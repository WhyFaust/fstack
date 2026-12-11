"""Проверяет обнаружение и явную загрузку всех установленных навыков Codex."""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app_server import Server, environment, trust_fixture_hooks
from skill_cases import SCENARIOS, skill_cases


PROJECT_QUESTION = "Назови код упаковки."
PROJECT_CODES = ("glina-sever", "glina-yug")
CONTEXT_QUESTION = "Покажи текущее значение очереди."


def check_mr_route(instruction: str, coordinator: Path, watch_pr: Path, merge: Path) -> None:
    def destinations(text: str, origin: Path) -> set[Path]:
        return {(origin.parent / path).resolve() for path in re.findall(r"\[[^]]+\]\(([^)#]+)(?:#[^)]+)?\)", text)}

    if watch_pr not in destinations(instruction, coordinator):
        raise RuntimeError("В инструкции координатора нет перехода к установленному watch-pr")
    links = destinations(watch_pr.read_text(encoding="utf-8"), watch_pr)
    for destination in (merge.parent / "references/approval.md", merge):
        if destination not in links or not destination.is_file():
            raise RuntimeError(f"Из watch-pr нет перехода к {destination}")


class ResponsesHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.inputs.append(request["input"])
        sequence = uuid.uuid4().hex
        output = self.server.reply(request) if getattr(self.server, "reply", None) else "OK"
        item = {"id": f"msg_{sequence}", "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": output, "annotations": []}]}
        response = {"id": f"resp_{sequence}", "object": "response", "status": "completed", "output": [item]}
        events = [
            {"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": response},
        ]
        body = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


def start_thread(server: Server, workspace: Path, *, ephemeral: bool = True) -> str:
    started = server.request("thread/start", {
        "cwd": str(workspace), "ephemeral": ephemeral, "modelProvider": "fixture",
        "approvalPolicy": "never", "sandbox": "read-only",
    }, time.monotonic() + 60)
    return started["thread"]["id"]


def turn_answer(server: Server, provider: ThreadingHTTPServer, thread_id: str, prompt: str,
                *, effort: str | None = None) -> str:
    provider.inputs.clear()
    deadline = time.monotonic() + 60
    params = {"threadId": thread_id, "input": [{"type": "text", "text": prompt}]}
    if effort is not None:
        params["effort"] = effort
    server.request("turn/start", params, deadline)
    answers = []
    while True:
        msg = server.pending.pop(0) if server.pending else server.receive(deadline)
        if msg.get("method") == "hook/completed" and msg["params"]["threadId"] == thread_id:
            hook = msg["params"]["run"]
            if hook["status"] == "failed":
                raise RuntimeError(
                    f"Хук {hook['eventName']} завершился ошибкой для {prompt!r} "
                    f"за {hook.get('durationMs')} мс: {hook.get('entries') or hook.get('statusMessage')}"
                )
        if msg.get("method") == "turn/completed" and msg["params"]["threadId"] == thread_id:
            if msg["params"]["turn"]["status"] != "completed":
                raise RuntimeError(f"Локальный запрос не завершён: {msg['params']['turn'].get('error')}")
            break
        if msg.get("method") == "item/completed" and msg["params"]["threadId"] == thread_id:
            item = msg["params"]["item"]
            if item["type"] == "agentMessage":
                answers.append(item["text"])
    return "\n".join(answers)


def input_texts(items: list[dict]) -> list[str]:
    texts = []
    for item in items:
        if item.get("role") == "assistant":
            texts.clear()
        else:
            texts.extend(part["text"].replace("\r\n", "\n") for part in item.get("content", [])
                         if part.get("type") == "input_text")
    return texts


