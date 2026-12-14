# Установка и обновление

## Через маркетплейс

Нужны Git, системный `curl` и Codex с поддержкой плагинов и хуков.
Платформы — Linux x64 (glibc 2.35+), Windows x64 и macOS Intel/Apple Silicon.

```bash
codex plugin marketplace add WhyFaust/fstack --ref main
codex plugin add fstack@fstack --json
```

Одобри хуки и открой чат. При первом старте `SessionStart` скачивает бинарник
и его SHA-256 параллельно при системном curl 7.66 или новее. Старый curl
скачивает их по очереди. Бинарник попадает в кэш профиля после сверки SHA-256.
Хук первого открытия ждёт до 15 секунд. Если runtime ещё недоступен,
чат открывается в обычном режиме и показывает сообщение. Если ты уже ввёл
`/faust-mode` или `/faust-mode-off`, повтори команду после подготовки runtime.
При медленной сети [установи бинарник вручную](#сверить-установленный-снимок).
Следующие чаты используют кэш.
Новая версия попадает в `main` после публикации
бинарников, ZIP и контрольных сумм для всех четырёх платформ.

Для автономной установки скачай ZIP платформы и `.zip.sha256` из
[выпуска](https://github.com/WhyFaust/fstack/releases). Сверь сумму, распакуй
архив в постоянный каталог и зарегистрируй его через
`codex plugin marketplace add <каталог>`. Затем выполни `codex plugin add fstack@fstack`.
Для установки из клона сначала [собери бинарник](development.md#минимальные-проверки).

## Диагностика установки

Оставайся в каталоге проверяемого проекта. Возьми `installedPath` из результата
`codex plugin add fstack@fstack --json`. Для запуска после подготовки runtime
указывать fstack в `PATH` не требуется. На Linux и macOS выполни

```bash
installedPath='/absolute/path/to/installed/fstack'
/bin/sh "$installedPath/launchers/fstack.sh" doctor --codex "$(command -v codex)" --json
```

В PowerShell используй путь своей установки

```powershell
$installedPath = 'C:\plugins\fstack'
& "$installedPath\launchers\fstack.ps1" doctor --codex (Get-Command codex).Source --json
```

Отчёт показывает активную версию, пути, число навыков и доверие к хукам.
Код выхода `0` означает успех, `1` — ошибки в поле `issues`.
Повтор навыка, инструкция из другой копии или расхождение версии источника
маркетплейса с загруженной копией fstack дают ошибку. Если Codex вернул
неполный список, `doctor` покажет найденные записи и отметит ошибку обнаружения.
`runtime_present` показывает наличие файла, `runtime_healthy` — результат
пробного запуска хука. Если повреждён бинарник в кэше, удали только файл
по пути `runtime` и открой чат для повторной загрузки. Для повреждённого
бинарника внутри установленного ZIP установи проверенную копию архива.
Профиль задаёт `CODEX_HOME`.

Хуки `SessionStart`, `SubagentStart` и `UserPromptSubmit` управляют координатором.
Его ручной выбор хранится в `CODEX_HOME/fstack/coordinator`. Профиль, инструкции
и настройки подагентов остаются под управлением Codex и пользователя.

## Автовключение координатора

Для отдельных правок и тестов оставь `manual`. В [парных замерах](benchmarks.md)
на коротких задачах `always` увеличил суммарный расход и чаще пропускал
граничные случаи. Для многоэтапной работы можно включить `/faust-mode` в одном чате.

Настройка относится к текущему `CODEX_HOME`. Запусти бинарник установленного
fstack или его запускатель с одной из этих команд.

```bash
/bin/sh "$installedPath/launchers/fstack.sh" mode-default
/bin/sh "$installedPath/launchers/fstack.sh" mode-default always
/bin/sh "$installedPath/launchers/fstack.sh" mode-default manual
```

По умолчанию действует `manual`. `always` включает режим на подтверждённых
ходах основного чата. Настройка применяется на очередном запросе.
Ручные `/faust-mode` и
`/faust-mode-off` имеют приоритет для конкретного чата. Во временном чате или
клиенте без такого журнала используй ручной вызов. Доставленное через T3 Code
поручение от другого агента получает контекст исполнителя. Прямой запрос
пользователя в том же чате оценивается по настройке профиля и ручному выбору.

Для доставленных поручений зарезервирована первая строка формата
`[T3 Code: the agent in T3 thread "…" sent this message, not the user.]`.
Чтобы процитировать этот заголовок в обычном запросе, начни с вводной строки
и помести цитату ниже.

## Обновление

Клиент с автообновлением получает marketplace при старте. Для ручного обновления:

```bash
codex plugin marketplace upgrade fstack --json
codex plugin list --json
```

Если `enabled: true`, выполни `codex plugin add fstack@fstack --json`, сверь
`version` и `installedPath`, одобри изменившиеся хуки и открой новый чат. Для
выключенного плагина отложи установку до его включения. Пустой `upgradedRoots`
означает, что marketplace уже обновлён.

Если установил из ZIP, сверь контрольную сумму нового ZIP и распакуй его
в отдельный постоянный каталог. Замени регистрацию локального marketplace:

```bash
codex plugin marketplace remove fstack --json
codex plugin marketplace add "/путь/к новому каталогу" --json
codex plugin add fstack@fstack --json
```

Codex не добавит новый путь, пока имя `fstack` занято старой регистрацией.
Проверь новую версию в выводе последней команды, одобри изменившиеся хуки и
открой новый чат. До проверки сохраняй старый каталог: те же команды
позволяют снова зарегистрировать его.

Для создания и обновления инструкции проверки используй `$fstack:test-setup`
(вместо прежнего `test-update`). Для подбора инженерного метода используй
`$fstack:route` (вместо прежнего `principles`): отдельный вызов подбирает метод,
но не выполняет его.
Для плана по ID вместо `scope` используй `$fstack:plan`. Проверка вывода RTK
входит в `$fstack:test`. Для комментариев вызывай `$fstack:no-comments`,
для чистки готового результата — `$fstack:unslop`.

Если после обновления пропал координатор, проверь `hooks.userPromptSubmit`
в выводе `doctor --json`. Статус `modified` означает, что Codex ждёт повторного
одобрения. Открой **Settings → Hooks**, просмотри изменённые хуки fstack и подтверди
их. Открой новый чат. Проверь `runtime_healthy: true` и статусы `trusted` или `managed` у
`userPromptSubmit` и `sessionStart`. Само наличие файла (`runtime_present`)
не подтверждает, что runtime запускается.

## Настройки подагентов

Координатор подбирает глубину для каждого поручения.
В журнале основного чата проверь аргументы нового вызова `spawn_agent`:
`fork_turns="none"` и `reasoning_effort` с выбранной глубиной. Фактическое
значение записано в `turn_context.payload.effort` дочернего чата. При передаче
полной истории действуют параметры родителя. [Выбор исполнителя](../skills/delegate/references/handoff.md#выбрать-исполнителя).

`agents.max_concurrent_threads_per_session` ограничивает число подагентов на чат.
Укажи положительный предел или удали поле для значения клиента по умолчанию.
Проверь слоты в новом чате.

## Сверить установленный снимок

В каталоге `installedPath` выполни команду своей платформы.

```bash
/bin/sh launchers/fstack.sh check-package .
```

```powershell
& .\launchers\fstack.ps1 check-package .
```

Для ручной загрузки бинарника передай запускателю `--install-runtime`
(в PowerShell — `-InstallRuntime`).

## Удаление

`codex plugin remove fstack@fstack` удаляет плагин,
`codex plugin marketplace remove fstack` — регистрацию источника.
