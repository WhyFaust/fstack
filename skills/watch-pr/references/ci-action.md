# Выбрать действие для GitLab CI

Передай JSON в `gitlab-ci-action`: `expected_head`/`head` и `expected_target`/`target` — ожидаемые и прочитанные SHA; `draft`, `pipeline_required`, `may_start` — логические поля. Для `pipeline` нужен статус площадки, подтверждённое `absent` либо `unknown`; `required_manual_job_id` — ID обязательной job, если она найдена.

Решение не исполняет операцию. Перед записью перечитай площадку и разрешение. Без запускателя те же условия действуют вручную.
