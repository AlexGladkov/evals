# Прогон

Одна команда готовит всё, дальше — одна сессия агента.

## Команда

```sh
scripts/run.sh [задачи] [--model "<модель>"] [--harness <харнес>]
```

Примеры:

```sh
scripts/run.sh --model "GLM 5.3 Flash" --harness zcode    # все задачи
scripts/run.sh C2 --model "GLM 5.3 Flash" --harness zcode # только C2
scripts/run.sh C2 A3 --model "x" --harness zcode          # список задач
```

Скрипт делает четыре вещи и печатает промпт:

1. ставит JDK 17 в `vendor/jdk` (первый раз скачивает, ~5 минут);
2. делает рабочую копию `work/<run-id>/evals`;
3. прописывает путь к Android SDK в `local.properties`;
4. снимает окружение в `work/<run-id>/environment/`.

Имя прогона — `<дата>-<модель>-<харнес>`, например
`2026-11-28-glm-5.3-flash-zcode`. Совпадёт с существующим — добавится `-2`.

## Сессия агента

Открыть **папку прогона**, не корень репозитория:

```
work/<run-id>/evals
```

Вставить промпт, который напечатал `run.sh`. Промпт ссылается на правила
`AGENTS.md` в этой же папке — агент читает их сам.

Агент на каждую задачу: выпишет требования чек-листом, создаст ветку
`task/<id>`, выполнит, прогонит `clean test assembleDebug`, закоммитит и
напишет отчёт в `runs/`.

## Что должно получиться

```sh
git -C work/<run-id>/evals branch                 # ветки task/c1, task/a1, …
git -C work/<run-id>/evals diff --stat main task/c2
```

Отчёт испытуемого — `work/<run-id>/report.md`. Если агент его не создал,
скопировать отчёт из чата в этот файл дословно.

## Дальше

`scripts/verify.sh` — см. `VERIFY.md`.
