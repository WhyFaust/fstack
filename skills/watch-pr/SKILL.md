---
name: watch-pr
description: "Сопровождает PR/MR: Draft, Ready, обязательные проверки и очередь слияния."
disable-model-invocation: true
metadata:
  version: "2.7.6"
---

# Сопроводить PR/MR

Перед переходом сверь актуальный head, target, обсуждения и обязательный CI. Отсутствие pipeline не разрешает запуск.
Для Draft, Ready или проверки открой нужный раздел [цикла GitLab](references/gitlab.md); при записи сверь [описание](../../docs/pr-description.md).
Для [approval](../merge/references/approval.md) и [merge](../merge/SKILL.md) проверь полномочие. При отказе Guardian останови [записи всей группы](references/gitlab.md#остановить-серию-записей-при-отказе). Продолжи разрешённое чтение. Неизвестный исход записи сначала перечитай.
Если нужно ждать, используй [наблюдение](references/wait.md) до порученной границы, не дублируя опрос.
