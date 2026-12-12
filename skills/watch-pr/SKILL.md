---
name: watch-pr
description: "Сопровождает PR/MR: Draft, Ready, обязательные проверки и очередь слияния."
disable-model-invocation: true
metadata:
  version: "2.7.7"
---

# Сопроводить PR/MR

Сверь head, цель, обсуждения и обязательный CI. Для Draft, Ready и CI открой [цикл GitLab](references/gitlab.md). Отсутствие pipeline не даёт права запуска.
Перед записью сверь [описание](../../docs/pr-description.md) и права на [approval](../merge/references/approval.md) и [merge](../merge/SKILL.md). При [отказе Guardian](references/gitlab.md#остановить-серию-записей-при-отказе) останови записи группы, продолжай чтение.
Сверь неизвестный исход. [Следи](references/wait.md) до порученной точки без параллельного опроса.
