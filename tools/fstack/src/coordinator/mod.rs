mod codex_task;
mod io;
mod message;
mod protocol;
#[cfg(test)]
mod tests;

use crate::{package::PR_DESCRIPTION_GUIDE, Result};
use message::{Activation, Context};
use protocol::read_json;
use serde_json::{json, Value};
use std::{
    ffi::OsString,
    path::{Path, PathBuf},
};

struct State {
    profile: PathBuf,
    directory: PathBuf,
}

impl State {
    fn new(profile: PathBuf) -> Result<Self> {
        let profile = io::absolute(&profile)?;
        Ok(Self {
            directory: profile.join("fstack/coordinator"),
            profile,
        })
    }

    fn marker(&self, session: &str) -> PathBuf {
        self.directory.join("sessions").join(io::digest(&[session]))
    }
}

fn profile_auto_enabled(state: &State) -> Result<bool> {
    match io::read_limit(&state.directory.join("mode-default"), 16)?.as_deref() {
        None | Some("manual\n") => Ok(false),
        Some("always\n") => Ok(true),
        Some(_) => Err("Некорректное значение mode-default. Укажи always или manual.".into()),
    }
}

pub fn run_mode_default(arguments: &[OsString]) -> Result<()> {
    let choice = match arguments {
        [] => None,
        [value] if value == "always" => Some("always"),
        [value] if value == "manual" => Some("manual"),
        _ => return Err("Использование: fstack mode-default [always|manual]".into()),
    };
    let state = State::new(io::configured_directory("CODEX_HOME", ".codex")?)?;
    io::profile_state(&state.directory, choice.is_some())?;
    if let Some(choice) = choice {
        let key = io::digest(&[&io::normalized(&state.directory)]);
        let _lock = io::lock_key(&format!("default-{key}"), None)?;
        let value = format!("{choice}\n");
        io::write(&state.directory.join("mode-default"), &value, true, None)?;
        println!("{choice}");
    } else {
        let choice = if profile_auto_enabled(&state)? {
            "always"
        } else {
            "manual"
        };
        println!("{choice}");
    }
    Ok(())
}

