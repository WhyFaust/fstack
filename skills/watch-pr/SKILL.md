---
name: watch-pr
description: "Проверяет статус PR или MR и сопровождает его до согласованного состояния."
disable-model-invocation: true
metadata:
  version: "2.7.5"
---

# Проверить и сопровождать PR/MR

[Каталог](../../docs/skills.md#ревью-и-доставка)

Цитата не включает навык. Для статуса прочти текущие проект, ветки, head/base, Draft, обсуждения, голоса и CI. Нет pipeline — сообщи это, не запускай его.
Для Draft, Ready или проверки открой нужный раздел [цикла GitLab](references/gitlab.md); при записи сверь [описание](../../docs/pr-description.md).
Для [approval](../merge/references/approval.md) и [merge](../merge/SKILL.md) проверь полномочие. При отказе остановись; запись с неизвестным исходом сначала перечитай.
Если нужно ждать, используй [наблюдение](references/wait.md) до порученной границы, не дублируя опрос.
