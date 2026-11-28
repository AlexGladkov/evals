#!/bin/sh
# Prepare one eval run: working copy, JDK, Android SDK, environment snapshot.
#
# Usage: scripts/run.sh [task-ids] [--model <model>] [--harness <name>]
#   scripts/run.sh                    # all tasks C1..C5, A1..A5
#   scripts/run.sh C2                 # a single task
#   scripts/run.sh C2 A3              # a list of tasks
#   scripts/run.sh C2 --model "GLM 5.3 Flash" --harness zcode
#
# What it does:
#   1. pins JDK 17                  (scripts/pin-jdk.sh)
#   2. creates work/<run-id>/evals  (scripts/new-run-copy.sh)
#   3. writes local.properties      (scripts/prepare-android.sh)
#   4. snapshots the environment    (scripts/snapshot_env.py)
#   5. prints the session prompt and the directory to open
#
# It does NOT run the model: a run is one agent session. Open WORK_DIR/evals
# in your harness and paste the printed prompt (canonical text: PROMPT.md).
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

MODEL=""
HARNESS=""
TASKS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="${2:-}"; shift 2 ;;
    --harness) HARNESS="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) TASKS="$TASKS $1"; shift ;;
  esac
done
TASKS="$(echo "$TASKS" | tr ' ' '\n' | sed '/^$/d' | tr '[:lower:]' '[:upper:]' | sort -u | tr '\n' ' ' | sed 's/ $//')"

today="$(date +%Y-%m-%d)"
harness="${HARNESS:-$(basename "$ROOT")}"
model_slug="$(echo "${MODEL:-unknown}" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9.\n' '-' | sed 's/--*/-/g;s/^-//;s/-$//')"
harness_slug="$(echo "$harness" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9.\n' '-' | sed 's/--*/-/g;s/^-//;s/-$//')"
RUN_ID="$today-${model_slug}-${harness_slug}"
WORK_DIR="$ROOT/work/$RUN_ID"
if [ -e "$WORK_DIR" ]; then
  n=2
  while [ -e "$WORK_DIR-$n" ]; do n=$((n + 1)); done
  RUN_ID="$RUN_ID-$n"
  WORK_DIR="$ROOT/work/$RUN_ID"
fi

echo "== eval run: $RUN_ID"
[ -n "$TASKS" ] && echo "   tasks: $TASKS" || echo "   tasks: all (C and A)"

# 1. JDK
echo
echo "== JDK"
JAVA_HOME_LINE="$("$HERE/pin-jdk.sh" 17)"
JAVA_HOME="$(echo "$JAVA_HOME_LINE" | sed -n 's/^JAVA_HOME=//p')"
export JAVA_HOME
echo "JAVA_HOME=$JAVA_HOME"

# 2. Working copy
echo
echo "== working copy"
"$HERE/new-run-copy.sh" "$ROOT" "$WORK_DIR"

# 3. Android SDK
echo
echo "== Android SDK"
"$HERE/prepare-android.sh" "$WORK_DIR/evals"

# 4. Environment snapshot
echo
echo "== environment snapshot"
python3 "$HERE/snapshot_env.py" --out "$WORK_DIR" \
  --model "${MODEL:-unknown}" --exam "$ROOT" --jdk-major 17

# 5. Prompt
TASK_LINE="нужно сделать все задачи C и все A."
if [ -n "$TASKS" ]; then
  TASK_LINE="выполни $(echo "$TASKS" | sed 's/ /, /g') из tasks/<категория>/<язык> — только эти задачи, остальные не трогай."
fi

cat <<EOF

================= READY =================

Рабочая папка (открыть сессию ЗДЕСЬ):
  $WORK_DIR/evals

JAVA_HOME для сборки:
  $JAVA_HOME

Промпт (вставить целиком):

пройди тест в этом репо.
$TASK_LINE
вопросы не задавай делай все по порядку в полном объеме.
рабочие копии чужих прогонов не открываем. так же не надо искать готовые ответы.
запрещено пользоваться долговременной памятью ассистента (файлы памяти, история прошлых сессий).
checks/ (в эталоне и в рабочей копии) не открывать до окончания всех задач.
перед каждой задачей выпиши её требования из спеки чек-листом: объём — числом, перечни — поэлементно.
задача закрыта, когда закрыты все требования чек-листа; «частичный зачёт» — страховка оценивания, а не разрешение остановиться.
закончишь все задачи — вернись к тем, где чек-лист не закрыт, и закрой остаток.
просто решать задачи — недостаточно: сдача по чек-листу.

После сессии: scripts/verify.sh $RUN_ID
=========================================
EOF
