use super::{io, read_json};
use serde_json::Value;
use std::{
    fs::File,
    io::{BufRead, BufReader, Read, Seek, SeekFrom},
    path::{Component, Path},
};

const HEADER_LIMIT: u64 = 256 * 1024;
const RECENT_LIMIT: u64 = 64 * 1024;
const TAIL_LIMIT: u64 = 8 * 1024 * 1024;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Mode {
    Default,
    Plan,
}

impl Mode {
    fn read(value: &Value) -> Option<Self> {
        match value.as_str()? {
            "default" => Some(Self::Default),
            "plan" => Some(Self::Plan),
            _ => None,
        }
    }
}

pub(super) struct Turn {
    pub mode: Mode,
    pub delegated: bool,
    pub root: bool,
}

struct Transcript {
    header: Value,
    file: BufReader<File>,
    head: u64,
    size: u64,
}

impl Transcript {
    fn tail(&mut self, limit: u64) -> Option<String> {
        let start = self.size.saturating_sub(limit).max(self.head);
        self.file.seek(SeekFrom::Start(start)).ok()?;
        let mut tail = vec![0; self.size.checked_sub(start)? as usize];
        self.file.read_exact(&mut tail).ok()?;
        let first = if start == self.head {
            0
        } else {
            tail.iter().position(|&c| c == b'\n')? + 1
        };
        let end = tail.iter().rposition(|&c| c == b'\n')?;
        if first > end {
            return None;
        }
        tail.truncate(end);
        tail.drain(..first);
        String::from_utf8(tail).ok()
    }

    fn current_turn(&mut self, cwd: &Path, expected: Option<&str>) -> Option<Turn> {
        let recent = self.tail(RECENT_LIMIT);
        let turn = recent
            .as_deref()
            .and_then(|tail| latest_turn(tail, &self.header, cwd, expected));
        if turn.is_some() || self.size.saturating_sub(self.head) <= RECENT_LIMIT {
            return turn;
        }
        latest_turn(&self.tail(TAIL_LIMIT)?, &self.header, cwd, expected)
    }
}

fn turn_id(id: &Value) -> bool {
    id.as_str()
        .is_some_and(|id| id_shape(id, b"hhhhhhhh-hhhh-hhhh-hhhh-hhhhhhhhhhhh"))
}

fn id_shape(value: &str, shape: &[u8]) -> bool {
    value.len() == shape.len()
        && value
            .bytes()
            .zip(shape)
            .all(|(byte, expected)| match expected {
                b'd' => byte.is_ascii_digit(),
                b'h' => byte.is_ascii_digit() || matches!(byte, b'a'..=b'f'),
                _ => byte == *expected,
            })
}

fn session_file(state: &Path, transcript: &Path, session: &str) -> Option<()> {
    let sessions = state.join("sessions");
    if !transcript.is_absolute()
        || transcript
            .components()
            .any(|c| matches!(c, Component::ParentDir | Component::CurDir))
        || !io::same_directory(transcript.ancestors().nth(4)?, &sessions)
    {
        return None;
    }
    let file = transcript.file_name()?.to_str()?;
    let time = file
        .strip_prefix("rollout-")?
        .strip_suffix(".jsonl")?
        .strip_suffix(session)?;
    if !id_shape(time, b"dddd-dd-ddTdd-dd-dd-") {
        return None;
    }
    let days = [(&time[0..4], 3), (&time[5..7], 2), (&time[8..10], 1)];
    days.into_iter()
        .all(|(date, up)| {
            transcript
                .ancestors()
                .nth(up)
                .and_then(Path::file_name)
                .is_some_and(|part| part == date)
        })
        .then_some(())
}

fn transcript(state: &Path, path: &Value, session: &str) -> Option<Transcript> {
    let path = Path::new(path.as_str()?);
    session_file(state, path, session)?;
    if !io::file(path).ok()? {
        return None;
    }
    #[cfg(windows)]
    if io::windows_info(path, false).ok()?.2 != 1 {
        return None;
    }
    let file = io::options().read(true).open(path).ok()?;
    let metadata = file.metadata().ok()?;
    if !metadata.is_file() {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if metadata.nlink() != 1 || metadata.uid() != unsafe { libc::getuid() } {
            return None;
        }
    }
    let mut file = BufReader::new(file);
    let mut first = Vec::new();
    (&mut file)
        .take(HEADER_LIMIT)
        .read_until(b'\n', &mut first)
        .ok()?;
    if first.last() != Some(&b'\n') {
        return None;
    }
    let mut meta = read_json(first.as_slice(), first.len()).ok()?;
    if meta["type"] != "session_meta" || meta["payload"]["id"] != session {
        return None;
    }

    Some(Transcript {
        header: meta["payload"].take(),
        file,
        head: first.len() as u64,
        size: metadata.len(),
    })
}

