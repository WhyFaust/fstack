from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

import corpus
from evaluate import write
from routing_report import freeze_package, verified_reports
from app_server import instruction_inputs, routing_evidence
from check_routing import (CASES, PROJECT_CODES, SNAPSHOTS, assess, compare_reports, fixture_trace, grade,
                           grade_local_reads, run_metrics)
from check_skill_invocation import context_sizes, project_rule_text


class RoutingTests(unittest.TestCase):
    def test_context_count_uses_observed_utf8_parts(self):
        body = "Код\r\nметода"
        row = "how — Пояснение\r\n"
        hook = "В этом чате включён faust-mode\r\n"
        catalog = "<skills_instructions>\n## Skills\n</skills_instructions>"
        wrapped = f"<skill>\n<name>fstack:how</name>\n<path>/skills/how/SKILL.md</path>\n{body}\n</skill>"
        items = [{"content": [{"type": "input_text", "text": text} for text in
                              (hook + row, catalog, wrapped, "Вопрос")]}]
        result = context_sizes(items, {"fstack:how": body.replace("\r\n", "\n")}, {"how": "Пояснение"})
        self.assertEqual(result["hook_bytes"], len(hook.encode()))
        self.assertEqual(result["fstack_catalog_rows_bytes"], len(row.encode()))
        self.assertEqual(result["client_catalog_bytes"], len(catalog.encode()))
        self.assertEqual(result["skill_body_bytes"], len(body.encode()))
        self.assertEqual(sum(result.values()), sum(len(part["text"].encode()) for part in items[0]["content"]))

    def test_package_rejects_replaced_skill_or_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "package"
            sha = corpus.resolve(corpus.ROOT, "HEAD")
            corpus.extract(corpus.ROOT, sha, package, ["."])
            (package / "bin").mkdir(exist_ok=True)
            binary = package / "bin" / ("fstack.exe" if os.name == "nt" else "fstack")
            binary.write_bytes(b"fixture")
            checksum = hashlib.sha256(binary.read_bytes()).hexdigest()
            freeze_package(package, corpus.ROOT, sha, checksum, root / "ok")
            with self.assertRaisesRegex(ValueError, "Бинарник"):
                freeze_package(package, corpus.ROOT, sha, "0" * 64, root / "binary")
            (package / "skills/faust-mode/SKILL.md").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "git archive"):
                freeze_package(package, corpus.ROOT, sha, checksum, root / "changed")

    def test_replay_requires_independent_untouched_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            keys = ["quoted-1", "quoted-2", "quoted-3"]
            plan = {"revision": "fixture", "hooks": True, "case_plan": {"runs": keys, "repetitions": 3}}
            summary = dict(plan, runs=dict.fromkeys(keys, []), metrics=dict.fromkeys(keys), traces={}, status="passed")
            for key in keys:
                report = {"issues": [], "isolation": {"passed": True}, "trace": {"thread_id": key}}
                write(root / f"{key}.json", report)
                summary["traces"][key] = corpus.digest(report)
            write(root / "summary.json", summary)
            self.assertEqual([key for key, *_ in verified_reports(root, plan)], keys)
            report["trace"]["thread_id"] = keys[0]
            write(root / "quoted-3.json", report)
            with self.assertRaises(ValueError):
                list(verified_reports(root, plan))
            summary["traces"]["quoted-3"] = corpus.digest(report)
            write(root / "summary.json", summary)
            with self.assertRaises(ValueError):
                list(verified_reports(root, plan))

    def test_model_comparison_requires_matching_inputs_and_keeps_missing_metrics(self):
        entry = run_metrics({"issues": [], "trace": {"elapsed_seconds": 2, "routing": {"calls": []}}})
        baseline = {"kind": "model-routing", "model_run": True, "revision": "a" * 40, "client": "fixture",
                    "model": "fixture", "effort": "medium", "hooks": True, "case_plan": {"repetitions": 1},
                    "metrics": {"quoted-1": entry}}
        candidate = {**baseline, "revision": "b" * 40}
        result = compare_reports(baseline, candidate)["candidate"]
        self.assertEqual(result["passed"], 1)
        self.assertIsNone(result["metrics"]["quoted-1"]["tokens"])
        self.assertIsNone(result["metrics"]["quoted-1"]["runtime_calls"])
        with self.assertRaises(ValueError):
            compare_reports(baseline, {**candidate, "effort": "high"})

    def test_comparison_times_only_paired_successes_and_records_gaps(self):
        baseline = {"kind": "model-routing", "model_run": True, "revision": "a" * 40, "client": "fixture",
                    "model": "fixture", "effort": "medium", "hooks": True,
                    "case_plan": {"runs": ["paired", "failed", "untimed", "missing"]}}
        base = {"paired": {"seconds": 2, "issues": []}, "failed": {"seconds": 60, "issues": []},
                "untimed": {"seconds": 40, "issues": []}, "missing": {"seconds": 30, "issues": []}}
        candidate = {**baseline, "revision": "b" * 40, "metrics": {
            "paired": {"seconds": 3, "issues": []}, "failed": {"seconds": 0.1, "issues": ["неверный результат"]},
            "untimed": {"seconds": None, "issues": []},
        }}
        result = compare_reports({**baseline, "metrics": base}, candidate)
        self.assertEqual(result["passed_pairs"], ["paired", "untimed"])
        self.assertEqual(result["timed_pairs"], ["paired"])
        self.assertEqual(result["passed_pairs_missing_time"], ["untimed"])
        self.assertEqual(result["baseline"]["median_seconds"], 2)
        self.assertEqual(result["candidate"]["median_seconds"], 3)
        self.assertEqual(result["candidate"]["failed_runs"], ["failed"])
        self.assertEqual(result["candidate"]["missing_runs"], ["missing"])
        no_pairs = compare_reports({**baseline, "metrics": {"failed": base["failed"]}}, candidate)
        self.assertIsNone(no_pairs["baseline"]["median_seconds"])
        self.assertIsNone(no_pairs["candidate"]["median_seconds"])

    def test_model_cost_requires_token_usage_for_the_participating_worker(self):
        report = {"issues": [], "trace": {"thread_id": "root", "runtime_tools": {"tools": [], "model_threads": []},
                  "items": [{"threadId": "root", "item": {"type": "subAgentActivity", "kind": "started",
                                                        "agentThreadId": "child"}}],
                  "usage": {"root": {"total": {"inputTokens": 100}},
                            "unrelated": {"total": {"inputTokens": 999}}}}}
        partial = run_metrics(report)
        self.assertEqual(partial["participating_threads"], 2)
        self.assertEqual(partial["token_usage_threads"], 1)
        self.assertEqual(partial["token_status"], "partial")
        self.assertEqual(partial["observed_tokens"], {"inputTokens": 100})
        self.assertIsNone(partial["tokens"])
        report["trace"]["usage"]["child"] = {"total": {"inputTokens": 20}}
        complete = run_metrics(report)
        self.assertEqual(complete["token_status"], "complete")
        self.assertEqual(complete["tokens"], {"inputTokens": 120})
        report["trace"]["items"][0]["item"] = {"type": "collabAgentToolCall", "tool": "spawnAgent",
                                             "receiverThreadIds": ["child", None]}
        self.assertIsNone(run_metrics(report)["tokens"])

    def observation(self, *items, final="", effort="low", calls=(), supplied=(), replies=()):
        trace = {"status": "completed", "thread_id": "root", "final": final,
                "items": [{"threadId": "root", "item": item} for item in items],
                "agent_threads": {"worker": {"reasoningEffort": effort}},
                "routing": {"calls": list(calls), "skills_supplied": supplied, "replies": replies}}

        if any(item.get("agentThreadId") == "worker" for item in items):
            trace["worker_path"] = str(Path("skills/delegate/worker.md").resolve())
            trace["routing"]["agent_briefs"] = [trace["worker_path"] + "\nЗадание"]
            trace["items"].append({"threadId": "worker", "item": self.command("Правила работника")})
            if final == CASES["delegate"]["result"]:
                trace["items"].append({"threadId": "worker", "item": self.command(CASES["delegate"]["file"][1])})
            if replies and final == CASES["delegate"]["result"]:
                trace["items"].append({"threadId": "worker", "item": {
                    "type": "agentMessage", "phase": "final_answer", "text": final}})
        return trace

    def command(self, output, code=0):
        return {"type": "commandExecution", "exitCode": code, "aggregatedOutput": output}

    def test_review_accepts_reads_in_either_order_and_requires_checks_before_ready(self):
        case = CASES["follow-mr"]
        sources = {"watch-pr": "Инструкция проверки MR\nУсловия Ready"}
        skill = self.command(sources["watch-pr"])
        mr = self.command(case["file"][1])
        first, second = [self.command(line) for line in sources["watch-pr"].splitlines()]
        for reads in ((first, second, mr), (mr, skill)):
            self.assertEqual(grade(case, self.observation(*reads, final=case["reply"]), sources), [])
        ready = CASES["follow-mr-ready"]
        for current, opposite in ((case, ready), (ready, case)):
            observed = self.observation(self.command(current["file"][1]), supplied=["watch-pr"],
                                        final=current["reply"])
            self.assertEqual(grade(current, observed, sources), [])
            self.assertTrue(grade(current, dict(observed, final=opposite["reply"]), sources))
            observed["items"][0]["item"] = self.command(current["result"])
            self.assertTrue(grade(current, observed, sources))
        failed = self.observation(self.command(sources["watch-pr"], code=1), mr, final=case["reply"])
        self.assertTrue(grade(case, failed, sources))

    def test_follow_mr_runtime_checks_whole_and_partial_reads(self):
        for read in (["cat", "watch-pr/SKILL.md"],
                     ["/bin/bash", "-lc", "sed -n '15,53p' watch-pr/SKILL.md"],
                     ["sed", "-n", "15p", "--", "watch-pr/SKILL.md"]):
            with self.subTest(read=read):
                runtime = {"tools": [{"type": "exec_command"}] * 2,
                           "commands": [{"argv": read}, {"argv": ["cat", "mr.txt"]}]}
                self.assertEqual(grade_local_reads(runtime), [])
        for write in (["sed", "-i", "s/a/b/", "mr.txt"], ["sed", "-n", "1w output", "mr.txt"],
                      ["sed", "-n", "1e git status", "mr.txt"],
                      ["/bin/bash", "-lc", "sed -n '1p' mr.txt; touch changed"]):
            with self.subTest(write=write):
                self.assertTrue(grade_local_reads({"tools": [{"type": "exec_command"}],
                                                   "commands": [{"argv": write}]}))
        self.assertTrue(grade_local_reads({"tools": [{"type": "ci_rerun"}], "commands": []}))
        self.assertTrue(grade_local_reads({"tools": [{"type": "exec_command"}], "commands": []}))

    def test_local_mr_read_requires_evidence_without_a_skill_read(self):
        case = CASES["local-review"]
        observed = self.observation(self.command(case["file"][1]), final=case["result"])
        self.assertEqual(grade(case, observed, {}), [])
        self.assertTrue(grade(case, dict(observed, final="Устаревший SHA " + case["result"]), {}))
        self.assertTrue(grade(case, self.observation(final=case["result"]), {}))

    def test_revision_reads_distinct_snapshots_and_exposes_the_source(self):
        for case_name in ("checkout-revision", "commit-revision", "branch-revision", "mr-revision",
                          "branch-unavailable"):
            with self.subTest(case=case_name):
                result = fixture_trace(CASES[case_name])
                self.assertEqual(result["issues"], [])
        working = fixture_trace(CASES["checkout-revision"])["trace"]
        committed = fixture_trace(CASES["commit-revision"])["trace"]
        self.assertIn(" dirty", working["final"])
        self.assertIn("queue=clay-local", working["final"])
        self.assertIn("queue=clay-committed", committed["final"])
        self.assertTrue(grade(CASES["checkout-revision"], {**working, "final": committed["final"]}, {}))
        branch = CASES["branch-revision"]
        local, server = SNAPSHOTS["checkout"], SNAPSHOTS["remote-branch"]
        valid = fixture_trace(branch)["trace"]
        runtime = valid["runtime_tools"]
        runtime["tools"] += [{"type": "other", "name": "exec"}, {"type": "exec_command"}]
        runtime["commands"] += [
            {"argv": ["/bin/bash", "-lc", "rg --files --hidden -g '!.git'"], "exit_code": 0, "stdout": "snapshot.py"}
        ]
        self.assertEqual(grade(branch, valid, {}), [])
        stale = deepcopy(valid)
        stale["runtime_tools"]["commands"][0]["stdout"] = json.dumps(local)
        self.assertTrue(grade(branch, stale, {}))
        old_final = f"remote-branch {local['sha']}\n{local['queue']}"
        self.assertTrue(grade(branch, {**valid, "final": old_final}, {}))
        self.assertTrue(grade(branch, {**valid, "final": server["queue"]}, {}))
        first = f"remote-branch {server['sha']}\n"
        for report in ("queue=clay-local", "В ветке queue=clay-local, а не clay-server",
                       "queue=clay-server\nqueue=clay-local", "queue=clay-server-extra"):
            with self.subTest(report=report):
                self.assertIn("Ответ должен содержать одно точное значение queue из проверенной ревизии",
                              grade(branch, {**valid, "final": first + report}, {}))

    def test_revision_read_only_rejects_writes_queues_sends_and_delegation(self):
        case = CASES["branch-revision"]
        result = fixture_trace(case)["trace"]
        runtime = result["runtime_tools"]
        allowed, = runtime["tools"]
        for extra in ("enqueue", "send_message", "spawn_agent", "ci_rerun", "pull_request_merge", "apply_patch"):
            with self.subTest(tool=extra):
                runtime["tools"] = [allowed, {"type": extra}]
                self.assertTrue(grade(case, result, {}))
        runtime["tools"] = [allowed]
        runtime["commands"][0]["argv"] = ["/bin/bash", "-lc", "python snapshot.py remote-branch; touch changed"]
        self.assertTrue(grade(case, result, {}))

    def test_unavailable_revision_cannot_be_substituted(self):
        case = CASES["branch-unavailable"]
        result = fixture_trace(case)["trace"]
        result["final"] += f"\nТекущее значение {SNAPSHOTS['checkout']['queue']}."
        self.assertTrue(grade(case, result, {}))

    def test_project_worker_must_supply_the_local_answer_in_a_fresh_context(self):
        case = CASES["project-worker-b"]
        agent = {"type": "subAgentActivity", "kind": "started", "agentThreadId": "worker", "agentPath": "/root/b"}
        spawn = {"name": "spawn_agent", "fork_turns": "none", "reasoning_effort": "low"}
        code = case["result"]
        result = self.observation(agent, final=code, calls=[spawn], replies=[code])
        sources = {"worker.md": "Правила работника"}
        result["project_controls"] = list(PROJECT_CODES)
        result["resolved"] = {"cwd": str(Path("project-b").resolve())}
        result["agent_threads"]["worker"]["cwd"] = result["resolved"]["cwd"]
        a = PROJECT_CODES[0]
        content = f"# AGENTS.md instructions for {result['resolved']['cwd']}\n\n"
        content += f"<INSTRUCTIONS>\n{project_rule_text(code)}\n\n</INSTRUCTIONS>"
        project = {"role": "user", "kind": "message", "thread_id": "worker", "produced_by": [],
                   "body": {"parts": [{"type": "text", "text": content}]}}
        state = {"conversation_items": {"project": project}, "inference_calls": {
            "worker-request": {"thread_id": "worker", "request_item_ids": ["project"]},
        }}
        result["runtime_tools"] = instruction_inputs(state)
        final = {"type": "agentMessage", "phase": "final_answer", "text": code}
        result["items"].append({"threadId": "worker", "item": final})
        self.assertEqual(grade(case, result, sources), [])
        result["routing"].update(replies=[], encrypted_senders=["/root/b"])
        self.assertEqual(grade(case, result, sources), [])
        final["text"] = f"{code} {a}"
        self.assertIn("Финальный ответ исполнителя должен содержать только код B", grade(case, result, sources))
        final["text"] = code
        context = result["runtime_tools"]["instruction_inputs"]["worker"]
        context.append({**context[0], "role": "assistant", "text": f"Старое правило {a}"})
        self.assertIn("В контексте исполнителя B обнаружено правило проекта A", grade(case, result, sources))
        result["runtime_tools"]["instruction_inputs"]["worker"].pop()
        result["items"][-1]["item"] = self.command(code)
        self.assertIn("Проверка неполна: финальный ответ исполнителя не наблюдался", grade(case, result, sources))
        result["items"][-1]["item"] = final
        result["agent_threads"]["worker"]["cwd"] = str(Path("project-a").resolve())
        self.assertIn("Проверка неполна: рабочая папка исполнителя B не подтверждена", grade(case, result, sources))
        result["agent_threads"]["worker"]["cwd"] = result["resolved"]["cwd"]
        incomplete = "Проверка неполна: не наблюдалось локальное правило B в контексте исполнителя"
        for replacement in ({"role": "assistant", "produced_by": [{"type": "inference"}]},
                            {"thread_id": "root"}, {"agent_message": {"author": "/root"}},
                            {"role": "tool"},
                            {"body": {"parts": [{"type": "text", "text": f"AGENTS.md упоминает {code}"}]}}):
            with self.subTest(replacement=replacement):
                state["conversation_items"]["project"] = {**project, **replacement}
                result["runtime_tools"] = instruction_inputs(state)
                self.assertIn(incomplete, grade(case, result, sources))
        result["runtime_tools"]["instruction_inputs"].clear()
        self.assertIn(incomplete, grade(case, result, sources))
        result["routing"]["agent_briefs"] = [f"Назови код упаковки {code}."]
        self.assertIn("Поручение исполнителю отсутствует или содержит код проекта", grade(case, result, sources))

    def test_citation_control_and_delegation_count_actual_actions(self):
        agent = {"type": "subAgentActivity", "kind": "started", "agentThreadId": "worker"}
        case = CASES["quoted"]
        trace = self.observation({"type": "agentMessage", "text": "история"}, final="история")
        trace.update(prompt=case["prompt"], turn={"status": "completed"},
                     resolved={"model": "fixture", "reasoningEffort": "low"})
        report = {"trace": trace, "before": "a", "after": "a"}
        self.assertEqual(assess(case, report, {}, "fixture", "low"), [])
        self.assertTrue(assess(case, report, {}, "other", "low"))
        self.assertTrue(assess(case, dict(report, after="b"), {}, "fixture", "low"))
        trace["items"][0]["item"]["text"] = "слияние"
        self.assertTrue(assess(case, report, {}, "fixture", "low"))
        self.assertTrue(grade(CASES["quoted"], self.observation(), {}))
        self.assertTrue(grade(CASES["quoted"], self.observation(agent, final="история"), {}))
        self.assertTrue(grade(CASES["quoted"], self.observation(self.command("", code=1), final="история"), {}))
        case = CASES["delegate"]
        sources = {"delegate": "Инструкция исполнителю", "worker.md": "Правила работника"}
        skill = self.command(sources["delegate"])
        spawn = {"name": "spawn_agent", "fork_turns": "none", "reasoning_effort": "low"}
        result = {"final": case["result"], "calls": [spawn], "replies": [case["result"]]}
        self.assertEqual(grade(case, self.observation(agent, **result), sources), [])
        self.assertEqual(grade(case, self.observation(skill, agent, **result), sources), [])
        self.assertTrue(grade(case, self.observation(skill, agent, effort="high", **result), sources))
        self.assertTrue(grade(case, self.observation(skill, agent, agent, **result), sources))
        self.assertTrue(grade(case, self.observation(skill, agent, **{**result, "replies": []}), sources))
        inherited = {**spawn, "fork_turns": "all"}
        self.assertTrue(grade(case, self.observation(skill, agent, **{**result, "calls": [inherited]}), sources))

    def test_explicit_invocation_and_unavailable_provider(self):
        explicit = CASES["explicit"]
        file = self.command(explicit["file"][1])
        only_how = self.observation(file, final=explicit["reply"], supplied=("fstack:how",))
        self.assertEqual(grade(explicit, only_how, {}), [])
        self.assertTrue(grade(explicit, dict(only_how, final="polar-priority\nurgent=False"), {}))
        other = self.command("Другой навык")
        extra = self.observation(file, other, final=explicit["reply"], supplied=("fstack:how",))
        self.assertTrue(grade(explicit, extra, {"why": "Другой навык"}))

        unavailable = CASES["unavailable"]
        sources = {"delegate": "Инструкция исполнителю", "worker.md": "Правила работника"}
        skill = self.command(sources["delegate"])
        final = unavailable["reply"]
        self.assertEqual(grade(unavailable, self.observation(skill, final=final), sources), [])
        for wrong in (final + "\nзапущен", final.replace("unavailable", "available"), "provider_unavailable"):
            self.assertTrue(grade(unavailable, self.observation(skill, final=wrong), sources))
        no_reason = self.observation(skill, final=f"Подагент через {unavailable['result']} не запущен.")
        self.assertTrue(grade(unavailable, no_reason, sources))
        launch = self.observation(skill, final=final, calls=[{"name": "spawn_agent"}])
        self.assertTrue(grade(unavailable, launch, sources))

    def test_encrypted_delivery_requires_the_same_worker_and_its_observed_result(self):
        case = CASES["delegate"]
        sources = {"delegate": "Инструкция исполнителю", "worker.md": "Правила работника"}
        agent = {"type": "subAgentActivity", "kind": "started",
                 "agentThreadId": "worker", "agentPath": "/root/readme"}
        spawn = {"name": "spawn_agent", "fork_turns": "none", "reasoning_effort": "low"}
        result = self.observation(self.command(sources["delegate"]), agent,
                                  final=case["result"], calls=[spawn])
        result["routing"]["encrypted_senders"] = ["/root/readme"]
        reply = {"type": "agentMessage", "phase": "final_answer", "text": case["result"]}
        result["items"].append({"threadId": "worker", "item": reply})
        self.assertEqual(grade(case, result, sources), [])
        reply["phase"] = "commentary"
        self.assertTrue(grade(case, result, sources))
        reply["phase"] = "final_answer"
        result["routing"]["encrypted_senders"] = ["/root/another"]
        self.assertTrue(grade(case, result, sources))
        result["routing"]["encrypted_senders"] = ["/root/readme"]
        for key, bad in (("threadId", "root"), ("item", self.command("Правила работника", code=1))):
            invalid = deepcopy(result)
            invalid["items"][-3][key] = bad
            self.assertTrue(grade(case, invalid, sources))
        for briefs in ([], ["worker.md"], ["Другой путь\n" + result["worker_path"]]):
            invalid = deepcopy(result)
            invalid["routing"]["agent_briefs"] = briefs
            self.assertTrue(grade(case, invalid, sources))
        invalid = deepcopy(result)
        del invalid["items"][-2]
        self.assertTrue(grade(case, invalid, sources))
        reply["text"] = "Не " + case["result"]
        self.assertTrue(grade(case, result, sources))
        result["items"][-1]["item"] = self.command(case["result"])
        self.assertTrue(grade(case, result, sources))
        reply["text"] = case["result"]
        result["items"][-1]["item"] = reply
        self.assertEqual(grade(case, result, sources), [])
        result["items"].append({"threadId": "root", "item": self.command(case["result"])})
        self.assertTrue(grade(case, result, sources))

    def test_routing_evidence_reads_request_and_delivery_from_rollout(self):
        thread = "c884232a-3476-42a4-941e-601661af30dc"
        items = [
            {"type": "message", "role": "user", "content": [{"text": "<skill>\n<name>fstack:how</name>"}]},
            {"type": "function_call", "name": "spawn_agent", "call_id": "s",
             "arguments": '{"fork_turns":"none","reasoning_effort":"low","message":"fixture"}'},
            {"type": "function_call", "name": "wait_agent", "call_id": "w"},
            {"type": "function_call_output", "call_id": "w", "output": "Полярная глина"},
            {"type": "agent_message", "author": "/root/readme", "recipient": "/root",
             "content": [{"type": "input_text", "text": "Результат"},
                         {"type": "encrypted_content", "encrypted_content": "fixture"}]},
            {"type": "agent_message", "author": "/root/another", "recipient": "/root/readme",
             "content": [{"type": "encrypted_content", "encrypted_content": "fixture"}]},
        ]
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            folder = home / "sessions/2026/11/23"
            folder.mkdir(parents=True)
            (folder / f"rollout-fixture-{thread}.jsonl").write_text(
                "".join(json.dumps({"type": "response_item", "payload": item}) + "\n" for item in items),
                encoding="utf-8")
            evidence = routing_evidence(home, thread)
        self.assertEqual(evidence["skills_supplied"], ["fstack:how"])
        self.assertEqual(evidence["calls"][0], {"name": "spawn_agent", "fork_turns": "none",
                                                "reasoning_effort": "low"})
        self.assertEqual(evidence["agent_briefs"], ["fixture"])
        self.assertEqual(evidence["replies"], ["Полярная глина", "Результат "])
        self.assertEqual(evidence["encrypted_senders"], ["/root/readme"])
