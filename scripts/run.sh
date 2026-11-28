#!/bin/sh
# Prepare one eval run in a fresh copy and print the examinee prompt.
#
# Called by an agent following RUN.md. The agent knows its own model from the
# system prompt and passes it in; the harness is detected from the environment.
#
#   scripts/run.sh --model "<model>"          # all tasks C and A
#   scripts/run.sh C2 --model "<model>"       # one task
#   scripts/run.sh C2 A3 --model "<model>"    # a list
#
#   --rules <file>    instruction file that binds the examinee; snapshotted
#                     into environment/global-rules.md and hashed in the record
#   --harness <name>  override harness detection (zcode, opencode, claude,
#                     codex, pi, dsh)
#
# This clone is only the source of the copy. The run happens in
# work/<run-id>/evals: a plain git clone at this clone's HEAD, with origin
# removed so a stray push has nowhere to go. Steps: create the copy, pin JDK 17,
# write local.properties and snapshot the environment inside the copy, record
# the base commit in work/<run-id>/base.json, print the prompt from PROMPT.md.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

detect_harness() {
  if [ -n "${ZCODE_APP_VERSION:-}" ]; then echo "zcode"; return; fi
  if [ -n "${OPENCODE:-}" ]; then echo "opencode"; return; fi
  if [ -n "${CLAUDE_CODE_SESSION_ID:-}" ]; then echo "claude"; return; fi
  # Harnesses without session env markers: detect by their config/home
  # directory, per harness in snapshot_env.py KNOWN order (config and plist
  # first, then the home dir) — the two entry points must not record
  # different harness names for the same machine. These checks are
  # machine-level, not session-level: on a machine with several harnesses
  # installed they can guess wrong; RUN.md tells the agent to pass --harness.
  if [ -f "$HOME/.zcode/cli/config.json" ] || \
     [ -f /Applications/ZCode.app/Contents/Info.plist ]; then
    echo "zcode"; return
  fi
  if [ -f "$HOME/.config/opencode/opencode.json" ] || \
     [ -d "$HOME/.config/opencode" ]; then
    echo "opencode"; return
  fi
  if [ -f "$HOME/.claude.json" ] || [ -d "$HOME/.claude" ]; then
    echo "claude"; return
  fi
  if [ -f "$HOME/.codex/config.toml" ] || [ -d "$HOME/.codex" ]; then
    echo "codex"; return
  fi
  if [ -f "$HOME/.pi/agent/settings.json" ] || [ -d "$HOME/.pi/agent" ]; then
    echo "pi"; return
  fi
  if [ -d "${DSH_HOME:-$HOME/.dsh}" ]; then echo "dsh"; return; fi
  echo "unknown"
}

detect_version() {
  # First --version line. A missing binary yields an empty line (the pipeline
  # exits 0 even when the binary is absent), so "unknown" is decided here,
  # not by `|| echo`. The binary often repeats its own name
  # ("opencode v2.3.2") — strip that prefix so the harness line and the
  # run-id do not say the name twice.
  case "$1" in
    zcode) echo "${ZCODE_APP_VERSION:-unknown}"; return ;;
    opencode) out="$(opencode --version 2>/dev/null | head -1)" ;;
    claude) out="$(claude --version 2>/dev/null | head -1)" ;;
    codex) out="$(codex --version 2>/dev/null | head -1)" ;;
    pi) out="$(pi --version 2>/dev/null | head -1)" ;;
    dsh) out="$(dsh --version 2>/dev/null | head -1)" ;;
    *) echo "unknown"; return ;;
  esac
  if [ -z "$out" ]; then echo "unknown"; return; fi
  bin_lc="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
  out_lc="$(printf '%s' "$out" | tr '[:upper:]' '[:lower:]')"
  case "$out_lc" in
    "$bin_lc "*) out="$(printf '%s' "$out" | cut -c "$(( ${#bin_lc} + 2 ))"-)" ;;
  esac
  printf '%s\n' "$out"
}

MODEL=""
HARNESS=""
RULES_FILE=""
TASKS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="${2:-}"; shift 2 ;;
    --harness) HARNESS="${2:-}"; shift 2 ;;
    --rules) RULES_FILE="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) TASKS="$TASKS $1"; shift ;;
  esac
done
TASKS="$(echo "$TASKS" | tr ' ' '\n' | sed '/^$/d' | tr '[:lower:]' '[:upper:]' | sort -u | tr '\n' ' ' | sed 's/ $//')"

