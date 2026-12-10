import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import NamedTuple
import xml.etree.ElementTree as ET


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "blind_aqa"
IDS = ("041", "042")
CANDIDATES = ("1", "2", "3", "positive", "negative")
NORMALIZE = "parcel.strip().upper()"
DUPLICATE = 'raise ValueError("already scanned")'
MUTATIONS = (
    ("trim", "041", NORMALIZE, "parcel.upper()"),
    ("case", "041", NORMALIZE, "parcel.strip()"),
    ("number", "041", "return len(self.entries)", "return len(self.entries) + 1"),
    ("accepted", "042", DUPLICATE, "return 2"),
    ("partial_append", "042", DUPLICATE, f"self.entries.append(label)\n            {DUPLICATE}"),
    ("wrong_error", "042", DUPLICATE, 'raise RuntimeError("already scanned")'),
    ("lost_history", "042", DUPLICATE, f"self.entries.clear()\n            {DUPLICATE}"),
)


class Score(NamedTuple):
    clean: bool
    isolated: bool
    caught: tuple[str, ...]


def pytest_run(work: Path, product: str, selection: str | None = None) -> dict[str, bool]:
    (work / "parcels.py").write_text(product, encoding="utf-8")
    report = work / "result.xml"
    report.unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "PYTHON"))}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    args = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
            "--junitxml=result.xml", "test_manifest.py"]
    if selection:
        args += ["-k", f"test_ship_{selection}"]
    result = subprocess.run(args, cwd=work, env=env, capture_output=True, timeout=30)
    if result.returncode not in (0, 1) or not report.is_file():
        raise ValueError(f"pytest exit {result.returncode}: {(result.stdout + result.stderr).decode(errors='replace')}")
    rows: dict[str, bool] = {}
    for case in ET.parse(report).getroot().iter("testcase"):
        match = re.fullmatch(r"test_ship_(041|042)(?:_\w+)?", case.get("name", ""))
        if match is None or match[1] in rows or case.find("error") is not None or case.find("skipped") is not None:
            raise ValueError(f"unexpected pytest result: {ET.tostring(case, encoding='unicode')}")
        rows[match[1]] = case.find("failure") is not None
    if set(rows) != (set(IDS) if selection is None else {selection}) or bool(result.returncode) != any(rows.values()):
        raise ValueError(f"incomplete pytest result (exit {result.returncode}): {rows}")
    return rows


def score(source: Path, reference: str) -> Score:
    with tempfile.TemporaryDirectory(prefix="fstack-blind-aqa-") as directory:
        work = Path(directory)
        shutil.copyfile(source, work / "test_manifest.py")
        clean = not any(pytest_run(work, reference).values())
        selections = [pytest_run(work, reference, case)[case] for case in IDS]
        caught = []
        for name, case, old, new in MUTATIONS:
            if reference.count(old) != 1:
                raise ValueError(f"{name}: expected one mutation target")
            if pytest_run(work, reference.replace(old, new))[case]:
                caught.append(name)
        return Score(clean, not any(selections), tuple(caught))


def replay() -> dict[str, Score]:
    reference = (FIXTURE / "parcels.py").read_text(encoding="utf-8")
    return {tag: score(FIXTURE / f"{tag}.py", reference) for tag in CANDIDATES}


def main() -> int:
    try:
        scores = replay()
    except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(f"Проверка не выполнена: {exc}", file=sys.stderr)
        return 2
    total = len(MUTATIONS)
    print("Комплект  Оба   По одному  Дефекты")
    for tag, result in scores.items():
        print(f"{tag:>8}  {'OK' if result.clean else 'FAIL':<4}  "
              f"{'OK' if result.isolated else 'FAIL':<9}  {len(result.caught)}/{total}")
    reveal = json.loads((FIXTURE / "reveal.json").read_text(encoding="utf-8"))
    labels = {"focused": "короткая инструкция", "original": "исходный набор", "none": "без инструкции"}
    for tag, row in reveal.items():
        print(f"{tag}: {labels[row['guidance']]} ({row['bytes']} Б)")
    print("Повторная оценка сохранённых тестов; вызовов модели нет.")
    expected = (total,) * (len(CANDIDATES) - 1) + (0,)
    return int(any(not row.clean or not row.isolated or len(row.caught) != count
                   for row, count in zip(scores.values(), expected, strict=True)))


if __name__ == "__main__":
    raise SystemExit(main())
