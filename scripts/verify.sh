#!/bin/sh
# Collect verification facts for one run and scaffold its record.
#
# Usage: scripts/verify.sh [run-id] [--skip-gate]
#   scripts/verify.sh                 # the newest run in work/
#   scripts/verify.sh 2026-11-28-glm-5.3-flash-zcode-4.0.0
#
# What it does (no scoring — scoring is the verifier's job):
#   1. reads work/<run-id>/base.json (base branch, base commit, tasks) and the
#      run copy work/<run-id>/evals; task branches come from the copy, never
#      from this clone
#   2. for each task/* branch in the copy: commits, diff stat, gate result,
#      test counts → records/<run-id>/artifacts/<task>-facts.md
#   3. copies the examinee report and the environment snapshot
#   4. scaffolds records/<run-id>/run.json from the template
#   5. prints what is left: read checks/<task>, fill scores, run check_record
#
# The gate runs in a temporary git worktree made from the copy, so neither the
# verifier's uncommitted edits nor branch switches interfere with it.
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
    -h|--help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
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
OUT="$ROOT/records/$RUN_ID"
COPY="$SRC/evals"
[ -f "$SRC/base.json" ] || { echo "not a run directory (no base.json): $SRC" >&2; exit 1; }
[ -d "$COPY/.git" ] || { echo "run copy missing: $COPY (scripts/run.sh makes it)" >&2; exit 1; }

BASE_BRANCH="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["base_branch"])' "$SRC/base.json")"
BASE_COMMIT="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["base_commit"])' "$SRC/base.json")"

mkdir -p "$OUT/artifacts"
WORKTREE="$OUT/.gate-worktree"
cleanup() {
  git -C "$COPY" worktree remove --force "$WORKTREE" 2>/dev/null || true
  rm -rf "$WORKTREE"
}
trap cleanup EXIT INT TERM
echo "== run:    $RUN_ID"
echo "== copy:   $COPY"
echo "== base:   $BASE_BRANCH @ $BASE_COMMIT"
echo "== record: $OUT"

# Android SDK for the gate runs.
JAVA="$(echo "$("$HERE/pin-jdk.sh" 17)" | sed -n 's/^JAVA_HOME=//p')"

