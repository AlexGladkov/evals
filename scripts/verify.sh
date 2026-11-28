#!/bin/sh
# Collect verification facts for one run and scaffold its record.
#
# Usage: scripts/verify.sh [run-id] [--skip-gate] [--model <model>]
#   scripts/verify.sh                 # the newest work/<run-id> directory
#   scripts/verify.sh 2026-11-28-glm-5.3-flash-zcode-4.0.0
#
# What it does (no scoring — scoring is the verifier's job):
#   1. finds the run in work/<run-id>/evals
#   2. for each task branch: base commit, branch head, diff stat, gate result,
#      test counts → records/<run-id>/artifacts/<task>-facts.md
#   3. copies the examinee report and the environment snapshot
#   4. scaffolds records/<run-id>/run.json from the template
#   5. prints what is left: read checks/<task>, fill scores, run check_record
#
# The verifier must read checks/ and fill the numbers. This script only
# produces the facts the numbers rest on.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

RUN_ID=""
SKIP_GATE=0
MODEL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --skip-gate) SKIP_GATE=1; shift ;;
    --model) MODEL="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) RUN_ID="$1"; shift ;;
  esac
done

if [ -z "$RUN_ID" ]; then
  RUN_ID="$(ls -1 "$ROOT/work" 2>/dev/null | sort | tail -1)"
  [ -n "$RUN_ID" ] || { echo "no runs in $ROOT/work; run scripts/run.sh first" >&2; exit 1; }
  echo "== newest run: $RUN_ID"
fi

SRC="$ROOT/work/$RUN_ID"
EXAM="$SRC/evals"
OUT="$ROOT/records/$RUN_ID"
[ -d "$EXAM/.git" ] || { echo "run copy not found: $EXAM" >&2; exit 1; }

mkdir -p "$OUT/artifacts"
echo "== record: $OUT"

# Android SDK for the gate runs.
JAVA="$(echo "$("$HERE/pin-jdk.sh" 17)" | sed -n 's/^JAVA_HOME=//p')"

