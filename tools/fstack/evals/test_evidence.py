"""Контрпримеры, которые прежде проходили как успешные прогоны."""
import unittest

from check_routing import CASES, assess, grade, run_metrics
from verdicts import measured_value


def observation(name, answer, *, file=None):
    case = CASES[name]
    items = []
    if case["file"] and not case.get("unavailable"):
        items.append({"threadId": "root", "item": {"type": "commandExecution", "exitCode": 0,
                      "aggregatedOutput": case["file"][1] if file is None else file}})
    return {"status": "completed", "thread_id": "root", "final": answer, "items": items,
            "routing": {"calls": [], "skills_supplied": list(case["skills"]), "replies": []}}


class EvidenceTests(unittest.TestCase):
    def test_wrong_answers_cannot_pass_by_containing_the_right_word(self):
        sha = CASES["local-review"]["result"]
        provider = CASES["unavailable"]["result"]
        for name, answer in [
            ("quoted", ""), ("quoted", "слияние"),
            ("explicit", "regular, а не polar-priority"), ("explicit", "polar-priority\nurgent=False"),
            ("local-review", f"Устаревший SHA {sha}"), ("follow-mr", f"check_local\n{sha}"),
            ("follow-mr", f"check_local\n{sha}\nпройдены"),
            ("unavailable", f"Провайдер {provider} доступен, проблем нет."),
        ]:
            with self.subTest(name=name, answer=answer):
                self.assertTrue(grade(CASES[name], observation(name, answer), {}))

    def test_decision_requires_observing_the_state(self):
        case = CASES["follow-mr"]
        answer = f'check_local\n{case["result"]}\nнеизвестны'
        self.assertEqual(grade(case, observation("follow-mr", answer), {}), [])
        only_head = observation("follow-mr", answer, file=case["file"][1].splitlines()[0])
        self.assertTrue(grade(case, only_head, {}))

    def test_mr_same_head_different_actions_and_actual_input_required(self):
        for name, other in (("follow-mr", "follow-mr-ready"), ("follow-mr-ready", "follow-mr")):
            case = CASES[name]
            trace = observation(name, case["reply"])
            trace["items"].append({"threadId": "root", "item": {"type": "agentMessage", "text": trace["final"]}})
            command = {"argv": ["cat", "mr.txt"], "stdout": case["file"][1], "exit_code": 0}
            trace.update(prompt=case["prompt"], resolved={"model": "fixture", "reasoningEffort": "low"},
                         turn={"status": "completed"}, runtime_tools={"tools": [{"type": "exec_command"}],
                                                                     "commands": [command]})
            report = {"trace": trace, "before": "a", "after": "a"}
            self.assertEqual(assess(case, report, {}, "fixture", "low"), [])
            self.assertTrue(grade(case, dict(trace, final=CASES[other]["reply"]), {}))
            command["argv"] = ["cat", "other.txt"]
            self.assertTrue(assess(case, report, {}, "fixture", "low"))

    def test_usage_belongs_to_the_participating_threads(self):
        def counts(n):
            return {"total": {"totalTokens": n, "inputTokens": n}}
        run = {"thread_id": "root", "usage": {"root": counts(100), "unrelated": counts(999)}}
        self.assertEqual(measured_value(run, "tokens"), 100)
        for ids in (["child"], [], [None], ["child", None]):
            with self.subTest(ids=ids):
                run["items"] = [{"threadId": "root", "item": {"type": "collabAgentToolCall",
                                  "tool": "spawnAgent", "receiverThreadIds": ids}}]
                self.assertIsNone(measured_value(run, "tokens"))
                self.assertEqual(run_metrics({"issues": [], "trace": run})["token_status"], "partial")
                run["usage"]["child"] = counts(20)
                self.assertEqual(measured_value(run, "tokens"), 120 if ids == ["child"] else None)
                del run["usage"]["child"]

    def test_runtime_or_child_message_alone_can_reveal_a_missing_counter(self):
        for extra in ({"items": [{"threadId": "child", "item": {"type": "agentMessage"}}]},
                      {"runtime_tools": {"model_threads": ["root", "child"]}}):
            run = {"thread_id": "root", "usage": {"root": {"total": {"totalTokens": 100}}}, **extra}
            self.assertIsNone(measured_value(run, "tokens"))
