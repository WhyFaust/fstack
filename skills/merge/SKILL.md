---
name: merge
description: "По разрешению пользователя сливает проверенную ревизию PR или MR."
disable-model-invocation: true
metadata:
  version: "2.3.4"
---

# Выполнить разрешённое слияние

Сверь полномочие, head/base, target, обсуждения, голоса и CI. Ready не разрешает слияние.
Для GitLab открой [одобрение](references/approval.md) или [слияние и train](references/merge.md).
Записывай только на проверенном SHA. Отказ останавливает запись, отказ Guardian — [всю серию](../watch-pr/references/gitlab.md#остановить-серию-записей-при-отказе). Неизвестный исход перечитай.
Подтверди merged и принятый коммит. Постановка в очередь не завершает задачу.
