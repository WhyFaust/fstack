use crate::{json, package, Result};
use package::{json_file, require, resources};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::ffi::OsString;
use std::fs;
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

pub(crate) mod doctor;

const PLUGIN: &str = "fstack@fstack";

fn default_executable() -> OsString {
    #[cfg(windows)]
    if let Some(path) = std::env::var_os("PATH") {
        for directory in std::env::split_paths(&path).filter(|dir| !dir.as_os_str().is_empty()) {
            for name in ["codex.exe", "codex.cmd", "codex.bat"] {
                let candidate = directory.join(name);
                if !candidate.is_file() {
                    continue;
                }
                if let Ok(path) = std::path::absolute(candidate) {
                    return path.into_os_string();
                }
            }
        }
    }
    OsString::from("codex")
}

struct Client {
    child: Child,
    messages: Receiver<std::result::Result<Value, String>>,
    errors: fs::File,
}

impl Drop for Client {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Client {
    fn start(executable: &OsString, home: Option<&Path>, directory: &Path) -> Result<Self> {
        let mut command = Command::new(executable);
        command.args([
            "app-server",
            "--stdio",
            "-c",
            "check_for_update_on_startup=false",
        ]);
        if let Some(home) = home {
            command.env("CODEX_HOME", home).args([
                "--strict-config",
                "--disable",
                "apps",
                "--disable",
                "remote_plugin",
            ]);
        }
        let errors = tempfile::tempfile().map_err(|e| e.to_string())?;
        let mut child = command
            .current_dir(directory)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(errors.try_clone().map_err(|e| e.to_string())?)
            .spawn()
            .map_err(|e| e.to_string())?;
        let stdout = child.stdout.take().ok_or("Нет stdout app-server")?;
        let (sender, messages) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines() {
                let value = line
                    .map_err(|e| e.to_string())
                    .and_then(|s| serde_json::from_str(&s).map_err(|e| e.to_string()));
                if sender.send(value).is_err() {
                    break;
                }
            }
        });
        Ok(Self {
            child,
            messages,
            errors,
        })
    }

    fn transport_error(&mut self, method: &str, cause: impl std::fmt::Display) -> String {
        let mut message = format!("{method}: {cause}");
        if let Ok(Some(status)) = self.child.try_wait() {
            message.push_str(&format!(" (Codex: {status})"));
        }
        let mut tail = Vec::new();
        if let Ok(meta) = self.errors.metadata() {
            let start = meta.len().saturating_sub(4096);
            if self.errors.seek(SeekFrom::Start(start)).is_ok()
                && Read::by_ref(&mut self.errors)
                    .take(4096)
                    .read_to_end(&mut tail)
                    .is_ok()
            {
                let text = String::from_utf8_lossy(&tail);
                if !text.trim().is_empty() {
                    message.push_str(&format!("\n{}", text.trim()));
                }
            }
        }
        message
    }

    fn send(&mut self, value: Value) -> Result<()> {
        let input = self.child.stdin.as_mut().ok_or("Нет stdin app-server")?;
        writeln!(input, "{value}")
            .and_then(|_| input.flush())
            .map_err(|e| e.to_string())
    }

    fn initialize(&mut self, name: &str) -> Result<Value> {
        let info = self.request(1, "initialize", json!({"clientInfo":{"name":name,"version":"1.0"},"capabilities":{"experimentalApi":true,"explicitGatewayOauth":true}}))?;
        self.send(json!({"method":"initialized"}))?;
        Ok(info)
    }

    fn request(&mut self, id: u64, method: &str, params: Value) -> Result<Value> {
        self.send(json!({"id":id,"method":method,"params":params}))
            .map_err(|e| self.transport_error(method, e))?;
        let deadline = Instant::now() + Duration::from_secs(30);
        loop {
            let value = self
                .messages
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .map_err(|e| self.transport_error(method, e))?
                .map_err(|e| self.transport_error(method, e))?;
            if value["id"] == id {
                require(
                    value.get("error").is_none(),
                    format!("{method}: {}", value["error"]),
                )?;
                return Ok(value["result"].clone());
            }
        }
    }
}

