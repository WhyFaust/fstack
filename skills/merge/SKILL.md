---
name: merge
description: "По разрешению пользователя сливает проверенную ревизию PR или MR."
disable-model-invocation: true
metadata:
  version: "2.3.5"
---

# Выполнить разрешённое слияние

Сверь полномочия, head, базу, цель, обсуждения, голоса и CI. Ready не даёт права слияния.
В GitLab открой [одобрение](references/approval.md) или [слияние и train](references/merge.md).
Записывай только на проверенном SHA. При отказе останови запись, при отказе Guardian — [всю серию](../watch-pr/references/gitlab.md#остановить-серию-записей-при-отказе). До повтора сверь исход.
После очереди подтверди merged и принятый коммит.
