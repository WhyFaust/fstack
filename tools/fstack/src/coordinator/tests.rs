use super::*;
use message::{INACTIVE, WORKER};
use std::fs;

fn package() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
}

struct Fixture {
    _temporary: tempfile::TempDir,
    base: PathBuf,
    repo: PathBuf,
    state: State,
}

impl Fixture {
    fn new() -> Self {
        let temporary = tempfile::tempdir().unwrap();
        let base = temporary.path().canonicalize().unwrap();
        let repo = base.join("repo");
        fs::create_dir(&repo).unwrap();
        let state = State::new(base.join("profile")).unwrap();
        Self {
            _temporary: temporary,
            base,
            repo,
            state,
        }
    }

    fn hook(&self, event: &str, fields: Value) -> Value {
        let mut payload = json!({"hook_event_name":event,"session_id":"session","turn_id":"turn","cwd":self.repo});
        payload
            .as_object_mut()
            .unwrap()
            .extend(fields.as_object().unwrap().clone());
        hook(
            &self.state,
            package(),
            Event::parse(event).unwrap(),
            &payload,
            &self.repo,
        )
        .unwrap()
    }

    fn context(&self, event: &str, fields: Value) -> String {
        self.hook(event, fields)["hookSpecificOutput"]["additionalContext"]
            .as_str()
            .unwrap_or_default()
            .to_owned()
    }

    fn submit(&self, prompt: &str) -> String {
        self.context("UserPromptSubmit", json!({"prompt":prompt}))
    }
}

#[test]
fn hook_ids_accept_only_one_to_128_ascii_name_bytes() {
    for id in ["a", "Z-0_x", &"9".repeat(128)] {
        assert!(hook_id(id));
    }
    for id in ["", "a.b", "я", "id\n", &"a".repeat(129)] {
        assert!(!hook_id(id));
    }
}

#[test]
fn ordinary_prompts_and_quoted_commands_do_not_activate_the_coordinator() {
    let f = Fixture::new();
    for prompt in [
        "Исправь ошибку",
        "Объясни /faust-mode",
        "`/faust-mode`",
        "> /faust-mode task",
        "[$fstack:faust-mode](/projects/tools(qa)/SKILL.md",
        "[$fstack:faust-mode](/projects/tools(qa)/SKILL.md)example",
        "Проверь инструкции с примерами $fstack:faust-mode и $fstack:debug",
        "$fstack:debug task",
    ] {
        let context = f.submit(prompt);
        assert!(context.is_empty());
    }
    assert!(!f.state.directory.exists());
}

#[test]
fn aliases_are_explicit_and_chat_state_is_isolated() {
    let f = Fixture::new();
    for prompt in [
        "/faust-mode task",
        " $fstack:faust-mode task",
        "$faust-mode\ntask",
        "[$fstack:faust-mode](C:/Codex Home/skills/faust-mode/SKILL.md) task",
        "[$fstack:faust-mode](/projects/tools(qa)/skills/faust-mode/SKILL.md) task",
        "Продолжи",
    ] {
        assert!(f.submit(prompt).contains("включён faust-mode"));
    }
    assert!(f
        .context(
            "UserPromptSubmit",
            json!({"session_id":"another","prompt":"Продолжи"})
        )
        .is_empty());
    assert!(f.submit("/faust-mode-off").contains("выключен"));
    assert!(f.submit("Продолжи").contains("выключен"));
}

#[test]
fn markdown_command_examples_preserve_the_current_mode() {
    let f = Fixture::new();
    for (session, active) in [("plain", false), ("coordinator", true)] {
        let submit = |prompt: &str| {
            f.context(
                "UserPromptSubmit",
                json!({"session_id":session,"prompt":prompt}),
            )
        };
        if active {
            assert!(submit("\n   /faust-mode задача").contains("включён faust-mode"));
        }
        for command in ["/faust-mode", "/faust-mode-off"] {
            for indent in ["    ", "\t", "  \t"] {
                let context = submit(&format!("\n{indent}{command}\n\nОбъясни пример."));
                assert_eq!(context.contains("включён faust-mode"), active);
                assert!(!context.contains("model-check —"));
            }
        }
        assert_eq!(submit("Продолжи").contains("включён faust-mode"), active);
    }
}

