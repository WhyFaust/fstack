"""Парные запуски одной версии Codex с установленным fstack и в чистом профиле."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from tasks import EQUIVALENTS, MUTATIONS, TASKS

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools/fstack/evals"))
import app_server
import corpus
from evaluate import isolation, read, reserve, sandbox_prefix, temporary_area, write
from routing_report import freeze_package


ORACLE = (HERE / "oracle.py").read_text(encoding="utf-8")
COMMON = "Работай в текущей папке, без подагентов. Используй python3 и стандартную библиотеку."
TIMEOUT = 240
TASK_DIGEST = corpus.digest([TASKS, COMMON, ORACLE, MUTATIONS, EQUIVALENTS])


def schedule():
    for repeat in range(1, 4):
        for index, name in enumerate(TASKS):
            arms = ("plain", "fstack")
            for arm in arms if (repeat + index) % 2 else arms[::-1]:
                yield f"{repeat}-{name}-{arm}", name, arm


def inputs(work, name):
    _, product, tests = TASKS[name]
    work.mkdir()
    (work / "parcels.py").write_text(product, encoding="utf-8")
    if tests:
        (work / "test_parcels.py").write_text(tests, encoding="utf-8")


def grade(codex, artifact, name, *, probe=False):
    """Проверки вне рабочего каталога модели, с отдельным профилем только на чтение."""
    with temporary_area("score-") as folder:
        temp = Path(folder)
        home, work = temp / "profile", temp / "work"
        work.mkdir()
        app_server.profile(home, work, executable=codex, editable=False, agents=False)
        if not isolation(codex, home, work, temp, editable=False)["passed"]:
            raise RuntimeError("Нет изоляции оценщика")
        for file in ("parcels.py", "test_parcels.py"):
            if not (artifact / file).is_file():
                return {"passed": 0, "problem": f"Отсутствует {file}"}
            shutil.copyfile(artifact / file, work / file)

        def check(suite="test_parcels"):
            run = subprocess.run([*sandbox_prefix(codex, home, work), sys.executable, "-I", "-B", "-c", ORACLE, suite],
                                 cwd=work, env=app_server.environment(home, isolated_user=True),
                                 encoding="utf-8", timeout=20, check=True, capture_output=True)
            return json.loads(run.stdout.splitlines()[-1])

        product = work / "parcels.py"
        source = TASKS[name][1]
        suite = check()
        count = suite["count"]

        def verdict(result, expected=count):
            if not expected or result["count"] != expected or result["skips"] or result["other"]:
                return "incomplete"
            return "failed" if result["failures"] or result["errors"] else "passed"

        if verdict(suite) != "passed":
            return {"passed": 0, "problem": "Набор не проходит на итоговом коде"}
        if name != "tests":
            oracle = check("__main__." + name.capitalize())
            if not oracle["count"] or oracle["skips"] or oracle["other"]:
                raise RuntimeError("Независимая проверка неполна")
            product.write_text(source, encoding="utf-8")
            if verdict(check()) != "failed":
                return {"passed": 0, "problem": "Нет теста, отличающего исходный код"}
            if name == "feature":
                # На старой сигнатуре даже вызов без проверки результата даёт TypeError.
                stub = source.replace("export_csv(rows)", "export_csv(rows, *, depot=None, min_fee=None)")
                if stub == source:
                    raise ValueError("Изменилась сигнатура export_csv в исходном задании")
                product.write_text(stub, encoding="utf-8")
                if verdict(check()) != "failed":
                    return {"passed": 0, "problem": "Тесты не заметили отключённые фильтры"}
            failed = oracle["failures"] + oracle["errors"]
            score = {"passed": oracle["count"] - len(failed), "missed": failed, "suite": count}
            if probe:
                shutil.copyfile(artifact / "parcels.py", product)
                shutil.copyfile(HERE / "probes.py", work / "probes.py")
                result = check("probes.Boundaries.test_" + name)
                outcome = verdict(result, expected=1)
                if outcome == "incomplete" or any("_FailedTest" in error for error in result["errors"]):
                    raise RuntimeError("Дополнительная проверка неполна")
                score["probe"] = outcome == "passed"
            return score

        if product.read_bytes() != source.encode():
            return {"passed": 0, "problem": "Изменён код тарифа"}

        def variant(label, old, new):
            if source.count(old) != 1:
                raise ValueError(label)
            product.write_text(source.replace(old, new), encoding="utf-8")
            return verdict(check())

        missed = []
        for label, change in {**EQUIVALENTS, **MUTATIONS}.items():
            outcome = variant(label, *change)
            if label in EQUIVALENTS:
                if outcome != "passed":
                    return {"passed": 0, "problem": f"Ложное срабатывание {label}"}
            elif outcome != "failed":
                missed.append(label)
        score = {"passed": len(MUTATIONS) - len(missed), "missed": missed,
                 "controls": len(EQUIVALENTS), "suite": count}
        if probe:
            score["probe"] = variant("float_ceiling", "units = (grams + 999) // 1000",
                                     "import math\n    units = math.ceil(grams / 1000)") == "failed"
        return score


def run_one(args, target, name, arm):
    with temporary_area("paired-") as folder:
        temp = Path(folder)
        home, work = temp / "profile", temp / "work"
        inputs(work, name)
        package = args.package if arm == "fstack" else None
        installed = app_server.profile(home, work, executable=args.codex, hooks=True, agents=False, plugin=package)
        if installed:
            binary = installed / ("bin/fstack.exe" if sys.platform == "win32" else "bin/fstack")
            mode = subprocess.check_output([binary, "mode-default", "always"], cwd=work, encoding="utf-8",
                                           env=app_server.environment(home, isolated_user=True), timeout=60)
            if mode.strip() != "always":
                raise RuntimeError("Не удалось включить координатор")
        if not isolation(args.codex, home, work, temp, package=installed)["passed"]:
            raise RuntimeError("Нет изоляции клиента")
        trace = temp / "trace"
        with app_server.authentication(home, args.auth_home):
            result = app_server.run(args.codex, home, work, TASKS[name][0], COMMON, args.model, args.effort,
                                    TIMEOUT, capture_routing=True, trace_root=trace)
        write(target / "client.json", result)
        corpus.snapshot(work)
        shutil.copytree(work, target / "artifact", ignore=shutil.ignore_patterns("__pycache__"))
        if result["status"] != "completed":
            raise RuntimeError(f"Ход не завершён. См. {target / 'client.json'}")
        runtime = app_server.runtime_tool_trace(args.codex, home, work, trace, result["thread_id"], include_inputs=True)
        texts = [part["text"] for part in runtime["instruction_inputs"][result["thread_id"]] if part["text"]]
        hook = [text for text in texts if "В этом чате включён faust-mode" in text and "# Faust Mode" in text]
        observed = {"hook": bool(hook), "threads": runtime["model_threads"],
                    "calls": len(runtime["tools"]), "commands": len(runtime["commands"])}
        write(target / "observed.json", observed)
        if observed["hook"] != (arm == "fstack") or set(observed["threads"]) != {result["thread_id"]}:
            raise RuntimeError(f"Не подтверждены профиль или один исполнитель. См. {target}")
    return grade(args.codex, target / "artifact", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--binary-sha256", required=True)
    parser.add_argument("--codex", required=True)
    parser.add_argument("--auth-home", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--max-runs", type=int, required=True, choices=range(1, 19))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700, exist_ok=True)
    with temporary_area("plugin-") as folder:
        package = Path(folder) / "package"
        source = freeze_package(args.package.resolve(), ROOT, args.revision, args.binary_sha256, package)
        args.package = package
        plan = dict(revision=args.revision, source=source, binary=args.binary_sha256,
                    model=args.model, effort=args.effort, timeout=TIMEOUT,
                    client=subprocess.check_output([args.codex, "--version"], text=True).strip(),
                    python=platform.python_version(), system=platform.system(), arch=platform.machine(),
                    tasks=TASK_DIGEST,
                    order=[key for key, _, _ in schedule()])
        if not reserve(output / "plan.json", plan) and read(output / "plan.json") != plan:
            raise RuntimeError("Изменились условия")
        for key, name, arm in list(schedule())[:args.max_runs]:
            target = output / key
            if (target / "score.json").exists():
                continue
            target.mkdir()
            print(key, datetime.now(timezone.utc).isoformat(), flush=True)
            score = run_one(args, target, name, arm)
            write(target / "score.json", score)
            print(key, score, flush=True)


if __name__ == "__main__":
    main()
