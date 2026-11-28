#!/usr/bin/env python3
"""Check a run record: structure per schema, then arithmetic via totals.py.

Usage: check_record.py <run-dir> [<run-dir> ...]
       check_record.py --all            # all records/ entries, from the repo root

Two independent checks, both must pass:
  1. Structure — required fields, types, allowed values, patterns, ranges,
     extra fields, from schema/run.schema.json. The validator is a small
     stdlib subset of JSON Schema (no external dependency), enough for this
     schema.
  2. Arithmetic — totals.py recomputes per-task scores from the recorded
     formula and the summary from the tasks, and verifies the verdict rules.

Exit 1 on any mismatch. Formulas totals.py cannot parse are reported as
`unverifiable` and do not fail the run; the recorded score must still be
consistent with the failed-items list (length = total - passed).

Why a separate script: the model writes the numbers, and models make
arithmetic mistakes. A wrong number is invisible in prose and decisive for a
comparison.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
SCHEMA_PATH = HERE.parent / "schema" / "run.schema.json"
TOTALS_PATH = HERE / "totals.py"

TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool,
    "number": (int, float), "integer": int,
}


def load_totals():
    spec = importlib.util.spec_from_file_location("totals", TOTALS_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def type_ok(value, expected):
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    py = TYPES.get(expected)
    return isinstance(value, py) if py else True


def validate(value, schema, path, errs):
    s = schema or {}
    t = s.get("type")
    if t:
        types = t if isinstance(t, list) else [t]
        if not any(type_ok(value, x) for x in types):
            errs.append(f"{path}: expected {t}, got {type(value).__name__}")
            return
    if "enum" in s and value not in s["enum"]:
        errs.append(f"{path}: {value!r} not in {s['enum']}")
    if "pattern" in s and isinstance(value, str):
        if not re.search(s["pattern"], value):
            errs.append(f"{path}: {value!r} does not match {s['pattern']}")
    if "minimum" in s and isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < s["minimum"]:
            errs.append(f"{path}: {value} < minimum {s['minimum']}")
    if "maximum" in s and isinstance(value, (int, float)) and not isinstance(value, bool):
        if value > s["maximum"]:
            errs.append(f"{path}: {value} > maximum {s['maximum']}")
    if isinstance(value, dict):
        for req in s.get("required", []):
            if req not in value:
                errs.append(f"{path}: missing required field {req!r}")
        props = s.get("properties", {})
        if s.get("additionalProperties") is False:
            for k in value:
                if k not in props:
                    errs.append(f"{path}: unexpected field {k!r}")
        for k, sub in props.items():
            if k in value:
                validate(value[k], sub, f"{path}.{k}", errs)
    if isinstance(value, list) and "items" in s:
        for i, item in enumerate(value):
            validate(item, s["items"], f"{path}[{i}]", errs)


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 2
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    totals = load_totals()
    if args[0] == "--all":
        records = REPO_ROOT / "records"
        if not records.is_dir():
            print(f"no records directory: {records}")
            return 1
        roots = sorted(p for p in records.iterdir() if p.is_dir())
    else:
        roots = [Path(a) for a in args]

    bad = 0
    for run in roots:
        print(f"== {run.name}")
        try:
            record = json.loads((run / "run.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"  FAIL cannot read run.json: {e}")
            bad += 1
            continue

        struct_errs = []
        validate(record, schema, "run.json", struct_errs)
        for e in struct_errs:
            print(f"  FAIL structure: {e}")
        print("  structure: FAIL" if struct_errs else "  structure: OK")

        try:
            errs, unver, comp = totals.check_run(run)
        except (OSError, json.JSONDecodeError, ValueError, TypeError, KeyError) as e:
            print(f"  FAIL arithmetic: {e.__class__.__name__}: {e}")
            bad += 1
            continue
        for e in errs:
            print(f"  FAIL arithmetic: {e}")
        for u in unver:
            print(f"  unverifiable: {u}")
        print(f"  computed summary: {json.dumps(comp, ensure_ascii=False)}")
        print("  arithmetic: FAIL" if errs else "  arithmetic: OK")
        bad += bool(struct_errs or errs)

    if bad:
        print(f"{bad} record(s) failed")
        return 1
    print("all records OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
