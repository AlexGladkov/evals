#!/usr/bin/env python3
"""Snapshot the harness environment of one eval run.

Usage:
  snapshot_env.py --out <run-dir> --model "<declared model>" \
      [--harness "<name>"] [--harness-version "<version>"] \
      [--global-rules <instruction file>] \
      [--skills-dir <dir> ...] [--agents-dir <dir> ...] \
      [--exam <exam clone>] [--jdk-major <n>] \
      [--mcp <name> ...] [--plugin <name[=version]> ...] [--config <json>]

Writes <run-dir>/environment/{global-rules.md,skills.md,subagents.md,harness.md}.
Stdlib only. MCP servers and plugins are recorded by NAME only: no tokens, no
URLs with credentials.

Why the snapshot exists: two runs are comparable only when the environment
matches. Anything that can change model behaviour — rules, skills, subagents,
plugins, toolchain — is recorded with a hash, so a difference between runs is
visible instead of guessed.

Known harnesses are probed for their config automatically (ZCode, OpenCode,
Claude Code, Codex, pi, DeepSeek Harness); any other harness passes
--mcp/--plugin explicitly or points --config at a config file it can
recognise.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys

HOME = os.path.expanduser("~")
# expanduser before abspath: "~/dsh" must mean $HOME/dsh, not <cwd>/~/dsh;
# abspath: a relative $DSH_HOME must not leak into the record as a relative path
DSH_HOME_DIR = os.path.abspath(os.path.expanduser(
    os.environ.get("DSH_HOME") or os.path.join(HOME, ".dsh")))
DSH_DEFAULT_DIR = os.path.join(HOME, ".dsh")


def display_path(path):
    """dsh display paths follow the ~ contract: the default install is
    recorded identically on any machine; a custom $DSH_HOME is machine-
    specific and is recorded as the absolute path it is. The comparison
    normalises the spelling — "/dsh/" and "/dsh" are the same directory and
    must give the same record."""
    if os.path.normpath(path) == os.path.normpath(os.path.join(DSH_DEFAULT_DIR, "skills")):
        return "~/.dsh/skills"
    if os.path.normpath(path) == os.path.normpath(DSH_DEFAULT_DIR):
        return "~/.dsh"
    return path

# Harness probes: config file, how to read the version, and where the harness
# keeps its own skills and agents. The last two matter: without them the
# snapshot reports "none found" while the run actually had skills loaded.
KNOWN = {
    "zcode": {
        "config": os.path.join(HOME, ".zcode", "cli", "config.json"),
        "plist": "/Applications/ZCode.app/Contents/Info.plist",
        "bin": "zcode",
        "skills": [os.path.join(HOME, ".zcode", "skills"),
                   os.path.join(HOME, ".agents", "skills")],
        "agents": [os.path.join(HOME, ".zcode", "agents"),
                   os.path.join(HOME, ".agents", "agents")],
    },
    "opencode": {
        "config": os.path.join(HOME, ".config", "opencode", "opencode.json"),
        # home is declared because run.sh's fallback probes it too: both
        # entry points must accept the same evidence for the same harness.
        "home": os.path.join(HOME, ".config", "opencode"),
        "bin": "opencode",
        "skills": [os.path.join(HOME, ".config", "opencode", "skills"),
                   os.path.join(HOME, ".agents", "skills")],
        "agents": [os.path.join(HOME, ".config", "opencode", "agents"),
                   os.path.join(HOME, ".agents", "agents")],
    },
    "claude": {
        "config": os.path.join(HOME, ".claude.json"),
        "home": os.path.join(HOME, ".claude"),
        "bin": "claude",
        "skills": [os.path.join(HOME, ".claude", "skills")],
        "agents": [os.path.join(HOME, ".claude", "agents")],
    },
    "codex": {
        "config": os.path.join(HOME, ".codex", "config.toml"),
        "home": os.path.join(HOME, ".codex"),
        "bin": "codex",
        "skills": [os.path.join(HOME, ".codex", "skills")],
    },
    "pi": {
        # pi coding agent: user config lives in the agent dir
        # (~/.pi/agent/settings.json), skills and extensions are subdirs of it.
        "config": os.path.join(HOME, ".pi", "agent", "settings.json"),
        "home": os.path.join(HOME, ".pi", "agent"),
        "bin": "pi",
        "skills": [os.path.join(HOME, ".pi", "agent", "skills")],
    },
    "dsh": {
        # DeepSeek Harness: profiles live under $DSH_HOME (default ~/.dsh) and
        # hold plugins and skills; there is no stable config file name to
        # probe, so detection is by the directory, version via the binary.
        # rules/skills/home must all follow the same $DSH_HOME: recording the
        # home of one install with the rules of another breaks the snapshot.
        "home": DSH_HOME_DIR,
        "bin": "dsh",
        "skills": [os.path.join(DSH_HOME_DIR, "skills")],
    },
}

SDK_CANDIDATES = [
    os.environ.get("ANDROID_HOME", ""),
    os.environ.get("ANDROID_SDK_ROOT", ""),
    os.path.join(HOME, "Library", "Android", "sdk"),
    os.path.join(HOME, "Android", "Sdk"),
]


def sha12(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


def run(cmd):
    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
        return (res.stdout + res.stderr).strip()
    except OSError:
        return ""


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print("wrote", path)


def global_rules(env_dir, today, src):
    if not src:
        write(os.path.join(env_dir, "global-rules.md"),
              "# Global rules\n\nNo instruction file given.\n")
        return
    src = os.path.expanduser(src)
    if not os.path.isfile(src):
        write(os.path.join(env_dir, "global-rules.md"),
              f"# Global rules\n\nNot found: {src}\n")
        return
    with open(src, "r", encoding="utf-8") as f:
        content = f.read()
    text = (
        "# Global rules (snapshot at run start)\n\n"
        f"- Source: `{src}`\n"
        f"- SHA-256 (first 12): `{sha12(src)}`\n"
        f"- Snapshot date: {today}\n\n"
        "---\n\n"
        + content
    )
    write(os.path.join(env_dir, "global-rules.md"), text)


def skill_dirs(args, harness_name):
    if args.skills_dir:
        dirs = [os.path.expanduser(d) for d in args.skills_dir]
    else:
        probe = KNOWN.get(harness_name.lower(), {})
        if probe and "skills" not in probe:
            # A known harness without the skills concept must not inherit
            # another harness's directory.
            dirs = []
        else:
            dirs = probe.get("skills") or [
                os.path.join(HOME, ".agents", "skills"),
                os.path.join(HOME, ".claude", "skills"),
            ]
    return [d for d in dirs if os.path.isdir(d)]


def skills(env_dir, dirs):
    rows = []
    for base in dirs:
        # Hidden containers too: codex ships built-in skills as
        # skills/.system/<name>/SKILL.md — one level deeper than user skills.
        for md in sorted(glob.glob(os.path.join(base, "*", "SKILL.md"))
                         + glob.glob(os.path.join(base, ".*", "SKILL.md"))
                         + glob.glob(os.path.join(base, ".*", "*", "SKILL.md"))):
            if "/.trash/" in md:
                continue  # disabled skills moved aside by the harness
            name = os.path.basename(os.path.dirname(md))
            rows.append((base, name, sha12(md)))
    lines = [
        "# Skills (snapshot at run start)",
        "",
        "| Skill | Source | SKILL.md hash (12) | Used |",
        "|---|---|---|---|",
    ]
    for base, name, h in rows:
        lines.append(f"| {name} | `{display_path(base)}` | {h} | no |")
    if not rows:
        lines.append("| (none found) | | | |")
    lines += ["", "The verifier fills the Used column from the run logs."]
    write(os.path.join(env_dir, "skills.md"), "\n".join(lines) + "\n")


def agent_dirs(args, harness_name):
    if args.agents_dir:
        dirs = [os.path.expanduser(d) for d in args.agents_dir]
    else:
        probe = KNOWN.get(harness_name.lower(), {})
        if probe and "agents" not in probe:
            # A known harness without the agents concept must not inherit
            # another harness's directory: a codex record naming Claude's
            # subagents would claim loads that never happened.
            dirs = []
        else:
            dirs = probe.get("agents") or [
                os.path.join(HOME, ".agents", "agents"),
                os.path.join(HOME, ".claude", "agents"),
            ]
    return [d for d in dirs if os.path.isdir(d)]


def subagents(env_dir, dirs):
    rows = []
    for base in dirs:
        for path in sorted(glob.glob(os.path.join(base, "*.md"))):
            name = os.path.splitext(os.path.basename(path))[0]
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
            m = re.search(r"^model:\s*(.+)$", text, re.MULTILINE)
            model = m.group(1).strip().strip('"') if m else "not set"
            rows.append((name, model, sha12(path)))
    lines = [
        "# Subagents (snapshot at run start)",
        "",
        "| Subagent | Model | Hash (12) | Called |",
        "|---|---|---|---|",
    ]
    for name, model, h in rows:
        lines.append(f"| {name} | {model} | {h} | no |")
    if not rows:
        lines.append("| (none found) | | | |")
    lines += ["", "The verifier fills the Called column from the run logs."]
    write(os.path.join(env_dir, "subagents.md"), "\n".join(lines) + "\n")


def detect_harness():
    """Name of the first known harness whose config exists on this machine."""
    for name, probe in KNOWN.items():
        if probe.get("config") and os.path.isfile(probe["config"]):
            return name
        if probe.get("plist") and os.path.isfile(probe["plist"]):
            return name
        if probe.get("home") and os.path.isdir(probe["home"]):
            return name
    return ""


def harness_version(name):
    probe = KNOWN.get(name.lower(), {})
    if probe.get("plist") and os.path.isfile(probe["plist"]):
        try:
            with open(probe["plist"], "rb") as f:
                plist = plistlib.load(f)
            ver = plist.get("CFBundleShortVersionString", "?")
            build = plist.get("CFBundleVersion", "?")
            return f"{ver} (build {build})"
        except (OSError, plistlib.InvalidFileException):
            pass
    if probe.get("bin") and shutil.which(probe["bin"]):
        out = run([probe["bin"], "--version"])
        if out:
            first = out.splitlines()[0]
            # `opencode --version` prints "opencode v2.3.2": drop the leading
            # binary name so the harness line does not repeat it.
            bin_name = probe["bin"]
            if first.lower().startswith(bin_name.lower() + " "):
                first = first[len(bin_name) + 1:]
            return first
    return ""


def probe_config(path):
    """Extract MCP server names and plugin names from a harness config.

    Tolerant: harnesses store these under different keys, so both the known
    shapes and a plain object of names are accepted. TOML configs (Codex) are
    handled by probe_config_toml. Values are never read into the snapshot —
    names only.
    """
    mcp_names, plugin_names = [], []
    if path.endswith(".toml"):
        return probe_config_toml(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return mcp_names, plugin_names
    if not isinstance(cfg, dict):
        # A JSON root that is not an object (null, list, string) has no
        # servers to name — degrade, not crash.
        return mcp_names, plugin_names

    servers = cfg.get("mcp", {}).get("servers") if isinstance(cfg.get("mcp"), dict) else None
    servers = servers or cfg.get("mcpServers") or cfg.get("mcp_servers") or {}
    if isinstance(servers, dict):
        mcp_names = sorted(str(k) for k in servers)

    plugins = cfg.get("plugins", {}).get("enabledPlugins") if isinstance(cfg.get("plugins"), dict) else None
    if isinstance(plugins, dict):
        plugin_names = sorted(str(k).split("@")[0] for k, v in plugins.items() if v is True)
    elif isinstance(cfg.get("plugins"), list):
        for p in cfg["plugins"]:
            if isinstance(p, str):
                plugin_names.append(p)
            elif isinstance(p, dict) and p.get("name"):
                plugin_names.append(str(p["name"]))
    return mcp_names, plugin_names


def probe_config_toml(path):
    """MCP server and plugin names from a TOML config (Codex).

    tomllib is stdlib only from 3.11; older interpreters fall back to reading
    section headers, which is enough for names. Values are never read —
    names only.
    """
    try:
        import tomllib
    except ImportError:
        return probe_config_toml_regex(path)
    try:
        with open(path, "rb") as f:
            cfg = tomllib.load(f)
    except (OSError, ValueError):
        return [], []
    mcp = cfg.get("mcp_servers", {})
    mcp_names = sorted(str(k) for k in mcp) if isinstance(mcp, dict) else []
    plugins = cfg.get("plugins", {})
    plugin_names = []
    if isinstance(plugins, dict):
        for name, val in plugins.items():
            if isinstance(val, dict) and val.get("enabled") is True:
                # Same display name as the JSON branch: drop the @runtime part.
                plugin_names.append(str(name).partition("@")[0])
    return mcp_names, sorted(set(plugin_names))


def probe_config_toml_regex(path):
    """Section-header parse of a TOML config for pre-3.11 interpreters.

    Reads `[mcp_servers.<name>]` and `[plugins."<name>"]` headers followed by
    `enabled = true`. Semantics match the tomllib branch: a header may carry a
    trailing comment, an unquoted dotted header is a subtable
    (`[mcp_servers.srv.env]` names the server `srv`), and plugin names lose
    their `@runtime` part. Boundary: plugins written as inline tables
    (`"e@rt" = { enabled = true }` under `[plugins]`) are only seen by
    tomllib on 3.11+ — this header fallback cannot parse them. Enough for
    names, nothing more.
    """
    mcp_names, plugin_names = [], []
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return [], []
    section = None
    for line in lines:
        s = line.strip()
        if s.startswith("["):
            m = re.match(
                r'^\[mcp_servers\.(?:"([^"]+)"|([^\]"\[]+))\]\s*(?:#.*)?$', s)
            if m:
                mcp_names.append((m.group(1) or m.group(2).split(".")[0]).strip())
            m = re.match(
                r'^\[plugins\.(?:"([^"]+)"|([^\]"\[]+))\]\s*(?:#.*)?$', s)
            section = (m.group(1) or m.group(2)).partition("@")[0] if m else None
            continue
        if section and re.match(r'^enabled\s*=\s*true(?:\s+#.*)?$', s):
            plugin_names.append(section)
            section = None
    return sorted(set(mcp_names)), sorted(set(plugin_names))


def java_line(jdk_major):
    """Report the JDK actually in use and flag a mismatch with the pinned one.

    The JDK major is part of the run conditions: a build that used a different
    JDK than an earlier run is not comparable with it, so a mismatch is
    recorded loudly instead of silently.
    """
    java_home = os.environ.get("JAVA_HOME", "")
    if not java_home:
        return "not set — run scripts/pin-jdk.sh before building"
    java_bin = os.path.join(java_home, "bin", "java")
    if not os.path.exists(java_bin):
        return f"`{java_home}` — no java binary under it"
    ver_out = run([java_bin, "-version"])
    first = ver_out.splitlines()[0] if ver_out else ""
    major = re.sub(r'.*"(\d+)\..*', r"\1", first) if first else ""
    line = f"`{java_home}` ({first})"
    if jdk_major and major and major != str(jdk_major):
        line += f" — MISMATCH: pinned JDK is {jdk_major}, run conditions differ"
    return line


def android_sdk():
    for sdk in [d for d in SDK_CANDIDATES if d]:
        if not os.path.isdir(sdk):
            continue
        plats = sorted(os.listdir(os.path.join(sdk, "platforms"))) \
            if os.path.isdir(os.path.join(sdk, "platforms")) else []
        btools = sorted(os.listdir(os.path.join(sdk, "build-tools"))) \
            if os.path.isdir(os.path.join(sdk, "build-tools")) else []
        parts = []
        if plats:
            parts.append(f"platforms {', '.join(plats)}")
        if btools:
            parts.append(f"build-tools {', '.join(btools)}")
        return f"`{sdk}`: " + ("; ".join(parts) if parts else "empty")
    return "not found"


def harness_block(env_dir, args, today):
    name = args.harness or detect_harness() or "unknown"
    version = args.harness_version or harness_version(name)

    mcp_names, plugin_names = [], []
    probe = KNOWN.get(name.lower(), {})
    for cfg in ([probe["config"]] if probe.get("config") else []) + list(args.config):
        names, plugins = probe_config(os.path.expanduser(cfg))
        mcp_names += [n for n in names if n not in mcp_names]
        plugin_names += [p for p in plugins if p not in plugin_names]
    mcp_names += [n for n in args.mcp if n not in mcp_names]
    for p in args.plugin:
        label = p if "=" in p else p
        if label not in plugin_names:
            plugin_names.append(label)

    base = ""
    if args.exam:
        base = run(["git", "-C", os.path.expanduser(args.exam),
                    "log", "-1", "--format=%H"]) or "not determined"

    os_ver = f"{platform.system()} {platform.release()} {platform.machine()}"
    lines = [
        "# Run environment",
        "",
        f"- Snapshot date: {today}",
        f"- Harness name: {name}",
        f"- Harness version: {version or 'unknown'}",
        f"- Declared session model: {args.model or '(not set)'}",
        f"- JAVA_HOME: {java_line(args.jdk_major)}",
        f"- Android SDK: {android_sdk()}",
        "- MCP servers (names): " + (", ".join(mcp_names) if mcp_names else "none"),
        "- Plugins (enabled): " + (", ".join(plugin_names) if plugin_names else "none"),
        f"- OS: {os_ver}",
    ]
    if base:
        lines.append(f"- Exam base commit: `{base}`")
    lines.append("")
    write(os.path.join(env_dir, "harness.md"), "\n".join(lines))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="run directory to write environment/ into")
    ap.add_argument("--model", default="", help="declared session model")
    ap.add_argument("--harness", default="")
    ap.add_argument("--harness-version", default="")
    ap.add_argument("--global-rules", default="", help="instruction file snapshot")
    ap.add_argument("--skills-dir", action="append", default=[])
    ap.add_argument("--agents-dir", action="append", default=[])
    ap.add_argument("--exam", default="", help="exam clone, for the base commit")
    ap.add_argument("--jdk-major", default="", help="pinned JDK major; a mismatch is flagged")
    ap.add_argument("--config", action="append", default=[],
                    help="extra harness config JSON to read MCP/plugin names from")
    ap.add_argument("--mcp", action="append", default=[], help="MCP server name (repeatable)")
    ap.add_argument("--plugin", action="append", default=[],
                    help="plugin name[=version] (repeatable)")
    args = ap.parse_args()
    if args.harness:
        # Normalize once: the record, the probes and the run-id must agree
        # ("Codex" vs codex would split comparability between entry points).
        args.harness = args.harness.lower()

    out = os.path.abspath(os.path.expanduser(args.out))
    env_dir = os.path.join(out, "environment")
    os.makedirs(env_dir, exist_ok=True)
    today = datetime.date.today().isoformat()
    harness_name = args.harness or detect_harness() or "unknown"
    global_rules(env_dir, today, args.global_rules)
    skills(env_dir, skill_dirs(args, harness_name))
    subagents(env_dir, agent_dirs(args, harness_name))
    harness_block(env_dir, args, today)
    return 0


if __name__ == "__main__":
    sys.exit(main())
