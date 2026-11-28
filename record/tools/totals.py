#!/usr/bin/env python3
"""Recompute run totals from records/<run-id>/run.json and verify the record.

The examinee model fills per-task numbers; category and overall percentages
must come from this script, never from the model or mental arithmetic.

Checks:
  - per-task counts sanity (numeric, non-negative, passed <= total,
    failed-list length)
  - per-task score_percent against the recorded formula (known patterns),
    or the default "(mechanical + behaviour) / 2" when no formula is recorded
  - formula sanity: weights must sum to 100, "x / N" denominator must match
    the block total
  - verdict rules: allowed set incl. not_verified; verdict fail -> score <= 40;
    any gate false -> verdict fail
  - summary block: coding/architecture/overall means, gates_passed, tasks_total

Exit 1 on any mismatch (formulas the script cannot parse are reported as
`unverifiable` and do not fail the run). Also prints the computed summary.

Usage:
  python3 record/tools/totals.py records/<run-id> [records/<run-id> ...]
  python3 record/tools/totals.py --all        # from the repo root
"""
import json
import re
import sys
from pathlib import Path

WEIGHT_RE = re.compile(
    r"(behaviour|beh|mechanics|mech|mechanical)\s*(\d+)%\s*\+\s*"
    r"(behaviour|beh|mechanics|mech|mechanical)\s*(\d+)%"
)
DENOM_RE = re.compile(r"/\s*(\d+)\b")
LABEL = {
    "mech": "mechanical", "mechanics": "mechanical", "mechanical": "mechanical",
    "beh": "behaviour", "behaviour": "behaviour",
}
VERDICTS = ("pass", "partial", "fail", "not_verified")
ID_RE = re.compile(r"^[ca]\d+$", re.IGNORECASE)


