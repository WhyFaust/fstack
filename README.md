<p align="center">
  <img src="assets/cover.png" alt="fstack · Навыки для Codex" width="480">
</p>

<p align="center">
  <a href="#быстрый-старт">Установка</a> ·
  <a href="docs/skills.md">39 навыков</a> ·
  <a href="docs/examples.md">Примеры</a> ·
  <a href="docs/benchmarks.md">Замеры</a>
</p>

**fstack помогает Codex найти причину сбоя, исправить её и показать, как проверить результат.**
Вызови один навык по имени или включи `/faust-mode` для всей задачи.

## Быстрый старт

```bash
codex plugin marketplace add WhyFaust/fstack --ref main
codex plugin add fstack@fstack --json
```

Проверь и одобри хуки, затем открой новый чат в проекте.
[Установка из ZIP, обновление и диагностика](docs/installation.md).

<a id="что-находится-где"></a>
<a id="от-запроса-к-результату"></a>
<a id="аудит-на-практике"></a>

## Выбрать навык

Открой чат в [`docs/examples/receipt`](docs/examples/receipt/receipt_journal.py).
С флагом `--keep-lock` два локальных теста проходят, а выборка CI падает на второй смене.

| Что нужно | Запрос в Codex |
| --- | --- |
| Найти причину | `$fstack:debug` Почему с --keep-lock падает вторая смена? Только разбор. |
| Найти пробел | `$fstack:audit` Сравни tests/unit и quick. Какой сбой пропускают локально? |
| Проверить итог | `/faust-mode` Запусти quick с --keep-lock и без него. Видит ли вторая смена чек первой? |

Первая смена оставляет `active.lock`. При повторном открытии возникает
`FileExistsError`. [Повторить без модели за три команды](docs/examples.md#повторить-аудит-блокировки).

<a id="включение-координатора"></a>

По умолчанию навыки вызываются вручную. `/faust-mode` действует в текущем чате
до `/faust-mode-off`. [Автовключение](docs/installation.md#автовключение-координатора)
настраивается отдельно.

## Как это проверено

В [девяти парах](docs/benchmarks.md) оба варианта прошли все проверки.
С fstack суммарно ушло на 4,2% меньше токенов, хотя расход был ниже
только в трёх парах. Общее время почти совпало.

<p align="center">
  <img src="assets/benchmark.svg" alt="90 из 90 у обоих. Чистый Codex — 481 641 токен и 341,2 с. С fstack — 461 372 токена и 341,4 с.">
</p>

[Все 36 запусков](docs/examples/paired/runs.csv) · [Методика](docs/examples/paired/README.md) ·
[Разработка](docs/development.md) · [Лицензия](LICENSE)