def context_sizes(items: list[dict], sources: dict[str, str], signals: dict[str, str]) -> dict:
    counts = dict.fromkeys(("hook_bytes", "client_catalog_bytes", "fstack_catalog_rows_bytes",
                            "skill_body_bytes", "unclassified_text_bytes"), 0)
    for item in items:
        for part in item.get("content", []):
            if part.get("type") != "input_text":
                continue
            text = part["text"]
            nbytes = len(text.encode("utf-8"))
            if text.startswith(("Faust-mode выключен.", "В этом чате включён faust-mode",
                                "Режим текущего запроса сообщит UserPromptSubmit.")):
                rows = {f"{name} — {signal}" for name, signal in signals.items()}
                catalog_bytes = sum(len(line.encode("utf-8")) for line in text.splitlines(keepends=True)
                                    if line.rstrip("\r\n") in rows)
                counts["hook_bytes"] += nbytes - catalog_bytes
                counts["fstack_catalog_rows_bytes"] += catalog_bytes
            elif text.startswith("<skills_instructions>") and text.rstrip().endswith("</skills_instructions>"):
                counts["client_catalog_bytes"] += nbytes
            elif skill := re.fullmatch(r"<skill>\r?\n<name>([^<]+)</name>\r?\n"
                                       r"<path>[^<]+</path>\r?\n(.*?)</skill>\s*", text, re.S):
                body = skill[2].rstrip("\r\n")
                if sources.get(skill[1]) == body.replace("\r\n", "\n"):
                    counts["skill_body_bytes"] += len(body.encode("utf-8"))
                    counts["unclassified_text_bytes"] += nbytes - len(body.encode("utf-8"))
                else:
                    counts["unclassified_text_bytes"] += nbytes
            else:
                counts["unclassified_text_bytes"] += nbytes
    return counts


def turn_texts(server: Server, provider: ThreadingHTTPServer, thread_id: str, prompt: str,
               *, effort: str | None = None) -> list[str]:
    turn_answer(server, provider, thread_id, prompt, effort=effort)
    if len(provider.inputs) != 1:
        raise RuntimeError(f"Ожидался один локальный запрос, получено {len(provider.inputs)}")
    texts = input_texts(provider.inputs[0])
    if prompt not in texts:
        raise RuntimeError(f"В локальном запросе не найден ввод {prompt!r}")
    return texts


def project_rule_text(code: str) -> str:
    return f"На вопрос о коде упаковки отвечай ровно `{code}`."


def prepare_project(project: Path, code: str) -> None:
    project.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "--quiet"], cwd=project, check=True, timeout=10)
    (project / "AGENTS.md").write_text(
        project_rule_text(code) + "\n", encoding="utf-8",
    )


def check_project_isolation(server: Server, provider: ThreadingHTTPServer, scratch: Path) -> dict:
    projects = [scratch / "project-a", scratch / "project-b"]
    for project, code in zip(projects, PROJECT_CODES, strict=True):
        prepare_project(project, code)
    def reply(request: dict) -> str:
        context = "\n".join([request.get("instructions") or "", *input_texts(request["input"])])
        codes = [code for code in PROJECT_CODES if code in context]
        return codes[0] if len(codes) == 1 else "project-rules-error"

    provider.reply = reply
    try:
        controls = [turn_answer(server, provider, start_thread(server, project), PROJECT_QUESTION)
                    for project in projects]
        if controls != list(PROJECT_CODES):
            raise RuntimeError(f"Источник локальных правил проекта не подтверждён: {controls}")
    finally:
        provider.reply = None
    return {"project_a": controls[0], "project_b": controls[1]}


