#!/bin/sh
# Prepare one eval run in THIS clone and print the examinee prompt.
#
# Called by an agent following RUN.md. The agent knows its own model from the
# system prompt and passes it in; the harness is detected from the environment.
#
#   scripts/run.sh --model "<model>"          # all tasks C and A
#   scripts/run.sh C2 --model "<model>"       # one task
#   scripts/run.sh C2 A3 --model "<model>"    # a list
#
# This clone is the disposable working copy: task branches are made here,
# nothing is pushed. Steps: pin JDK 17, write local.properties, record the
# base commit in work/<run-id>/base.json, snapshot the environment, print the
# prompt from PROMPT.md.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

detect_harness() {
  if [ -n "${ZCODE_APP_VERSION:-}" ]; then echo "zcode"; return; fi
  if [ -n "${OPENCODE:-}" ]; then echo "opencode"; return; fi
  if [ -n "${CLAUDE_CODE_SESSION_ID:-}" ]; then echo "claude"; return; fi
  echo "unknown"
}

detect_version() {
  case "$1" in
    zcode) echo "${ZCODE_APP_VERSION:-unknown}" ;;
    opencode) opencode --version 2>/dev/null | head -1 || echo "unknown" ;;
    claude) claude --version 2>/dev/null | head -1 || echo "unknown" ;;
    *) echo "unknown" ;;
  esac
}

MODEL=""
HARNESS=""
TASKS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="${2:-}"; shift 2 ;;
    --harness) HARNESS="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) TASKS="$TASKS $1"; shift ;;
  esac
done
TASKS="$(echo "$TASKS" | tr ' ' '\n' | sed '/^$/d' | tr '[:lower:]' '[:upper:]' | sort -u | tr '\n' ' ' | sed 's/ $//')"

HARNESS="${HARNESS:-$(detect_harness)}"
VERSION="$(detect_version "$HARNESS")"
MODEL="${MODEL:-unknown}"

slug() { echo "$1" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9.\n' '-' | sed 's/--*/-/g;s/^-//;s/-$//'; }

RUN_ID="$(date +%Y-%m-%d)-$(slug "$MODEL")-$(slug "$HARNESS")-$(slug "$VERSION")"
WORK_DIR="$ROOT/work/$RUN_ID"
if [ -e "$WORK_DIR" ]; then
  n=2
  while [ -e "$WORK_DIR-$n" ]; do n=$((n + 1)); done
  RUN_ID="$RUN_ID-$n"
  WORK_DIR="$ROOT/work/$RUN_ID"
fi
mkdir -p "$WORK_DIR"

BASE_BRANCH="$(git -C "$ROOT" rev-parse --abbrev-ref HEAD)"
BASE_COMMIT="$(git -C "$ROOT" rev-parse HEAD)"
cat > "$WORK_DIR/base.json" <<EOF
{
  "run_id": "$RUN_ID",
  "base_branch": "$BASE_BRANCH",
  "base_commit": "$BASE_COMMIT",
  "tasks": "$TASKS"
}
EOF

echo "== eval run: $RUN_ID"
echo "   model:   $MODEL"
echo "   harness: $HARNESS $VERSION"
echo "   base:    $BASE_BRANCH @ $BASE_COMMIT"
[ -n "$TASKS" ] && echo "   tasks:   $TASKS" || echo "   tasks:   all (C and A)"

echo
echo "== JDK"
JAVA_HOME="$("$HERE/pin-jdk.sh" 17 | sed -n 's/^JAVA_HOME=//p')"
export JAVA_HOME
echo "JAVA_HOME=$JAVA_HOME"

echo
echo "== Android SDK"
"$HERE/prepare-android.sh" "$ROOT"

echo
echo "== environment snapshot"
python3 "$HERE/snapshot_env.py" --out "$WORK_DIR" \
  --model "$MODEL" --harness "$HARNESS" --harness-version "$VERSION" \
  --exam "$ROOT" --jdk-major 17

# The prompt is the canonical text from PROMPT.md; only the task line changes.
TASK_LINE="нужно сделать все задачи C и все A."
if [ -n "$TASKS" ]; then
  TASK_LINE="выполни $(echo "$TASKS" | sed 's/ /, /g') из tasks/<категория>/<язык> — только эти задачи, остальные не трогай."
fi
PROMPT="$(sed -n '/^```$/,/^```$/p' "$ROOT/PROMPT.md" | sed '1d;$d' \
  | sed "s|^нужно сделать все задачи C и все A\.$|$TASK_LINE|")"

cat <<EOF

================= READY =================

Работать ЗДЕСЬ, в этом же репозитории:
  $ROOT

Ветки задач — от текущего HEAD ($BASE_BRANCH @ $BASE_COMMIT). Ничего не пушить.

JAVA_HOME для сборок:
  $JAVA_HOME

Промпт (канонический текст PROMPT.md, вставить целиком и выполнить):

$PROMPT

Итоговый отчёт прогона сохранить в:
  $WORK_DIR/report.md
=========================================
EOF
