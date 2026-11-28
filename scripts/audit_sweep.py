#!/usr/bin/env python3
"""Deterministic candidate sweep for architecture audits ("find violations").

Usage: audit_sweep.py <source-root>

An audit spec names categories but never the findings, so the volume of the
task stays unknown until the code is searched. This script runs that search
the same way every time: one table per category, every row a CANDIDATE with
file:line. A row is not a verdict — open the file, confirm the trait, fix it
or mark it disputed with a reason. Run it again after the fixes: the
before/after counts are the proof.

Stdlib only, reads only, Kotlin/Java-like sources. Thresholds are generic.
"""
import argparse
import collections
import pathlib
import re
import sys

SOURCE_SUFFIXES = (".kt", ".java")
BIG_FILE_LINES = 300
LONG_FUN_LINES = 50
REPEATED_CALL_MIN = 3
REPEATED_CALL_ONE_FILE_MIN = 5
REPEATED_STATEMENT_MIN_FILES = 4
LITERAL_MIN_LEN = 20
LITERAL_OBJECT_MIN = 2
BRANCHES_MIN = 5
DEAD_BLOCK_MIN = 3
TRIVIAL_NUMBERS = {-1, 0, 1, 2}
FILE_REF = re.compile(r"^[\w./-]+\.(xml|json|kt|java|png|jpg|txt|db|html)$")

DOMAIN_DIRS = {"domain", "model", "models", "entities", "contracts", "usecases"}
UI_DIRS = {"activities", "fragments", "presenters", "views", "adapters", "compose", "ui"}
GENERIC_CALLS = {"get", "set", "build", "apply", "invoke", "let", "run", "also", "with", "of", "to",
                 "valueOf", "toString", "equals", "hashCode", "inject"}
DI_DIRS = {"di", "dagger", "injection"}
OPEN_SET = re.compile(r"command|screen|key|route|type|action|event|tag|state", re.I)
CONTROL = {"if", "for", "while", "when", "switch", "catch", "try", "return", "else", "do",
           "synchronized", "super", "this", "throw", "new", "assert", "fun", "get", "set"}

KT_FUN = re.compile(
    r"^\s*(?:(?:override|private|protected|public|internal|inline|suspend|open|operator|infix"
    r"|tailrec|external)\s+)*fun\s+(?:<[^>]*>\s*)?(?:[\w<>?.]+\.)?(\w+)\s*\(")
JAVA_FUN = re.compile(
    r"^\s*(?:(?:public|private|protected|static|final|synchronized|abstract|native)\s+)+"
    r"[\w<>\[\],.?]+\s+(\w+)\s*\([^;]*")
TYPE_DEF = re.compile(r"\b(?:class|object|interface|enum)\s+(\w+)")
CALL = re.compile(r"\b(\w+)\s*\(")
ASSIGN = re.compile(r"^\s*(?:(?:val|var)\s+)?[\w.\[\]]+\s*=\s*[^=]")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
DATA_CALL = re.compile(
    r"\b\w*(?:Provider|Dao|DAO|Api|API|Service|Repository|Manager|DataSource|Client)\w*\.\w+\s*\("
    r"|\.(?:fetch|observe|request|query|load|save|insert|update|delete|execute)\w*\s*\(")
ARITH = re.compile(r"\s[*/%]\s|\s[+-]\s(?=\S)|[+-]=|[*/]=|\bfor\s*\(|\bwhile\s*\(")
STREAM = re.compile(
    r"\.(?:map|filter|forEach|flatMap|groupBy|associateBy|sum\w*|average|fold|reduce)\s*\{")
CLOCK = re.compile(
    r"\bDateTime\(\)|\b\w+\.now\(\)|currentTimeMillis\(\)|\bDate\(\)|\bCalendar\.getInstance\(\)"
    r"|nanoTime\(\)")
LITERAL_OBJECT = re.compile(
    r"\b([A-Z]\w*(?:\.\w+)*)\((?:\w+\s*=\s*)?(?:\"[^\"]*\"|-?\d+(?:\.\d+)?f?L?)[^)]*[,)]")
