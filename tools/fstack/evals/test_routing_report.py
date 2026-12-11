"""Контрольные примеры проверки отчёта без аккаунта и модели."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import corpus
from check_routing import CASES, assess, grade, run_metrics
from evaluate import write
from routing_report import freeze_package, verified_reports
from skill_cases import SCENARIOS, skill_cases


class RoutingReportTests(unittest.TestCase):
    def test_each_skill_distinguishes_three_decisions_and_requires_delivery(self):
        self.assertEqual(set(SCENARIOS), {p.parent.name for p in (corpus.ROOT / "skills").glob("*/SKILL.md")})
        for skill in SCENARIOS:
            cases = skill_cases(skill)
            answers = {case["result"] for case in cases.values()}
            self.assertEqual(len(answers), 3)
            for name, case in cases.items():
                with self.subTest(name=name):
                    trace = {"thread_id": "t", "status": "completed", "items": [],
                             "routing": {"calls": [], "skills_supplied": [f"fstack:{skill}"]}}
                    for answer in answers | {"", " / ".join(sorted(answers))}:
                        self.assertEqual(grade(case, dict(trace, final=answer), {}) == [], answer == case["result"])
                    trace["final"] = case["result"]
                    trace["routing"]["skills_supplied"] = []
                    self.assertTrue(grade(case, trace, {}))
                    trace["routing"].update(skills_supplied=[skill], calls=[{"name": "exec_command"}])
                    self.assertTrue(grade(case, trace, {}))

    def test_source_and_binary_are_pinned_before_running_codex(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo, package = root / "repo", root / "package"
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            (repo / "SKILL.md").write_bytes(b"skill\n")
            corpus.git(repo, "add", "SKILL.md")
            corpus.git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                       "commit", "--no-gpg-sign", "-qm", "fixture")
            sha = corpus.resolve(repo, "HEAD")
            corpus.extract(repo, sha, package, ["."])
            (package / "bin").mkdir()
            binary = package / "bin" / ("fstack.exe" if os.name == "nt" else "fstack")
            binary.write_bytes(b"fixture")
            checksum = hashlib.sha256(binary.read_bytes()).hexdigest()
            frozen = root / "ok"
            freeze_package(package, repo, sha, checksum, frozen)
            with self.assertRaises(subprocess.CalledProcessError):
                freeze_package(package, repo, "f" * 40, checksum, root / "missing")
            with self.assertRaisesRegex(ValueError, "Бинарник"):
                freeze_package(package, repo, sha, "0" * 64, root / "binary")
            (package / "SKILL.md").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "git archive"):
                freeze_package(package, repo, sha, checksum, root / "changed")
            self.assertEqual((frozen / "SKILL.md").read_bytes(), b"skill\n")

    def test_report_rejects_missing_reused_or_changed_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keys = ["quoted-1", "quoted-2", "quoted-3"]
            expected = {"revision": "b" * 40, "binary_sha256": "d" * 64, "hooks": True,
                        "case_plan": {"runs": keys, "repetitions": 3}}
            summary = dict(expected, runs={}, metrics={}, traces={}, status="passed")
            for key in keys:
                trace = {"thread_id": key, "status": "completed", "turn": {"status": "completed"},
                         "resolved": {"model": "fixture", "reasoningEffort": "low"},
                         "routing": {"calls": [], "skills_supplied": []}, "items": [],
                         "prompt": CASES["quoted"]["prompt"], "final": "история"}
                trace["items"].append({"threadId": key, "item": {"type": "agentMessage", "text": trace["final"]}})
                report = {"issues": [], "isolation": {"passed": True}, "trace": trace, "before": "a", "after": "a"}
                summary["runs"][key] = []
                summary["metrics"][key] = run_metrics(report)
                summary["traces"][key] = corpus.digest(report)
                write(root / f"{key}.json", report)

            def replay(data):
                write(root / "summary.json", data)
                return list(verified_reports(root, expected))

            self.assertEqual(len(replay(summary)), 3)
            for change in ({"revision": "a" * 40}, {"binary_sha256": "c" * 64}, {"status": "partial"},
                           {"metrics": {}}, {"hooks": False}, {"case_plan": {"runs": keys[:1]}}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    replay({**summary, **change})
            for field, value in (("thread_id", keys[0]), ("final", "слияние")):
                modified = deepcopy(report)
                modified["trace"][field] = value
                write(root / f"{keys[-1]}.json", modified)
                with self.assertRaises(ValueError):
                    replay(summary)
                rewritten = deepcopy(summary)
                rewritten["traces"][keys[-1]] = corpus.digest(modified)
                if field == "thread_id":
                    with self.assertRaises(ValueError):
                        replay(rewritten)
                else:
                    _, changed, _ = replay(rewritten)[-1]
                    self.assertTrue(assess(CASES["quoted"], changed, {}, "fixture", "low"))
            self.assertEqual(assess(CASES["quoted"], report, {}, "fixture", "low"), [])
            self.assertTrue(assess(CASES["quoted"], report, {}, "other", "low"))
            self.assertTrue(assess(CASES["quoted"], dict(report, after="b"), {}, "fixture", "low"))
