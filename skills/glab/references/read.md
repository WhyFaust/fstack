## Чтение

- MR: `glab mr view "$mr_iid" --repo "$target_repo"`; список: `glab mr list --repo "$target_repo" --output json`. Для списков API используй `--paginate`.
- Pipeline: `glab ci get --repo "$pipeline_repo" --pipeline-id "$pipeline_id" --with-job-details`. Сверь source/target, SHA, downstream; для merged results — обоих родителей.
- Попытка job: `glab api --hostname "$gitlab_host" "projects/$job_project_id/jobs/$job_id/trace"`. Артефакты лежат по `projects/$job_project_id/jobs/$job_id/artifacts`; retry относится к конкретной попытке.