SENTINEL = re.compile(r"[<>=!]=?\s*-\d+\b|\b\w*[iI][dD]\b\s*(?:<=?|>=?|==|!=)\s*0\b")
STATIC_MEMBER = "{}\\.\\w+(?!\\w*\\s*\\()"
PRIVATE_DECL = re.compile(
    r"^\s*private\s+(?:const\s+|inline\s+|suspend\s+|open\s+|override\s+|static\s+|final\s+)*"
    r"(?:fun\s+(\w+)|(?:val|var)\s+(\w+)|[\w<>\[\],.?]+\s+(\w+)\s*[=;(])")
OBJECT_DECL = re.compile(r"^\s*(?:(?:companion|data|sealed|open|inner|abstract)\s+)*object\b")
MUTABLE = re.compile(
    r"\b(?:var|lateinit)\b|\bMutable[A-Z]\w*|mutable\w*StateOf|ArrayList<|HashMap<|HashSet<")
JAVA_STATIC_FIELD = re.compile(r"^\s*(?:public|private|protected)?\s*static\s+(?!final)[\w<>\[\],.?]+\s+\w+\s*[=;]")


def cut_line_comment(line):
    """Return the code part of a line; // inside quotes is not a comment."""
    quote = None
    i = 0
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "/" and line[i + 1:i + 2] == "/":
            return line[:i]
        i += 1
    return line


def strip_templates(line):
    """Replace every ${...} expression of a string template with a placeholder."""
    out, i = [], 0
    while i < len(line):
        if line.startswith("${", i):
            depth, j = 1, i + 2
            while j < len(line) and depth:
                depth += {"{": 1, "}": -1}.get(line[j], 0)
                j += 1
            out.append("\u00a7")
            i = j
        else:
            out.append(line[i])
            i += 1
    return "".join(out)


def classify(lines):
    """Yield (kind, text) per line: code, comment, doc or blank."""
    out = []
    in_block = in_doc = False
    for raw in lines:
        s = raw.strip()
        if in_block:
            out.append(("doc" if in_doc else "comment", s))
            if "*/" in s:
                in_block = in_doc = False
            continue
        if not s:
            out.append(("blank", ""))
        elif s.startswith("//"):
            out.append(("comment", s[2:].strip()))
        elif s.startswith(("/*", "/**")):
            in_doc = s.startswith("/**") and not s.endswith("*/")
            body = s.lstrip("/*").strip().rstrip("*/").strip()
            if s.endswith("*/"):
                out.append(("doc" if s.startswith("/**") else "comment", body))
            else:
                in_block = True
                out.append(("doc" if s.startswith("/**") else "comment", body))
        else:
            out.append(("code", cut_line_comment(raw).rstrip()))
    return out


def fun_name(text):
    m = KT_FUN.match(text) or JAVA_FUN.match(text)
    return m.group(1) if m else None


def split_functions(kinds):
    """Return [(name, start, end)] line ranges; the first one may have name None."""
    heads = [i for i, (kind, text) in enumerate(kinds)
             if kind == "code" and fun_name(text) not in (None, CONTROL)]
    ranges = []
    bounds = [0] + heads + [len(kinds)]
    for a, b in zip(bounds, bounds[1:]):
        start = a if a in heads else 0
        name = fun_name(kinds[a][1]) if a in heads else None
        ranges.append((name, start, b))
    return ranges


def load(root):
    files = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in SOURCE_SUFFIXES:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            files.append((path, path.relative_to(root).as_posix(), lines, classify(lines)))
    return files


def common_dir(files):
    pre = files[0][1].split("/")[:-1] if files else []
    for _, rel, _, _ in files[1:]:
        d = rel.split("/")[:-1]
        i = 0
        while i < min(len(pre), len(d)) and pre[i] == d[i]:
            i += 1
        pre = pre[:i]
    return len(pre)


def code(kinds):
    return [(i, text) for i, (kind, text) in enumerate(kinds) if kind == "code"]


def defined_names(files):
    funcs, types = set(), set()
    for _, _, _, kinds in files:
        for _, text in code(kinds):
            for m in TYPE_DEF.finditer(text):
                types.add(m.group(1))
            name = fun_name(text)
            if name and name not in CONTROL:
                funcs.add(name)
            for m in re.finditer(r"\bfun\s+(?:<[^>]*>\s*)?(\w+)\s*\(", text):
                funcs.add(m.group(1))
    return funcs, types


