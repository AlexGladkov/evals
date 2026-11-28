#!/usr/bin/env python3
"""Build a static HTML comparison of the runs in records/.

Reads records/<run-id>/run.json and writes one HTML file: overall, category
and per-task bar charts plus a summary table. Only records that pass the
canonical validator (record/tools/totals.py) are charted — numbers come from
run.json, never recomputed or invented here; the graph never replaces the
record (record/README.md, section 9). A run that is invalid as an exam stays
on the graph, flagged in the legend, notes and table.

Usage:
  python3 record/tools/compare.py [records-dir] [-o out.html]
Defaults: records-dir "records", out "<records-dir>/comparison.html".

Exit 1 when no readable records were found.
"""
import argparse
import html
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import totals  # noqa: E402  — canonical record validator, same directory

PALETTE = ["#58a6ff", "#bc8cff", "#3fb950", "#f0883e", "#e3b341", "#f85149",
           "#db61a2", "#39c5cf"]
ID_RE = re.compile(r"^([ca])(\d+)$", re.IGNORECASE)

CSS = """
:root { color-scheme: dark; }
body { background:#0d1117; color:#e6edf3; font-family:-apple-system,'Segoe UI',Roboto,sans-serif;
       margin:0; padding:32px 40px 60px; max-width:1200px; margin-inline:auto; }
h1 { font-size:22px; margin:0 0 4px; }
.sub { color:#8b949e; font-size:14px; margin-bottom:24px; max-width:860px; line-height:1.5; }
h2 { font-size:16px; margin:34px 0 14px; color:#c9d1d9; }
.legend { display:flex; gap:22px; font-size:13px; margin:0 0 20px; flex-wrap:wrap; }
.legend span { display:inline-flex; align-items:center; gap:7px; color:#c9d1d9; }
.sw { width:14px; height:14px; border-radius:3px; display:inline-block; }
.row2 { display:grid; grid-template-columns:repeat(2,1fr); gap:26px; max-width:560px; }
.tasks { display:grid; grid-template-columns:repeat(auto-fill,minmax(225px,1fr)); gap:22px 26px; }
.block .t { font-size:13px; font-weight:600; margin-bottom:2px; }
.block .s { font-size:11.5px; color:#8b949e; margin-bottom:8px; min-height:15px; }
.chart { position:relative; height:130px; margin-top:14px;
         border-left:1px solid #21262d; border-bottom:1px solid #30363d; }
.chart .grid { position:absolute; left:0; right:0; height:1px; background:#1c2129; }
.bars { position:absolute; inset:0; display:flex; align-items:flex-end; }
.col { position:relative; flex:1; height:100%; }
.col .v { position:absolute; left:0; right:0; text-align:center; font-size:11px;
          color:#c9d1d9; margin-bottom:3px; line-height:1; z-index:1; }
.col .b { position:absolute; bottom:0; left:0; right:0; border-radius:1px 1px 0 0; }
.cap { font-size:11.5px; color:#8b949e; line-height:1.45; margin-top:6px; }
.big .col .v { font-size:13px; }
table { border-collapse:collapse; font-size:12.5px; margin:6px 0 0; }
th, td { padding:6px 10px; border-bottom:1px solid #21262d; text-align:right; white-space:nowrap; }
th { color:#8b949e; font-weight:600; font-size:11.5px; text-align:center; }
th.rowh, td.rowh { text-align:left; color:#c9d1d9; }
td.run { text-align:left; color:#e6edf3; font-weight:600; }
td.total { font-weight:600; }
.dim { color:#6e7681; }
.note { color:#8b949e; font-size:12.5px; line-height:1.55; margin-top:30px;
        border-top:1px solid #21262d; padding-top:14px; max-width:900px; }
"""


def id_key(tid):
    """Sort task ids C1..C5, A1..A5; unknown ids keep order at the end."""
    m = ID_RE.match(tid or "")
    if not m:
        return (2, 0, tid or "")
    return (0 if m.group(1).lower() == "c" else 1, int(m.group(2)), tid.upper())


