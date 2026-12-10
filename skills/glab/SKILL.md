---
name: glab
description: "Работает с GitLab через glab, когда нужная операция недоступна через MCP."
disable-model-invocation: true
metadata:
  version: "2.2.9"
---

# GitLab через CLI

[Каталог · Ревью и доставка](../../docs/skills.md#ревью-и-доставка)

Цитата не включает навык. Используй CLI, когда нужной операции нет в MCP или повторяются таймауты. Отказ в правах нельзя обходить сменой клиента или токена. Сверь хост и целевой проект: одинаковый IID в двух проектах означает разные MR.

## Чтение

- MR: `glab mr view "$mr_iid" --repo "$target_repo"`; список: `glab mr list --repo "$target_repo" --output json`. Для списков API используй `--paginate`.
- Pipeline: `glab ci get --repo "$pipeline_repo" --pipeline-id "$pipeline_id" --with-job-details`. Сверь source/target, SHA, downstream; для merged results — обоих родителей.
- Попытка job: `glab api --hostname "$gitlab_host" "projects/$job_project_id/jobs/$job_id/trace"`. Артефакты лежат по `projects/$job_project_id/jobs/$job_id/artifacts`; retry относится к конкретной попытке.

## Запись

За порядком переходов и остановкой при отказе следи по [watch-pr](../watch-pr/SKILL.md#полный-цикл-gitlab-mr); проверку полномочий и SHA для голоса или слияния определяет [merge](../merge/SKILL.md). [Команды записи](references/writes.md) открывай только для порученного действия. До публикации сверь [описание](../../docs/pr-description.md#проверить-перед-записью); при неизвестном исходе сначала прочти состояние на сервере. Сменился head или target — проверь новый снимок.