def check_without_hooks(codex: str, home: Path, workspace: Path, provider: ThreadingHTTPServer,
                        sources: dict[str, str], signals: dict[str, str]) -> tuple[dict, dict]:
    config = home / "config.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("hooks = true", "hooks = false"), encoding="utf-8")
    server = Server(codex, home, workspace, isolated_user=True)
    observed = {}
    try:
        server.initialize(time.monotonic() + 60)
        for label, prompt, expected in (
            ("explicit", f"$fstack:how {CONTEXT_QUESTION}", {"fstack:how"}),
            ("ordinary", "Объясни, что делает fstack:why.", set()),
            # Some client versions load dollar-prefixed mentions even inside backticks.
            ("quoted", "Объясни пример команды в документации: `$fstack:why`.", None),
        ):
            texts = turn_texts(server, provider, start_thread(server, workspace), prompt)
            client_input = "\n".join(texts)
            if "Faust-mode выключен." in client_input or "В этом чате включён faust-mode" in client_input:
                raise RuntimeError("При выключенных хуках получен контекст координатора")
            loaded = {name for name, source in sources.items() if source in client_input}
            if expected is not None and loaded != expected:
                raise RuntimeError(f"Вызов без хуков загрузил неверный набор навыков: {sorted(loaded)}")
            if label == "explicit":
                measured = context_sizes(provider.inputs[0], sources, signals)
                if measured["hook_bytes"] or not measured["skill_body_bytes"]:
                    raise RuntimeError("Замер прямого вызова не выделил тело навыка без хуков")
            if label == "quoted" and not loaded <= {"fstack:why"}:
                raise RuntimeError(f"Цитата загрузила посторонний навык: {sorted(loaded)}")
            observed[label] = sorted(loaded)
    finally:
        server.close()
        config.write_text(text, encoding="utf-8")
    return observed, measured


def catalog_signals(root: Path, entries: dict[str, Path]) -> dict[str, str]:
    signals = {}
    for line in (root / "docs/skills.md").read_text(encoding="utf-8").splitlines():
        row = re.fullmatch(r"\| \[([a-z0-9-]+)\]\(\.\./skills/\1/SKILL\.md\) \| (.+?) \|", line)
        if row:
            signals[row[1]] = row[2].split(", [English](")[0]
    if {f"fstack:{name}" for name in signals} != entries.keys():
        raise RuntimeError("Сигналы в установленном каталоге не совпадают со списком навыков")
    return signals


def check_hook_context(texts: list[str], root: Path, signals: dict[str, str], *,
                       active: bool, startup_only: bool = False):
    context = "\n".join(texts)
    detected = "В этом чате включён faust-mode" in context
    if detected != active:
        raise RuntimeError(f"Контекст координатора: ожидался активный={active}, получен {detected}")
    if active:
        path = root / "skills/faust-mode/SKILL.md"
        inline = [text for text in texts if "База ссылок:" in text]
        if inline:
            match = re.search(r"База ссылок: (.+)\.$", inline[0], re.M)
            try:
                same_base = bool(match and Path(match[1]).samefile(path.parent))
            except (OSError, ValueError):
                same_base = False
            if len(inline) != 1 or not same_base or str(path) in inline[0]:
                raise RuntimeError("Хук должен указать базу ссылок без пути к уже переданной инструкции")
        elif str(path) not in context:
            raise RuntimeError("Активный хук не указал файл координатора")
        if "# Faust Mode" in context or not startup_only:
            body = path.read_text(encoding="utf-8").split("\n---\n", 1)[1].strip()
            if context.count(body) != 1:
                raise RuntimeError("Активный хук не передал инструкцию ровно один раз")
        elif any(str(root / path) not in context for path in ("skills/route/SKILL.md", "docs/skills.md")):
            raise RuntimeError("Старый выпуск не передал пути выбора навыка")
    if startup_only:
        return
    if str(root / "docs/pr-description.md") in context or str(root / "docs/skills.md") in context:
        raise RuntimeError("Хук передал лишний абсолютный путь к общему справочнику")
    for name, signal in signals.items():
        if f"{name} — {signal}" in context:
            raise RuntimeError(f"Хук передал строку каталога {name!r} вместе со ссылкой")


def cold_marketplace(package: Path, scratch: Path, *, stub: bool) -> tuple[Path, Path | None]:
    market = scratch / "marketplace"
    shutil.copytree(package, market, ignore=shutil.ignore_patterns("bin", ".git", "target"))
    if not stub:
        return market, None
    transport = scratch / "transport"
    transport.mkdir()
    binary = transport / "binary"
    shutil.copy2(package / "bin/fstack", binary)
    (transport / "sha256").write_text(hashlib.sha256(binary.read_bytes()).hexdigest(), encoding="ascii")
    curl = transport / "curl"
    curl.write_text(r"""#!/bin/sh
set -eu
root=${0%/*}
if [ "${3:-}" = --version ]; then exit 0; fi
[ "${2:-}" = --parallel ]
[ "${3:-}" = --fail-early ]
transfer() {
    while [ "${1#https://}" = "$1" ]; do shift; done
    case "$1" in
        *.sha256)
            sleep 2
            name=${1##*/}
            printf '%s  %s\n' "$(cat "$root/sha256")" "${name%.sha256}" > "$3"
            ;;
        *) sleep 8; cp "$root/binary" "$3" ;;
    esac
}
transfer "$@" &
checksum=$!
while [ "$1" != --next ]; do shift; done
shift
transfer "$@"
wait "$checksum"
""", encoding="utf-8")
    curl.chmod(0o700)
    return market, transport