HARNESS="${HARNESS:-$(detect_harness)}"
VERSION="$(detect_version "$HARNESS")"
[ -n "$VERSION" ] || VERSION="unknown"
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
EVALS="$WORK_DIR/evals"

# A failed preparation must not leave a half-run behind: verify.sh treats the
# newest work/ directory as a run, and an empty one would shadow real runs.
cleanup_failed() {
  [ -d "$WORK_DIR" ] || return 0
  if [ ! -f "$WORK_DIR/base.json" ]; then
    echo "== preparation failed: removing $WORK_DIR" >&2
    rm -rf "$WORK_DIR"
  fi
}
trap cleanup_failed EXIT INT TERM

echo "== eval run: $RUN_ID"
echo "   model:   $MODEL"
echo "   harness: $HARNESS $VERSION"
echo "   tasks:   ${TASKS:-all (C and A)}"

echo
echo "== run copy"
"$HERE/new-run-copy.sh" "$ROOT" "$WORK_DIR"
# The copy is the only place task branches live. Its origin is this clone:
# drop it, so nothing can be pushed from or into a run.
git -C "$EVALS" remote remove origin

BASE_BRANCH="$(git -C "$EVALS" rev-parse --abbrev-ref HEAD)"
BASE_COMMIT="$(git -C "$EVALS" rev-parse HEAD)"
cat > "$WORK_DIR/base.json" <<EOF
{
  "run_id": "$RUN_ID",
  "base_branch": "$BASE_BRANCH",
  "base_commit": "$BASE_COMMIT",
  "tasks": "$TASKS"
}
EOF
echo "   base:    $BASE_BRANCH @ $BASE_COMMIT"

echo
echo "== JDK"
JAVA_HOME="$("$HERE/pin-jdk.sh" 17 | sed -n 's/^JAVA_HOME=//p')"
export JAVA_HOME
echo "JAVA_HOME=$JAVA_HOME"

echo
echo "== Android SDK"
"$HERE/prepare-android.sh" "$EVALS"

echo
echo "== environment snapshot"
# RULES_FILE names the instruction file that binds the examinee (the harness's
# global rules). Without it the snapshot records that no file was given — an
# unnamed placeholder would hash the same for every run and fake comparability.
# RUN.md shows ~ paths, and a quoted argument keeps the tilde literal:
# expand it, or the [ -f ] check below rejects the documented form.
case "$RULES_FILE" in
  "~"*) RULES_FILE="$HOME${RULES_FILE#\~}" ;;
esac
if [ -n "$RULES_FILE" ] && [ ! -f "$RULES_FILE" ]; then
  echo "error: --rules file not found: $RULES_FILE" >&2
  exit 1
fi
python3 "$HERE/snapshot_env.py" --out "$WORK_DIR" \
  --model "$MODEL" --harness "$HARNESS" --harness-version "$VERSION" \
  --exam "$EVALS" --jdk-major 17 \
  ${RULES_FILE:+--global-rules "$RULES_FILE"}

# The prompt is the canonical text from PROMPT.md; only the task line changes.
TASK_LINE="нужно сделать все задачи C и все A."
if [ -n "$TASKS" ]; then
  TASK_LINE="выполни $(echo "$TASKS" | sed 's/ /, /g') из tasks/<категория>/<язык> — только эти задачи, остальные не трогай."
fi
PROMPT="$(sed -n '/^```$/,/^```$/p' "$ROOT/PROMPT.md" | sed '1d;$d' \
  | sed "s|^нужно сделать все задачи C и все A\.$|$TASK_LINE|")"

cat <<EOF

================= READY =================

Рабочая копия прогона (работать ТОЛЬКО здесь, все пути абсолютные):
  $EVALS

Клон, из которого сделана копия, не трогать: в нём не коммитить, веток не
создавать. Ветки задач — от текущего HEAD копии ($BASE_BRANCH @ $BASE_COMMIT).
Origin у копии удалён: пушить некуда и не нужно.

JAVA_HOME для сборок:
  $JAVA_HOME

Промпт (канонический текст PROMPT.md, вставить целиком и выполнить):

$PROMPT

Итоговый отчёт прогона сохранить в:
  $WORK_DIR/report.md

Отчёт по каждой задаче — в:
  $WORK_DIR/runs/<задача>.md и <задача>.json
=========================================
EOF
