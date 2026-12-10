use std::path::Path;

pub(super) enum Context {
    Inactive,
    Session,
    Worker,
    Active(Activation, bool),
    UnsavedOff,
}

impl Context {
    pub(super) fn render(self, package: &Path) -> String {
        match self {
            Self::Inactive => INACTIVE.into(),
            Self::Session => SESSION_START.into(),
            Self::Worker => WORKER.into(),
            Self::Active(state, plan) => activation(package, plan, state),
            Self::UnsavedOff => "Faust-mode выключен только на этот запрос. Постоянный выбор не сохранён: состояние профиля недоступно. Следующий запрос использует последний сохранённый режим. Выполняй текущий запрос напрямую и применяй только явно вызванные навыки.".into(),
        }
    }
}

pub(super) const INACTIVE: &str = "Faust-mode выключен. Выполняй запрос напрямую. Применяй только явно вызванный пользователем навык fstack. Цитаты, ссылки внутри навыка и разбор его исходников не разрешают другие вызовы.";
const SESSION_START: &str = "Режим текущего запроса сообщит UserPromptSubmit. До включения применяй только явно вызванный пользователем навык fstack.";
pub(super) const WORKER: &str = "Если активный координатор передал инструкцию исполнителя, применяй навыки в границах поручения. Иначе требуется прямой вызов пользователя. Цитата не включает навык.";

#[derive(PartialEq, Eq)]
pub(super) enum Activation {
    Enter,
    Restore,
    Continue,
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
    let mut text = format!(
        "{status} Следуй fstack:faust-mode из {}. \
         Для выбора незнакомого метода доступны {} и каталог {}. \
         Файл выбранного метода — <имя>/SKILL.md в {}.",
        package.join("skills/faust-mode/SKILL.md").display(),
        package.join("skills/route/SKILL.md").display(),
        package.join("docs/skills.md").display(),
        package.join("skills").display()
    );
    if plan {
        text.push_str(" Клиент в нативном Plan Mode. Подготовь план в формате клиента.");
    }
    text
}