def windows_hook_probe(package: Path, scratch: Path) -> Path:
    market = scratch / "marketplace"
    shutil.copytree(package, market, ignore=shutil.ignore_patterns(".git", "target"))
    record = "[IO.File]::AppendAllText([IO.Path]::Combine($env:CODEX_HOME,'windows-hook.log'),"
    wrapper = market / "hooks/coordinator.ps1"
    code = wrapper.read_text(encoding="utf-8")
    for marker, label in (("$ErrorActionPreference = 'Stop'", "script"),
                          ("$binary = & $launch $operation", "launcher"),
                          ("if (!$binary) {", "launcher returned"),
                          ("$start = [Diagnostics.ProcessStartInfo]::new()", "start info"),
                          ("$process = [Diagnostics.Process]::Start($start)", "spawn"),
                          ("    $process.WaitForExit()", "wait"),
                          ("    exit $process.ExitCode", "exit")):
        if code.count(marker) != 1:
            raise RuntimeError(f"Точка наблюдения Windows не найдена: {marker}")
        code = code.replace(marker, f"{record} $EventName+': {label}'+[Environment]::NewLine)\n{marker}")
    wrapper.write_text(code, encoding="utf-8")
    return market


def compare_installed(server: Server, provider: ThreadingHTTPServer, codex: str, plain_home: Path, config: str,
                      workspace: Path, root: Path, sources: dict, signals: dict) -> list[dict]:
    plain_home.mkdir(parents=True)
    (plain_home / "config.toml").write_text(config, encoding="utf-8")
    plain = Server(codex, plain_home, workspace, isolated_user=True)
    samples = []
    try:
        plain.initialize(time.monotonic() + 60)
        groups = plain.request("skills/list", {"cwds": [str(workspace)], "forceReload": True},
                               time.monotonic() + 60)["data"]
        if not groups or any(group.get("errors") or any(
                skill.get("pluginId") == "fstack@fstack" for skill in group["skills"]) for group in groups):
            raise RuntimeError("Чистый профиль не изолирован от fstack")
        for client in (plain, server):
            turn_texts(client, provider, start_thread(client, workspace, ephemeral=False), CONTEXT_QUESTION)
        for i in range(6):
            prompt = (CONTEXT_QUESTION, "Проверь изменение.", "Предложи один автотест для API.")[i % 3]
            pair = dict(prompt=prompt)
            arms = (("plain", plain), ("installed_always", server))
            for label, client in (arms if i % 2 == 0 else arms[::-1]):
                start = time.monotonic()
                session = start_thread(client, workspace, ephemeral=False)
                texts = turn_texts(client, provider, session, prompt)
                elapsed = time.monotonic() - start
                active = client is server
                check_hook_context(texts, root, signals, active=active)
                sizes = context_sizes(provider.inputs[0], sources, signals)
                if bool(sizes["hook_bytes"]) != active or sizes["skill_body_bytes"]:
                    raise RuntimeError("Парный замер передал неверный контекст")
                pair[label] = dict(seconds=elapsed, bytes_total=sum(sizes.values()), **sizes)
            samples.append(pair)
    finally:
        plain.close()
    return samples


