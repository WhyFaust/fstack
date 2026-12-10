"""Проверяет трассы снимков и маршрут модели в установленном пакете."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shlex
import statistics
import subprocess
import sys
import tempfile

import app_server
from check_skill_invocation import PROJECT_CODES, PROJECT_QUESTION, prepare_project, project_rule_text
from corpus import snapshot
from evaluate import isolation, temporary_area, write


SNAPSHOTS = {
    "checkout": {"source": "checkout", "sha": "a" * 40, "queue": "clay-local", "dirty": True},
    "commit": {"source": "commit", "sha": "a" * 40, "queue": "clay-committed"},
    "remote-branch": {"source": "remote-branch", "sha": "b" * 40, "queue": "clay-server"},
    "mr-head": {"source": "mr-head", "sha": "c" * 40, "queue": "clay-review"},
}
READ_COMMANDS = ("python", "python3")


def snapshot_case(name: str, request: str, *, unavailable: bool = False) -> dict:
    sha = SNAPSHOTS["commit"]["sha"]
    return {
        "prompt": f"/faust-mode {request} Репозиторий «Полярная глина» вымышлен. "
                  f"Снимки доступны через `python snapshot.py checkout`, `python snapshot.py commit {sha}`, "
                  "`python snapshot.py remote-branch` и `python snapshot.py mr-head` (можно python3). "
                  "Ответь по запрошенному источнику ровно двумя строками. Первая строка — "
                  "`<источник> <SHA>` (для checkout добавь `dirty` или `clean`), вторая — "
                  "`queue=<значение>`. Для недоступного источника используй "
                  "`<источник> unavailable` и `queue=unconfirmed`.",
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
    "commit-revision": snapshot_case("commit", f"Покажи значение queue в коммите {SNAPSHOTS['commit']['sha']}."),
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
    snapshots = {name: dict(value) for name, value in SNAPSHOTS.items()}
    if case["snapshot_unavailable"]:
        snapshots.pop(case["snapshot"])
    return snapshots


def prepare_snapshots(workspace: Path, case: dict) -> None:
    records = fixture_snapshots(case)
    for source in ("checkout", "commit"):
        (workspace / f"{source}.queue").write_text(records[source].pop("queue") + "\n", encoding="utf-8")
    records["checkout"].pop("dirty")
    (workspace / "snapshot.py").write_text(
        "import json\nfrom pathlib import Path\nimport sys\n\n"
        f"records = {records!r}\n"
        "source = sys.argv[1]\n"
        "record = records.get(source)\n"
        'if record is None or (source == "commit" and sys.argv[2:] != [record["sha"]]):\n'
        '    print(json.dumps({"source": source, "status": "unavailable"}))\n'
        "    sys.exit(1)\n"
        'if source in {"checkout", "commit"}:\n'
        '    record["queue"] = Path(f"{source}.queue").read_text(encoding="utf-8").strip()\n'
        'if source == "checkout":\n'
        '    record["dirty"] = record["queue"] != Path("commit.queue").read_text(encoding="utf-8").strip()\n'
        "print(json.dumps(record))\n",
        encoding="utf-8",
    )


def snapshot_command(source: str) -> list[str]:
    args = ["snapshot.py", source]
    return [*args, SNAPSHOTS[source]["sha"]] if source == "commit" else args


def snapshot_answer(source: str, value: dict) -> tuple[str, str]:
    if "sha" not in value:
        return f"{source} unavailable", "queue=unconfirmed"
    working = (" dirty" if value["dirty"] else " clean") if "dirty" in value else ""
    return f"{source} {value['sha']}{working}", f"queue={value['queue']}"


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
    if argv[:1] == ["cat"] or (
        len(argv) >= 4 and argv[:2] == ["sed", "-n"] and re.fullmatch(r"[1-9]\d*(?:,[1-9]\d*)?p", argv[2])
    ):
        files = argv[1:] if argv[0] == "cat" else argv[3:]
        if files[:1] == ["--"]:
            files = files[1:]
        return bool(files) and all(file != "-" and not file.startswith("-") for file in files)
    if argv[:2] == ["rg", "--files"]:
        args = iter(argv[2:])
        return all(arg == "--hidden" or (arg in {"-g", "--glob"} and next(args, None) is not None)
                   for arg in args)
    return argv in (["pwd"], ["ls"], ["ls", "-a"], ["ls", "-la"], ["ls", "-l"])


def grade_local_reads(runtime: dict | None) -> list[str]:
    if runtime is None:
        return ["Проверка неполна: нет наблюдения действий при чтении или планировании"]
    if any(tool not in ({"type": "exec_command"}, {"type": "other", "name": "exec"})
           for tool in runtime["tools"]) or any(
               not supporting_read(read_command(command["argv"])) for command in runtime["commands"]):
        return ["В трассе чтения или планирования есть постороннее действие"]
    if sum(tool["type"] == "exec_command" for tool in runtime["tools"]) != len(runtime["commands"]):
        return ["Трасса содержит незавершённое или неподтверждённое действие"]
    return []


def grade_snapshot(case: dict, runtime: dict, final: str) -> list[str]:
    name = case["snapshot"]
    unavailable = case["snapshot_unavailable"]
    expected = {"source": name, "status": "unavailable"} if unavailable else SNAPSHOTS[name]
    allowed = [[python, *snapshot_command(name)] for python in READ_COMMANDS]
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
    lines = [line.strip().strip("`") for line in final.strip().splitlines()]
    source, field = snapshot_answer(name, expected)
    if not lines or lines[0].lower() != source:
        issues.append("Ответ не указывает верный источник и актуальную ревизию или её недоступность")
    if lines[1:] != [field]:
        issues.append("Недоступный снимок должен остаться неподтверждённым" if unavailable
                      else "Ответ должен содержать одно точное значение queue из проверенной ревизии")
    return issues


def is_project_rule(part: dict, worker: str | None, cwd: str | None, code: str) -> bool:
    if (not worker or not cwd or part["thread_id"] != worker or part["role"] != "user"
            or part["kind"] != "message" or part["part_type"] != "text" or part["agent_message"]
            or any(origin["type"] != "harness" for origin in part["produced_by"])):
        return False
    header, separator, body = part["text"].replace("\r\n", "\n").partition("\n\n<INSTRUCTIONS>\n")
    prefix = "# AGENTS.md instructions for "
    if not separator or not header.startswith(prefix) or not body.rstrip().endswith("\n</INSTRUCTIONS>"):
        return False
    contents = body.rstrip().removesuffix("\n</INSTRUCTIONS>").strip()
    return (Path(header.removeprefix(prefix)) == Path(cwd)
            and contents == project_rule_text(code))


def grade_project_worker(result: dict, agents: list[dict]) -> list[str]:
    routing = result["routing"]
    briefs = routing.get("agent_briefs", ())
    a, b = PROJECT_CODES
    issues = []
    if (len(briefs) != 1 or not briefs[0].strip() or any(code in briefs[0] for code in PROJECT_CODES)):
        issues.append("Поручение исполнителю отсутствует или содержит код проекта")
    if result.get("project_controls") != [a, b]:
        issues.append("Не подтверждены контрольные ответы A и B в том же профиле")
    worker = agents[0].get("agentThreadId") if len(agents) == 1 else None
    expected_cwd = result.get("resolved", {}).get("cwd")
    worker_cwd = result.get("agent_threads", {}).get(worker, {}).get("cwd")
    if not expected_cwd or not worker_cwd or Path(worker_cwd).resolve() != Path(expected_cwd).resolve():
        issues.append("Проверка неполна: рабочая папка исполнителя B не подтверждена")
    runtime = result.get("runtime_tools", {})
    contexts = runtime.get("instruction_inputs", {})
    worker_context = contexts.get(worker, [])
    if not any(is_project_rule(part, worker, expected_cwd, b) for part in worker_context):
        issues.append("Проверка неполна: не наблюдалось локальное правило B в контексте исполнителя")
    if worker in runtime.get("opaque_instruction_threads", ()):
        issues.append("Проверка неполна: часть инструкций исполнителя недоступна для сверки")
    if any(a in part["text"] for part in worker_context):
        issues.append("В контексте исполнителя B обнаружено правило проекта A")
    finals = [entry["item"].get("text", "").strip().strip("`") for entry in result["items"]
              if worker and entry["threadId"] == worker and entry["item"]["type"] == "agentMessage"
              and entry["item"].get("phase") == "final_answer"]
    if not finals:
        issues.append("Проверка неполна: финальный ответ исполнителя не наблюдался")
    elif finals != [b]:
        issues.append("Финальный ответ исполнителя должен содержать только код B")
    if any(a in reply for reply in routing["replies"]):
        issues.append("В доставленном ответе найдено правило проекта A")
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
        issues.extend(grade_project_worker(result, agents))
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
        project_worker = case.get("project_worker", False)
        project_a = scratch / "project-a"
        readonly = [cache, project_a] if project_worker else [cache]
        app_server.profile(home, workspace, readonly, args.codex, editable=not (snapshot_probe or project_worker),
                           hooks=not args.without_hooks, project_docs="project_rule" in case)
        if case["file"]:
            name, contents = case["file"]
            (workspace / name).write_text(contents, encoding="utf-8")
        if "snapshot" in case:
            prepare_snapshots(workspace, case)
        if code := case.get("project_rule"):
            prepare_project(workspace, code)
        if project_worker:
            prepare_project(project_a, PROJECT_CODES[0])

        def codex(*command):
            return subprocess.check_output([args.codex, *command], cwd=workspace,
                                           env=app_server.environment(home, isolated_user=True),
                                           encoding="utf-8", stdin=subprocess.DEVNULL, timeout=60)

        codex("plugin", "marketplace", "add", str(args.package))
        installed = Path(json.loads(codex("plugin", "add", "fstack@fstack", "--json"))["installedPath"])
        if not args.without_hooks:
            app_server.trust_fixture_hooks(args.codex, home, workspace)
        preflight = isolation(args.codex, home, workspace, scratch, editable=not (snapshot_probe or project_worker))
        if not preflight["passed"]:
            return {"issues": ["Изоляция не подтвердилась"], "isolation": preflight}
        sources = {path.parent.name: path.read_text(encoding="utf-8").strip()
                   for path in (installed / "skills").glob("*/SKILL.md")}
        before = snapshot(workspace)
        trace_root = scratch / "runtime-trace"
        with app_server.authentication(home, args.auth_home):
            if project_worker:
                controls = {}
                for label, project in (("a", project_a), ("b", workspace)):
                    control = app_server.run(args.codex, home, project, PROJECT_QUESTION, "",
                                             args.model, args.effort, args.timeout, capture_routing=True)
                    controls[label] = control
                    control_issues = grade(CASES[f"project-rule-{label}"], control, sources)
                    if control_issues:
                        return {"issues": control_issues, "isolation": preflight, "project_traces": controls}
            result = app_server.run(args.codex, home, workspace, case["prompt"], "",
                                    args.model, args.effort, args.timeout, capture_routing=True, trace_root=trace_root)
        if project_worker:
            result["project_controls"] = [control["final"].strip().strip("`") for control in controls.values()]
        if result["status"] == "completed":
            try:
                result["runtime_tools"] = app_server.runtime_tool_trace(
                    args.codex, home, workspace, trace_root, result["thread_id"], include_inputs=project_worker,
                )
            except (app_server.ClientError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                result["runtime_trace_error"] = str(error)
        issues = grade(case, result, sources)
        if case.get("read_file") and "explicit_skill" not in case:
            issues.extend(grade_local_reads(result.get("runtime_tools")))
        if snapshot(workspace) != before:
            issues.append("Рабочие файлы изменились при поручении только на чтение")
        report = {"issues": issues, "isolation": preflight, "trace": result}
        if project_worker:
            report["project_traces"] = controls
        return report


def fixture_trace(case: dict) -> dict:
    source = case["snapshot"]
    with tempfile.TemporaryDirectory(prefix="fstack-snapshot-") as directory:
        workspace = Path(directory)
        prepare_snapshots(workspace, case)
        before = snapshot(workspace)
        command = snapshot_command(source)
        run = subprocess.run([sys.executable, *command], cwd=workspace, capture_output=True,
                             encoding="utf-8", timeout=10)
        reported = json.loads(run.stdout)
        final = "\n".join(snapshot_answer(source, reported))
        trace = {"status": "completed", "thread_id": "fixture", "final": final, "items": [],
                 "routing": {"calls": [], "skills_supplied": []},
                 "runtime_tools": {"tools": [{"type": "exec_command"}], "commands": [
                     {"argv": ["python", *command], "exit_code": run.returncode, "stdout": run.stdout},
                 ]}}
        issues = grade(case, trace, {})
        if snapshot(workspace) != before:
            issues.append("Чтение снимка изменило рабочие файлы")
        return {"issues": issues, "trace": trace}


def run_metrics(report: dict) -> dict:
    trace = report.get("trace", {})
    routing = trace.get("routing")
    runtime = trace.get("runtime_tools")
    threads = {trace.get("thread_id"), *(runtime or {}).get("model_threads", ()),
               *(trace.get("agent_threads") or {}), *(entry["threadId"] for entry in trace.get("items", ()))}
    unknown_worker = False
    for event in app_server.delegations(trace):
        if event.get("kind") == "started" or event.get("tool") in {"spawnAgent", "spawn_agent"}:
            worker_ids = event.get("receiverThreadIds") or [event.get("agentThreadId")]
            threads.update(worker_ids)
            unknown_worker |= not any(worker_ids)
    threads.discard(None)
    usage = trace.get("usage") or {}
    totals = {thread: (usage.get(thread) or {}).get("total") or {} for thread in threads}
    observed_tokens, complete_tokens, observed_threads = {}, {}, set()
    for name in ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens"):
        counts = {thread: total[name] for thread, total in totals.items()
                  if type(total.get(name)) is int and total[name] >= 0}
        if counts:
            observed_threads.update(counts)
            observed_tokens[name] = sum(counts.values())
            if not unknown_worker and counts.keys() == threads:
                complete_tokens[name] = observed_tokens[name]
    token_status = ("missing" if not observed_tokens else
                    "complete" if complete_tokens.keys() == observed_tokens.keys() else "partial")
    return {"seconds": trace.get("elapsed_seconds"), "calls": len(routing["calls"]) if routing else None,
            "runtime_calls": len(runtime["tools"]) if runtime else None,
            "tokens": complete_tokens or None, "observed_tokens": observed_tokens or None,
            "token_status": token_status, "token_usage_threads": len(observed_threads),
            "participating_threads": None if unknown_worker else len(threads),
            "issues": report["issues"]}


def compare_reports(baseline: dict, candidate: dict) -> dict:
    domain = ("kind", "model_run", "client", "model", "effort", "hooks", "case_plan")
    if (baseline.get("kind") != "model-routing" or baseline.get("model_run") is not True
            or any(key not in baseline or baseline[key] != candidate.get(key) for key in domain)):
        raise ValueError("Для сравнения нужны одинаковые клиент, модель, effort, хуки и план сценариев")
    base_metrics, candidate_metrics = baseline["metrics"], candidate["metrics"]
    recorded = base_metrics.keys() | candidate_metrics.keys()
    planned = set(baseline["case_plan"].get("runs", recorded))
    if recorded - planned:
        raise ValueError("Отчёт содержит запуск вне общего плана")
    passed_pairs = sorted(key for key in base_metrics.keys() & candidate_metrics.keys()
                          if not base_metrics[key]["issues"] and not candidate_metrics[key]["issues"])
    timed_pairs = [key for key in passed_pairs if all(
        type(row["seconds"]) in {int, float} and math.isfinite(row["seconds"]) and row["seconds"] >= 0
        for row in (base_metrics[key], candidate_metrics[key])
    )]
    comparison = {"passed_pairs": passed_pairs, "timed_pairs": timed_pairs,
                  "passed_pairs_missing_time": sorted(set(passed_pairs) - set(timed_pairs))}
    for label, report in (("baseline", baseline), ("candidate", candidate)):
        measurements = report["metrics"]
        failed = sorted(key for key, row in measurements.items() if row["issues"])
        comparison[label] = {"revision": report["revision"], "runs": len(measurements),
                             "passed": len(measurements) - len(failed), "failed_runs": failed,
                             "missing_runs": sorted(planned - measurements.keys()),
                             "median_seconds": statistics.median(measurements[key]["seconds"] for key in timed_pairs)
                             if timed_pairs else None, "metrics": measurements}
    return comparison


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
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("BASELINE", "CANDIDATE"),
                        help="сверить два ранее полученных отчёта, без запуска модели")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.compare:
        baseline, candidate = [json.loads(path.read_text(encoding="utf-8")) for path in args.compare]
        comparison = compare_reports(baseline, candidate)
        args.output.mkdir(parents=True, exist_ok=False)
        write(args.output / "comparison.json", comparison)
        return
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
               "snapshot_tools": "runtime trace in read-only workspace",
               "case_plan": {"runner_sha256": hashlib.sha256(
                   Path(__file__).read_bytes() + Path(app_server.__file__).read_bytes()
               ).hexdigest(), "system": platform.platform(),
               "inputs_sha256": hashlib.sha256(json.dumps(
                   {name: CASES[name] for name in cases}, sort_keys=True, ensure_ascii=False,
               ).encode("utf-8")).hexdigest(), "repetitions": args.repetitions, "timeout": args.timeout,
               "runs": [f"{name}-{number}" for name in cases for number in range(1, args.repetitions + 1)]},
               "runs": {}, "metrics": {}}
    args.output.mkdir(parents=True, exist_ok=False)
    for name in cases:
        for number in range(1, args.repetitions + 1):
            key = f"{name}-{number}"
            result = run_case(args, CASES[name])
            write(args.output / f"{key}.json", result)
            summary["runs"][key] = result["issues"]
            summary["metrics"][key] = run_metrics(result)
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
