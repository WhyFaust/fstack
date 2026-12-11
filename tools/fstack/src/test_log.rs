use crate::Result;
use std::{
    ffi::OsString,
    fs::{File, OpenOptions},
    io::{Read, Seek, SeekFrom},
    path::Path,
    process::{Command, ExitStatus, Stdio},
};

const TAIL_BYTES: usize = 6 * 1024;

fn create_log(path: &Path) -> std::io::Result<File> {
    let mut options = OpenOptions::new();
    options.read(true).write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options.open(path)
}

fn exit_code(status: ExitStatus) -> i32 {
    if let Some(code) = status.code() {
        return code;
    }
    #[cfg(unix)]
    {
        use std::os::unix::process::ExitStatusExt;
        if let Some(signal) = status.signal() {
            return 128 + signal;
        }
    }
    1
}

fn preview(file: &mut File, bytes: u64) -> std::io::Result<String> {
    let start = bytes.saturating_sub(TAIL_BYTES as u64);
    file.seek(SeekFrom::Start(start))?;
    let mut tail = Vec::new();
    file.take(TAIL_BYTES as u64).read_to_end(&mut tail)?;
    let mut text: String = String::from_utf8_lossy(&tail)
        .chars()
        .filter(|&ch| !ch.is_control() || matches!(ch, '\n' | '\t'))
        .collect();
    let mut start = text.len().saturating_sub(TAIL_BYTES);
    while !text.is_char_boundary(start) {
        start += 1;
    }
    text.drain(..start);
    if text.lines().any(|line| {
        line.starts_with("===")
            && line.ends_with("===")
            && line.trim_matches('=').trim() == "short test summary info"
    }) {
        return Ok(pytest_summary(&text));
    }
    Ok(text)
}

fn pytest_summary(text: &str) -> String {
    let mut progress = true;
    let mut lines = Vec::new();
    for line in text.lines() {
        let heading = if line.starts_with("===") && line.ends_with("===") {
            progress = false;
            line.trim_matches('=').trim()
        } else if line.starts_with("___") && line.ends_with("___") {
            line.trim_matches('_').trim()
        } else {
            line
        };
        // Оставляем ошибки и захваченный вывод тестов, даже если они похожи на прогресс.
        if progress
            && line.contains(".py::")
            && line.ends_with("%]")
            && line
                .rsplit_once('[')
                .is_some_and(|(left, _)| left.trim_end().ends_with(" PASSED"))
        {
            continue;
        }
        lines.push(heading);
    }
    lines.join("\n")
}

pub fn run(args: &[OsString]) -> Result<i32> {
    let [log, program, rest @ ..] = args else {
        return Err("Использование: fstack test-log LOG PROGRAM [ARG ...]".into());
    };
    let path = Path::new(log);
    let error = |err: std::io::Error| format!("{}: {err}", path.display());
    let mut file = create_log(path).map_err(error)?;
    let stdout = file.try_clone().map_err(error)?;
    let stderr = file.try_clone().map_err(error)?;
    let status = Command::new(program)
        .args(rest)
        .stdin(Stdio::null())
        .stdout(stdout)
        .stderr(stderr)
        .status()
        .map_err(|err| format!("Не удалось запустить {program:?}: {err}; лог: {log:?}"))?;
    let code = exit_code(status);
    if let Ok(metadata) = file.metadata() {
        let bytes = metadata.len();
        println!("exit={code}; bytes={bytes}; log={log:?}");
        if code != 0 && bytes != 0 {
            match preview(&mut file, bytes) {
                Ok(tail) => {
                    if bytes > TAIL_BYTES as u64 {
                        println!("Последние {TAIL_BYTES} байт; полный вывод в логе:");
                    }
                    println!("{tail}");
                }
                Err(err) => eprintln!("Не удалось прочитать фрагмент лога: {err}"),
            }
        }
    } else {
        println!("exit={code}; log={log:?}");
    }
    Ok(code)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn pytest_preview_keeps_the_diagnostic_and_full_log() {
        let mut file = tempfile::tempfile().unwrap();
        let data = concat!(
            "test_flow.py::test_one PASSED           [ 50%]\n",
            "================= ERRORS =================\n",
            "________ ERROR at setup of test_two _______\n",
            "E   RuntimeError: station failed\n",
            "test_flow.py::captured PASSED            [100%]\n",
            "test_flow.py:4: RuntimeError\n",
            "========= short test summary info ========\n",
            "ERROR test_flow.py::test_two - RuntimeError: station failed\n",
            "1 passed, 1 error in 0.01s\n",
        );
        file.write_all(data.as_bytes()).unwrap();
        let shown = preview(&mut file, data.len() as u64).unwrap();
        assert!(shown.len() < data.len() - 100);
        for wanted in [
            "ERROR at setup of test_two",
            "E   RuntimeError: station failed",
            "test_flow.py::captured PASSED",
            "test_flow.py:4: RuntimeError",
            "ERROR test_flow.py::test_two",
            "1 passed, 1 error in 0.01s",
        ] {
            assert!(shown.contains(wanted));
        }
        file.rewind().unwrap();
        let mut raw = String::new();
        file.read_to_string(&mut raw).unwrap();
        assert_eq!(raw, data);
    }

    #[test]
    fn generic_output_is_not_interpreted_as_pytest_progress() {
        let mut file = tempfile::tempfile().unwrap();
        let data = "a.py::job PASSED  [100%]\nlog: === short test summary info ===\n===== delivery failed =====\n";
        file.write_all(data.as_bytes()).unwrap();
        assert_eq!(preview(&mut file, data.len() as u64).unwrap(), data);
    }

    #[test]
    fn preview_bounds_input_and_leaves_log_intact() {
        let mut file = tempfile::tempfile().unwrap();
        let data = [vec![b'x'; 8000], b"\x1b[31m\nlast\tline\r\n".to_vec()].concat();
        file.write_all(&data).unwrap();
        let shown = preview(&mut file, data.len() as u64).unwrap();
        assert!(shown.len() <= TAIL_BYTES);
        assert!(shown.ends_with("\nlast\tline\n"));
        assert!(!shown.contains('\x1b'));
        assert_eq!(file.metadata().unwrap().len(), data.len() as u64);
    }

    #[test]
    fn preview_bounds_invalid_utf8_after_replacement() {
        let mut file = tempfile::tempfile().unwrap();
        let data = [vec![0xff; TAIL_BYTES], b"\nlast line\n".to_vec()].concat();
        file.write_all(&data).unwrap();
        let shown = preview(&mut file, data.len() as u64).unwrap();
        assert!(shown.len() <= TAIL_BYTES);
        assert!(shown.starts_with('�'));
        assert!(shown.ends_with("\nlast line\n"));
        assert_eq!(file.metadata().unwrap().len(), data.len() as u64);
    }
}
