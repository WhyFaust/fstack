---
name: watch-pr
description: "Сопровождает PR/MR: Draft, Ready, обязательные проверки и очередь слияния."
disable-model-invocation: true
metadata:
  version: "2.7.6"
---

# Сопроводить PR/MR

Сверь head, target, обсуждения и обязательный CI. Отсутствие pipeline не разрешает запуск.
Для Draft, Ready и CI открой [цикл GitLab](references/gitlab.md). При записи проверь [описание](../../docs/pr-description.md).
Сверь права на [approval](../merge/references/approval.md) и [merge](../merge/SKILL.md). При [отказе Guardian](references/gitlab.md#остановить-серию-записей-при-отказе) прекрати записи всей группы, продолжай чтение. Неизвестный исход перечитай.
[Наблюдай](references/wait.md) до порученной точки без параллельного опроса.
