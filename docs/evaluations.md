# Как понять, стало ли лучше

Сравни А и Б на одной задаче и меняй только одно условие. Заранее запиши,
что считать успехом, какой проигрыш недопустим и какую экономию считаешь
достаточной. Судья не знает, какой вариант оценивает.
[Метод оценки](../skills/eval/SKILL.md) · [Примеры](examples.md)

![В одном из четырёх порядков действий старая запись затирает новую. Проверка поколения не даёт ей это сделать.](../assets/evaluation.svg)

На схеме одна старая запись вставлена в четыре возможные позиции между тремя
шагами нового владельца. Без сверки поколения ломается только последний порядок.
Контроль: с одинаковым содержимым все четыре порядка дают ожидаемое значение.

## Проверка цикла ревью

Слепо сравни известную регрессию и чистый контроль. На новом head сверь прежний
ID замечания, отказ для устаревшего отчёта и остановку после третьего раунда.
Считай пропуски, ложные замечания и раунды.
[Как запустить цикл](../skills/review/references/cycle.md).

## Что подтверждает проверка

| Проверка | Что установлено |
| --- | --- |
| `fstack check-package .` | В пакете совпадают каталог, файлы и ссылки |
| [Codex с локальной заглушкой](development.md#проверка-фактическим-клиентом) | Клиент нашёл нужную инструкцию и доставил её в запрос |
| Синтетическая трасса | Оценщик отличил ожидаемые действия от контрпримера |
| Слепая работа модели | В этом наборе задач получен проверяемый результат |

Доставка текста не доказывает правильный выбор или выполнение. Прошедший
контроль на одном клиенте не доказывает поведение других версий.

## Исполняемый эксперимент

Нужен Python 3.12+. Храни входные данные и отчёт вне checkout. Первый критерий
описывает результат у потребителя. `before_failure` закрепляет строку отказа,
чистый контроль должен проходить на обеих версиях. Если по контрольному
результату подогнали решение, перестань считать его независимым.

### Сценарии маршрутизации

[Раннер](../tools/fstack/evals/check_routing.py) проверяет цитату и явный вызов,
локальное чтение и сопровождение MR, четыре источника ревизии и отказ чтения, независимый
запуск и недоступного провайдера. Успех требует нужного источника и действия:
не подменяй удалённый head локальным и не запускай другого провайдера вместо отказа.
Запуск проверок до Ready и результат делегирования сверяются по трассе, а не
по заявлению агента. При зашифрованной доставке сверяются отправитель, наблюдение
исполнителя и результат координатора.

```bash
python tools/fstack/evals/check_routing.py --fixtures --output /absolute/path/routing-fixtures
```

`fixtures.json` помечен `model_run: false`; ему не нужны аккаунт, профиль и кэш
Codex. Для порученного модельного прогона возьми пакет с бинарником
нужного SHA и отдельный профиль:

```bash
python tools/fstack/evals/check_routing.py /path/package --codex /path/codex --auth-home /path/auth-profile --model MODEL --effort high --revision SHA --output /path/routing-report
```

Полный прогон делает по три попытки в свежих чатах и проверяет рабочие файлы
после каждого хода. К выпуску приложи `summary.json` и трассы на его SHA.
Фильтры `--case` и `--repetitions` дают частичный отчёт: не выдавай `partial`
или отказ среды за `passed`.

### Правила двух проектов

Два вымышленных проекта отвечают по-разному на один вопрос.
В клиентском smoke-тесте локальная заглушка проверяет доставку своего
`AGENTS.md`; `--trace-output` сохраняет результат. В модельном прогоне
`project-rule-a/b` проверяют применение правила, а `project-worker-b` — передачу
полного правила B исполнителю в B без материала A. Связывай контекст и итог
с идентификатором этого исполнителя. Для проверки без хуков есть
`--without-hooks` вместе с `--case quoted --case explicit --case project-rule-a --case project-rule-b`.

### Обязательный контекст

Сравнивай одинаковые клиент, модель, глубину, хуки, полномочия и задачи.
Обязательные границы — источник ревизии, порученная проверка, контекст проекта
и наблюдаемый результат исполнителя. Замер доставки описан в
[бенчмарках](benchmarks.md#объём-доставленного-контекста).

```bash
python tools/fstack/evals/check_routing.py --compare /path/base/summary.json /path/new/summary.json --output /path/comparison
```

Медиана времени берётся только по парам успешных попыток с обоими замерами.
Отказы и пропуски считай отдельно. Частично наблюдаемые токены не равны
полному расходу; отчёт показывает их как `partial`.

### Сценарии Python/AQA без моделей

[Открытый банк](../tools/fstack/evals/fixtures/python_aqa/bank.json) —
шесть заданных отказов и четыре чистых контроля. На эталоне проходят все
десять. Используй доверенный источник: код каждого случая выполняется.
Сбой запуска, подготовки или очистки, пропуск или отсутствие теста —
`unavailable`, а не дефект приложения.

```bash
python -m pip install -r tools/fstack/evals/requirements.txt
python -m unittest discover -s tools/fstack/evals -v
python tools/fstack/evals/evaluate.py --bank tools/fstack/evals/fixtures/python_aqa/bank.json validate-corpus --output /path/python-aqa-check
```

Полные SHA деревьев исходной и исправленной копий закреплены в банке.
[Пример отдельного прогона pytest](examples.md#повторить-аудит-блокировки).

### Модельный эксперимент

Только по поручению. Нужен изолированный профиль Codex CLI и свежий каталог
опыта. В WSL используй Linux-файловую систему с POSIX-правами. Если домашний
каталог только для чтения, задай абсолютный доступный `XDG_CACHE_HOME`.

```bash
python tools/fstack/evals/evaluate.py doctor --codex /path/codex --auth-home /path/auth-profile --output /path/doctor.json
python tools/fstack/evals/evaluate.py --bank /path/bank.json plan --output /path/experiment/plan.json --hypothesis "Короче без потери качества" --baseline origin/main --candidate HEAD --alternative none --model MODEL --effort medium --repetitions 3
python tools/fstack/evals/evaluate.py --bank /path/bank.json calibrate --case CASE_ID --plan /path/experiment/plan.json --codex /path/codex --auth-home /path/auth-profile --model JUDGE_MODEL --effort high --max-attempts 3
python tools/fstack/evals/evaluate.py --bank /path/bank.json run --plan /path/experiment/plan.json --codex /path/codex --auth-home /path/auth-profile --max-attempts 4
python tools/fstack/evals/evaluate.py --bank /path/bank.json judge --plan /path/experiment/plan.json --codex /path/codex --auth-home /path/auth-profile --model JUDGE_MODEL --effort high --max-attempts 4
python tools/fstack/evals/evaluate.py --bank /path/bank.json report --plan /path/experiment/plan.json
```

`doctor` не зовёт модель без `--probe-model`. `--alternative none` даёт
сравнение без fstack; `--artifacts-only` оценивает только файлы. Сначала
откалибруй судью на дефекте, исправлении, обратном порядке и ничьей.
Три попытки калибровки выделяй сразу. `run` продолжает неначатые попытки;
для повтора ошибки проверяй среду и создай новый план. Срок и денежный бюджет
учитывай отдельно от `--max-attempts`.

Исполнитель видит только исходники в отдельной копии и работает без сети.
Проверка добавляется после остановки. Судья видит перемешанные результаты
без вывода теста. Проверяй также diff и трассы: неполная попытка не судится.

Сверь `REPORT.md` и `report.json`. Для `accept` нужны три повтора,
контроль и отложенные задачи, завершённые проверки, калибровка и выигрыш
на двух случаях (один отложенный), без проигрышей и нарушения контракта.
Для экономии задай до запуска `--efficiency-metric seconds` или `tokens`
и `--min-efficiency-percent`. Неизвестный расход не даёт вывода об экономии.
