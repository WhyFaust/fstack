"""Измеряет штатные вызовы координатора с проверкой контекста каждого ответа."""
import argparse
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from http.client import HTTPException
import json
import math
import os
from pathlib import Path, PurePath, PureWindowsPath
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[3]
EVENT = "UserPromptSubmit"
BUILD_EVIDENCE = "cargo compiler-artifact from measured sources"
LABELS = {
    "cold_inactive": "Обычный запрос с новым профилем",
    "explicit_activation": "Явное включение с новым профилем",
    "warm_continuation": "Продолжение включённого чата",
}
WARMUPS = {"cold_inactive": 0, "explicit_activation": 0, "warm_continuation": 1}
ACTIVE = "В этом чате включён faust-mode до команды /faust-mode-off."
INACTIVE = "Faust-mode выключен."
EMPTY_RESPONSE = hashlib.sha256(b"{}").hexdigest()
Observation = dict[str, str | int]
REPOSITORY = "WhyFaust/fstack"
RELEASE_TIMES = ("open_seconds", "ready_seconds", "warm_open_seconds", "warm_ready_seconds")


def fingerprint(paths: Iterable[Path], root: Path = ROOT) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def inputs() -> dict[str, str]:
    runtime = ROOT / "tools/fstack"
    return {
        "runtime_sha256": fingerprint([
            *runtime.glob("src/**/*.rs"), runtime / "Cargo.toml", runtime / "Cargo.lock",
        ]),
        "package_sha256": fingerprint([
            ROOT / "docs/skills.md", ROOT / ".codex-plugin/plugin.json",
            *ROOT.glob("skills/*/SKILL*.md"),
        ]),
        "harness_sha256": fingerprint([Path(__file__).resolve()]),
    }


def expect_context(value: object, root: PurePath, *, active: bool) -> Observation:
    if value == {} and not active:
        context = ""
    else:
        if not isinstance(value, dict) or set(value) != {"hookSpecificOutput"}:
            raise ValueError("Хук вернул неожиданный ответ или служебное сообщение")
        output = value["hookSpecificOutput"]
        if not isinstance(output, dict) or output.get("hookEventName") != EVENT:
            raise ValueError("Хук вернул контекст другого события")
        context = output.get("additionalContext")
        if not isinstance(context, str) or not context:
            raise ValueError("Хук не передал текст контекста")
    if active:
        if not context.startswith(ACTIVE) or INACTIVE in context:
            raise ValueError("Хук не подтвердил постоянное включение координатора")
        if "База ссылок:" in context:
            paths = ["skills/faust-mode"]
            if str(root / "skills/faust-mode/SKILL.md") in context:
                raise ValueError("Хук просит открыть уже переданный файл")
        else:
            paths = ["skills/faust-mode/SKILL.md"]
        if "# Faust Mode" not in context:
            paths += ["skills/route/SKILL.md", "docs/skills.md"]
        for relative in paths:
            path = root / relative
            spellings = [str(path)]
            if isinstance(path, PureWindowsPath) and path.is_absolute():
                normal = str(path)
                if normal.startswith("\\\\") and not normal.startswith(("\\\\?\\", "\\\\.\\")):
                    spellings.append("\\\\?\\UNC\\" + normal[2:])
                elif not normal.startswith("\\\\"):
                    spellings.append("\\\\?\\" + normal)
            alternatives = "|".join(map(re.escape, spellings))
            if not re.search(r"(?<!\S)(?:" + alternatives + r")(?=[.,;:]?(?:\s|$))", context):
                raise ValueError("Хук потерял путь к методу или каталогу пакета")
    elif context and (not context.startswith(INACTIVE) or "включён faust-mode" in context):
        raise ValueError("Обычный запрос самопроизвольно включил координатор")
    if any(re.fullmatch(r"[a-z0-9-]+ — .+", line) for line in context.splitlines()):
        raise ValueError("Хук передал строки каталога вместо одного пути")
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return {
        "response_sha256": hashlib.sha256(encoded).hexdigest(),
        "context_bytes": len(context.encode("utf-8")),
        "index_entries": 0,
    }


