"""Связь проверяемой установки с Git и полнота сохранённых наблюдений."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess

import corpus
from evaluate import fingerprint, read


def freeze_package(package: Path, repo: Path, revision: str, binary_sha256: str, target: Path) -> str:
    """В работу идёт отдельный снимок из Git с проверенной копией бинарника."""
    if corpus.resolve(repo, revision) != revision:
        raise ValueError("Ожидался точный коммит пакета")
    expected = corpus.extract(repo, revision, target, ["."])
    actual = corpus.snapshot(package)
    binary = "bin/fstack.exe" if os.name == "nt" else "bin/fstack"
    if actual.pop(binary, {}).get("sha256") != binary_sha256:
        raise ValueError("Бинарник не совпадает с контрольной суммой сборки")

    def identity(files):
        return {path: (item["sha256"], bool(item["mode"] & 0o111)) for path, item in files.items()}

    if identity(actual) != identity(expected):
        raise ValueError("Файлы пакета не совпадают с git archive указанного SHA")
    (target / "bin").mkdir(exist_ok=True)
    shutil.copy(package / binary, target / binary)
    with (target / binary).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != binary_sha256:
            raise ValueError("Бинарник изменился при копировании")
    return corpus.digest(identity(expected))


def manifest(args, cases: dict, source_digest: str) -> dict:
    return {"kind": "model-routing", "model_run": True, "hooks": not args.without_hooks,
            "revision": args.revision, "client": subprocess.check_output(
                [args.codex, "--version"], encoding="utf-8", timeout=10).strip(),
            "runtime_id": (args.package / "launchers/runtime-id").read_text(encoding="ascii").strip(),
            "source_sha256": source_digest, "binary_sha256": args.binary_sha256,
            "model": args.model, "effort": args.effort,
            "case_plan": {"runner_sha256": fingerprint(), "system": platform.platform(),
                          "inputs_sha256": corpus.digest(cases), "repetitions": args.repetitions,
                          "timeout": args.timeout, "runs": [f"{name}-{n}" for name in cases
                                                          for n in range(1, args.repetitions + 1)]}}


def verified_reports(directory: Path, expected: dict):
    summary = read(directory / "summary.json")
    plan = expected["case_plan"]
    if (summary.get("status") != "passed" or not expected["hooks"] or plan["repetitions"] < 3
            or any(summary.get(key) != value for key, value in expected.items())):
        raise ValueError("Неполный отчёт или несовпадение с проверяемой поставкой и планом")
    for field in ("runs", "metrics", "traces"):
        if set(summary[field]) != set(plan["runs"]):
            raise ValueError(f"Неполный набор {field}")
    seen = set()
    for key in plan["runs"]:
        report = read(directory / f"{key}.json")
        trace = report["trace"]
        if (summary["traces"][key] != corpus.digest(report) or summary["runs"][key] != []
                or report["issues"] != [] or report["isolation"]["passed"] is not True
                or not trace["thread_id"] or trace["thread_id"] in seen):
            raise ValueError(f"Неподтверждённый прогон {key}")
        seen.add(trace["thread_id"])
        yield key, report, summary["metrics"][key]