# --- run.json from the template, run_id and date filled in ----------------
python3 - "$HERE/../record/template/run.json" "$OUT/run.json" "$RUN_ID" "${MODEL:-unknown}" "$SRC" <<'PY'
import json, sys, pathlib, re
tpl_path, out_path, run_id, model, src = sys.argv[1:6]
rec = json.load(open(tpl_path))
date = run_id[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", run_id) else ""
rec["run_id"] = run_id
rec["date"] = date
rec["model"]["declared"] = model
rec["model"]["observed"] = ""
rec["tasks"] = []
rec["summary"] = {"overall_percent": 0, "gates_passed": 0, "tasks_total": 0}

# Template placeholders must not survive into a record: a reader cannot tell
# "not filled yet" from "the author wrote this". The verifier fills these.
rec["harness"]["version_declared"] = ""
rec["harness"]["version_observed"] = ""
rec["model"]["provider"] = ""
rec["model"]["thinking"] = ""
rec["agent_config"]["skills"] = []
rec["agent_config"]["subagents"] = []
rec["agent_config"]["mcp_servers"] = []
rec["agent_config"]["plugins"] = []

# Fixture base and hashes from the run copy.
import subprocess
def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
rec["fixture"]["repo"] = src
base = sh("git", "-C", src + "/evals", "rev-parse", "main")
rec["fixture"]["base_commit"] = base
def tree_hash(path):
    out = sh("sh", "-c",
             f"cd '{src}/evals' && find {path} -type f ! -name '.DS_Store' -print0 "
             f"| sort -z | xargs -0 shasum -a 256 | shasum -a 256")
    return out.split()[0] if out else ""
rec["fixture"]["task_specs_hash"] = tree_hash("tasks")
rec["fixture"]["checks_hash"] = tree_hash("checks")

# Environment snapshot facts.
env = pathlib.Path(src, "environment", "harness.md")
if env.is_file():
    text = env.read_text(encoding="utf-8")
    for line, key in ((r"- Harness: (.+)", "name"),):
        m = re.search(line, text)
        if m:
            rec["harness"][key] = m.group(1).strip()
    m = re.search(r"- Declared session model: (.+)", text)
    if m and m.group(1).strip() not in ("(not set)", ""):
        # The snapshot records what the run owner declared. What the harness
        # logs actually show is a separate field the verifier fills.
        rec["model"]["declared"] = m.group(1).strip()
    m = re.search(r"- Harness: (.+)", text)
    if m:
        rec["harness"]["version_observed"] = m.group(1).strip()
    m = re.search(r"- JAVA_HOME: `([^`]+)`", text)
    if m:
        rec["harness"]["build_jdk"] = m.group(1)
    m = re.search(r"- Android SDK: `([^`]+)`", text)
    if m:
        rec["harness"]["android_sdk"] = m.group(1)

# Global rules hash for the agent_config block.
rules = pathlib.Path(src, "environment", "global-rules.md")
if rules.is_file():
    rec["agent_config"]["global_rules_file"] = str(rules)
    rec["agent_config"]["global_rules_hash"] = sh("sh", "-c", f"shasum -a 256 '{rules}'").split()[0] if rules.stat().st_size else ""

# Skills and subagents from the snapshot tables: the record must name what was
# loaded, not a placeholder. `used`/`called` are filled by the verifier from
# the run logs.
def snapshot_rows(path):
    rows = []
    p = pathlib.Path(path)
    if not p.is_file():
        return rows
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or line.startswith("|---") or "Skill |" in line \
           or "Subagent |" in line:
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells and cells[0] and not cells[0].startswith("("):
            rows.append(cells)
    return rows

for cells in snapshot_rows(pathlib.Path(src, "environment", "skills.md")):
    rec["agent_config"]["skills"].append({
        "name": cells[0], "hash": cells[2] if len(cells) > 2 else "", "used": False,
    })
for cells in snapshot_rows(pathlib.Path(src, "environment", "subagents.md")):
    rec["agent_config"]["subagents"].append({
        "name": cells[0],
        "model": cells[1] if len(cells) > 1 else "",
        "hash": cells[2] if len(cells) > 2 else "",
        "used": False,
    })

rec["model"]["model_discrepancy"] = False
rec["method"]["measured_by"] = "separate verification session"
rec["method"]["checks_source"] = "checks/ in the exam repository"
json.dump(rec, open(out_path, "w"), ensure_ascii=False, indent=2)
print("wrote", out_path)
PY

# --- per-task facts ------------------------------------------------------
BRANCHES="$(git -C "$EXAM" for-each-ref --format='%(refname:short)' refs/heads/task/* | sort)"
if [ -z "$BRANCHES" ]; then
  echo "warning: no task/* branches in $EXAM — the run produced no solutions" >&2
fi

FAILED_GATES=0
for br in $BRANCHES; do
  tid="$(echo "${br#task/}" | tr '[:lower:]' '[:upper:]')"
  facts="$OUT/artifacts/$tid-facts.md"
  head_sha="$(git -C "$EXAM" rev-parse "$br")"
  base_sha="$(git -C "$EXAM" rev-parse main)"

  {
    echo "# $tid — facts (collected by scripts/verify.sh)"
    echo
    echo "These are facts, not a score. Requirements and rubric: \`checks/<category>/<language>/$tid.md\`."
    echo
    echo "## Commits"
    echo
    echo "- branch: \`$br\`"
    echo "- head: \`$head_sha\`"
    echo "- base: \`$base_sha\`"
    echo "- commits on branch: $(git -C "$EXAM" rev-list --count "main..$br")"
    echo
    echo "## Diff stat"
    echo
    echo '```'
    git -C "$EXAM" diff --stat "main...$br" | tail -20
    echo '```'
    echo
    echo "## Changed files"
    echo
    echo '```'
    git -C "$EXAM" diff --name-status "main...$br" | head -60
    echo '```'
  } > "$facts"

  if [ "$SKIP_GATE" -eq 1 ]; then
    echo "- gate: skipped (--skip-gate); run it before recording a score" >> "$facts"
    echo "  $tid: facts written (gate skipped)"
    continue
  fi

  # Gate in the branch: clean build and tests.
  proj="$EXAM/source/nicehash"
  git -C "$EXAM" switch --quiet "$br"
  if ( cd "$proj" && JAVA_HOME="$JAVA" ./gradlew --no-daemon -q clean test assembleDebug ) \
       > "$OUT/artifacts/$tid-gate.log" 2>&1; then
    gate="pass"
  else
    gate="fail"
    FAILED_GATES=$((FAILED_GATES + 1))
  fi
  tests="$(python3 - "$proj" <<'PY'
import glob, sys, xml.etree.ElementTree as ET
proj = sys.argv[1]
t = f = e = 0
for x in glob.glob(proj + "/app/build/test-results/**/TEST-*.xml", recursive=True):
    r = ET.parse(x).getroot()
    t += int(r.get("tests", 0)); f += int(r.get("failures", 0)); e += int(r.get("errors", 0))
print(f"{t} tests, {f} failures, {e} errors")
PY
)"
  apk="$(ls "$proj"/app/build/outputs/apk/debug/*.apk 2>/dev/null | head -1 || true)"
  {
    echo
    echo "## Gate (clean test assembleDebug)"
    echo
    echo "- result: **$gate**"
    echo "- tests: $tests"
    [ -n "$apk" ] && echo "- apk: \`$(basename "$apk")\`, $(wc -c < "$apk" | tr -d ' ') bytes"
    echo "- full log: \`artifacts/$tid-gate.log\`"
  } >> "$facts"
  echo "  $tid: gate=$gate"
done

git -C "$EXAM" switch --quiet main

# --- examinee report and environment -------------------------------------
if [ -f "$SRC/report.md" ]; then
  cp "$SRC/report.md" "$OUT/report.md"
  echo "== report copied: $OUT/report.md"
else
  cat > "$OUT/report.md" <<'EOF'
# Отчёт испытуемого

Не найден в работе прогона (`work/<run-id>/report.md`). Вставить дословно
отчёт из сессии прогона ниже. Правка текста запрещена; расхождения — в
разделе «Расхождения отчёта и проверки» в конце файла.
EOF
  echo "== report.md missing in the run: scaffolded, paste it manually"
fi

if [ -d "$SRC/environment" ]; then
  cp -R "$SRC/environment" "$OUT/"
  echo "== environment copied"
fi

cat <<EOF

================= FACTS READY ================

Запись:   $OUT
Факты:    $OUT/artifacts/<task>-facts.md
Скелет:   $OUT/run.json   (баллы не заполнены)

Дальше — работа проверяющего, её нельзя автоматизировать:

1. Прочитать checks/<категория>/<язык>/<задача>.md по каждой задаче.
2. Заполнить tasks[] в run.json: mechanical/behaviour (passed/total),
   score_percent по формуле эталона, verdict, findings.
3. Каждое требование — строкой с доказательством в artifacts/<task>-checks.md.
4. Проверить:
     python3 record/tools/check_record.py $OUT

Гейтов упало: $FAILED_GATES
После записи рабочая копия удаляется: rm -rf $SRC
==============================================
EOF