fn hook_id(id: &str) -> bool {
    (1..=128).contains(&id.len())
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Event {
    Session,
    Worker,
    Prompt,
}

impl Event {
    fn parse(name: &str) -> Option<Self> {
        match name {
            "SessionStart" => Some(Self::Session),
            "SubagentStart" => Some(Self::Worker),
            "UserPromptSubmit" => Some(Self::Prompt),
            _ => None,
        }
    }

    fn name(self) -> &'static str {
        match self {
            Self::Session => "SessionStart",
            Self::Worker => "SubagentStart",
            Self::Prompt => "UserPromptSubmit",
        }
    }

    fn command(self, payload: &Value) -> Option<bool> {
        if self == Self::Prompt {
            payload["prompt"].as_str().and_then(mode_command)
        } else {
            None
        }
    }

    fn output(self, context: Context, package: &Path) -> Value {
        json!({"hookSpecificOutput":{"hookEventName":self.name(),"additionalContext":context.render(package)}})
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ManualChoice {
    Enabled,
    Disabled,
}

fn read_choice(text: Option<&str>) -> Result<Option<ManualChoice>> {
    match text {
        None => Ok(None),
        Some("enabled\n") => Ok(Some(ManualChoice::Enabled)),
        Some("disabled\n") => Ok(Some(ManualChoice::Disabled)),
        Some(_) => Err("Invalid coordinator choice".into()),
    }
}

fn previous_chat_mode(
    state: &State,
    cwd: &Path,
    session: &str,
    command: Option<bool>,
) -> Result<Option<ManualChoice>> {
    io::state(&state.directory, cwd, false)?;
    let marker = state.marker(session);
    let Some(enabled) = command else {
        return read_choice(io::read(&marker)?.as_deref());
    };
    io::state(&state.directory, cwd, true)?;
    io::directory(marker.parent().unwrap(), true, true)?;
    let key = io::digest(&[&io::normalized(&state.directory), session]);
    let _lock = io::lock_key(&format!("mode-{}", &key[..2]), Some(cwd))?;
    let previous = io::read(&marker)?;
    let choice = read_choice(previous.as_deref())?;
    let next = if enabled { "enabled\n" } else { "disabled\n" };
    if previous.as_deref() != Some(next) {
        io::write(&marker, next, true, previous.as_deref())?;
    }
    Ok(choice)
}

fn fallback(package: &Path, event: Event, payload: &Value) -> Value {
    let context = match (event, event.command(payload)) {
        (Event::Prompt, Some(false)) => Context::UnsavedOff,
        (Event::Prompt, Some(true)) => {
            Context::Active(Activation::SingleTurn, explicit_plan(payload))
        }
        (Event::Prompt, None) => Context::Inactive,
        (Event::Session, _) => Context::Session,
        (Event::Worker, _) => Context::Worker,
    };
    event.output(context, package)
}

fn explicit_plan(payload: &Value) -> bool {
    let collaboration = if payload["collaboration_mode"].is_object() {
        &payload["collaboration_mode"]["mode"]
    } else {
        &payload["collaboration_mode"]
    };
    [&payload["permission_mode"], collaboration, &payload["mode"]]
        .iter()
        .any(|v| **v == "plan")
}

fn hook(state: &State, package: &Path, event: Event, payload: &Value, cwd: &Path) -> Result<Value> {
    let child = payload.get("agent_id").is_some() || payload.get("agent_type").is_some();
    if payload["hook_event_name"] != event.name()
        || child != (event == Event::Worker)
        || (child
            && (!payload["agent_id"].as_str().is_some_and(hook_id)
                || !payload["agent_type"].is_string()))
    {
        return Ok(json!({}));
    }
    let Some(cwd) = payload["cwd"]
        .as_str()
        .map(Path::new)
        .filter(|path| io::same_directory(path, cwd))
    else {
        return Ok(json!({}));
    };
    let Some(session) = payload["session_id"].as_str().filter(|s| hook_id(s)) else {
        return Ok(json!({}));
    };
    if io::within(&state.directory, cwd) {
        return Ok(fallback(package, event, payload));
    }
    if event == Event::Worker {
        return Ok(event.output(Context::Worker, package));
    }
    let turn = if event == Event::Prompt {
        let Some(turn) = payload["turn_id"].as_str().filter(|s| hook_id(s)) else {
            return Ok(json!({}));
        };
        Some(turn)
    } else {
        None
    };
    let command = event.command(payload);
    let previous = previous_chat_mode(state, cwd, session, command)?;
    let choice = Choice::resolve(event, command, previous);
    if choice == Choice::Off {
        return Ok(event.output(Context::Inactive, package));
    }
    let profile_auto = choice == Choice::Automatic && profile_auto_enabled(state)?;
    let journal = codex_task::current(&state.profile, payload, cwd, session, turn);
    let recorded = journal.as_ref().ok().and_then(Option::as_ref);
    let plan =
        explicit_plan(payload) || recorded.is_some_and(|turn| turn.mode == codex_task::Mode::Plan);
    let mut output = event.output(choice.context(recorded, profile_auto, plan), package);
    if profile_auto {
        if let Err(problem) = journal {
            output["systemMessage"] = json!(format!(
                "fstack не смог проверить автовключение: {problem}. Режим можно включить командой /faust-mode."
            ));
        }
    }
    Ok(output)
}

#[derive(PartialEq, Eq)]
enum Choice {
    Off,
    Resume,
    Active(Activation),
    Automatic,
}

impl Choice {
    fn resolve(event: Event, command: Option<bool>, previous: Option<ManualChoice>) -> Self {
        match (event, command, previous) {
            (Event::Session, _, Some(ManualChoice::Enabled)) => Self::Active(Activation::Restore),
            (Event::Session, _, _) => Self::Resume,
            (_, Some(true), _) => Self::Active(Activation::Enter),
            (_, Some(false), _) | (_, None, Some(ManualChoice::Disabled)) => Self::Off,
            (_, None, Some(ManualChoice::Enabled)) => Self::Active(Activation::Continue),
            (_, None, None) => Self::Automatic,
        }
    }

    fn context(
        self,
        recorded: Option<&codex_task::Turn>,
        profile_auto: bool,
        plan: bool,
    ) -> Context {
        match self {
            Self::Off => Context::Inactive,
            Self::Active(activation) => Context::Active(activation, plan),
            Self::Automatic if profile_auto && recorded.is_some_and(|turn| turn.root) => {
                Context::Active(Activation::Profile, plan)
            }
            _ if recorded.is_some_and(|turn| turn.delegated) => Context::Worker,
            Self::Resume => Context::Session,
            Self::Automatic => Context::Inactive,
        }
    }
}

pub fn run(arguments: &[OsString], package: &Path) -> Result<()> {
    let [event] = arguments else {
        return Err("Использование: fstack hook EVENT".into());
    };
    let Some(event) = event.to_str().and_then(Event::parse) else {
        return Err("Неизвестное событие координатора".into());
    };
    let payload = protocol::read_hook_json(std::io::stdin().lock(), 2_097_152);
    let mut output = match payload {
        Ok(payload) => {
            let result = (|| {
                let state = State::new(io::configured_directory("CODEX_HOME", ".codex")?)?;
                let cwd = std::env::current_dir().map_err(io::err)?;
                hook(&state, package, event, &payload, &cwd)
            })();
            result.unwrap_or_else(|_| {
                let mut output = fallback(package, event, &payload);
                if event == Event::Prompt {
                    output["systemMessage"] = json!(
                        "fstack не смог прочитать или сохранить режим чата. Проверьте состояние каталога fstack/coordinator в профиле Codex."
                    );
                }
                output
            })
        }
        Err(_) if event == Event::Prompt => json!({
            "systemMessage": "fstack не обработал запрос: данные хука некорректны или превышают лимит 2 МиБ. Режим чата не изменён. Для переключения отправьте команду отдельным сообщением."
        }),
        Err(_) => json!({}),
    };
    if matches!(event, Event::Prompt | Event::Worker) {
        if let Some(extra) = output.get_mut("hookSpecificOutput") {
            if let Some(context) = extra["additionalContext"].as_str() {
                extra["additionalContext"] = json!(format!(
                    "{context} При создании или обновлении описания PR/MR соблюдай шаблон и правила из {}.",
                    package.join(PR_DESCRIPTION_GUIDE).display()
                ));
            }
        }
    }
    println!("{output}");
    Ok(())
}

fn mode_command(prompt: &str) -> Option<bool> {
    let line = prompt.lines().find(|line| !line.trim().is_empty())?;
    let prompt = line.trim_start_matches(' ');
    if line.len() - prompt.len() >= 4 || prompt.starts_with('\t') {
        return None;
    }
    match prompt.split_whitespace().next() {
        Some("/faust-mode" | "$fstack:faust-mode" | "$faust-mode") => Some(true),
        Some("/faust-mode-off") => Some(false),
        _ => {
            let target = prompt.strip_prefix("[$fstack:faust-mode](")?;
            let mut depth = 1;
            for (index, ch) in target.char_indices() {
                match ch {
                    '(' => depth += 1,
                    ')' => depth -= 1,
                    _ => continue,
                }
                if depth == 0 {
                    let rest = &target[index + 1..];
                    return (index > 0 && rest.chars().next().is_none_or(char::is_whitespace))
                        .then_some(true);
                }
            }
            None
        }
    }
}