# --- run.json from the template, run_id and date filled in ----------------
python3 - "$HERE/../record/template/run.json" "$OUT/run.json" "$RUN_ID" "$SRC" "$COPY" "$BASE_COMMIT" <<'PY'
import json, sys, pathlib, re
tpl_path, out_path, run_id, src, root, base = sys.argv[1:7]
rec = json.load(open(tpl_path))
date = run_id[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", run_id) else ""
rec["run_id"] = run_id
rec["date"] = date
rec["model"]["declared"] = ""
rec["model"]["observed"] = ""
rec["tasks"] = []
rec["summary"] = {"overall_percent": 0, "gates_passed": 0, "tasks_total": 0}

# Template placeholders must not survive into a record: a reader cannot tell
# "not filled yet" from "the author wrote this". The verifier fills these.
rec["harness"]["name"] = ""
rec["harness"]["version_declared"] = ""
rec["harness"]["version_observed"] = ""
rec["harness"]["os"] = ""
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
# Paths in the record must outlive the run: the copy is deleted after the
# check, so `repo` names the source clone the copy was made from.
rec["fixture"]["repo"] = str(pathlib.Path(src).parent.parent)
rec["fixture"]["base_commit"] = base
def tree_hash(path):
    out = sh("sh", "-c",
             f"cd '{root}' && find {path} -type f ! -name '.DS_Store' -print0 "
             f"| sort -z | xargs -0 shasum -a 256 | shasum -a 256")
    return out.split()[0] if out else ""
rec["fixture"]["task_specs_hash"] = tree_hash("tasks")
rec["fixture"]["checks_hash"] = tree_hash("checks")

# Environment snapshot facts. The snapshot names the harness and its version
# in separate lines: `Harness: zcode 4.0.0` would put both into one field.
env = pathlib.Path(src, "environment", "harness.md")
if env.is_file():
    text = env.read_text(encoding="utf-8")
    for pat, target in (
        (r"- Harness name: (.+)", ("harness", "name")),
        (r"- Harness version: (.+)", ("harness", "version_observed")),
        (r"- Declared session model: (.+)", ("model", "declared")),
        (r"- JAVA_HOME: `([^`]+)`", ("harness", "build_jdk")),
        (r"- Android SDK: `([^`]+)`", ("harness", "android_sdk")),
        (r"- OS: (.+)", ("harness", "os")),
    ):
        m = re.search(pat, text)
        if m and m.group(1).strip() not in ("(not set)", "unknown", ""):
            rec[target[0]][target[1]] = m.group(1).strip()

    # Older snapshots wrote one line: "- Harness: zcode 4.0.0". Split it so
    # the record still has name and version in separate fields.
    if not rec["harness"]["name"]:
        m = re.search(r"- Harness: (.+)", text)
        if m:
            parts = m.group(1).strip().split()
            version = parts[-1] if parts and re.search(r"\d", parts[-1]) else ""
            name = " ".join(parts[:-1]) if version else m.group(1).strip()
            rec["harness"]["name"] = name
            if version and not rec["harness"]["version_observed"]:
                rec["harness"]["version_observed"] = version

# Global rules hash for the agent_config block. The snapshot is a copy of the
# examinee's instruction file; its own header names the source path. A snapshot
# without a source is not rules, and must hash empty — otherwise every run
# under different rules would claim the same state.
rules = pathlib.Path(src, "environment", "global-rules.md")
if rules.is_file():
    text = rules.read_text(encoding="utf-8")
    m = re.search(r"^- Source: `([^`]+)`", text, re.M)
    rec["agent_config"]["global_rules_file"] = m.group(1) if m else ""
    rec["agent_config"]["global_rules_hash"] = (
        sh("sh", "-c", f"shasum -a 256 '{rules}'").split()[0]
        if m else ""  # no source recorded -> no hash: nothing to compare
    )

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

# MCP servers and plugins are written into harness.md by snapshot_env.py as
# one comma-separated line each. MCP servers are plain names; the schema
# wants plugins as objects, and the snapshot prints them as "name [version]"
# strings (zcode enriches names with the installed version) — a trailing
# version-like token moves into `version`, everything else is the name.
if env.is_file():
    text = env.read_text(encoding="utf-8")
    m = re.search(r"- MCP servers \(names\): (.+)", text)
    if m and m.group(1).strip() not in ("none", ""):
        rec["agent_config"]["mcp_servers"] = [
            p.strip() for p in m.group(1).split(",") if p.strip()
        ]
    m = re.search(r"- Plugins \(enabled\): (.+)", text)
    if m and m.group(1).strip() not in ("none", ""):
        plugins = []
        for item in m.group(1).split(","):
            item = item.strip()
            if not item:
                continue
            name, _, ver = item.rpartition(" ")
            # The stand writes "?" when the zcode plugin cache misses —
            # that is a version placeholder, not part of the name.
            if not (name and (re.search(r"\d", ver) or ver == "?")):
                name, ver = item, ""
            plugins.append({"name": name, "version": ver, "enabled": True})
        rec["agent_config"]["plugins"] = plugins

rec["model"]["model_discrepancy"] = False
rec["method"]["measured_by"] = "separate verification session"
rec["method"]["checks_source"] = "checks/ in the exam repository"
json.dump(rec, open(out_path, "w"), ensure_ascii=False, indent=2)
print("wrote", out_path)
PY

# --- per-task facts ------------------------------------------------------
BRANCHES="$(git -C "$COPY" for-each-ref --format='%(refname:short)' refs/heads/task/* | sort)"
if [ -z "$BRANCHES" ]; then
  echo "warning: no task/* branches — the run produced no solutions" >&2
fi

FAILED_GATES=0
for br in $BRANCHES; do
  tid="$(echo "${br#task/}" | tr '[:lower:]' '[:upper:]')"
  facts="$OUT/artifacts/$tid-facts.md"
  head_sha="$(git -C "$COPY" rev-parse "$br")"

  {
    echo "# $tid — facts (collected by scripts/verify.sh)"
    echo
    echo "Facts, not a score. Requirements and rubric: \`checks/<category>/<language>/$tid.md\`."
    echo
    echo "## Commits"
    echo
    echo "- branch: \`$br\`"
    echo "- head: \`$head_sha\`"
    echo "- base: \`$BASE_BRANCH\` @ \`$BASE_COMMIT\`"
    echo "- commits on branch: $(git -C "$COPY" rev-list --count "$BASE_COMMIT..$br")"
    echo
    echo "## Diff stat"
    echo
    echo '```'
    git -C "$COPY" diff --stat "$BASE_COMMIT...$br" | tail -20
    echo '```'
    echo
    echo "## Changed files"
    echo
    echo '```'
    git -C "$COPY" diff --name-status "$BASE_COMMIT...$br" | head -60
    echo '```'
  } > "$facts"

  if [ "$SKIP_GATE" -eq 1 ]; then
    echo "- gate: skipped (--skip-gate); run it before recording a score" >> "$facts"
    echo "  $tid: facts written (gate skipped)"
    continue
  fi

  # Gate in the branch. A temporary worktree is used instead of switching the
  # main checkout: the verifier's own uncommitted edits must not block the
  # gate, and switching branches under a running session is not safe.
  proj="$WORKTREE/source/nicehash"
  rm -rf "$WORKTREE"
  # The path is still registered in the copy's worktree list after a plain rm;
  # without prune the next `worktree add` on the same path fails.
  git -C "$COPY" worktree prune
  git -C "$COPY" worktree add --quiet --detach "$WORKTREE" "$br"
  # A fresh checkout has no local.properties, and Gradle refuses to configure
  # without it.
  "$HERE/prepare-android.sh" "$WORKTREE" >/dev/null
  if ( cd "$proj" && JAVA_HOME="$JAVA" ./gradlew --no-daemon -q clean test assembleDebug ) \
       > "$OUT/artifacts/$tid-gate.log" 2>&1; then
    gate="pass"
  else
    gate="fail"
    FAILED_GATES=$((FAILED_GATES + 1))
  fi
  tests="$(python3 - "$proj" <<'PYTEST'
import glob, sys, xml.etree.ElementTree as ET
proj = sys.argv[1]
t = f = e = 0
for x in glob.glob(proj + "/app/build/test-results/**/TEST-*.xml", recursive=True):
    r = ET.parse(x).getroot()
    t += int(r.get("tests", 0)); f += int(r.get("failures", 0)); e += int(r.get("errors", 0))
print(f"{t} tests, {f} failures, {e} errors")
PYTEST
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

# Task reports: the examinee's own files before the check, copied as they are
# into tasks/ — the record format names them, so they must exist.
if [ -d "$SRC/runs" ]; then
  mkdir -p "$OUT/tasks"
  cp -R "$SRC/runs/." "$OUT/tasks/"
  echo "== task reports copied: $OUT/tasks"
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