def num(x):
    """A finite plain number, else None: JSON NaN/Infinity and oversized ints
    must render as "—", never as a wrong bar (totals cannot catch a NaN
    summary — every comparison with it is False) or a crash."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        return x if math.isfinite(x) else None
    except OverflowError:
        return None


def frac(blk):
    """"passed/total" fraction, or None when the block is absent/empty."""
    if not isinstance(blk, dict):
        return None
    p, t = num(blk.get("passed")), num(blk.get("total"))
    if p is None or t is None:
        return None
    return f"{p:g}/{t:g}"


def fracs(t):
    """"мех 8/9 · повед 6/7" for a task block, or "" when nothing to show."""
    return " · ".join(f"{k} {v}" for k, v in
                      (("мех", t.get("mech")), ("повед", t.get("beh"))) if v)


def fmt(v):
    """91.8 -> "91.8", 100.0 -> "100"; None -> "—"."""
    if v is None:
        return "—"
    s = f"{v:.1f}".rstrip("0").rstrip(".")
    return s or "0"


def esc(s):
    return html.escape(str(s), quote=True)


def extract(run_id, data):
    method = data.get("method") or {}
    assumed = False
    if not isinstance(method, dict):
        assumed = True
        print(f"compare: {run_id}: method is not an object, "
              "assumed a valid exam", file=sys.stderr)
        contam = {}
    elif "contamination" not in method:
        # No contamination block: assume a valid exam (the schema default),
        # but say so — the assumption must stay visible in the HTML too.
        assumed = True
        print(f"compare: {run_id}: no method.contamination block, "
              "assumed a valid exam", file=sys.stderr)
        contam = {}
    else:
        contam = method.get("contamination") or {}
    flag = contam.get("valid_as_exam")
    if flag is None or flag is True:
        valid = True
    elif flag is False:
        valid = False
    else:
        # A mis-typed flag must never chart a contaminated run as clean
        # (README section 9.2): chart it as "not an exam" and say so.
        valid = False
        print(f"compare: {run_id}: valid_as_exam is not a boolean ({flag!r}), "
              "charted as not an exam", file=sys.stderr)
    tasks = {}
    for t in data.get("tasks") or []:
        tid = t.get("id") if isinstance(t, dict) else None
        if not isinstance(tid, str) or not tid:
            continue
        key = tid.upper()
        if key in tasks:
            # The same task twice (language/attempt) is a data error: the
            # chart would show one score while summary counts both.
            raise ValueError(f"duplicate task id {tid!r}")
        tasks[key] = {
            "score": num(t.get("score_percent")),
            "mech": frac(t.get("mechanical")),
            "beh": frac(t.get("behaviour")),
        }
    model = data.get("model") or {}
    harness = data.get("harness") or {}
    summary = data.get("summary") or {}
    label = f"{model.get('declared') or '?'} · {harness.get('name') or '?'}"
    version = harness.get("version_declared") or harness.get("version_observed")
    if version:
        label += f" {version}"
    date = data.get("date")
    return {
        "run_id": run_id,
        "date": date if isinstance(date, str) else "",
        "label": label,
        "valid_as_exam": valid,
        "assumed": assumed,
        "tasks": tasks,
        "overall": num(summary.get("overall_percent")),
        "coding": num(summary.get("coding_percent")),
        "arch": num(summary.get("architecture_percent")),
    }


def load_runs(records_dir):
    """Read every record; return (runs, skipped, unverified).

    skipped: [(dir name, reason)] — a malformed run.json or a record
    totals.py rejects (section 9.1: only verified numbers are charted).
    unverified: [dir name] — totals accepted the record but could not
    machine-check the score formula ("unverifiable" is allowed by the
    record format, README section 3; the chart just says so).
    """
    runs, skipped, unverified = [], [], []
    for d in sorted(records_dir.iterdir()):
        rf = d / "run.json"
        if not d.is_dir() or not rf.is_file():
            continue
        try:
            data = json.loads(rf.read_text(encoding="utf-8"))
            run = extract(d.name, data)
            errs, unver, _comp = totals.check_run(d)
        except (OSError, ValueError, ArithmeticError, TypeError,
                KeyError, AttributeError) as e:
            reason = f"malformed run.json ({e.__class__.__name__}: {e})"
            skipped.append((d.name, reason))
            print(f"compare: skip {d.name}: {reason}", file=sys.stderr)
            continue
        if errs:
            skipped.append((d.name, f"fails record/tools/totals.py ({errs[0]})"))
            print(f"compare: skip {d.name}: {skipped[-1][1]}", file=sys.stderr)
            continue
        if unver:
            unverified.append(d.name)
            print(f"compare: {d.name}: score formula unverifiable by "
                  "totals.py, charted as-is", file=sys.stderr)
        runs.append(run)
    runs.sort(key=lambda r: (r["date"], r["run_id"]))
    return runs, skipped, unverified


def col(run, value, title):
    """One chart column: a proportional bar with the label anchored to its top."""
    if value is None:
        return '<div class="col"><div class="v" style="bottom:0">—</div></div>'
    h = max(0.0, min(100.0, float(value)))
    return (f'<div class="col">'
            f'<div class="v" style="bottom:{h:g}%">{fmt(value)}</div>'
            f'<div class="b" style="height:{h:g}%;background:{run["color"]}"'
            f' title="{esc(title)}"></div></div>')


def chart(runs, getter, titles):
    grid = "".join(f'<div class="grid" style="top:{p}%"></div>' for p in (0, 25, 50, 75))
    cols = "".join(col(r, getter(r), titles(r)) for r in runs)
    return f'<div class="chart">{grid}<div class="bars">{cols}</div></div>'


def block(runs, title, getter, titles, cls="block", style="", caps=None):
    s = f' style="{style}"' if style else ""
    cap = f'<div class="cap">{"".join(caps)}</div>' if caps else ""
    return (f'<div class="{cls}"{s}><div class="t">{title}</div>'
            f'<div class="s">в порядке прогонов 1 → {len(runs)}</div>'
            f'{chart(runs, getter, titles)}{cap}</div>')


def build_html(runs, all_task_ids, skipped, unverified):
    for i, r in enumerate(runs):
        r["color"] = PALETTE[i % len(PALETTE)]
    first, last = esc(runs[0]["date"] or "?"), esc(runs[-1]["date"] or "?")
    subtitle = (f"{len(runs)} прогон(ов), {first} … {last}. Числа — из run.json, "
                f"уже проверенных record/tools/totals.py; график не заменяет запись.")

    legend = []
    for r in runs:
        mark = "" if r["valid_as_exam"] else " · <b>не экзамен</b>"
        legend.append(f'<span><i class="sw" style="background:{r["color"]}"></i>'
                      f'{esc(r["label"])}{mark}</span>')

    def title_overall(r):
        extra = "" if r["valid_as_exam"] else " · не экзамен"
        return f'{r["run_id"]} · {r["date"]}{extra}'

    invalid = [r for r in runs if not r["valid_as_exam"]]
    notes = []
    assumed_runs = [r["run_id"] for r in runs if r.get("assumed")]
    if assumed_runs:
        names = ", ".join(f"<code>{esc(n)}</code>" for n in assumed_runs)
        notes.append(f'<div class="note">Сведения о загрязнении отсутствуют '
                     f'({names}) — отмечены как чистый экзамен по умолчанию; '
                     'заполните method.contamination в записи.</div>')
    if skipped:
        # A saved comparison.html must not look complete when records were
        # dropped: every skip is listed in the file itself, not only in stderr.
        items = "".join(f"<li><code>{esc(n)}</code> — {esc(r)}</li>" for n, r in skipped)
        notes.append(f'<div class="note">На график не попали '
                     f'(числа не подтверждены):<ul>{items}</ul></div>')
    if invalid:
        items = "".join(
            f"<li>{esc(r['run_id'])} — не экзамен "
            "(<code>valid_as_exam: false</code>): знание эталона завышает числа, "
            "с чистыми прогонами сравнивать нельзя.</li>" for r in invalid)
        notes.append(f'<div class="note"><ul>{items}</ul></div>')
    if unverified:
        names = ", ".join(f"<code>{esc(n)}</code>" for n in unverified)
        notes.append(f'<div class="note">Формула балла не проверяется '
                     f'totals.py автоматически (unverifiable): {names}. '
                     'Запись принимается по её score_formula.</div>')
    notes_html = "".join(notes)

    parts = [
        "<!DOCTYPE html>",
        '<html lang="ru">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>evals — сравнение {len(runs)} прогонов</title>",
        "<!-- Сгенерировано record/tools/compare.py; правила чисел — record/README.md, раздел 9. -->",
        f"<style>{CSS}</style>",
        "</head>",
        "<body>",
        f"<h1>evals: сравнение {len(runs)} прогонов</h1>",
        f'<div class="sub">{subtitle}</div>',
        f'<div class="legend">{"".join(legend)}</div>',
        "<h2>Итог</h2>",
        block(runs, "Общий балл", lambda r: r["overall"], title_overall,
              cls="block big", style="max-width:800px"),
    ]

    parts += ["<h2>Категории</h2>", '<div class="row2">']
    parts.append(block(runs, "Кодинг C1–C5", lambda r: r["coding"], title_overall))
    parts.append(block(runs, "Архитектура A1–A5", lambda r: r["arch"], title_overall))
    parts.append("</div>")

    parts += ["<h2>Задачи</h2>", '<div class="tasks">']
    for tid in sorted(all_task_ids, key=id_key):
        def title_task(r, tid=tid):
            extra = "" if r["valid_as_exam"] else " · не экзамен"
            return f'{r["run_id"]}{extra}: {fracs(r["tasks"].get(tid) or {}) or "нет данных"}'
        caps = []
        for r in runs:
            f = fracs(r["tasks"].get(tid) or {})
            if f:
                extra = " · не экзамен" if not r["valid_as_exam"] else ""
                caps.append(f'{esc(r["run_id"])}{extra}: {esc(f)}<br>')
        parts.append(block(runs, esc(tid),
                           lambda r, tid=tid: (r["tasks"].get(tid) or {}).get("score"),
                           title_task, caps=caps))
    parts.append("</div>")

    rows = []
    head_tasks = "".join(f"<th>{esc(t)}</th>" for t in sorted(all_task_ids, key=id_key))
    rows.append(f"<tr><th class='rowh'>Прогон</th>{head_tasks}"
                "<th>Кодинг</th><th>Архитектура</th><th>Итог</th></tr>")
    for i, r in enumerate(runs):
        cells = []
        for t in sorted(all_task_ids, key=id_key):
            v = (r["tasks"].get(t) or {}).get("score")
            cells.append(f'<td class="{"" if v is not None else "dim"}">{fmt(v)}</td>')
        sw = f'<i class="sw" style="background:{r["color"]}"></i> '
        mark = "" if r["valid_as_exam"] else ' <span class="dim">не экзамен</span>'
        rows.append(
            f'<tr><td class="run rowh">{sw}{esc(r["run_id"])}{mark}</td>{"".join(cells)}'
            f"<td>{fmt(r['coding'])}</td><td>{fmt(r['arch'])}</td>"
            f"<td class='total'>{fmt(r['overall'])}</td></tr>")
    parts += ["<h2>Таблица</h2>", "<table>", "".join(rows), "</table>"]

    parts += [
        notes_html,
        '<div class="note">График не заменяет запись: спор о числе решается '
        "run.json и artifacts/, а не картинкой. Прогоны с разным состоянием "
        "харнеса (правила, скиллы, тулчейн, фикстура) сравнивать нельзя. "
        "Правила чисел — record/README.md, раздел 9; файл пересобирается "
        "record/tools/compare.py.</div>",
        "</body>",
        "</html>",
    ]
    return "\n".join(p for p in parts if p != "") + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("records", nargs="?", default="records",
                    help="records directory (default records/)")
    ap.add_argument("-o", "--out", default="",
                    help="output HTML (default <records>/comparison.html)")
    args = ap.parse_args()

    records_dir = Path(args.records)
    if not records_dir.is_dir():
        print(f"compare: no records directory: {records_dir}", file=sys.stderr)
        return 2
    runs, skipped, unverified = load_runs(records_dir)
    if not runs:
        if skipped:
            print(f"compare: no chartable records under {records_dir} "
                  f"({len(skipped)} rejected, see messages above)", file=sys.stderr)
        else:
            print(f"compare: no readable run.json under {records_dir}", file=sys.stderr)
        return 1

    all_task_ids = sorted({t for r in runs for t in r["tasks"]}, key=id_key)
    out = Path(args.out) if args.out else records_dir / "comparison.html"
    try:
        out.write_text(build_html(runs, all_task_ids, skipped, unverified),
                       encoding="utf-8")
    except OSError as e:
        print(f"compare: cannot write {out}: {e}", file=sys.stderr)
        return 2
    print(f"wrote {out}: {len(runs)} run(s), {len(all_task_ids)} task(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