fn wait(child: &mut Child, timeout: Duration) -> Result<ExitStatus> {
    let deadline = Instant::now() + timeout;
    loop {
        if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
            return Ok(status);
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            return Err("Истёк таймаут команды".into());
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn command(
    executable: &OsString,
    args: &[OsString],
    home: &Path,
    directory: &Path,
) -> Result<String> {
    let output = tempfile::tempfile().map_err(|e| e.to_string())?;
    let errors = tempfile::tempfile().map_err(|e| e.to_string())?;
    let mut child = Command::new(executable)
        .args(args)
        .env("CODEX_HOME", home)
        .current_dir(directory)
        .stdin(Stdio::null())
        .stdout(output.try_clone().map_err(|e| e.to_string())?)
        .stderr(errors.try_clone().map_err(|e| e.to_string())?)
        .spawn()
        .map_err(|e| e.to_string())?;
    let status = wait(&mut child, Duration::from_secs(45)).map_err(|e| format!("{args:?}: {e}"))?;
    let mut output = output;
    let mut errors = errors;
    output.rewind().map_err(|e| e.to_string())?;
    errors.rewind().map_err(|e| e.to_string())?;
    let mut text = String::new();
    let mut error = String::new();
    output
        .read_to_string(&mut text)
        .map_err(|e| e.to_string())?;
    errors
        .read_to_string(&mut error)
        .map_err(|e| e.to_string())?;
    require(status.success(), format!("{args:?}: {error}{text}"))?;
    Ok(text)
}

fn check_installed_methods(source: &Path, installed: &Path) -> Result<()> {
    for installed_file in package::descendants(&installed.join("skills"), &[])? {
        if installed_file.is_file() {
            let relative = installed_file
                .strip_prefix(installed)
                .map_err(|e| e.to_string())?;
            require(
                source.join(relative).is_file(),
                format!("Лишний файл установленного метода: {}", relative.display()),
            )?;
        }
    }
    let mut files = vec![source.join("docs/skills.md")];
    files.extend(package::descendants(&source.join("skills"), &[])?);
    for file in files.into_iter().filter(|path| path.is_file()) {
        let relative = file.strip_prefix(source).map_err(|e| e.to_string())?;
        let target = package::contained(installed, installed, relative, false)?;
        require(
            fs::read(&file).map_err(|e| e.to_string())?
                == fs::read(&target).map_err(|e| e.to_string())?,
            format!("Установленная копия отличается: {}", relative.display()),
        )?;
    }
    Ok(())
}

fn discovery(reply: &Value, key: &str) -> Result<(Vec<Value>, bool)> {
    let groups = reply["data"]
        .as_array()
        .ok_or_else(|| format!("Codex не вернул data для {key}"))?;
    let mut items = Vec::new();
    let mut complete = true;
    for group in groups {
        complete &= group["errors"].as_array().is_some_and(Vec::is_empty);
        items.extend(
            group[key]
                .as_array()
                .ok_or_else(|| format!("Нет массива {key}"))?
                .iter()
                .filter(|entry| entry["pluginId"] == PLUGIN)
                .cloned(),
        );
    }
    Ok((items, complete))
}

fn skill_issues(root: &Path, expected: &BTreeSet<String>, skills: &[Value]) -> Vec<String> {
    let mut issues = Vec::new();
    let mut found = BTreeSet::new();
    for skill in skills {
        let name = skill["name"]
            .as_str()
            .and_then(|s| s.strip_prefix("fstack:"))
            .unwrap_or("?");
        if !found.insert(name.to_owned()) {
            issues.push(format!("Codex несколько раз вернул навык fstack:{name}."));
        }
        if skill["enabled"] != true {
            issues.push(format!("Codex не включил навык fstack:{name}."));
        }
        let path = skill["path"]
            .as_str()
            .and_then(|p| Path::new(p).canonicalize().ok());
        let target = root.join("skills").join(name).join("SKILL.md");
        if !expected.contains(name) || !target.is_file() || path.as_deref() != Some(&target) {
            issues.push(format!(
                "Неверный путь к инструкции навыка {name}. Переустановите fstack."
            ));
        }
    }
    for name in expected.difference(&found) {
        issues.push(format!("Codex не загрузил навык fstack:{name}."));
    }
    issues
}

fn hook_counts(config: &Path) -> Result<BTreeMap<String, usize>> {
    let config = json_file(config)?;
    let mut counts = BTreeMap::new();
    for (name, group) in config["hooks"]
        .as_object()
        .ok_or("Нет событий в hooks.json")?
    {
        let mut name = name.clone();
        if let Some(first) = name.get_mut(..1) {
            first.make_ascii_lowercase();
        }
        let mut count = 0;
        for rule in group.as_array().ok_or("Некорректные группы хуков")? {
            count += rule["hooks"]
                .as_array()
                .ok_or("Некорректный список обработчиков")?
                .len();
        }
        counts.insert(name, count);
    }
    Ok(counts)
}

pub fn run(args: &[OsString], root: &Path) -> Result<()> {
    let executable = match args {
        [] => default_executable(),
        [flag, path] if flag == "--codex" => path.clone(),
        _ => return Err("check-installation [--codex PATH]".into()),
    };
    package::check(root)?;
    let version = json_file(&root.join(".codex-plugin/plugin.json"))?["version"].clone();
    let expected = package::skill_names(root)?;
    let temporary = tempfile::tempdir().map_err(|e| e.to_string())?;
    let directory = temporary.path();
    let home = directory.join("codex");
    fs::create_dir(&home).map_err(|e| e.to_string())?;
    let execute = |args: &[&str]| {
        command(
            &executable,
            &args.iter().map(OsString::from).collect::<Vec<_>>(),
            &home,
            directory,
        )
    };
    let client_version = execute(&["--version"])?;
    command(
        &executable,
        &[
            "plugin".into(),
            "marketplace".into(),
            "add".into(),
            ".".into(),
        ],
        &home,
        root,
    )?;
    let installed: Value =
        serde_json::from_str(&execute(&["plugin", "add", "fstack@fstack", "--json"])?)
            .map_err(|e| e.to_string())?;
    let installed_path = PathBuf::from(
        installed["installedPath"]
            .as_str()
            .ok_or("Нет installedPath")?,
    )
    .canonicalize()
    .map_err(|e| e.to_string())?;
    require(
        installed_path.starts_with(home.canonicalize().map_err(|e| e.to_string())?)
            && installed["version"] == version,
        "Установка не соответствует временному профилю или версии",
    )?;
    let listing: Value = serde_json::from_str(&execute(&["plugin", "list", "--json"])?)
        .map_err(|e| e.to_string())?;
    require(
        listing["installed"].as_array().is_some_and(|items| {
            items.iter().any(|v| {
                v["pluginId"] == "fstack@fstack" && v["enabled"] == true && v["installed"] == true
            })
        }),
        "Нет включённого плагина",
    )?;
    check_installed_methods(root, &installed_path)?;
    for path in package::entries(&installed_path.join("skills"))? {
        if path.is_dir() {
            resources(&path, &installed_path)?;
        }
    }
    let native_path = installed_path.join(if cfg!(windows) {
        "bin/fstack.exe"
    } else {
        "bin/fstack"
    });
    require(
        native_path.is_file(),
        "Для проверки клиента подготовьте полный локальный пакет с бинарником",
    )?;
    require(
        ["AGENTS.md", "agents"]
            .iter()
            .all(|path| !home.join(path).exists()),
        "Пакет создал пользовательские инструкции или агентов",
    )?;
    let mut client = Client::start(&executable, Some(&home), directory)?;
    client.initialize("fstack-installation-check")?;
    let skills = client.request(
        2,
        "skills/list",
        json!({"cwds":[directory],"forceReload":true}),
    )?;
    let hooks = client.request(3, "hooks/list", json!({"cwds":[directory]}))?;
    let (skills, complete) = discovery(&skills, "skills")?;
    require(complete, "Codex не полностью загрузил навыки проекта.")?;
    let issues = skill_issues(&installed_path, &expected, &skills);
    require(issues.is_empty(), issues.join("\n"))?;
    let (hooks, complete) = discovery(&hooks, "hooks")?;
    require(complete, "Codex не полностью загрузил хуки проекта.")?;
    let manifest = json_file(&root.join(".codex-plugin/plugin.json"))?;
    let relative = manifest["hooks"]
        .as_str()
        .ok_or("Нет пути hooks в манифесте")?;
    let expected_handlers = hook_counts(&package::contained(root, root, relative, false)?)?;
    let installed_hooks = package::contained(&installed_path, &installed_path, relative, false)?;
    let mut actual_handlers = BTreeMap::new();
    for hook in &hooks {
        let event = hook["eventName"].as_str().ok_or("Нет eventName")?;
        *actual_handlers.entry(event.to_owned()).or_insert(0) += 1;
    }
    require(
        actual_handlers == expected_handlers,
        format!("Обнаруженные обработчики не совпадают с пакетом: {actual_handlers:?}"),
    )?;
    for hook in hooks {
        let source = Path::new(hook["sourcePath"].as_str().ok_or("Нет sourcePath")?)
            .canonicalize()
            .map_err(|e| e.to_string())?;
        require(
            hook["source"] == "plugin"
                && hook["handlerType"] == "command"
                && hook["trustStatus"] == "untrusted"
                && source == installed_hooks,
            "Источник или доверие хука не совпадают",
        )?;
    }
    let events: Vec<_> = expected_handlers.keys().collect();
    println!(
        "{}",
        json!({"status":"passed","client":client_version.trim(),"version":version,"skills_discovered":expected.len(),"skill_files_and_catalog":"matched_source","hooks_discovered":events,"profile_instructions_created":false,"global_roles_installed":false,"model_availability":"not_checked","implicit_invocation":"not_verified","model_tasks":"not_run","role_execution":"not_run"})
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn discovery_retains_plugin_entries_but_detects_incomplete_results() {
        for key in ["skills", "hooks"] {
            let ours = json!({"pluginId": PLUGIN, "name": "review"});
            let other = json!({"pluginId": "other@market", "name": "other"});
            let mut first = json!({"errors": [], "warnings": ["not an error"]});
            first[key] = json!([ours, other]);
            let mut second = json!({"errors": []});
            second[key] = json!([]);
            let read = |second: &Value| discovery(&json!({"data": [first, second]}), key).unwrap();
            assert_eq!(read(&second), (vec![ours.clone()], true));
            for errors in [
                json!([{"path": "elsewhere", "message": "bad"}]),
                Value::Null,
            ] {
                second["errors"] = errors;
                assert_eq!(read(&second), (vec![ours.clone()], false));
            }
        }
    }

    #[test]
    fn loaded_skill_must_be_unique_enabled_and_from_this_installation() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().canonicalize().unwrap();
        let expected = ["review".to_owned()].into_iter().collect();
        let skill = root.join("skills/review/SKILL.md");
        let stale = root.join("stale/SKILL.md");
        for file in [&skill, &stale] {
            fs::create_dir_all(file.parent().unwrap()).unwrap();
            fs::write(file, "review").unwrap();
        }
        let good = json!({"name":"fstack:review","path":skill,"enabled":true});
        assert!(skill_issues(&root, &expected, std::slice::from_ref(&good)).is_empty());
        for (loaded, issue) in [
            (vec![good.clone(), good], "несколько раз"),
            (
                vec![json!({"name":"fstack:review","path":stale,"enabled":true})],
                "Неверный путь",
            ),
            (
                vec![json!({"name":"fstack:review","path":skill,"enabled":false})],
                "не включил",
            ),
            (vec![], "не загрузил"),
        ] {
            let issues = skill_issues(&root, &expected, &loaded);
            assert_eq!(issues.len(), 1);
            assert!(issues[0].contains(issue), "{issues:?}");
        }
    }

    #[test]
    fn installed_templates_must_match_the_source() {
        let temp = tempfile::tempdir().unwrap();
        let source = temp.path().join("source");
        let installed = temp.path().join("installed");
        let template = Path::new("skills/example/assets/template.md");
        for root in [&source, &installed] {
            fs::create_dir_all(root.join(template).parent().unwrap()).unwrap();
            fs::create_dir_all(root.join("docs")).unwrap();
            fs::write(root.join("docs/skills.md"), "catalog").unwrap();
            fs::write(root.join(template), "current template").unwrap();
        }
        check_installed_methods(&source, &installed).unwrap();
        let obsolete = installed.join("skills/example/assets/retired.md");
        fs::write(&obsolete, "retired template").unwrap();
        assert!(check_installed_methods(&source, &installed).is_err());
        fs::remove_file(obsolete).unwrap();
        fs::write(installed.join(template), "previous template").unwrap();
        assert!(check_installed_methods(&source, &installed).is_err());
        fs::remove_file(installed.join(template)).unwrap();
        assert!(check_installed_methods(&source, &installed).is_err());
    }
}