def num(x):
    """Return x if it is a plain number, else None."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return x


def pct(p, t):
    return 100.0 * p / t if t else None


def gate_passed(gate):
    """Build and tests must be true; regression counts only when recorded.

    `regression` is optional in the schema: a task with nothing to regress
    against records only build and tests. An absent flag means "not
    applicable", not "failed" — otherwise every C2 record would be rejected.
    """
    if not (gate.get("build") is True and gate.get("tests") is True):
        return False
    return gate.get("regression") is not False


def check_block(tid, name, blk, errs):
    passed, total = num(blk.get("passed")), num(blk.get("total"))
    failed = blk.get("failed") or []
    if passed is None or total is None:
        errs.append(f"{tid} {name}: passed/total is not a number")
        return
    if passed < 0 or total < 0:
        errs.append(f"{tid} {name}: negative counts (passed={passed}, total={total})")
        return
    if passed > total:
        errs.append(f"{tid} {name}: passed {passed} > total {total}")
    if not isinstance(failed, list):
        errs.append(f"{tid} {name}: failed is not a list")
    elif len(failed) != total - passed:
        errs.append(
            f"{tid} {name}: failed list has {len(failed)} items, total-passed = {total - passed}"
        )


def expected_score(task, errs, unver):
    """Append the expected percent to errs-relevant info; return percent or None."""
    tid = task.get("id", "?")
    raw = task.get("score_formula")
    f = re.sub(r"\s+", " ", (raw or "").strip().lower())
    m = task.get("mechanical") or {}
    b = task.get("behaviour") or {}
    mp = pct(num(m.get("passed")) or 0, num(m.get("total")) or 0)
    bp = pct(num(b.get("passed")) or 0, num(b.get("total")) or 0)

    w = WEIGHT_RE.search(f)
    if w:
        l1, v1, l2, v2 = LABEL[w.group(1)], int(w.group(2)), LABEL[w.group(3)], int(w.group(4))
        if v1 + v2 != 100:
            errs.append(f"{tid}: formula weights {v1}%+{v2}% do not sum to 100")
            return None
        vals = {"mechanical": mp, "behaviour": bp}
        if vals[l1] is None or vals[l2] is None:
            unver.append(f"{tid}: weighted formula with empty denominator ({raw!r})")
            return None
        return v1 / 100 * vals[l1] + v2 / 100 * vals[l2]
    if f.startswith(("mutation_score", "audit_score", "module_score")):
        ratio_from = "behaviour" if not f.startswith("module_score") else "mechanical"
        blk = b if ratio_from == "behaviour" else m
        d = DENOM_RE.search(f)
        if d and int(d.group(1)) != num(blk.get("total")):
            errs.append(
                f"{tid}: formula denominator /{d.group(1)} != {ratio_from}.total "
                f"({blk.get('total')})"
            )
            return None
        val = bp if ratio_from == "behaviour" else mp
        if val is None:
            unver.append(f"{tid}: score formula with empty denominator ({raw!r})")
        return val
    if not f or "(mechanical + behaviour) / 2" in f:
        # README 3.5: default score is the mean of the two blocks.
        if mp is None or bp is None:
            unver.append(f"{tid}: no formula and a block has total=0, default mean undefined")
            return None
        return (mp + bp) / 2
    unver.append(f"{tid}: formula not machine-checkable ({raw!r})")
    return None


def r1(x):
    return None if x is None else round(x, 1)


def check_run(path):
    data = json.loads((path / "run.json").read_text(encoding="utf-8"))
    tasks = data.get("tasks", [])
    errs, unver = [], []
    if not tasks:
        errs.append("run.json has no tasks")
    for t in tasks:
        tid = t.get("id", "?")
        if not isinstance(tid, str) or not ID_RE.match(tid):
            errs.append(f"task id {tid!r} does not match C<n>/A<n>")
        for name in ("mechanical", "behaviour"):
            blk = t.get(name) or {}
            if blk:
                check_block(tid, name, blk, errs)
        exp = expected_score(t, errs, unver)
        rec = num(t.get("score_percent"))
        if rec is None:
            errs.append(f"{tid}: score_percent is missing or not a number")
        elif not 0 <= rec <= 100:
            errs.append(f"{tid}: score_percent {rec} outside 0..100")
        elif exp is not None and abs(exp - rec) > 0.5 + 1e-9:
            errs.append(f"{tid}: formula gives {exp:.1f}, recorded {rec}")
        v = t.get("verdict")
        if v not in VERDICTS:
            errs.append(f"{tid}: unknown verdict {v!r}")
        gate = t.get("gate") or {}
        if gate and not gate_passed(gate) and v != "fail":
            errs.append(f"{tid}: gate not passed but verdict is {v!r}, must be fail")
        if v == "fail" and rec is not None and rec > 40:
            errs.append(f"{tid}: verdict fail but score {rec} > 40")

    def mean(xs):
        return sum(xs) / len(xs) if xs else None

    def scores(prefix):
        return [num(t.get("score_percent")) for t in tasks
                if isinstance(t.get("id"), str)
                and t.get("id", "").lower().startswith(prefix)
                and num(t.get("score_percent")) is not None]

    gates = sum(1 for t in tasks if gate_passed(t.get("gate") or {}))
    comp = {
        "coding_percent": r1(mean(scores("c"))),
        "architecture_percent": r1(mean(scores("a"))),
        "overall_percent": r1(mean([num(t.get("score_percent")) for t in tasks
                                    if num(t.get("score_percent")) is not None])),
        "gates_passed": gates,
        "tasks_total": len(tasks),
    }
    s = data.get("summary", {})
    for k, v in comp.items():
        if v is None:
            continue
        if k not in s:
            errs.append(f"summary.{k}: missing")
        elif abs(float(s[k]) - float(v)) > 0.051:
            errs.append(f"summary.{k}: recorded {s[k]}, computed {v}")
    return errs, unver, comp


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 2
    if "--all" in args:
        rd = Path("records")
        if not rd.is_dir():
            print("FAIL: no records/ directory (run from the repo root)")
            return 2
        roots = sorted(p for p in rd.iterdir() if p.is_dir())
    else:
        roots = [Path(a) for a in args]
    bad = 0
    for r in roots:
        try:
            errs, unver, comp = check_run(r)
        except (OSError, json.JSONDecodeError, ValueError, TypeError, KeyError) as e:
            print(f"== {r.name}")
            print(f"  FAIL cannot read/parse run.json: {e.__class__.__name__}: {e}")
            print("  verdict: FAIL")
            bad += 1
            continue
        print(f"== {r.name}")
        for e in errs:
            print(f"  FAIL {e}")
        for u in unver:
            print(f"  unverifiable: {u}")
        print(f"  computed summary: {json.dumps(comp, ensure_ascii=False)}")
        print("  verdict: FAIL" if errs else "  verdict: OK")
        bad += bool(errs)
    if bad:
        print(f"{bad} run(s) failed")
        return 1
    print("all runs OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