def summary(samples: list[int | float]) -> dict[str, float]:
    if not samples or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in samples):
        raise ValueError("Замеры должны быть непустыми, конечными и неотрицательными")
    return {
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 3),
    }


def measure(prepare: Callable[[int], Callable[[], Observation]], samples: int,
            warmups: int = 0) -> dict:
    timings, responses = [], []
    for index in range(-warmups, samples):
        operation = prepare(index)
        started = time.perf_counter_ns()
        response = operation()
        elapsed = round((time.perf_counter_ns() - started) / 1_000_000, 3)
        if index >= 0:
            timings.append(elapsed)
            responses.append(response)
    return {"samples_ms": timings, "responses": responses, "warmups": warmups,
            **summary(timings), "verified": True}


def build(target: str | None) -> Path:
    command = ["cargo", "+1.90.0", "build", "--release", "--locked", "--message-format=json",
               "--manifest-path", str(ROOT / "tools/fstack/Cargo.toml")]
    if target:
        command += ["--target", target]
    completed = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, check=True)
    artifacts = [json.loads(line) for line in completed.stdout.splitlines()]
    binaries = [Path(item["executable"]) for item in artifacts
                if item.get("reason") == "compiler-artifact" and item.get("executable")
                and item["target"]["name"] == "fstack"]
    if len(binaries) != 1:
        raise ValueError("Cargo не вернул единственный исполняемый файл fstack")
    return binaries[0].resolve(strict=True)


class HookRunner:
    def __init__(self, directory: Path, binary: Path, package: Path):
        self.binary, self.package = binary, package
        self.project = directory / "project"
        self.project.mkdir(parents=True)
        keep = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "LANG", "LC_ALL"}
        self.env = {key: value for key, value in os.environ.items() if key.upper() in keep}
        for name, folder in {
            "CODEX_HOME": "codex", "HOME": "user", "USERPROFILE": "user",
            "APPDATA": "config", "LOCALAPPDATA": "cache",
            "XDG_CONFIG_HOME": "config", "XDG_CACHE_HOME": "cache",
        }.items():
            path = directory / folder
            path.mkdir(exist_ok=True)
            self.env[name] = str(path)

    def invoke(self, prompt: str, turn: str, *, active: bool) -> Observation:
        payload = {
            "hook_event_name": EVENT, "session_id": "benchmark", "turn_id": turn,
            "cwd": str(self.project), "prompt": prompt, "permission_mode": "default",
            "collaboration_mode": {"mode": "default"}, "transcript_path": None,
        }
        result = subprocess.run(
            [str(self.binary), "--package", str(self.package), "hook", EVENT],
            input=json.dumps(payload, ensure_ascii=False).encode(),
            capture_output=True, cwd=self.project, env=self.env, timeout=10,
        )
        if result.returncode or result.stderr:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Вызов координатора завершился с кодом {result.returncode}: {detail}")
        return expect_context(json.loads(result.stdout), self.package, active=active)