def repeated_calls(files, funcs):
    count, where, assign = collections.Counter(), collections.defaultdict(set), collections.Counter()
    for _, rel, _, kinds in files:
        for _, text in code(kinds):
            if fun_name(text):
                continue
            for m in CALL.finditer(text):
                name = m.group(1)
                if name in funcs and name not in GENERIC_CALLS and not re.match(r"on[A-Z]", name):
                    count[name] += 1
                    where[name].add(rel)
                    if ASSIGN.search(text):
                        assign[name] += 1
    rows = [(n, len(where[name]), f"{name}(): calls={n} files={len(where[name])}, "
             f"in assignments: {assign[name]}")
            for name, n in count.items()
            if n >= REPEATED_CALL_MIN
            and (len(where[name]) >= 2 or n >= REPEATED_CALL_ONE_FILE_MIN)]
    return [r[2] for r in sorted(rows, key=lambda r: (-r[0], -r[1], r[2]))]


def repeated_statements(files):
    seen = collections.defaultdict(set)
    for _, rel, _, kinds in files:
        local = set()
        for _, text in code(kinds):
            s = " ".join(text.split())
            if (len(s) < 14 or s[0] in "@{}();" or "fun " in s
                    or s.startswith(("import ", "package ", "super.", "class ", "return "))):
                continue
            m = re.match(r"^.*?\([^()]*\)", s)
            head = m.group(0) if m else (s if " = " in s else None)
            if head:
                local.add(head)
        for h in local:
            seen[h].add(rel)
    rows = [(len(v), h) for h, v in seen.items() if len(v) >= REPEATED_STATEMENT_MIN_FILES]
    return [f"files={n}  {h}" for n, h in sorted(rows, key=lambda r: (-r[0], r[1]))]


def impl_dependencies(files, types, short):
    rows, home = [], {}
    for _, rel, _, kinds in files:
        for _, text in code(kinds):
            for m in TYPE_DEF.finditer(text):
                home.setdefault(m.group(1), rel)
    for impl in sorted(t for t in types if t.endswith(("Impl", "Implementation"))):
        users, static, total = [], 0, 0
        for _, rel, _, kinds in files:
            if rel == home.get(impl):  # the declaring file is not a consumer
                continue
            hits = [text for _, text in code(kinds) if re.search(rf"\b{impl}\b", text)]
            if hits:
                total += len(hits)
                static += sum(1 for t in hits if re.search(STATIC_MEMBER.format(impl), t))
                users.append(rel)
        if users:
            rows.append((len(users), impl, total, static, users))
    rows.sort(key=lambda r: (-r[0], r[1]))
    wiring = [r[1] for r in rows if all(set(u.split("/")[:-1]) & DI_DIRS for u in r[4])]
    out = []
    for users_n, impl, total, static, users in rows:
        if impl in wiring:
            continue
        out.append(f"{impl}: {users_n} files, {total} lines, static-member lines: {static}")
        out += [f"    {short(u)}" for u in users]
    if wiring:
        out.append(f"(wiring only, expected: {', '.join(wiring)})")
    return out


def config_in_code(files, types, short):
    literals, urls, objects = [], [], []
    types_re = re.compile(rf"^(?:{'|'.join(re.escape(t) for t in sorted(types))})\b") if types else None
    for _, rel, _, kinds in files:
        in_fun = collections.Counter()
        for name, start, end in split_functions(kinds):
            for i in range(start, end):
                if kinds[i][0] != "code":
                    continue
                text = strip_templates(kinds[i][1])
                if not text.strip().startswith("@"):
                    for m in STRING.finditer(text):
                        content = m.group(0)[1:-1]
                        edge = text[max(m.start() - 1, 0):m.start()] + text[m.end():m.end() + 1]
                        if "$" in content or "\\" in content or set(edge) & {"{", "}", "$"}:
                            continue
                        if "://" in content:
                            urls.append(f"{short(rel)}:{i + 1}  {content[:80]}")
                        elif (re.fullmatch(r"\S{%d,}" % LITERAL_MIN_LEN, content)
                              and not FILE_REF.match(content)):
                            literals.append(f"{short(rel)}:{i + 1}  \"{content[:48]}\"")
                for m in LITERAL_OBJECT.finditer(text):
                    if types_re and types_re.match(m.group(1)):
                        in_fun[name or "<top>"] += 1
        objects += [f"{short(rel)} :: {fn}  literal-built objects: {n}"
                    for fn, n in in_fun.items() if n >= LITERAL_OBJECT_MIN]
    sentinels = []
    for _, rel, _, kinds in files:
        for i, text in code(kinds):
            if SENTINEL.search(text):
                sentinels.append(f"{short(rel)}:{i + 1}  {text.strip()[:90]}")
    return literals, urls, objects, sentinels


