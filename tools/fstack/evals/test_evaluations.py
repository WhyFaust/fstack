import io
import json
import contextlib
from pathlib import Path
import py_compile
import queue
import tarfile
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import app_server
from check_skill_invocation import check_hook_context
import corpus
import evaluate
import verdicts


class EvaluationTests(unittest.TestCase):
    def test_isolated_launcher_keeps_windows_architecture_without_inheriting_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "profile"
            for architecture in (
                {"PROCESSOR_ARCHITECTURE": "AMD64"},
                {"PROCESSOR_ARCHITECTURE": "x86", "PROCESSOR_ARCHITEW6432": "AMD64"},
                {"PROCESSOR_ARCHITECTURE": "ARM64"},
                {},
            ):
                parent = {**architecture, "PROCESSOR_IDENTIFIER": "private", "OPENAI_API_KEY": "fixture"}
                with self.subTest(architecture=architecture), patch.dict(app_server.os.environ, parent, clear=True):
                    env = app_server.environment(home, isolated_user=True)
                    self.assertEqual({key: env[key] for key in parent if key in env}, architecture)
                    self.assertEqual(env["CODEX_HOME"], str(home))

    def test_inline_coordinator_uses_directory_identity_not_catalog_spelling(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            directory = root / "skills/faust-mode"
            directory.mkdir(parents=True)
            file = directory / "SKILL.md"
            body = "# Faust Mode\n\nРаботай напрямую."
            file.write_text("---\nname: faust-mode\n---\n\n" + body, encoding="utf-8")
            alias = directory / ".." / directory.name
            hook = f"В этом чате включён faust-mode. База ссылок: {alias}.\n\n{body}"
            check_hook_context([hook, f"Нативный список: {file}"], root, {}, active=True)
            for raw in (hook.replace(str(alias), str(root)), f"{hook}\n{file}"):
                with self.assertRaises(RuntimeError):
                    check_hook_context([raw], root, {}, active=True)

    def test_corpus_rejects_failure_from_an_unrelated_missing_helper(self):
        case = {"id": "python-manifest-fails-as-unit", "split": "development",
                "before_failure": [" : MANIFEST_DRAINS_SIBLING"]}
        unrelated = {"status": "fail", "output": "AttributeError: module 'dispatch' has no attribute 'issue_manifest'"}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(corpus, "cases", return_value=[case]), \
                patch.object(corpus, "materialize"), \
                patch.object(corpus, "grade", side_effect=[unrelated, {"status": "pass"}]), \
                contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            self.assertFalse(corpus.validate(root, root / "bank.json", root / "check"))

    def test_v2_agent_activity_preserves_configured_routing_in_report(self):
        result = {"thread_id": "root", "items": [], "reroutes": []}
        activity = {"type": "subAgentActivity", "id": "spawn-1", "kind": "started",
                    "agentThreadId": "child", "agentPath": "/root/facts"}
        app_server.observe(result, {"method": "thread/started", "params": {"thread": {
            "id": "child", "model": "gpt-6-luna", "reasoningEffort": "low"}}})
        for method in ("item/started", "item/completed"):
            app_server.observe(result, {"method": method, "params": {
                "threadId": "root", "turnId": "turn-1", "item": activity}})
        self.assertEqual(len(result["items"]), 1)
        delegation = app_server.delegations(result)[0]
        self.assertEqual(delegation["agentThreadId"], "child")
        self.assertEqual(delegation["configured"]["model"], "gpt-6-luna")
        self.assertEqual(delegation["configured"]["reasoningEffort"], "low")
        reroute = {"threadId": "child", "turnId": "child-turn", "fromModel": "gpt-6-luna",
                   "toModel": "gpt-6-sol", "reason": "capacity"}
        app_server.observe(result, {"method": "model/rerouted", "params": reroute})
        self.assertEqual(result["reroutes"], [reroute])
        old = {"type": "collabAgentToolCall", "model": "gpt-6-sol", "reasoningEffort": "high"}
        app_server.observe(result, {"method": "item/completed", "params": {"threadId": "root", "item": old}})
        self.assertEqual(app_server.delegations(result)[1], old)

    def test_repetitions_have_one_attempt_per_variant_in_randomized_order(self):
        plan = {"cases": ["one", "two"], "repetitions": 3, "seed": 17,
                "variants": [{"id": "a"}, {"id": "b"}]}
        order = evaluate.schedule(plan)
        self.assertEqual(len(order), 12)
        self.assertEqual(len({evaluate.attempt_id(x) for x in order}), 12)
        self.assertEqual(order, evaluate.schedule(plan))
        self.assertNotEqual(order, evaluate.schedule({**plan, "seed": 19}))
        with self.assertRaises(ValueError):
            evaluate.schedule({**plan, "cases": ["one", "one", "two"]})

    def test_evaluation_cache_honors_only_absolute_override_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for setting, parent in ((str(root / "custom"), root / "custom"),
                                    ("relative-cache", root / ".cache"),
                                    ("", root / ".cache")):
                with self.subTest(setting=setting), \
                        patch.dict(evaluate.os.environ, {"XDG_CACHE_HOME": setting}), \
                        patch.object(Path, "home", return_value=root):
                    with evaluate.temporary_area("case-") as area:
                        path = Path(area)
                        self.assertEqual(path.parent, parent / "fstack-evaluations")
                        self.assertTrue(path.is_dir())
                    self.assertFalse(path.exists())

    def test_reservation_keeps_first_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "result.json"
            self.assertTrue(evaluate.reserve(target, {"status": "interrupted"}))
            self.assertFalse(evaluate.reserve(target, {"status": "completed"}))
            self.assertEqual(evaluate.read(target), {"status": "interrupted"})
            unpublished = Path(directory) / "unpublished.json"
            def interrupt_dump(data, stream, **kwargs):
                stream.write('{"status":')
                raise KeyboardInterrupt
            with patch.object(evaluate.json, "dump", side_effect=interrupt_dump), self.assertRaises(KeyboardInterrupt):
                evaluate.reserve(unpublished, {"status": "interrupted"})
            self.assertFalse(unpublished.exists())
            self.assertEqual(list(Path(directory).glob(".reserve-*")), [])

    def test_judge_preserves_interruption_and_refuses_changed_artifacts(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            stack.enter_context(patch.dict(evaluate.os.environ, {"XDG_CACHE_HOME": str(root / "cache")}))
            plan = {"cases": ["one"], "repetitions": 1, "seed": 17, "artifacts_only": True,
                    "variants": [{"id": "baseline"}, {"id": "candidate"}]}
            args = SimpleNamespace(plan=root / "plan.json", bank=root / "bank.json", repo=root,
                codex="codex", auth_home=root, max_attempts=1, model="model", effort="low")
            evaluate.write(args.plan, plan)
            evaluate.write(root / "calibration.json", {"model": "model", "effort": "low", "client_version": "fixture"})
            for variant in ("baseline", "candidate"):
                target = root / "attempts" / f"one-1-{variant}"
                (target / "artifact").mkdir(parents=True)
                (target / "artifact/source.py").write_text("answer = 42\n", encoding="utf-8")
                (target / "change.patch").write_text("", encoding="utf-8")
                evaluate.write(target / "result.json", {"status": "completed", "case": "one", "repeat": 0,
                    "variant": variant, "final": f"My assigned variant is {variant}", "plan_sha256": corpus.digest(plan),
                    "patch_sha256": corpus.digest(""), "artifact_sha256": corpus.digest(corpus.snapshot(target / "artifact"))})
            for target, name, options in [
                (evaluate, "check_plan", {}), (evaluate, "report", {}),
                (evaluate, "calibration_ready", {"return_value": True}),
                (evaluate.subprocess, "check_output", {"return_value": "fixture"}),
                (corpus, "cases", {"return_value": [{"id": "one", "prompt": "Task", "criteria": ["Correct"]}]}),
                (corpus, "materialize", {}),
            ]:
                stack.enter_context(patch.object(target, name, **options))
            assessor = stack.enter_context(patch.object(evaluate, "assess", side_effect=KeyboardInterrupt))
            with self.assertRaises(KeyboardInterrupt):
                evaluate.judge(args)
            evidence = assessor.call_args.args[2]
            self.assertEqual(evidence, {"prompt": "Task", "criteria": ["Correct"],
                                        "A": {"patch": ""}, "B": {"patch": ""}})
            judgment = root / "judgments/one-1-baseline-vs-candidate.json"
            self.assertEqual(evaluate.read(judgment)["status"], "interrupted")
            evaluate.judge(args)
            self.assertEqual(assessor.call_count, 1)
            judgment.unlink()
            (root / "attempts/one-1-candidate/artifact/source.py").write_text("answer = 0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                evaluate.judge(args)
            self.assertEqual(assessor.call_count, 1)

    def test_expired_deadline_does_not_drain_an_active_stream(self):
        server = app_server.Server.__new__(app_server.Server)
        server.messages = queue.Queue()
        server.messages.put({"method": "item/started"})
        with self.assertRaises(TimeoutError):
            server.receive(time.monotonic() - 1)

    def test_usage_updates_replace_totals_and_reasoning_items_are_not_saved(self):
        result = {"usage": {}, "items": [], "errors": [], "reroutes": []}
        for total in (10, 25):
            app_server.observe(result, {"method": "thread/tokenUsage/updated", "params": {
                "threadId": "root", "tokenUsage": {"total": {"totalTokens": total}}}})
        app_server.observe(result, {"method": "item/completed", "params": {
            "item": {"type": "reasoning", "text": "must not be stored"}}})
        self.assertEqual(result["usage"]["root"]["total"]["totalTokens"], 25)
        self.assertEqual(result["items"], [])

    def test_archive_cannot_escape_with_windows_paths(self):
        for name in ("../escape", "C:/escape", "C:escape", "safe/file:stream", "safe/CON", "safe./file"):
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as tar:
                member = tarfile.TarInfo(name)
                member.size = 1
                tar.addfile(member, io.BytesIO(b"x"))
            with tempfile.TemporaryDirectory() as directory, patch.object(corpus, "git", return_value=archive.getvalue()):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    corpus.extract(Path(directory), "reference", Path(directory) / "output", ["."])

    def test_malformed_or_incomplete_judgment_is_not_a_verdict(self):
        for criteria in (["looks good"], [], [{"criterion": "x", "A": "pass", "B": "pass"}]):
            self.assertFalse(evaluate.valid_judgment({"winner": "A", "reason": "Reason", "criteria": criteria}, ["x"]))

    def test_candidate_syntax_error_is_failure_not_environment_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "dispatch.py").write_bytes(b"def invalid syntax!\n")
            case = {"oracle_file": "oracle.py", "reference": "ref", "test": "oracle.DispatchContractTests.test_one"}
            oracle = b"import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parent))\nimport dispatch\n"
            with patch.object(corpus, "git", return_value=oracle):
                self.assertEqual(corpus.grade(root, case, root)["status"], "fail")

    def test_grade_uses_saved_source_instead_of_solver_bytecode(self):
        case = {"id": "cache", "prompt": "Исправь реализацию", "oracle_file": "oracle.py",
                "reference": "ref", "test": "oracle.DispatchContractTests.test_one",
                "split": "control", "before_failure": []}
        oracle = b'''import unittest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import dispatch
class DispatchContractTests(unittest.TestCase):
    def test_one(self): self.assertEqual(dispatch.answer, 42)
'''
        def materialize(repo, case, target, reference=False):
            target.mkdir(parents=True)
            (target / "dispatch.py").write_text("answer = 42\n", encoding="utf-8")

        def solve(executable, home, workspace, *args):
            source = workspace / "dispatch.py"
            py_compile.compile(str(source), invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
            source.write_text("answer = 0\n", encoding="utf-8")
            return {"status": "completed"}

        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            stack.enter_context(patch.dict(evaluate.os.environ, {"XDG_CACHE_HOME": str(root / "cache")}))
            args = SimpleNamespace(plan=root / "plan.json", bank=root / "bank.json", repo=root,
                                   codex="codex", auth_home=root, max_attempts=1)
            evaluate.write(args.plan, {"variants": [{"id": "candidate"}], "model": "model",
                                      "effort": "low", "timeout_seconds": 30})
            for target, name, options in [
                (evaluate, "check_plan", {}), (evaluate, "report", {}),
                (evaluate, "schedule", {"return_value": [{"case": "cache", "repeat": 0, "variant": "candidate"}]}),
                (evaluate, "isolation", {"return_value": {"passed": True}}),
                (evaluate, "sandbox_prefix", {"return_value": []}),
                (corpus, "cases", {"return_value": [case]}),
                (corpus, "materialize", {"side_effect": materialize}),
                (corpus, "git", {"return_value": oracle}),
                (evaluate.subprocess, "check_output", {"return_value": "fixture-client"}),
                (app_server, "authentication", {"return_value": contextlib.nullcontext()}),
                (app_server, "run", {"side_effect": solve}),
            ]:
                stack.enter_context(patch.object(target, name, **options))
            evaluate.execute(args)
            result = evaluate.read(root / "attempts/cache-1-candidate/result.json")
            self.assertEqual(result["check"]["status"], "fail")
            self.assertFalse(list((root / "attempts/cache-1-candidate/artifact").rglob("*.pyc")))

    def fixture(self, repetitions=3):
        plan = {"cases": ["development", "holdout", "control"], "repetitions": repetitions}
        cases = {c: {"split": c} for c in plan["cases"]}
        runs, judgments = [], []
        for case in cases:
            for repeat in range(repetitions):
                for variant in ("baseline", "candidate"):
                    runs.append({"case": case, "repeat": repeat, "variant": variant,
                                 "status": "completed", "check": {"status": "pass"}})
                judgments.append({"case": case, "repeat": repeat, "comparator": "baseline",
                    "candidate": "candidate", "status": "completed", "fresh": True,
                    "labels": {"A": "baseline", "B": "candidate"}, "verdict": {
                        "winner": "tie" if case == "control" else "B",
                        "criteria": [{"A": "pass", "B": "pass"}]}})
        return plan, cases, runs, judgments

    def decide(self, fixture, calibrated=True, stale=False):
        return verdicts.compare(*fixture, "baseline", "candidate", calibrated, stale)["decision"]

    def test_accept_requires_repeat_holdout_control_and_calibrated_judge(self):
        self.assertEqual(self.decide(self.fixture()), "accept")
        self.assertEqual(self.decide(self.fixture(1)), "inconclusive")
        self.assertEqual(self.decide(self.fixture(), calibrated=False), "inconclusive")
        changed_bank = self.fixture()
        changed_bank[1].clear()
        self.assertEqual(self.decide(changed_bank, stale=True), "inconclusive")

    def test_regression_and_missing_runs_cannot_be_compensated_by_other_wins(self):
        data = self.fixture()
        data[2][-1]["check"]["status"] = "fail"
        self.assertEqual(self.decide(data), "revise")
        data[2][-1].update(status="timeout", check={})
        self.assertEqual(self.decide(data), "inconclusive")

    def test_unassessed_comparator_cannot_support_a_win(self):
        data = self.fixture()
        data[3][0]["verdict"]["criteria"][0]["A"] = "unknown"
        self.assertEqual(self.decide(data), "inconclusive")

    def test_changed_corpus_and_mislabeled_result_still_produce_a_stale_report(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            args = SimpleNamespace(plan=root / "plan.json", bank=root / "bank.json")
            evaluate.write(args.bank, {"cases": []})
            plan = {"cases": ["removed"], "variants": [{"id": "a"}, {"id": "b"}],
                    "repetitions": 1, "seed": 1, "hypothesis": "fixture",
                    "harness_sha256": evaluate.fingerprint(), "bank_sha256": "old"}
            evaluate.write(args.plan, plan)
            evaluate.write(root / "attempts/removed-1-a/result.json", {
                "case": "wrong", "repeat": 0, "variant": "a", "status": "interrupted"})
            evaluate.report(args)
            report = evaluate.read(root / "report.json")
            self.assertTrue(report["stale"])
            self.assertEqual(report["decisions"][0]["decision"], "inconclusive")

    def test_partial_calibration_budget_never_starts_an_attempt(self):
        for limit in (1, 2):
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, "три попытки"):
                evaluate.calibrate(SimpleNamespace(max_attempts=limit))

    def test_ties_reject_an_unproven_change(self):
        data = self.fixture()
        for judgment in data[3]:
            judgment["verdict"]["winner"] = "tie"
        self.assertEqual(self.decide(data), "reject")

    def test_equal_quality_and_repeated_efficiency_can_support_accept(self):
        plan, cases, runs, judgments = self.fixture()
        for judgment in judgments:
            judgment["verdict"]["winner"] = "tie"
        for run in runs:
            duration = 10 if run["variant"] == "baseline" else 1
            run.update(elapsed_seconds=duration, thread_id="root", agent_threads={"worker": {}},
                       usage={thread: {"total": {"totalTokens": duration * 100}}
                              for thread in ("root", "worker")})
        for metric in ("seconds", "tokens"):
            with self.subTest(metric=metric):
                plan["efficiency"] = {"metric": metric, "minimum_percent": 15}
                result = verdicts.compare(plan, cases, runs, judgments, "baseline", "candidate", True, False)
                self.assertEqual(result["decision"], "accept")
                self.assertEqual(result["efficiency"]["samples"][0]["saving_percent"], 90)
        runs[-1]["usage"].pop("worker")
        self.assertEqual(self.decide((plan, cases, runs, judgments)), "inconclusive")
        runs[-1]["check"]["status"] = "fail"
        self.assertEqual(self.decide((plan, cases, runs, judgments)), "revise")

    def test_unrelated_or_unmeasured_threads_cannot_create_a_saving(self):
        data = plan, cases, runs, judgments = self.fixture()
        plan["efficiency"] = {"metric": "tokens", "minimum_percent": 15}
        for judgment in judgments:
            judgment["verdict"]["winner"] = "tie"
        for run in runs:
            run.update(thread_id="root", usage={"root": {"total": {"totalTokens": 100}}})
            if run["variant"] == "baseline":
                run["usage"]["unrelated"] = {"total": {"totalTokens": 999}}
        self.assertNotEqual(self.decide(data), "accept")
        for run in runs:
            if run["variant"] == "candidate":
                run["usage"]["root"]["total"]["totalTokens"] = 50
                run["items"] = [{"threadId": "root", "item": {"type": "collabAgentToolCall",
                                "tool": "spawnAgent", "receiverThreadIds": ["worker"]}}]
        self.assertEqual(self.decide(data), "inconclusive")
        for run in runs:
            if run["variant"] == "candidate":
                run["usage"]["worker"] = {"total": {"totalTokens": 20}}
        self.assertEqual(self.decide(data), "accept")

    def test_efficiency_does_not_hide_a_material_slowdown(self):
        plan, cases, runs, judgments = self.fixture()
        plan["efficiency"] = {"metric": "seconds", "minimum_percent": 15}
        for run in runs:
            run["elapsed_seconds"] = 10 if run["variant"] == "baseline" else 1
        runs[-1]["elapsed_seconds"] = 13
        self.assertEqual(self.decide((plan, cases, runs, judgments)), "revise")

    def test_large_target_cannot_hide_repeatable_cost_increase_on_control(self):
        plan, cases, runs, judgments = self.fixture()
        plan["efficiency"] = {"metric": "tokens", "minimum_percent": 50}
        for judgment in judgments:
            judgment["verdict"]["winner"] = "tie"
        for run in runs:
            tokens = 100
            if run["variant"] == "candidate":
                tokens = 143 if cases[run["case"]]["split"] == "control" else 45
            run.update(thread_id="root", usage={"root": {"total": {"totalTokens": tokens}}})
        result = verdicts.compare(plan, cases, runs, judgments, "baseline", "candidate", True, False)
        self.assertEqual(result["decision"], "revise")
        self.assertEqual(result["efficiency"]["repeated_increases"],
                         [case for case in plan["cases"] if cases[case]["split"] == "control"])

    def test_runner_exposes_deadline_and_retains_observed_reply_on_timeout(self):
        with patch.object(app_server, "Server") as create:
            server = create.return_value
            server.pending = [{"method": "item/completed", "params": {"threadId": "root",
                "item": {"type": "agentMessage", "text": "Проверен первый файл\nБлокировка среды: нет входных данных"}}}]
            server.request.side_effect = [
                {"thread": {"id": "root"}, "cwd": str(Path.cwd()), "model": "model",
                 "reasoningEffort": "low", "approvalPolicy": "never",
                 "activePermissionProfile": {"id": "fstack-eval"}},
                {"turn": {"id": "turn"}}, {},
            ]
            server.receive.side_effect = TimeoutError("deadline")
            result = app_server.run("codex", Path.cwd(), Path.cwd(), "Задача", "Инструкция",
                                    "model", "low", 30)
            instruction = server.request.call_args_list[0].args[1]["developerInstructions"]
            self.assertIn("Инструкция", instruction)
            self.assertIn("30 с", instruction)
            self.assertRegex(instruction, r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00")
            self.assertEqual(server.request.call_args.args[0], "turn/interrupt")
            self.assertEqual(result["status"], "timeout")
            self.assertTrue(result["partial_answer"].startswith("Проверен первый файл"))
            self.assertEqual(result["reported_blocker"], "нет входных данных")

    def test_shared_critical_failure_blocks_accept_even_when_judge_prefers_candidate(self):
        data = self.fixture()
        for judgment in data[3]:
            judgment["verdict"]["criteria"] = [{"A": "fail", "B": "fail"}]
        self.assertEqual(self.decide(data), "revise")
        self.assertEqual(self.decide(data, calibrated=False), "inconclusive")

    def test_executable_does_not_grant_read_access_to_its_parent(self):
        import tomllib
        with tempfile.TemporaryDirectory(prefix="eval-🧪-") as directory:
            root = Path(directory)
            binary = root / "codex"
            binary.write_bytes(b"fixture")
            workspace = root / "workspace"
            workspace.mkdir()
            app_server.profile(root / "home", workspace, executable=str(binary))
            permissions = tomllib.loads((root / "home/config.toml").read_text(encoding="utf-8"))["permissions"]["fstack-eval"]["filesystem"]
            self.assertEqual(permissions[str(binary.resolve())], "read")
            self.assertNotIn(str(root.resolve()), permissions)
            self.assertNotIn(str(root.parent.resolve()), permissions)


if __name__ == "__main__":
    unittest.main()
