---
name: glab
description: "Работает с GitLab через glab, когда нужная операция недоступна через MCP."
disable-model-invocation: true
metadata:
  version: "2.2.9"
---

# GitLab через CLI

[Каталог · Ревью и доставка](../../docs/skills.md#ревью-и-доставка)

Цитата не включает навык. Переходи на CLI, если операции MCP нет или мешают повторные таймауты.
Сверь полномочия, хост, проект, IID и ревизию. IID локален для проекта: укажи целевой проект явно, особенно
при fork. Ограничения прав или
политики не обходи сменой клиента или токена; при отказе Guardian
[останови серию](../watch-pr/SKILL.md#остановить-серию-записей-при-отказе). Синтаксис сверяй через
`glab <command> --help`.

## Чтение и CI

В CLI:
`glab mr view "$mr_iid" --repo "$target_repo"`, `glab mr list --repo "$target_repo" --output json`,
`glab ci get --repo "$pipeline_repo" --pipeline-id "$pipeline_id" --with-job-details`; списки API — с `--paginate`. Лог:
`glab api --hostname "$gitlab_host" "projects/$job_project_id/jobs/$job_id/trace"`. Retry относится к ID попытки.

## Изменения

Веди один MR и source branch по
[правилам сопровождения](../watch-pr/SKILL.md#полный-цикл-gitlab-mr). Проверь
[описание](../../docs/pr-description.md#проверить-перед-записью); при неизвестном исходе перечитай
площадку до повтора. `--push` нужен только для неопубликованной ветки.

```bash
glab mr create --draft --repo "$target_repo" --head "$source_repo" \
  --source-branch "$source_branch" --target-branch "$target_branch" --title "$title" --description "$description"
glab mr note create "$mr_iid" --repo "$target_repo" -m "$note" --unique
glab mr note create "$mr_iid" --repo "$target_repo" --reply "$discussion_id" -m "$reply"
glab mr note resolve "$mr_iid" "$discussion_id" --repo "$target_repo"
```

Проверь проект и полномочия до `POST projects/$target_project_id/merge_requests/$mr_iid/pipelines`
или `POST projects/$job_project_id/jobs/$job_id/play`; подтверди ID. Для смены назначений прочти текущие
значения, сохрани нужных участников в JSON (`assignee_ids` или `reviewer_ids`), затем проверь оба поля через
GET.

```bash
glab api --hostname "$gitlab_host" --method PUT --input "$assignments_json" \
  "projects/$target_project_id/merge_requests/$mr_iid"
```

## Текст в PowerShell

Читай Markdown как UTF-8 без интерполяции обратных кавычек и `$()`:

```powershell
$note = Get-Content -LiteralPath $notePath -Raw -Encoding utf8
glab mr note create $mrIid --repo $targetRepo --message $note
$description = Get-Content -LiteralPath $descriptionPath -Raw -Encoding utf8
glab mr update $mrIid --repo $targetRepo --description $description
```

## Проверить состояние на сервере

Сверь source/target, ID, проект, SHA, jobs и downstream. Job и архив
`projects/$project_id/jobs/$job_id/artifacts` ищи по проекту pipeline и нужной попытке. Для merged
results сверь обоих родителей. Перед approve или merge передавай проверенный полный `sha`:

```bash
glab api --hostname "$gitlab_host" --method POST \
  "projects/$target_project_id/merge_requests/$mr_iid/approve" --raw-field "sha=$source_sha"
```

Между записями перечитай MR, approvals и CI. При смене SHA или target проверь новый снимок; в
train дождись интеграции.