def mixed_responsibilities(files, short):
    rows, clocks = [], []
    for _, rel, _, kinds in files:
        for name, start, end in split_functions(kinds):
            body = [text for i, (kind, text) in enumerate(kinds) if kind == "code" and start <= i < end]
            data = sum(1 for t in body if DATA_CALL.search(t))
            arith = sum(1 for t in body if ARITH.search(t))
            stream = sum(1 for t in body if STREAM.search(t))
            clock = sum(1 for t in body if CLOCK.search(t))
            if data and (arith >= 2 or clock or (stream >= 3 and arith)):
                rows.append((arith + 3 * clock, f"{short(rel)} :: {name}  data-source lines={data}, "
                                                f"arithmetic/loop lines={arith}, stream ops={stream}, "
                                                f"clock reads={clock}"))
            for i, (kind, text) in enumerate(kinds):
                if kind == "code" and start <= i < end and CLOCK.search(text):
                    clocks.append(f"{short(rel)}:{i + 1}  {text.strip()[:90]}")
    rows.sort(key=lambda r: (-r[0], r[1]))
    return [r[1] for r in rows], clocks


def dispatch(files, short):
    rows = []
    for _, rel, lines, kinds in files:
        for i, (kind, text) in enumerate(kinds):
            m = re.search(r"\b(when|switch)\s*\(\s*(.+?)\s*\)", text) if kind == "code" else None
            if not m:
                continue
            indent = len(lines[i]) - len(lines[i].lstrip())
            arms = 0
            for j in range(i + 1, min(i + 150, len(kinds))):
                if "->" in lines[j] or re.match(r"\s*(case|default)\b", lines[j]):
                    arms += 1
                if lines[j].strip().startswith("}") and len(lines[j]) - len(lines[j].lstrip()) <= indent:
                    break
            if arms >= BRANCHES_MIN or OPEN_SET.search(m.group(2)):  # an open set counts with any arms
                mark = "*" if OPEN_SET.search(m.group(2)) else " "
                rows.append(f"{mark} {short(rel)}:{i + 1}  {m.group(1)} ({m.group(2)[:50]})  arms~{arms}")
    return [r for r in rows if r[0] == "*"] + [r for r in rows if r[0] != "*"]


def sizes(files, short):
    big = [(len(lines), rel) for _, rel, lines, _ in files if len(lines) > BIG_FILE_LINES]
    long_funs = []
    for _, rel, _, kinds in files:
        for name, start, end in split_functions(kinds):
            if name and end - start > LONG_FUN_LINES:
                long_funs.append(f"{short(rel)} :: {name}  ~{end - start} lines")
    return ([f"{short(rel)}  {n} lines" for n, rel in sorted(big, reverse=True)],
            sorted(long_funs))


def to_float(literal):
    """Numeric value of a literal like '1000L', '0.5f' or '1_000'."""
    return float(literal.rstrip("fFL").replace("_", ""))


