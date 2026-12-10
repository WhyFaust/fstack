# Запись через glab

Синтаксис установленной версии проверь через `glab <command> --help`. У fork `target_repo` — проект назначения; `source_repo` владеет исходной веткой. `--push` нужен лишь для неопубликованной ветки.

## Создание и обсуждения

```bash
glab mr create --draft --repo "$target_repo" --head "$source_repo" \
  --source-branch "$source_branch" --target-branch "$target_branch" --title "$title" --description "$description"
glab mr note create "$mr_iid" --repo "$target_repo" -m "$note" --unique
glab mr note create "$mr_iid" --repo "$target_repo" --reply "$discussion_id" -m "$reply"
glab mr note resolve "$mr_iid" "$discussion_id" --repo "$target_repo"
```

Создание и закрытие обсуждения требуют разных полномочий. Ответ передавай в существующий тред.

## Назначения

Прочти действующие `assignee_ids` и `reviewer_ids`, сохрани нужных участников при формировании JSON. После записи заново прочти оба поля.

```bash
glab api --hostname "$gitlab_host" --method PUT --input "$assignments_json" \
  "projects/$target_project_id/merge_requests/$mr_iid"
```

## PowerShell: текст без интерполяции

Читай Markdown как UTF-8 из файла: обратные кавычки и `$()` должны попасть в сообщение буквально.

```powershell
$note = Get-Content -LiteralPath $notePath -Raw -Encoding utf8
glab mr note create $mrIid --repo $targetRepo --message $note
$description = Get-Content -LiteralPath $descriptionPath -Raw -Encoding utf8
glab mr update $mrIid --repo $targetRepo --description $description
```

## Запуск и одобрение

Для pipeline: `POST projects/$target_project_id/merge_requests/$mr_iid/pipelines`; для обязательной ручной job: `POST projects/$job_project_id/jobs/$job_id/play`. Сверь ID и обязательность до, исход — после. Для разрешённого голоса передай полный SHA проверенного head:

```bash
glab api --hostname "$gitlab_host" --method POST \
  "projects/$target_project_id/merge_requests/$mr_iid/approve" --raw-field "sha=$source_sha"
```
