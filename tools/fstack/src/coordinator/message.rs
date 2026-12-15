use super::io;
use std::path::Path;

pub(super) enum Context {
    Inactive,
    Quiet,
    Worker,
    Active(Activation, bool),
    UnsavedOff,
}

impl Context {
    pub(super) fn render(self, package: &Path) -> String {
        match self {
            Self::Inactive => INACTIVE.into(),
            Self::Quiet => String::new(),
            Self::Worker => WORKER.into(),
            Self::Active(state, plan) => activation(package, plan, state),
            Self::UnsavedOff => "Faust-mode выключен только на этот запрос. Постоянный выбор не сохранён: состояние профиля недоступно. Следующий запрос использует последний сохранённый режим. Выполняй текущий запрос напрямую и применяй только явно вызванные навыки.".into(),
        }
    }
}

pub(super) const INACTIVE: &str = "Faust-mode выключен. Выполняй запрос напрямую.";
pub(super) const WORKER: &str = "Если активный координатор передал инструкцию исполнителя, применяй навыки в границах поручения. Иначе нужен запрос пользователя на действие, а не упоминание команды.";

#[derive(PartialEq, Eq)]
pub(super) enum Activation {
    Manual,
    Restore,
    Skill,
    SingleTurn,
    Profile,
}

fn activation(package: &Path, plan: bool, state: Activation) -> String {
    let status = match state {
        Activation::Restore => "При старте чата восстановлен faust-mode до /faust-mode-off.",
        Activation::SingleTurn => "В этом чате включён faust-mode на этот запрос. Состояние режима недоступно для этой рабочей папки.",
        Activation::Profile => "В этом чате включён faust-mode на этот запрос по настройке профиля.",
        _ => "В этом чате включён faust-mode до команды /faust-mode-off.",
    };
    let directory = package.join("skills/faust-mode");
    let path = directory.join("SKILL.md");
    let source = io::read_limit(&path, 4_096).ok().flatten();
    let body = source
        .as_deref()
        .and_then(|text| text.strip_prefix("---\n"))
        .and_then(|text| text.split_once("\n---\n"))
        .map(|(_, body)| body.trim())
        .filter(|body| !body.is_empty());
    let Some(body) = body else {
        return INACTIVE.into();
    };
    let mut text = if state == Activation::Skill {
        format!(
            "{status} Если инструкция не загружена, открой {}.",
            path.display()
        )
    } else {
        format!(
            "{status} Инструкция уже загружена.\n\n{body}\n\nБаза ссылок: {}.",
            directory.display()
        )
    };
    if plan {
        text.push_str("\n\nКлиент в нативном Plan Mode. Подготовь план в формате клиента.");
    }
    text
}