def run(args: argparse.Namespace) -> None:
    before = inputs()
    binary = build(args.target)
    subprocess.run([binary, "--package", ROOT, "check-package", ROOT], stdout=sys.stderr, check=True)
    methods = sum(1 for path in ROOT.glob("skills/*/SKILL.md") if path.is_file())
    binary_hash = hashlib.sha256(binary.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="fstack-benchmark-") as temporary:
        temporary = Path(temporary).resolve()

        def fresh(name: str, prompt: str, active: bool):
            def prepare(sample: int):
                runner = HookRunner(temporary / name / str(sample), binary, ROOT)
                return lambda: runner.invoke(prompt, "measured", active=active)
            return prepare

        results = {
            "cold_inactive": measure(fresh("inactive", "Проверь модуль.", False), args.samples),
            "explicit_activation": measure(fresh("activate", "/faust-mode Проверь модуль.", True), args.samples),
        }
        runner = HookRunner(temporary / "continuation", binary, ROOT)
        runner.invoke("/faust-mode Проверь модуль.", "setup", active=True)
        results["warm_continuation"] = measure(
            lambda sample: lambda: runner.invoke("Продолжи проверку.", f"turn-{sample}", active=True),
            args.samples, WARMUPS["warm_continuation"],
        )
    if inputs() != before:
        raise ValueError("Исходники или пакет изменились во время замера; повторите запуск")
    if hashlib.sha256(binary.read_bytes()).hexdigest() != binary_hash:
        raise ValueError("Бинарник изменился во время замера; повторите запуск")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT))
    data = {
        "schema": 3, "kind": "coordinator", "created_at": datetime.now(timezone.utc).isoformat(),
        "revision": revision, "tracked_changes": dirty, "inputs": before,
        "binary_sha256": binary_hash,
        "build": {"toolchain": "1.90.0", "profile": "release", "locked": True,
                  "target": args.target, "verified_by": BUILD_EVIDENCE},
        "environment": {"system": platform.system(), "release": platform.release(),
                        "machine": platform.machine(), "processor": platform.processor(),
                        "python": platform.python_version()},
        "settings": {"samples": args.samples, "methods": methods, "event": EVENT,
                     "cold": "new process and isolated profile; operating-system caches retained"},
        "results": results,
    }
    validate_result(data)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "results": {k: summary(v["samples_ms"]) for k, v in results.items()}}, ensure_ascii=False))


def validate_result(data: object) -> None:
    if not isinstance(data, dict) or data.get("schema") not in (2, 3) or data.get("kind") != "coordinator":
        raise ValueError("Неизвестный формат результата замера координатора")
    try:
        settings = data["settings"]
        samples, methods = settings["samples"], settings["methods"]
        if type(samples) is not int or type(methods) is not int or samples < 5 or methods < 1:
            raise ValueError("Недостаточно замеров или неверное число методов")
        if settings["event"] != EVENT or set(data["results"]) != set(LABELS):
            raise ValueError("Неверное событие или неполный набор сценариев")
        if data["schema"] == 3:
            revision, build, env = data["revision"], data["build"], data["environment"]
            if (not re.fullmatch(r"[0-9a-f]{40}", revision) or type(data["tracked_changes"]) is not bool
                    or not re.fullmatch(r"\d+\.\d+\.\d+", build["toolchain"])
                    or build["profile"] != "release" or build["locked"] is not True
                    or build["verified_by"] != BUILD_EVIDENCE
                    or (build["target"] is not None and not re.fullmatch(r"[a-zA-Z0-9_.-]+", build["target"]))
                    or any(not isinstance(env[k], str) or not env[k].strip()
                           for k in ("system", "release", "machine", "python"))):
                raise ValueError("Не подтверждены ревизия, среда или параметры сборки")
        hashes = data["inputs"]
        if set(hashes) != {"runtime_sha256", "package_sha256", "harness_sha256"}:
            raise ValueError("Не зафиксированы входы измерителя")
        for value in [*hashes.values(), data["binary_sha256"]]:
            if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
                raise ValueError("Не зафиксированы хэши входов или бинарника")
        for name, result in data["results"].items():
            expected_entries = methods if data["schema"] == 2 and name == "explicit_activation" else 0
            if (result["verified"] is not True or type(result["warmups"]) is not int
                    or result["warmups"] != WARMUPS[name]
                    or not isinstance(result["samples_ms"], list)
                    or len(result["samples_ms"]) != samples
                    or not isinstance(result["responses"], list) or len(result["responses"]) != samples):
                raise ValueError("Отсутствуют успешные проверки, ответы или сырые замеры")
            for key, expected in summary(result["samples_ms"]).items():
                if type(result[key]) not in (int, float) or result[key] != expected:
                    raise ValueError("Агрегаты не соответствуют сырым замерам")
            for response in result["responses"]:
                digest, size = response["response_sha256"], response["context_bytes"]
                silent = digest == EMPTY_RESPONSE
                if (not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                        or type(size) is not int or size < 0 or (size == 0) != silent
                        or (silent and (data["schema"] != 3 or name != "cold_inactive"))
                        or type(response["index_entries"]) is not int
                        or response["index_entries"] != expected_entries):
                    raise ValueError("Не подтверждены контекст и индекс каждого ответа")
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Неполный или неверный формат результата") from error