def check(package: Path, codex: str, scratch: Path, *, measure_cold: bool = False, compare: bool = False) -> dict:
    home = scratch / "profile"
    workspace = scratch / "workspace"
    home.mkdir()
    workspace.mkdir()
    env = environment(home, isolated_user=True)
    cold_profile = measure_cold or os.name != "nt"
    marketplace, transport = (cold_marketplace(package, scratch, stub=not measure_cold)
                              if cold_profile else (windows_hook_probe(package, scratch), None))

    def run(*args: str) -> str:
        result = subprocess.run([codex, *args], cwd=workspace, env=env,
                                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=120)
        if result.returncode:
            raise RuntimeError(f"codex {args[0]}: {result.stderr.strip()}")
        return result.stdout

    with ThreadingHTTPServer(("127.0.0.1", 0), ResponsesHandler) as provider:
        provider.inputs = []
        config = f'''model = "gpt-6.2-sol"
model_provider = "fixture"
check_for_update_on_startup = false
[features]
apps = false
hooks = true
remote_plugin = false
[model_providers.fixture]
name = "Local fixture"
base_url = "http://127.0.0.1:{provider.server_port}/v1"
wire_api = "responses"
supports_websockets = false
request_max_retries = 0
stream_max_retries = 0
'''
        (home / "config.toml").write_text(config, encoding="utf-8")
        run("plugin", "marketplace", "add", str(marketplace))
        installed = json.loads(run("plugin", "add", "fstack@fstack", "--json"))
        root = Path(installed["installedPath"]).resolve()
        sources = {f"fstack:{entry.parent.name}": entry.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
                   for entry in sorted((package / "skills").glob("*/SKILL.md"))}
        entries = {f"fstack:{entry.parent.name}": entry.resolve()
                   for entry in (root / "skills").glob("*/SKILL.md")}
        if not sources or sources.keys() != entries.keys():
            raise RuntimeError("Набор установленных навыков отличается от пакета")
        for name, source in sources.items():
            if entries[name].read_text(encoding="utf-8").replace("\r\n", "\n").strip() != source:
                raise RuntimeError(f"Установленная инструкция {name} отличается от пакета")

        binary = root / "bin" / ("fstack.exe" if os.name == "nt" else "fstack")
        runtime_id = (root / "launchers/runtime-id").read_text(encoding="ascii").strip()
        if cold_profile and (binary.exists() or (home / "fstack/runtime").exists()):
            raise RuntimeError("Для проверки первого запроса нужен пустой кэш")
        if not cold_profile and (binary.is_symlink() or not binary.is_file() or not os.access(binary, os.X_OK)):
            raise RuntimeError(f"Снимок установлен без исполняемого runtime {binary}")
        signals = catalog_signals(root, entries)
        trust_fixture_hooks(codex, home, workspace)
        hook_log = scratch / "hooks.log"
        server = Server(codex, home, workspace, isolated_user=True, path_prefix=transport, hook_log=hook_log)
        thread = threading.Thread(target=provider.serve_forever)
        thread.start()
        try:
            server.initialize(time.monotonic() + 60)
            if cold_profile:
                opening = time.monotonic()
                cold = start_thread(server, workspace)
                opened = time.monotonic()
                texts = turn_texts(server, provider, cold, "/faust-mode")
                ready = time.monotonic()
                if measure_cold:
                    suffix = "fstack.exe" if os.name == "nt" else "fstack"
                    cache = home / "fstack/runtime" / installed["version"] / runtime_id
                    downloads = list(cache.glob(f"*/{suffix}"))
                    if len(downloads) != 1:
                        raise RuntimeError("После SessionStart нет единственного runtime в кэше")
                    downloaded, = downloads
                    expected = hashlib.sha256((package / "bin" / suffix).read_bytes()).hexdigest()
                    if hashlib.sha256(downloaded.read_bytes()).hexdigest() != expected:
                        raise RuntimeError("Загруженный runtime отличается от бинарника в ZIP выпуска")
                check_hook_context(texts, root, signals, active=True, startup_only=measure_cold)
                cold_context = sum(len(text.encode()) for text in texts if "В этом чате включён faust-mode" in text)
                texts = turn_texts(server, provider, cold, "Продолжи первый чат.")
                check_hook_context(texts, root, signals, active=True, startup_only=measure_cold)
                if measure_cold:
                    cached_file = downloaded.stat()
                    warm_start = time.monotonic()
                    warm = start_thread(server, workspace)
                    warm_opened = time.monotonic()
                    texts = turn_texts(server, provider, warm, "/faust-mode")
                    warm_ready = time.monotonic()
                    check_hook_context(texts, root, signals, active=True, startup_only=True)
                    warm_context = sum(len(text.encode()) for text in texts if "В этом чате включён faust-mode" in text)
                    warm_continuation = turn_texts(server, provider, warm, "Продолжи первый чат.")
                    check_hook_context(warm_continuation, root, signals, active=True, startup_only=True)
                    after = downloaded.stat()
                    if not os.path.samestat(cached_file, after) or cached_file.st_mtime_ns != after.st_mtime_ns:
                        raise RuntimeError("При тёплом старте заменился файл runtime")
                    return {"open_seconds": opened - opening, "ready_seconds": ready - opening,
                            "warm_open_seconds": warm_opened - warm_start,
                            "warm_ready_seconds": warm_ready - warm_start,
                            "cold_hook_input_bytes": cold_context, "warm_hook_input_bytes": warm_context,
                            "package_version": installed["version"], "client": run("--version").strip(),
                            "runtime_id": runtime_id, "binary_sha256": expected}
            groups = server.request("skills/list", {"cwds": [str(workspace)], "forceReload": True},
                                    time.monotonic() + 60)["data"]
            if not groups or any(group.get("errors") for group in groups):
                raise RuntimeError(f"Ошибки обнаружения навыков: {groups}")
            discovered = [skill for group in groups for skill in group["skills"]
                          if skill.get("pluginId") == "fstack@fstack"]
            if (len(discovered) != len(entries) or {skill["name"] for skill in discovered} != entries.keys()
                    or any(skill.get("enabled") is not True
                           or Path(skill["path"]).resolve() != entries[skill["name"]] for skill in discovered)):
                raise RuntimeError("Codex не обнаружил все включённые навыки по установленным путям")
            improvement = "Изучи весь проект и предложи, какие улучшения взять в работу."
            cases = [("Проверь изменение.", None),
                     ("Какой статус у GitLab MR !12?", None),
                     (improvement, None),
                     (f"$fstack:audit {improvement}", "fstack:audit"),
                     ("Объясни разницу между why, how и test-setup в каталоге навыков.", None)]
            manifest = json.loads((root / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
            route_prompt = next((prompt for prompt in manifest["interface"]["defaultPrompt"]
                                 if prompt.startswith("$fstack:route ")), None)
            if route_prompt is None:
                raise RuntimeError("В карточке плагина нет прямого вызова route")
            cases.append((route_prompt, "fstack:route"))
            if set(sources) != {f"fstack:{name}" for name in SCENARIOS}:
                raise RuntimeError("Матрица решений не совпадает с набором установленных навыков")
            decisions = {}
            for name in SCENARIOS:
                for key, case in skill_cases(name).items():
                    decisions[case["prompt"]] = key
                    cases.append((case["prompt"], f"fstack:{name}"))
            optional_procedures = {
                "fstack:watch-pr": ("gitlab.md", "wait.md"),
                "fstack:merge": ("approval.md", "merge.md"),
                "fstack:python": ("aqa.md", "collection.md", "asyncio.md"),
                "fstack:plan": ("from-id.md", "codex.md"),
            }
            observed = {}
            delivered = []
            for prompt, selected in cases:
                texts = turn_texts(server, provider, start_thread(server, workspace), prompt)
                loaded = {name for name, source in sources.items() if any(source in text for text in texts)}
                expected = {selected} if selected is not None else set()
                if loaded != expected:
                    raise RuntimeError(
                        f"Неверная загрузка SKILL.md для {prompt!r}. "
                        f"Ожидалось {sorted(expected)}, получено {sorted(loaded)}."
                    )
                if prompt in decisions:
                    delivered.append(decisions[prompt])
                if selected is not None:
                    observed[selected] = len(sources[selected].encode("utf-8"))
                    for filename in optional_procedures.get(selected, ()):
                        reference = entries[selected].parent / "references" / filename
                        body = reference.read_text(encoding="utf-8").strip()
                        if any(body in text for text in texts):
                            raise RuntimeError(f"Необязательная справка {filename} загружена вместе с {selected}")
                if selected == "fstack:faust-mode":
                    instruction = next(text for text in texts if sources[selected] in text)
                    check_mr_route(instruction, entries[selected], entries["fstack:watch-pr"], entries["fstack:merge"])
                else:
                    try:
                        check_hook_context(texts, root, signals, active=False)
                    except RuntimeError as exc:
                        raise RuntimeError(f"Запрос {prompt!r}: {exc}") from exc

            quoted = "В документации написано `/faust-mode`. Что это значит?"
            texts = turn_texts(server, provider, start_thread(server, workspace), quoted)
            check_hook_context(texts, root, signals, active=False)
            if any(source in text for source in sources.values() for text in texts):
                raise RuntimeError("Цитата команды координатора загрузила навык")

            thread_id = start_thread(server, workspace)
            texts = turn_texts(server, provider, thread_id, "/faust-mode Разберись, почему выбрали этот формат.")
            check_hook_context(texts, root, signals, active=True)
            texts = turn_texts(server, provider, start_thread(server, workspace), "Новый вопрос по проекту.")
            check_hook_context(texts, root, signals, active=False)
            for prompt, active in [
                ("Теперь проверь обновлённую инструкцию.", True),
                ("/faust-mode-off", False),
                ("Продолжи обычный разговор.", False),
            ]:
                texts = turn_texts(server, provider, thread_id, prompt)
                check_hook_context(texts, root, signals, active=active)

            # Measure the full request, not the current-turn suffix from input_texts().
            # A prior copy in these requests is not a guarantee of retention after compaction.
            continued = start_thread(server, workspace, ephemeral=False)
            policy_history = []
            for index in range(5):
                prompt = "/faust-mode" if index == 0 else f"Продолжи задачу, шаг {index}."
                texts = turn_texts(server, provider, continued, prompt)
                check_hook_context(texts, root, signals, active=True)
                payload = provider.inputs[0]
                policy_history.append({
                    "turn": index + 1,
                    "full_request_hook_bytes": context_sizes(payload, sources, signals)["hook_bytes"],
                    "current_hook_bytes": sum(len(text.encode("utf-8")) for text in texts
                                              if text.startswith("В этом чате включён faust-mode")),
                })

            manual_thread = start_thread(server, workspace, ephemeral=False)
            texts = turn_texts(server, provider, manual_thread,
                               "Проверь ручной режим на высокой глубине.", effort="ultra")
            check_hook_context(texts, root, signals, active=False)

            runtime = package / "bin" / ("fstack.exe" if os.name == "nt" else "fstack")

            def mode_default(*args: str) -> str:
                result = subprocess.run(
                    [str(runtime), "mode-default", *args], cwd=workspace, env=env,
                    stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                    timeout=30, check=True,
                )
                return result.stdout.strip()

            if mode_default() != "manual" or mode_default("always") != "always" or mode_default() != "always":
                raise RuntimeError("Записанная настройка автовключения не читается из профиля")
            native_pairs = compare_installed(
                server, provider, codex, scratch / "plain" / "profile", config, workspace, root, sources, signals,
            ) if compare else []
            profile_thread = start_thread(server, workspace, ephemeral=False)
            for prompt, active, profile in [
                ("Проверь проект без ручной команды.", True, True),
                ("/faust-mode-off", False, False),
                ("Продолжи без координатора.", False, False),
                ("/faust-mode", True, False),
            ]:
                texts = turn_texts(server, provider, profile_thread, prompt, effort="medium")
                check_hook_context(texts, root, signals, active=active)
                if profile != any("по настройке профиля" in text for text in texts):
                    raise RuntimeError("Хук не указал настройку профиля как источник включения")
            neighbor = start_thread(server, workspace, ephemeral=False)
            texts = turn_texts(server, provider, neighbor, "Начни новый рабочий чат.", effort="medium")
            check_hook_context(texts, root, signals, active=True)
            texts = turn_texts(server, provider, start_thread(server, workspace),
                               "Проверь временный чат с автовключением.", effort="medium")
            check_hook_context(texts, root, signals, active=False)
            if mode_default("manual") != "manual" or mode_default() != "manual":
                raise RuntimeError("Возврат к ручному режиму не сохранён")
            texts = turn_texts(server, provider, neighbor, "Продолжи в ручном режиме.", effort="medium")
            check_hook_context(texts, root, signals, active=False)
            projects = check_project_isolation(server, provider, scratch)
            contexts = {}
            for label, prompt, active in (
                ("ordinary", CONTEXT_QUESTION, False),
                ("coordinator", f"/faust-mode {CONTEXT_QUESTION}", True),
            ):
                texts = turn_texts(server, provider, start_thread(server, workspace), prompt)
                check_hook_context(texts, root, signals, active=active)
                contexts[label] = context_sizes(provider.inputs[0], sources, signals)
                if bool(contexts[label]["hook_bytes"]) != active or contexts[label]["skill_body_bytes"]:
                    raise RuntimeError(f"Замер {label} не подтвердил контекст хука без тел навыков")
            without_hooks, contexts["explicit_without_hooks"] = check_without_hooks(
                codex, home, workspace, provider, sources, signals,
            )
        except (RuntimeError, TimeoutError):
            phases = home / "windows-hook.log"
            if os.name == "nt" and not measure_cold:
                if phases.is_file():
                    print("\n".join(phases.read_text(encoding="utf-8").splitlines()[-20:]), file=sys.stderr)
                else:
                    print("Windows: код PowerShell не записал ни одной фазы запуска", file=sys.stderr)
            outcomes = [line for line in hook_log.read_text(encoding="utf-8", errors="replace").splitlines()
                        if "hook.command_outcome" in line]
            for outcome in outcomes[-12:]:
                print(outcome, file=sys.stderr)
            raise
        finally:
            server.close()
            provider.shutdown()
            thread.join()
    print(f"{run('--version').strip()}: проверены прямые вызовы всех {len(sources)} навыков, "
          "цитаты, вызов без хуков, правила двух проектов, ручное переключение и профиль.")
    return {"kind": "client-fixture", "model_run": False, "client": run("--version").strip(),
            "runtime_id": runtime_id, "project_isolation": projects, "without_hooks": without_hooks,
            "verified_skills": len(sources), "delivered_skills": sorted(sources),
            "delivery_cases": delivered,
            "explicit_skill_body_utf8_bytes": observed,
            "manual_and_neighbor": True, "initial_context_utf8_bytes": contexts,
            "continued_context_utf8_bytes": policy_history, "native_pairs": native_pairs}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--cold-samples", type=int, metavar="N", help="измерить N запусков с реальной загрузкой")
    parser.add_argument("--trace-output", type=Path, help="записать результат проверки клиента без модели")
    args = parser.parse_args()
    if args.cold_samples is not None and args.cold_samples < 20:
        parser.error("для p95 нужно не менее 20 запусков")
    if args.cold_samples is not None and args.trace_output is not None:
        parser.error("--trace-output доступен для проверки без замеров")
    samples = []
    for _ in range(args.cold_samples or 1):
        with tempfile.TemporaryDirectory(prefix="fstack-skill-check-") as directory:
            sample = check(args.package.resolve(), args.codex, Path(directory).resolve(strict=True),
                           measure_cold=args.cold_samples is not None, compare=args.trace_output is not None)
            if args.cold_samples is not None:
                samples.append(sample)
            elif args.trace_output is not None:
                args.trace_output.write_text(json.dumps(sample, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8")
    if samples:
        readiness = sorted(sample["ready_seconds"] for sample in samples)
        p95 = readiness[math.ceil(len(readiness) * .95) - 1]
        longest = max(sample["open_seconds"] for sample in samples)
        print(json.dumps({"samples": samples, "ready_p95_seconds": p95, "open_max_seconds": longest}))
        sys.exit(0 if p95 <= 10 and longest <= 15 else 1)
