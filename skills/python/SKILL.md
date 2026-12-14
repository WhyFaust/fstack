---
name: python
description: "Выбирает решение для Python по версиям, типам, владению ресурсами и поведению автотестов при отказе."
disable-model-invocation: true
metadata:
  version: "2.2.8"
---

# Python

Сверь версии и проверки проекта. Проверь вход, сохрани тип и причину ошибки. Избегай I/O при импорте.
Для отмены и гонок см. [asyncio](references/asyncio.md). При таймауте записи проверь исход.
Для [автотеста](references/assertions.md) выбери вход, на котором правдоподобная ошибка меняет результат. Учти очистку созданных ресурсов.
Для pytest и xdist см. [AQA](references/aqa.md) и [сравнение сборов](references/collection.md).