def read_result(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_result(data)
    return data


def report(args: argparse.Namespace) -> None:
    data = read_result(args.input)
    if data["schema"] == 2:
        print("Исторический замер: при активации передавался полный индекс. Не сравнивайте с schema 3.",
              file=sys.stderr)
    print(json.dumps({name: summary(result["samples_ms"]) for name, result in data["results"].items()}, ensure_ascii=False))


def release_target() -> str:
    system, machine = platform.system(), platform.machine().lower()
    targets = {
        ("Windows", "amd64"): "x86_64-pc-windows-msvc",
        ("Linux", "x86_64"): "x86_64-unknown-linux-gnu",
        ("Darwin", "x86_64"): "x86_64-apple-darwin",
        ("Darwin", "arm64"): "aarch64-apple-darwin",
    }
    if (system, machine) not in targets:
        raise ValueError(f"Выпуск не поддерживает {system} {machine}")
    return targets[system, machine]


class PackagePreparationError(RuntimeError):
    def __init__(self, stage: str, error: Exception):
        super().__init__(str(error))
        self.stage = stage


@contextmanager
def preparation(stage: str):
    try:
        yield
    except (OSError, ValueError, HTTPException, BadZipFile, subprocess.SubprocessError) as error:
        raise PackagePreparationError(stage, error) from error


def published_package(tag: str, target: str, directory: Path, identity: dict) -> Path:
    asset = f"fstack-{tag[1:]}-{target}.zip"
    identity["archive"] = asset
    with preparation("tag"):
        directory.mkdir()
        ref = f"refs/tags/{tag}"
        refs = dict(line.split()[::-1] for line in subprocess.check_output(
            ["git", "ls-remote", "--exit-code", f"https://github.com/{REPOSITORY}.git", ref, f"{ref}^{{}}"],
            cwd=directory, text=True, timeout=30,
        ).splitlines())
        revision = refs.get(f"{ref}^{{}}") or refs.get(ref)
        if not revision or not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise ValueError(f"Git не подтвердил SHA тега {tag}")
        identity["revision"] = revision
    with preparation("download"):
        for name in (asset, f"{asset}.sha256"):
            url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}"
            with urlopen(url, timeout=60) as response, (directory / name).open("wb") as target_file:
                shutil.copyfileobj(response, target_file)
    archive = directory / asset
    with preparation("checksum"):
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if (directory / f"{asset}.sha256").read_text(encoding="ascii").strip() != f"{digest}  {asset}":
            raise ValueError(f"SHA-256 архива {asset} не совпадает с опубликованной суммой")
        identity["archive_sha256"] = digest
    with preparation("package"):
        root = directory / "fstack"
        with ZipFile(archive) as package:
            package.extractall(directory)
        binary = root / "bin" / ("fstack.exe" if os.name == "nt" else "fstack")
        if os.name != "nt":
            binary.chmod(0o755)
        if (root / "launchers/package-version").read_text(encoding="ascii").strip() != tag[1:]:
            raise ValueError(f"Версия в архиве {asset} отличается от тега")
        identity["runtime_id"] = (root / "launchers/runtime-id").read_text(encoding="ascii").strip()
        with binary.open("rb") as stream:
            identity["binary_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    return root


def release_statistics(observations: list[dict]) -> dict:
    results = {}
    for metric in RELEASE_TIMES:
        values = [round(row[metric] * 1000, 3) for row in observations]
        results[metric.removesuffix("_seconds")] = {
            "samples_ms": values, "min_ms": min(values), "max_ms": max(values), **summary(values),
        }
    return results


def measure_releases(args: argparse.Namespace) -> None:
    sys.path.insert(0, str(ROOT / "tools/fstack/evals"))
    from check_skill_invocation import check

    target = release_target()
    codex = str(Path(args.codex).resolve(strict=True))
    client = subprocess.check_output([codex, "--version"], encoding="utf-8", timeout=10).strip()
    releases = {}
    tags = args.tags
    with tempfile.TemporaryDirectory(prefix="fstack-release-bench-") as temporary:
        scratch = Path(temporary).resolve()
        packages = {}
        identities = {tag: {"client": client} for tag in tags}
        preparation_results = {}
        for tag in tags:
            try:
                packages[tag] = published_package(tag, target, scratch / tag, identities[tag])
            except PackagePreparationError as error:
                preparation_results[tag] = {"status": "failed", "stage": error.stage, "error": str(error)}
                print(f"{tag} [{error.stage}]: {error}", file=sys.stderr, flush=True)
            else:
                preparation_results[tag] = {"status": "ready"}
        observations = {tag: [] for tag in tags}
        failures = {tag: [] for tag in tags}
        for sample in range(args.samples):
            for tag in tags if sample % 2 == 0 else reversed(tags):
                if tag not in packages:
                    continue
                identity = identities[tag]
                try:
                    with tempfile.TemporaryDirectory(dir=scratch) as area:
                        result = check(packages[tag], codex, Path(area), measure_cold=True)
                    if (result["package_version"] != tag[1:]
                            or any(result[key] != identity[key] for key in ("runtime_id", "binary_sha256", "client"))):
                        raise ValueError("Codex установил другую версию или изменился клиент либо бинарник")
                    release_statistics([result])
                    for key in ("cold_hook_input_bytes", "warm_hook_input_bytes"):
                        if type(result[key]) is not int or result[key] < 1:
                            raise ValueError("Отсутствует измерение контекста хука")
                except (RuntimeError, TimeoutError, OSError, KeyError, TypeError, ValueError,
                        subprocess.SubprocessError) as error:
                    failures[tag].append({"sample": sample + 1, "stage": "measurement", "error": str(error)})
                    print(f"{tag} {sample + 1}/{args.samples}: {error}", file=sys.stderr, flush=True)
                    continue
                observations[tag].append(result)
                print(f"{tag} {sample + 1}/{args.samples}: {result['ready_seconds']:.3f} с", flush=True)
        for tag in tags:
            rows = observations[tag]
            context = {key: [row[key] for row in rows] for key in ("cold_hook_input_bytes", "warm_hook_input_bytes")}
            releases[tag] = {**identities[tag], "preparation": preparation_results[tag],
                             "verified": len(rows) == args.samples,
                             "successes": len(rows), "failures": failures[tag], "hook_input_bytes": context,
                             "results": release_statistics(rows) if rows else {}}
    data = {
        "schema": 1, "kind": "published-startup", "created_at": datetime.now(timezone.utc).isoformat(),
        "baseline": tags[0], "target": target, "samples": args.samples,
        "environment": {"os": platform.platform(), "python": platform.python_version()},
        "cache": {"cold": "empty fstack runtime cache for every sample", "warm": "same cache, new chat",
                  "os": "retained"},
        "transport": "GitHub Releases HTTPS", "response_provider": "local stub, no model calls",
        "releases": releases,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not all(entry["verified"] for entry in releases.values()):
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Сборка и проверяемые замеры координатора fstack без запуска моделей")
    sub = parser.add_subparsers(dest="command", required=True)
    runner = sub.add_parser("run")
    runner.add_argument("--target", help="Cargo target для сборки, по умолчанию текущая платформа")
    runner.add_argument("--output", type=Path, required=True)
    runner.add_argument("--samples", type=int, default=11)
    published = sub.add_parser("release", help="сравнить два опубликованных пакета в Codex CLI")
    published.add_argument("tags", nargs=2, metavar="TAG")
    published.add_argument("--codex", required=True, help="путь к исполняемому файлу Codex")
    published.add_argument("--output", type=Path, required=True)
    published.add_argument("--samples", type=int, default=20)
    reporter = sub.add_parser("report")
    reporter.add_argument("input", type=Path)
    args = parser.parse_args()
    if args.command == "release":
        if (args.samples < 5 or len(set(args.tags)) != 2
                or any(not re.fullmatch(r"v\d+\.\d+\.\d+", tag) for tag in args.tags)):
            parser.error("укажите два разных тега выпуска и не менее пяти замеров")
        measure_releases(args)
    elif args.command == "run":
        if args.samples < 5:
            parser.error("Нужно не менее пяти замеров")
        run(args)
    else:
        report(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