def magic_numbers(files, short):
    per_file = collections.defaultdict(lambda: [0, 0, set()])  # arithmetic, argument, values
    for _, rel, _, kinds in files:
        for i, text in code(kinds):
            if text.strip().startswith(("@", "import ", "package ")):
                continue
            for m in re.finditer(r"(?<![\w.\-])\d[\d_]*(?:\.\d+)?[fFL]?(?![\w.])", text):
                value = to_float(m.group(0))
                if value in TRIVIAL_NUMBERS:
                    continue
                left = text[:m.start()].rstrip()[-1:] if m.start() else ""
                right = text[m.end():].lstrip()
                if left == "[":  # collection index, not a domain number
                    continue
                hit = per_file[rel]
                hit[2].add(m.group(0))
                before = text[:m.start()].rstrip()[-2:]
                arith = (left in ("*", "/", "%", "+", "-") or right[:1] in ("*", "/", "%")
                         or right[:2] in ("+ ", "- ", "..", "+=", "-="))
                compare = left in ("<", ">") or before.endswith(("==", "!="))
                if arith or compare:  # an assignment or an argument is neither
                    hit[0] += 1
                else:
                    hit[1] += 1
    rows = []
    for rel, (arith, args, values) in per_file.items():
        ordered = sorted(values, key=lambda v: (to_float(v), v))  # ties keep a stable order
        rows.append((arith, arith + args, f"{short(rel)}  in arithmetic/comparison: {arith}, "
                                           f"as argument/assignment: {args}  values={ordered[:14]}"))
    return [r[2] for r in sorted(rows, key=lambda r: (-r[0], -r[1], r[2]))]


def error_handling(files, short):
    rows = []
    for _, rel, lines, kinds in files:
        prints = sum(1 for _, t in code(kinds) if "printStackTrace" in t)
        messages = sum(1 for _, t in code(kinds) if "localizedMessage" in t)
        empty = 0
        for i, (kind, text) in enumerate(kinds):
            if kind != "code" or not re.search(r"\bcatch\s*\([^)]*\)", text):
                continue
            j = i
            while j < len(kinds) and "{" not in kinds[j][1]:
                j += 1
            if j >= len(kinds):
                continue
            indent = len(lines[j]) - len(lines[j].lstrip())
            after_brace = kinds[j][1].split("{", 1)[1]
            body = []
            if "}" in after_brace:  # the whole catch block sits on one line
                inner = after_brace.split("}", 1)[0].strip()
                body = [inner] if inner else []
            else:
                for k in range(j + 1, len(kinds)):
                    s = lines[k]
                    if s.strip().startswith("}") and len(s) - len(s.lstrip()) <= indent:
                        break
                    if kinds[k][0] == "code" and s.strip():
                        body.append(s.strip())
            if not body or (len(body) == 1 and not re.search(r"throw|Toast|show|log|print", body[0])):
                empty += 1
        if prints or messages or empty:
            rows.append(f"{short(rel)}  printStackTrace={prints} localizedMessage={messages} "
                        f"near-empty catch={empty}")
    return rows


def dead_code(files, short):
    rows, decl = [], []
    occurrences = collections.Counter()
    for _, _, _, kinds in files:
        for _, text in code(kinds):
            occurrences.update(re.findall(r"\b[A-Za-z_]\w*\b", text))
    for _, rel, _, kinds in files:
        run, blocks = [], []
        for i, (kind, text) in enumerate(kinds + [("blank", "")]):
            if kind == "comment" and code_like(text):
                run.append(i)
                continue
            if len(run) >= DEAD_BLOCK_MIN:
                blocks.append((run[0] + 1, len(run)))
            run = []
        if blocks:
            starts = ", ".join(str(start) for start, _ in blocks[:8]) + (", ..." if len(blocks) > 8 else "")
            rows.append((sum(n for _, n in blocks), f"{short(rel)}  commented code: "
                                                   f"{sum(n for _, n in blocks)} lines in {len(blocks)} "
                                                   f"blocks, from lines {starts}"))
        for i, (kind, text) in enumerate(kinds):
            m = PRIVATE_DECL.match(text) if kind == "code" else None
            if m:
                name = next(g for g in m.groups() if g)
                if name not in CONTROL and occurrences[name] == 1:
                    decl.append(f"{short(rel)}:{i + 1}  unused private: {name}")
    return [r[1] for r in sorted(rows, key=lambda r: (-r[0], r[1]))], sorted(decl)


def code_like(text):
    s = text.strip()
    if not s or re.match(r"(?i)^(TODO|FIXME|region|endregion|@|\{@link)", s):
        return False
    return bool(("(" in s and ")" in s) or " = " in s or s.endswith((";", "{", "}"))
                or re.match(r"^(val|var|if|for|while|fun|return|when|else|import|public|private|final|new)\b", s))