#[test]
fn activation_and_restore_deliver_one_short_policy_without_the_catalog() {
    let f = Fixture::new();
    let assert_paths = |context: &str| {
        let path = package().join("skills/faust-mode/SKILL.md");
        let source = fs::read_to_string(&path).unwrap().replace("\r\n", "\n");
        let (_, body) = source.split_once("\n---\n").unwrap();
        assert_eq!(context.matches(body.trim()).count(), 1);
        assert!(context.contains(&format!(
            "База ссылок: {}.",
            path.parent().unwrap().display()
        )));
        assert!(!context.contains(&path.display().to_string()));
        assert!(!context.contains(&package().join("docs/skills.md").display().to_string()));
        assert!(!context.contains("pr-description.md"));
        assert!(!context.contains("model-check —"));
    };
    let initial = f.context("SessionStart", json!({}));
    assert!(initial.is_empty());
    assert_paths(&f.submit("/faust-mode"));
    assert_paths(&f.submit("Продолжи"));
    for source in ["resume", "compact"] {
        assert_paths(&f.context("SessionStart", json!({"source":source})));
    }
    assert_eq!(
        f.context("SessionStart", json!({"session_id":"other"})),
        initial
    );
    let worker = f.context(
        "SubagentStart",
        json!({"agent_id":"worker","session_id":"worker","agent_type":"worker"}),
    );
    assert!(worker.contains("активный координатор передал"));
    assert!(!worker.contains("SKILL.md"));
    f.submit("/faust-mode-off");
    assert_eq!(
        f.context("SessionStart", json!({"source":"resume"})),
        initial
    );
}

#[test]
fn native_child_uses_parent_session_without_changing_its_coordinator_choice() {
    let f = Fixture::new();
    f.submit("/faust-mode");
    let marker = f.state.marker("session");
    let before = fs::read(&marker).unwrap();
    let child = json!({"session_id":"session","agent_id":"child","agent_type":"default"});
    assert_eq!(f.context("SubagentStart", child.clone()), WORKER);
    let mut prompt = child;
    prompt["prompt"] = json!("/faust-mode-off");
    assert_eq!(f.hook("UserPromptSubmit", prompt), json!({}));
    assert_eq!(fs::read(&marker).unwrap(), before);
    assert!(!f.state.marker("child").exists());
    for id in [json!("../child"), json!(null), json!(false)] {
        assert_eq!(
            f.hook(
                "SubagentStart",
                json!({"agent_id":id,"agent_type":"default"})
            ),
            json!({})
        );
    }
}

#[test]
fn profile_default_requires_a_verified_root_turn() {
    let f = Fixture::new();
    let sessions = f.state.profile.join("sessions/2026/11/20");
    fs::create_dir_all(&sessions).unwrap();
    let transcript = sessions.join("rollout-2026-11-20T12-00-00-session.jsonl");
    let start = json!({"type":"event_msg","payload":{"type":"task_started","turn_id":"turn","collaboration_mode_kind":"default"}});
    let snapshot = |source: Value, cwd: &Path, mode: Value| {
        let meta = json!({"type":"session_meta","payload":{"id":"session","source":source}});
        let mut rows = format!("{meta}\n{start}\n");
        if !mode.is_null() {
            let context = json!({"type":"turn_context","payload":{"turn_id":"turn","cwd":cwd,"collaboration_mode":mode}});
            rows.push_str(&format!("{context}\n"));
        }
        fs::write(&transcript, rows).unwrap();
    };
    let submit = |prompt: &str| {
        f.context(
            "UserPromptSubmit",
            json!({"prompt":prompt,"transcript_path":transcript}),
        )
    };

    let default_mode = json!({"mode":"default"});
    let missing_journal = || {
        f.hook(
            "UserPromptSubmit",
            json!({
                "prompt":"Продолжи", "transcript_path":sessions.join("missing.jsonl"),
            }),
        )
    };
    snapshot(json!("cli"), &f.repo, default_mode.clone());
    assert!(submit("Выполни задачу").is_empty());
    assert!(missing_journal()["systemMessage"].is_null());
    assert!(!f.state.directory.exists());
    io::profile_state(&f.state.directory, true).unwrap();
    let preference = f.state.directory.join("mode-default");
    fs::write(&preference, "always\n").unwrap();
    assert!(submit("Выполни задачу").contains("по настройке профиля"));
    assert!(submit("Продолжи").contains("# Faust Mode"));
    let missing = missing_journal();
    assert!(missing["systemMessage"]
        .as_str()
        .unwrap()
        .contains("журнал"));
    assert!(!missing.to_string().contains(sessions.to_str().unwrap()));
    assert!(!f.state.marker("session").exists());
    assert_eq!(f.submit("Временный чат без журнала"), INACTIVE);
    assert_eq!(
        f.context(
            "UserPromptSubmit",
            json!({
                "prompt":"Продолжи", "transcript_path":transcript, "turn_id":"other",
            })
        ),
        INACTIVE
    );
    snapshot(json!("cli"), &f.repo, Value::Null);
    assert_eq!(submit("Продолжи"), INACTIVE);
    snapshot(json!("cli"), &f.repo, json!({"kind":"default"}));
    assert_eq!(submit("Продолжи"), INACTIVE);
    snapshot(json!("cli"), &f.base, default_mode.clone());
    assert_eq!(submit("Продолжи"), INACTIVE);
    snapshot(
        json!({"subagent":{"thread_spawn":{}}}),
        &f.repo,
        default_mode.clone(),
    );
    assert_eq!(submit("Выполни поручение"), INACTIVE);
    snapshot(json!("cli"), &f.repo, default_mode);
    assert_eq!(submit("/faust-mode-off"), INACTIVE);
    assert_eq!(submit("Продолжи"), INACTIVE);
    assert!(submit("/faust-mode").contains("до команды"));
    assert!(submit("Продолжи").contains("до команды"));
}

