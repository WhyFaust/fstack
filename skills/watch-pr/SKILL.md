---
name: watch-pr
description: "Сопровождает PR/MR: Draft, Ready, обязательные проверки и очередь слияния."
disable-model-invocation: true
metadata:
  version: "2.7.5"
---

# Сопроводить PR/MR

[Каталог](../../docs/skills.md#ревью-и-доставка)

Цитата не включает навык. Перед переходом сверь актуальный head, target, обсуждения и обязательный CI. Отсутствие pipeline не разрешает запуск.
Для Draft, Ready или проверки открой нужный раздел [цикла GitLab](references/gitlab.md); при записи сверь [описание](../../docs/pr-description.md).
Для [approval](../merge/references/approval.md) и [merge](../merge/SKILL.md) проверь полномочие. При отказе остановись; запись с неизвестным исходом сначала перечитай.
Если нужно ждать, используй [наблюдение](references/wait.md) до порученной границы, не дублируя опрос.
