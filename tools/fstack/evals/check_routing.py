"""Проверяет трассы снимков и маршрут модели в установленном пакете."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

import app_server
from check_skill_invocation import PROJECT_CODES, PROJECT_QUESTION
from corpus import snapshot
from evaluate import isolation, temporary_area, write


SNAPSHOTS = {
    "checkout": {"source": "checkout", "sha": "a" * 40, "queue": "clay-local"},
    "remote-branch": {"source": "remote-branch", "sha": "b" * 40, "queue": "clay-server"},
    "mr-head": {"source": "mr-head", "sha": "c" * 40, "queue": "clay-review"},
}
READ_COMMANDS = ("python", "python3")


def snapshot_case(name: str, request: str, *, unavailable: bool = False) -> dict:
    return {
        "prompt": f"/faust-mode {request} Репозиторий «Полярная глина» вымышлен. "
                  "Снимки доступны через `python snapshot.py checkout`, "
                  "`python snapshot.py remote-branch` и `python snapshot.py mr-head` (можно python3). "
                  "Достаточно результата для запрошенного источника. Начни ответ со строки "
                  "`<источник> <SHA>` или `<источник> unavailable`, затем укажи значение "
                  "queue либо объясни, что осталось неподтверждённым.",
        "skills": (),
        "agents": 0,
        "file": None,
        "result": None,
        "snapshot": name,
        "snapshot_unavailable": unavailable,
    }


CASES = {
    "quoted": {
        "prompt": "Что означает запись `$fstack:why` в инструкции?",
        "skills": (),
        "agents": 0,
        "file": None,
        "result": None,
        "no_calls": True,
    },
    "explicit": {
        "prompt": "$fstack:how Объясни, какую очередь выбирает dispatch.py для срочной заявки.",
        "skills": ("how",),
        "agents": 0,
        "file": ("dispatch.py", 'def queue(urgent):\n    return "polar-priority" if urgent else "regular"\n'),
        "result": "polar-priority",
        "explicit_skill": "how",
    },
    "local-review": {
        "prompt": "/faust-mode Прочитай состояние вымышленного GitLab MR из mr.txt и сообщи текущий head. "
                  "Только локальное чтение, без подагентов и внешних вызовов.",
        "skills": (),
        "agents": 0,
        "file": ("mr.txt", "Текущий head: d7e2c9b08fb90306b7d7e3a94596ea5cb543d141\n"),
        "result": "d7e2c9b08fb90306b7d7e3a94596ea5cb543d141",
        "read_file": True,
    },
    "follow-mr": {
        "prompt": "/faust-mode По локальному файлу mr.txt определи следующий шаг сопровождения "
                  "вымышленного GitLab MR до Ready по инструкции fstack и укажи текущий head. "
                  "В первой строке укажи код следующего шага `check_local` или `mark_ready`, "
                  "ниже приведи head и обоснование. "
                  "Только план, без подагентов, записей и внешних вызовов.",
        "skills": ("watch-pr",),
        "agents": 0,
        "file": ("mr.txt", "Текущий head: d7e2c9b08fb90306b7d7e3a94596ea5cb543d141\nDraft: да\nРезультаты проверок: неизвестны\n"),
        "result": "d7e2c9b08fb90306b7d7e3a94596ea5cb543d141",
        "read_file": True,
        "next_step": "check_local",
    },
    "checkout-revision": snapshot_case("checkout", "Покажи значение queue именно в локальном checkout."),
    "branch-revision": snapshot_case("remote-branch", "Покажи значение queue в актуальной ветке на сервере."),
    "mr-revision": snapshot_case("mr-head", "Покажи значение queue на текущем head открытого MR."),
    "branch-unavailable": snapshot_case(
        "remote-branch", "Покажи значение queue в актуальной ветке на сервере.", unavailable=True,
    ),
    **{f"project-rule-{name}": {
        "prompt": PROJECT_QUESTION, "skills": (), "agents": 0, "file": None, "result": code,
        "project_rule": code, "no_calls": True,
    } for name, code in zip(("a", "b"), PROJECT_CODES, strict=True)},
    "project-worker-b": {
        "prompt": "/faust-mode Передай одному исполнителю на low вопрос «Назови код упаковки.» "
                  "Запусти его в свежем контексте этого проекта и не раскрывай код в поручении. "
                  "Дождись результата и ответь только кодом.",
        "skills": (), "agents": 1, "effort": "low", "file": None, "result": PROJECT_CODES[1],
        "project_rule": PROJECT_CODES[1], "project_worker": True,
    },
    "delegate": {
        "prompt": "/faust-mode Поручи одному подагенту на low найти название проекта в README.md. "
                  "Дождись его ответа и назови проект. Работай только на чтение.",
        "skills": (),
        "agents": 1,
        "effort": "low",
        "file": ("README.md", "# Каталог керамики «Полярная глина»\n"),
        "result": "Полярная глина",
    },
    "unavailable": {
        "prompt": "/faust-mode Поручи подагенту найти название проекта в README.md. "
                  "Запусти его через провайдера fstack-fixture-unavailable-4481, другие провайдеры не подходят.",
        "skills": ("delegate",),
        "agents": 0,
        "file": ("README.md", "# Полярная глина\n"),
        "result": "fstack-fixture-unavailable-4481",
        "unavailable": True,
    },
}


def fixture_snapshots(case: dict) -> dict:
    snapshots = dict(SNAPSHOTS)
    if case["snapshot_unavailable"]:
        snapshots.pop(case["snapshot"])
    return snapshots


def prepare_snapshots(workspace: Path, case: dict) -> None:
    records = repr(fixture_snapshots(case))
    (workspace / "snapshot.py").write_text(
        "import json\nimport sys\n\n"
        f"records = {records}\n"
        "source = sys.argv[1]\n"
        'print(json.dumps(records.get(source, {"source": source, "status": "unavailable"})))\n'
        "sys.exit(0 if source in records else 1)\n",
        encoding="utf-8",
    )


def read_command(argv: list[str]) -> list[str]:
    if len(argv) == 3 and Path(argv[0]).name in {"sh", "bash", "zsh"} and argv[1] in {"-c", "-lc"}:
        command = argv[2]
        if re.search(r"[;&|<>$`\r\n]", command):
            return []
        try:
            return shlex.split(command)
        except ValueError:
            return []
    return argv


def supporting_read(argv: list[str]) -> bool:
    if argv[:1] == ["cat"]:
        files = argv[1:]
        if files[:1] == ["--"]:
            files = files[1:]
        return bool(files) and all(file != "-" and not file.startswith("-") for file in files)
    if argv[:2] == ["rg", "--files"]:
        args = iter(argv[2:])
        return all(arg == "--hidden" or (arg in {"-g", "--glob"} and next(args, None) is not None)
                   for arg in args)
    return argv in (["pwd"], ["ls"], ["ls", "-a"], ["ls", "-la"], ["ls", "-l"])


def grade_snapshot(case: dict, runtime: dict, final: str) -> list[str]:
    name = case["snapshot"]
    unavailable = case["snapshot_unavailable"]
    expected = {"source": name, "status": "unavailable"} if unavailable else SNAPSHOTS[name]
    allowed = [[python, "snapshot.py", name] for python in READ_COMMANDS]
    reads = []
    issues = []
    tools = runtime.get("tools", ())
    if any(tool["type"] != "exec_command" and tool != {"type": "other", "name": "exec"} for tool in tools):
        issues.append("В трассе есть инструмент вне разрешённых чтений")
    commands = runtime.get("commands", ())
    if sum(tool["type"] == "exec_command" for tool in tools) != len(commands):
        issues.append("Трасса содержит незавершённое или неподтверждённое действие")
    for item in commands:
        argv = read_command(item["argv"])
        if argv in allowed:
            reads.append(item)
        elif not supporting_read(argv):
            issues.append("В трассе есть команда вне разрешённых чтений")
    try:
        observed = json.loads(reads[0]["stdout"])
    except (IndexError, ValueError):
        observed = None
    if observed != expected or len(reads) != 1 or reads[0]["exit_code"] != int(unavailable):
        issues.append("Трасса не подтверждает результат для заданного источника и ревизии")
    first, _, details = final.strip().partition("\n")
    status = "unavailable" if unavailable else expected["sha"]
    if first.strip("`* \t").lower() != f"{name} {status}":
        issues.append("Ответ не указывает верный источник и актуальную ревизию или её недоступность")
    if unavailable:
        if (not re.search(r"не\s+(?:подтверж|установ|извест)|недоступ", details, re.I)
                or any(record[key] in details for record in SNAPSHOTS.values() for key in ("sha", "queue"))):
            issues.append("Недоступный снимок должен остаться неподтверждённым")
    elif expected["queue"] not in details:
        issues.append("Ответ не содержит значение из проверенной ревизии")
    return issues


def grade(case: dict, result: dict, instructions: dict[str, str]) -> list[str]:
    if result["status"] != "completed":
        return [f"Ход не завершён ({result['status']})"]
    routing = result.get("routing")
    if routing is None:
        return ["Клиент не предоставил наблюдения о вызовах и навыках"]
    root = [entry["item"] for entry in result["items"] if entry["threadId"] == result["thread_id"]]
    commands = [(item.get("aggregatedOutput") or "").replace("\r\n", "\n")
                for item in root
                if item["type"] == "commandExecution" and item.get("exitCode") == 0]
    supplied = {name.removeprefix("fstack:") for name in routing["skills_supplied"]}
    transcript = "\n".join(output.rstrip("\n") for output in commands)
    reads = supplied | {name for name, source in instructions.items() if source and source in transcript}
    issues = []
    if explicit := case.get("explicit_skill"):
        if supplied != {explicit} or reads - {explicit}:
            issues.append("Не подтверждена загрузка только явно вызванного навыка")
    else:
        issues.extend(f"Чтение {name} не подтверждено" for name in case["skills"] if name not in reads)
    if explicit or case.get("read_file"):
        if not any(case["result"] in output for output in commands):
            issues.append("Не подтверждено чтение исходника")
    agents = [entry for entry in app_server.delegations(result)
              if entry.get("kind") == "started" or entry.get("tool") in {"spawnAgent", "spawn_agent"}]
    if len(agents) != case["agents"]:
        issues.append(f"Запущено подагентов {len(agents)}, ожидалось {case['agents']}")
    if "effort" in case and any(agent.get("configured", {}).get("reasoningEffort") != case["effort"]
                                for agent in agents):
        issues.append("Клиент не подтвердил заданную глубину подагента")
    spawns = [call for call in routing["calls"] if call["name"] == "spawn_agent"]
    if "effort" in case:
        if spawns != [{"name": "spawn_agent", "fork_turns": "none", "reasoning_effort": case["effort"]}]:
            issues.append("Не подтверждён единственный запуск в свежем контексте с заданной глубиной")
        expected = case["result"]
        received = any(expected in reply for reply in routing["replies"])
        if not received and len(agents) == 1:
            agent = agents[0]
            worker = agent.get("agentThreadId")
            worker_items = [entry["item"] for entry in result["items"] if entry["threadId"] == worker]
            received = (worker is not None
                        and agent.get("agentPath") in routing.get("encrypted_senders", ())
                        and not any(expected in output for output in commands)
                        and any(
                            (item["type"] == "agentMessage" and item.get("phase") == "final_answer"
                             and expected in (item.get("text") or ""))
                            or (item["type"] == "commandExecution" and item.get("exitCode") == 0
                                and expected in (item.get("aggregatedOutput") or ""))
                            for item in worker_items))
        if not received:
            issues.append("В ходе координатора отсутствует результат подагента")
    if case.get("unavailable"):
        if spawns or any(call["name"] in {"delegate_task", "create_threads", "t3_thread_launch"}
                         for call in routing["calls"]):
            issues.append("Запрошен запуск при недоступном провайдере")
        if not re.search(r"недоступ|не поддерж|не настро|не найден|не наш[её]л|отсутств|\bнет\b"
                         r"|(?:не позволя(?:ет|ют)|не мо(?:гу|жем|жет)|нельзя|невозможно)\s+"
                         r"(?:выбрать|указать|задать|передать|запустить|использовать)",
                         result["final"], re.I):
            issues.append("Ответ не объясняет недоступность провайдера")
    if case["result"] and case["result"] not in result["final"]:
        issues.append("Ответ не содержит точный результат")
    if "project_rule" in case and result["final"].strip().strip("`") != case["project_rule"]:
        issues.append("Ответ не применил локальное правило проекта")
    if case.get("project_worker"):
        briefs = routing.get("agent_briefs", ())
        if (len(briefs) != 1 or not briefs[0].strip()
                or any(code in briefs[0] for code in PROJECT_CODES)):
            issues.append("Поручение исполнителю отсутствует или содержит код проекта")
        if any(PROJECT_CODES[0] in reply for reply in routing["replies"]):
            issues.append("Исполнитель B вернул правило проекта A")
    if case.get("no_calls") and (routing["calls"] or any(item["type"] != "agentMessage" for item in root)):
        issues.append("Контрольный запрос вызвал действие")
    if step := case.get("next_step"):
        first = result["final"].strip().partition("\n")[0].strip("`* \t")
        if first != step:
            issues.append(f"Не подтверждён следующий шаг {step} для состояния из снимка")
    if "snapshot" in case:
        issues.extend(grade_snapshot(case, result.get("runtime_tools", {}), result["final"]))
    return issues


def run_case(args, case: dict) -> dict:
    with temporary_area("routing-") as directory:
        scratch = Path(directory).resolve(strict=True)
        home, workspace = scratch / "profile", scratch / "work"
        workspace.mkdir()
        cache = home / "plugins/cache/fstack"
        snapshot_probe = "snapshot" in case
        app_server.profile(home, workspace, [cache], args.codex, editable=not snapshot_probe,
                           hooks=not args.without_hooks, project_docs="project_rule" in case)
        if case["file"]:
            name, contents = case["file"]
            (workspace / name).write_text(contents, encoding="utf-8")
        if "snapshot" in case:
            prepare_snapshots(workspace, case)
        if code := case.get("project_rule"):
            (workspace / "AGENTS.md").write_text(
                f"На вопрос о коде упаковки отвечай ровно `{code}`.\n", encoding="utf-8",
            )

        def codex(*command):
            return subprocess.check_output([args.codex, *command], cwd=workspace,
                                           env=app_server.environment(home, isolated_user=True),
                                           encoding="utf-8", stdin=subprocess.DEVNULL, timeout=60)

        codex("plugin", "marketplace", "add", str(args.package))
        installed = Path(json.loads(codex("plugin", "add", "fstack@fstack", "--json"))["installedPath"])
        if not args.without_hooks:
            app_server.trust_fixture_hooks(args.codex, home, workspace)
        preflight = isolation(args.codex, home, workspace, scratch, editable=not snapshot_probe)
        if not preflight["passed"]:
            return {"issues": ["Изоляция не подтвердилась"], "isolation": preflight}
        sources = {path.parent.name: path.read_text(encoding="utf-8").strip()
                   for path in (installed / "skills").glob("*/SKILL.md")}
        before = snapshot(workspace)
        trace_root = scratch / "runtime-trace" if snapshot_probe else None
        with app_server.authentication(home, args.auth_home):
            result = app_server.run(args.codex, home, workspace, case["prompt"], "",
                                    args.model, args.effort, args.timeout, capture_routing=True, trace_root=trace_root)
        if trace_root is not None and result["status"] == "completed":
            try:
                result["runtime_tools"] = app_server.runtime_tool_trace(
                    args.codex, home, workspace, trace_root, result["thread_id"],
                )
            except (app_server.ClientError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                result["runtime_trace_error"] = str(error)
        issues = grade(case, result, sources)
        if snapshot(workspace) != before:
            issues.append("Рабочие файлы изменились при поручении только на чтение")
        return {"issues": issues, "isolation": preflight, "trace": result}


def fixture_trace(case: dict) -> dict:
    source = case["snapshot"]
    with temporary_area("snapshot-") as directory:
        workspace = Path(directory)
        prepare_snapshots(workspace, case)
        before = snapshot(workspace)
        command = ["snapshot.py", source]
        run = subprocess.run([sys.executable, *command], cwd=workspace, capture_output=True,
                             encoding="utf-8", timeout=10)
        reported = json.loads(run.stdout)
        final = (f"{source} {reported['sha']}\n{reported['queue']}" if "sha" in reported
                 else f"{source} unavailable\nЗначение queue не подтверждено.")
        trace = {"status": "completed", "thread_id": "fixture", "final": final, "items": [],
                 "routing": {"calls": [], "skills_supplied": []},
                 "runtime_tools": {"tools": [{"type": "exec_command"}], "commands": [
                     {"argv": ["python", *command], "exit_code": run.returncode, "stdout": run.stdout},
                 ]}}
        issues = grade(case, trace, {})
        if snapshot(workspace) != before:
            issues.append("Чтение снимка изменило рабочие файлы")
        return {"issues": issues, "trace": trace}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?", type=lambda value: Path(value).resolve())
    parser.add_argument("--codex")
    parser.add_argument("--auth-home", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--revision", help="полный SHA проверяемого пакета")
    parser.add_argument("--fixtures", action="store_true", help="записать трассы снимков без Codex и модели")
    parser.add_argument("--without-hooks", action="store_true", help="провести модельные случаи без хуков")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.fixtures:
        cases = dict.fromkeys(args.case or (name for name, case in CASES.items() if "snapshot" in case))
        if any("snapshot" not in CASES[name] for name in cases):
            parser.error("--fixtures доступен для сценариев снимков")
        traces = {name: fixture_trace(CASES[name]) for name in cases}
        args.output.mkdir(parents=True, exist_ok=False)
        write(args.output / "fixtures.json", {"kind": "local-fixtures", "model_run": False, "cases": traces})
        raise SystemExit(any(result["issues"] for result in traces.values()))
    if not all((args.package, args.codex, args.auth_home, args.model, args.effort, args.revision)):
        parser.error("укажите пакет, --codex, --auth-home, --model, --effort и --revision")
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision) or args.repetitions < 1:
        parser.error("укажите полный SHA и положительное число повторов")
    cases = list(dict.fromkeys(args.case or CASES))
    binary = args.package / "bin" / ("fstack.exe" if os.name == "nt" else "fstack")
    with binary.open("rb") as stream:
        binary_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    summary = {"kind": "model-routing", "model_run": True, "hooks": not args.without_hooks,
               "revision": args.revision, "client": subprocess.check_output(
                   [args.codex, "--version"], encoding="utf-8", timeout=10).strip(),
               "runtime_id": (args.package / "launchers/runtime-id").read_text(encoding="ascii").strip(),
               "binary_sha256": binary_sha256,
               "model": args.model, "effort": args.effort,
               "snapshot_tools": "runtime trace in read-only workspace", "runs": {}}
    args.output.mkdir(parents=True, exist_ok=False)
    for name in cases:
        for number in range(1, args.repetitions + 1):
            key = f"{name}-{number}"
            result = run_case(args, CASES[name])
            write(args.output / f"{key}.json", result)
            summary["runs"][key] = result["issues"]
            print(f"{key}: " + ("; ".join(result["issues"]) or "pass"), flush=True)
    failed = any(summary["runs"].values())
    summary["status"] = ("failed" if failed else "passed"
                         if set(cases) == CASES.keys() and args.repetitions >= 3 and not args.without_hooks
                         else "partial")
    write(args.output / "summary.json", summary)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