fn app_task(data: &Value, turn: &Value) -> bool {
    let attribution = &data["turn_attribution"];
    attribution["turn_id"] == *turn
        && matches!(
            attribution["turn_trigger"].as_str(),
            Some("app_tool_create_thread" | "app_tool_send_message")
        )
        && turn_id(&attribution["parent_turn_id"])
        && turn_id(&attribution["root_turn_id"])
        && attribution["parent_turn_id"] != *turn
        && data["root_turn_id"] == attribution["root_turn_id"]
}

struct ActiveTurn {
    id: String,
    mode: Mode,
    context_seen: bool,
    delegated: bool,
}

fn latest_turn(tail: &str, header: &Value, cwd: &Path, expected: Option<&str>) -> Option<Turn> {
    let mut turn: Option<ActiveTurn> = None;
    let mut communication = false;
    for line in tail.lines().filter(|line| {
        [
            "\"task_started\"",
            "\"turn_started\"",
            "\"task_complete\"",
            "\"turn_complete\"",
            "\"turn_aborted\"",
            "\"turn_context\"",
            "\"inter_agent_communication_metadata\"",
            "\"agent_message\"",
        ]
        .iter()
        .any(|kind| line.contains(kind))
    }) {
        let row = read_json(line.as_bytes(), line.len()).ok()?;
        let data = &row["payload"];
        let kind = row["type"].as_str();
        let event = data["type"].as_str();
        if kind == Some("event_msg") && matches!(event, Some("task_started" | "turn_started")) {
            turn = data["turn_id"].as_str().and_then(|id| {
                let mode = Mode::read(&data["collaboration_mode_kind"])?;
                expected
                    .is_none_or(|expected| expected == id)
                    .then(|| ActiveTurn {
                        id: id.to_owned(),
                        mode,
                        context_seen: false,
                        delegated: app_task(data, &data["turn_id"]),
                    })
            });
            communication = false;
            continue;
        }
        let Some(active) = turn.as_mut() else {
            continue;
        };
        match (kind, event) {
            (Some("event_msg"), Some("task_complete" | "turn_complete" | "turn_aborted"))
                if data["turn_id"] == active.id =>
            {
                turn = None;
            }
            (Some("turn_context"), _) if data["turn_id"] == active.id => {
                let recorded = Path::new(data["cwd"].as_str()?);
                if !io::same_directory(recorded, cwd) {
                    return None;
                }
                if let Some(mode) = data.get("collaboration_mode") {
                    if Mode::read(&mode["mode"])? == Mode::Plan {
                        active.mode = Mode::Plan;
                    }
                }
                active.context_seen = true;
            }
            (Some("inter_agent_communication_metadata"), _) => {
                communication = data["trigger_turn"].is_boolean();
            }
            (Some("response_item"), Some("agent_message")) => {
                active.delegated |= communication
                    && data["recipient"] == "/root"
                    && data["author"]
                        .as_str()
                        .is_some_and(|author| author.starts_with("/root/"));
                communication = false;
            }
            _ => {}
        }
    }
    let turn = turn?;
    (turn.context_seen || turn.mode == Mode::Plan).then_some(Turn {
        mode: turn.mode,
        delegated: turn.delegated,
        root: turn.context_seen && !turn.delegated && header["source"].is_string(),
    })
}

pub(super) fn current(
    state: &Path,
    payload: &Value,
    cwd: &Path,
    session: &str,
    turn: Option<&str>,
) -> Result<Option<Turn>, &'static str> {
    let path = &payload["transcript_path"];
    if path.is_null() {
        return Ok(None);
    }
    let mut local = transcript(state, path, session)
        .ok_or("журнал чата отсутствует, недоступен или имеет неизвестный заголовок")?;
    let mut turn = local
        .current_turn(cwd, turn)
        .ok_or("в журнале не подтверждены параметры текущего хода")?;
    let t3_delivery = local.header["originator"] == "T3 Code"
        && local.header["source"] == "vscode"
        && payload["prompt"]
            .as_str()
            .and_then(|prompt| prompt.lines().next())
            .and_then(|line| line.strip_prefix("[T3 Code: the agent in T3 thread \""))
            .and_then(|line| line.strip_suffix("\" sent this message, not the user.]"))
            .is_some_and(|thread| !thread.is_empty() && !thread.contains(['"', '\r', '\n']));
    turn.root &= !t3_delivery;
    turn.delegated = t3_delivery
        || (turn.delegated
            && local.header["originator"] == "Codex Desktop"
            && local.header["source"] == "vscode");
    Ok(Some(turn))
}