#[test]
fn compact_turn_context_uses_the_mode_of_the_same_started_turn() {
    let f = Fixture::new();
    let sessions = f.state.profile.join("sessions/2026/11/20");
    fs::create_dir_all(&sessions).unwrap();
    let transcript = sessions.join("rollout-2026-11-20T12-00-00-session.jsonl");
    io::profile_state(&f.state.directory, true).unwrap();
    fs::write(f.state.directory.join("mode-default"), "always\n").unwrap();
    let meta = json!({"type":"session_meta","payload":{"id":"session","source":"vscode"}});
    let context = json!({"type":"turn_context","payload":{"turn_id":"turn","cwd":f.repo}});
    for plan in [false, true] {
        let kind = if plan { "plan" } else { "default" };
        let start = json!({"type":"event_msg","payload":{"type":"task_started","turn_id":"turn","collaboration_mode_kind":kind}});
        fs::write(&transcript, format!("{meta}\n{start}\n{context}\n")).unwrap();
        let result = f.context(
            "UserPromptSubmit",
            json!({"prompt":"Проверь", "transcript_path":transcript}),
        );
        assert!(result.contains("по настройке профиля"));
        assert_eq!(result.contains("нативном Plan Mode"), plan);
    }
}

#[test]
fn current_turn_can_begin_before_the_recent_window() {
    let f = Fixture::new();
    let sessions = f.state.profile.join("sessions/2026/11/20");
    fs::create_dir_all(&sessions).unwrap();
    let transcript = sessions.join("rollout-2026-11-20T12-00-00-session.jsonl");
    io::profile_state(&f.state.directory, true).unwrap();
    fs::write(f.state.directory.join("mode-default"), "always\n").unwrap();
    let meta = json!({"type":"session_meta","payload":{"id":"session","source":"cli"}});
    let start = json!({"type":"event_msg","payload":{"type":"task_started","turn_id":"turn","collaboration_mode_kind":"default"}});
    let context = json!({"type":"turn_context","payload":{"turn_id":"turn","cwd":f.repo}});
    let other = json!({"type":"response_item","payload":{"text":"x".repeat(128 * 1024)}});
    for (tail, active) in [
        (format!("{other}\n{start}\n{context}\n"), true),
        (format!("{start}\n{other}\n{context}\n"), true),
        (format!("{start}\n{other}\n{context}"), false),
    ] {
        fs::write(&transcript, format!("{meta}\n{tail}")).unwrap();
        let result = f.context(
            "UserPromptSubmit",
            json!({"prompt":"Проверь", "transcript_path":transcript}),
        );
        assert_eq!(result.contains("по настройке профиля"), active);
    }
}