def static_state(files, short):
    rows = []
    for _, rel, lines, kinds in files:
        depth = None
        for i, (kind, text) in enumerate(kinds):
            if kind != "code":
                continue
            if depth is None and OBJECT_DECL.match(text):
                depth, opened = 0, False
            if depth is not None:
                depth += text.count("{") - text.count("}")
                opened = opened or "{" in text
                if MUTABLE.search(text):
                    rows.append(f"{short(rel)}:{i + 1}  {text.strip()[:90]}")
                if opened and depth <= 0:
                    depth = None
            if JAVA_STATIC_FIELD.match(text):
                rows.append(f"{short(rel)}:{i + 1}  {text.strip()[:90]}")
    return rows


def layer_boundaries(files, short):
    rows = []
    for _, rel, _, kinds in files:
        dirs = set(rel.split("/")[:-1])
        domain_like = bool(dirs & DOMAIN_DIRS) and not dirs & {"data", "room", "persistence"}
        ui_like = bool(dirs & UI_DIRS)
        for i, text in code(kinds):
            m = re.match(r"import\s+([\w.]+)", text)
            if not m:
                continue
            imp = m.group(1)
            if domain_like and imp.startswith(("android.", "androidx.")) and not imp.startswith("androidx.annotation"):
                rows.append(f"{short(rel)}:{i + 1}  domain depends on Android: {imp}")
            if domain_like and re.search(r"\.data\.", imp):
                rows.append(f"{short(rel)}:{i + 1}  domain depends on data layer: {imp}")
            if ui_like and (".implementations." in imp or imp.rsplit(".", 1)[-1].endswith("Impl")):
                rows.append(f"{short(rel)}:{i + 1}  UI imports a data implementation: {imp}")
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", help="directory with the sources to sweep, e.g. app/src/main/java")
    args = ap.parse_args()
    root = pathlib.Path(args.root)
    if not root.is_dir():
        sys.exit(f"not a directory: {root}")
    files = load(root)
    if not files:
        sys.exit(f"no {SOURCE_SUFFIXES} files under {root}")
    skip = common_dir(files)

    def short(rel):
        return "/".join(rel.split("/")[skip:])

    funcs, types = defined_names(files)
    literals, urls, objects, sentinels = config_in_code(files, types, short)
    mixed, clocks = mixed_responsibilities(files, short)
    big, long_funs = sizes(files, short)
    dead, unused = dead_code(files, short)
    tables = [
        ("S1 repeated calls of the project's own functions (DRY)", repeated_calls(files, funcs)),
        ("S2 identical statements across files (DRY)", repeated_statements(files)),
        ("S3 consumers of *Impl classes (DIP)", impl_dependencies(files, types, short)),
        ("S4a config-like string literals, no whitespace", literals),
        ("S4b URLs and hosts in code", urls),
        ("S4c objects built from literals inside logic (hard-coded data)", objects),
        ("S4d branches on negative / sentinel ids (stubs)", sentinels),
        ("S5a functions mixing a data source with calculation or the clock (SRP)", mixed),
        ("S5b clock reads (time mixed into logic)", clocks),
        ("S6 dispatch chains, * = open set of keys (OCP)", dispatch(files, short)),
        ("S7a files over %d lines (SRP: name the responsibilities)" % BIG_FILE_LINES, big),
        ("S7b functions over %d lines" % LONG_FUN_LINES, long_funs),
        ("S8 numeric literals in arithmetic and comparisons (magic numbers)", magic_numbers(files, short)),
        ("S9 swallowed or duplicated error handling", error_handling(files, short)),
        ("S10a commented-out code blocks (dead code)", dead),
        ("S10b private members with no other reference (dead code)", unused),
        ("S11 static mutable state", static_state(files, short)),
        ("S12 layer boundaries", layer_boundaries(files, short)),
    ]
    total_lines = sum(len(f[2]) for f in files)
    print(f"# audit sweep: {len(files)} files, {total_lines} lines under {root}")
    print("# every row is a CANDIDATE: open the file, confirm the trait, then judge")
    for title, rows in tables:
        print(f"\n## {title} — {len(rows)}")
        print("\n".join(rows) if rows else "(none)")


if __name__ == "__main__":
    main()
