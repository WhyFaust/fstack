---
name: glab
description: "Работает с GitLab через glab, когда нужная операция недоступна через MCP."
disable-model-invocation: true
metadata:
  version: "2.2.10"
---

# GitLab через CLI

Используй CLI, если MCP не умеет выполнить операцию или повторно не отвечает. Не обходи отказ в доступе.
Уточни хост, проект и IID. Выбери [чтение](references/read.md) или [порученную запись](references/writes.md).
До записи сверь [состояние MR](../watch-pr/references/gitlab.md) и [описание](../../docs/pr-description.md). Для голоса и слияния открой [merge](../merge/SKILL.md).
Проверь неизвестный исход до повтора. При смене head или target повтори сверку.