#[test]
fn t3_agent_delivery_stays_a_worker_with_profile_automation() {
    let f = Fixture::new();
    let sessions = f.state.profile.join("sessions/2026/11/20");
    fs::create_dir_all(&sessions).unwrap();
    let transcript = sessions.join("rollout-2026-11-20T12-00-00-session.jsonl");
    io::profile_state(&f.state.directory, true).unwrap();
    fs::write(f.state.directory.join("mode-default"), "always\n").unwrap();

    let submit = |originator: &str, id: &str, prompt: &str| {
        let meta = json!({"type":"session_meta","payload":{"id":"session","source":"vscode","originator":originator,"thread_source":"user"}});
        let start = json!({"type":"event_msg","payload":{"type":"task_started","turn_id":id,"collaboration_mode_kind":"default","root_turn_id":id,"turn_attribution":{"turn_id":id,"turn_trigger":null,"parent_turn_id":null,"root_turn_id":id}}});
        let context = json!({"type":"turn_context","payload":{"turn_id":id,"cwd":f.repo}});
        fs::write(&transcript, format!("{meta}\n{start}\n{context}\n")).unwrap();
        f.context(
            "UserPromptSubmit",
            json!({"prompt":prompt,"transcript_path":transcript,"turn_id":id}),
        )
    };
    let delivered = "[T3 Code: the agent in T3 thread \"mcp:launch:source\" sent this message, not the user.]\n\nПроверь пакет.";
    assert_eq!(submit("T3 Code", "first", delivered), WORKER);
    assert_eq!(submit("T3 Code", "second", delivered), WORKER);
    assert!(!f.state.marker("session").exists());
    assert!(submit("T3 Code", "third", "Продолжи проверку.").contains("по настройке профиля"));
    assert!(submit("Codex Desktop", "fourth", delivered).contains("по настройке профиля"));
    assert!(submit("T3 Code", "fifth", "Объясни пример:\n\n[T3 Code: the agent in T3 thread \"source\" sent this message, not the user.]").contains("по настройке профиля"));
    assert_eq!(submit("T3 Code", "sixth", "/faust-mode-off"), INACTIVE);
    assert_eq!(submit("T3 Code", "seventh", delivered), INACTIVE);
    assert!(submit("T3 Code", "eighth", "/faust-mode").contains("до команды"));
    assert!(submit("T3 Code", "ninth", delivered).contains("до команды"));
}

#[test]
fn failed_state_update_preserves_the_last_completed_choice() {
    let f = Fixture::new();
    assert!(f.submit("/faust-mode").contains("включён faust-mode"));
    let marker = f.state.marker("session");
    let previous = fs::read(&marker).unwrap();
    let key = io::digest(&[&io::normalized(&f.state.directory), "session"]);
    let lock = io::lock_key(&format!("mode-{}", &key[..2]), Some(&f.repo)).unwrap();
    let input = json!({"hook_event_name":"UserPromptSubmit","session_id":"session","turn_id":"turn","cwd":f.repo,"prompt":"/faust-mode-off"});
    assert!(hook(&f.state, package(), Event::Prompt, &input, &f.repo).is_err());
    assert_eq!(fs::read(&marker).unwrap(), previous);
    assert!(f.submit("Продолжи").contains("включён faust-mode"));
    drop(lock);
    assert!(f.submit("/faust-mode-off").contains("выключен"));
    assert_eq!(fs::read_to_string(&marker).unwrap(), "disabled\n");
    assert!(f.submit("Продолжи").contains("выключен"));
}

#[test]
fn plan_and_workspace_containing_profile_keep_coordination_without_other_state() {
    let f = Fixture::new();
    let context = f.context(
        "UserPromptSubmit",
        json!({"prompt":"/faust-mode plan","permission_mode":"plan"}),
    );
    assert!(context.contains("нативном Plan Mode"));
    let inside = State::new(f.repo.join("profile")).unwrap();
    let input = json!({"hook_event_name":"UserPromptSubmit","session_id":"inside","turn_id":"turn","cwd":f.repo,"prompt":"/faust-mode task"});
    let output = hook(&inside, package(), Event::Prompt, &input, &f.repo).unwrap();
    assert!(output["hookSpecificOutput"]["additionalContext"]
        .as_str()
        .unwrap()
        .contains("на этот запрос"));
    assert!(!inside.directory.exists());
}

#[test]
fn malformed_or_mismatched_hook_inputs_do_not_modify_state() {
    let f = Fixture::new();
    for (input, limit) in [
        (
            br#"{"session_id":"first","session_id":"second"}"#.as_slice(),
            100,
        ),
        (b"[]".as_slice(), 100),
        (b"{} {}".as_slice(), 100),
        (b"{}".as_slice(), 1),
    ] {
        assert!(read_json(input, limit).is_err());
        assert!(protocol::read_hook_json(input, limit).is_err());
    }
    assert_eq!(
        protocol::read_hook_json(b"\xef\xbb\xbf{}\r\n".as_slice(), 7).unwrap(),
        json!({})
    );
    for fields in [
        json!({"cwd":f.base}),
        json!({"session_id":"../other"}),
        json!({"turn_id":null}),
        json!({"hook_event_name":"Stop"}),
        json!({"agent_id":"worker","agent_type":"worker"}),
    ] {
        let mut fields = fields;
        fields["prompt"] = json!("/faust-mode");
        assert_eq!(f.hook("UserPromptSubmit", fields), json!({}));
    }
    assert!(!f.state.directory.exists());
}

#[test]
fn parallel_test_fixtures_do_not_share_lock_shards() {
    let _held = io::lock_key("mode-fixture-isolation", None).unwrap();
    assert!(
        std::thread::spawn(|| io::lock_key("mode-fixture-isolation", None).is_ok())
            .join()
            .unwrap()
    );
}
