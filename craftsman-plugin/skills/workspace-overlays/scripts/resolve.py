#!/usr/bin/env python3
"""Resolve Craftsman's layered, private workspace configuration for a repository.

Layers, least to most specific (later wins, except protected safety rules):

  1. framework defaults  skills/workspace-overlays/defaults.json (ships with Craftsman)
  2. personal            $CRAFTSMAN_CONFIG_HOME or ${XDG_CONFIG_HOME:-~/.config}/craftsman/
  3. workspace / group   <ancestor>/.craftsman/ for every ancestor of the repository's
                         main checkout, outermost first (e.g. a workspace root, then a
                         product-group folder)
  4. repository          <ancestor>/.craftsman/repos/<repo-dir-name>/ (private, kept
                         outside the repo), then <repo>/.craftsman/ (inside the repo)

Each layer directory may hold overlay.md (instructions, read on demand) and
overlay.json ({"schema": 1, "layer": "...", "settings": {...}}). Only the
paths are printed into a session; file contents are read by the agent when
relevant, which keeps prompts small.

Worktrees resolve through the git common directory, so a worktree outside the
workspace tree gets the same layers as its main checkout. Sibling repositories
never see each other's repo layers.

Standard library only. Exit codes: 0 ok, 1 `check` found problems, 2 usage error.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULTS = SKILL_DIR / "defaults.json"
OVERLAY_DIR = ".craftsman"
MAX_MD_BYTES = 8 * 1024

# Credentials must stay in secret stores or environment variables, never in
# overlay files. A layer containing one of these is excluded entirely.
SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), "GitHub token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"), "GitHub token"),
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}"), "API secret key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), "Slack token"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), "JWT"),
    (re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?)://[^\s:/@]+:[^\s@]{3,}@"), "database URL with password"),
    (re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|token)[\"']?\s*[:=]\s*[\"'][^\"'\s$<{]{6,}[\"']"), "inline credential"),
    (re.compile(r"(?im)^\s*(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*[^\s\"'$<{(][^\s()]{7,}\s*$"), "inline credential"),
]


def git(path, *args):
    try:
        out = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def repo_roots(start):
    """Returns (worktree_root, main_checkout_root); both are `start` outside git."""
    start = Path(start).resolve()
    top = git(start, "rev-parse", "--show-toplevel")
    if not top:
        return start, start
    top = Path(top).resolve()
    common = git(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main = top
    if common:
        common = Path(common).resolve()
        if common.name == ".git":
            main = common.parent
    return top, main


def ceiling_for(path):
    env = os.environ.get("CRAFTSMAN_OVERLAY_CEILING")
    if env:
        return Path(env).resolve()
    home = Path.home().resolve()
    return home if home in path.parents or path == home else Path(path.anchor)


def ancestors(main):
    """Ancestor directories of `main`, outermost first, bounded by the ceiling."""
    ceiling = ceiling_for(main)
    chain = []
    for parent in main.parents:
        chain.append(parent)
        if parent == ceiling:
            break
    return list(reversed(chain))


def scan_secrets(text):
    return sorted({label for pattern, label in SECRET_PATTERNS if pattern.search(text)})


def first_heading(text):
    for line in text.splitlines():
        if line.startswith("#"):
            return line.lstrip("#").strip()[:80]
    return ""


def read_layer(directory, kind):
    """Reads one layer directory. Returns None when it holds no overlay files."""
    md = directory / "overlay.md"
    js = directory / "overlay.json"
    if not md.is_file() and not js.is_file():
        return None
    layer = {"kind": kind, "dir": str(directory), "errors": [], "warnings": [], "settings": {}}
    texts = []
    if md.is_file():
        try:
            text = md.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            layer["errors"].append(f"overlay.md unreadable: {exc}")
        else:
            texts.append(text)
            layer["md"] = str(md)
            layer["title"] = first_heading(text)
            layer["md_bytes"] = len(text.encode("utf-8"))
            if layer["md_bytes"] > MAX_MD_BYTES:
                layer["warnings"].append(
                    f"overlay.md is {layer['md_bytes']} bytes; keep it under {MAX_MD_BYTES} and link smaller files")
    if js.is_file():
        try:
            raw = js.read_text(encoding="utf-8")
            texts.append(raw)
            data = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            layer["errors"].append(f"overlay.json ignored (malformed): {exc}")
        else:
            if not isinstance(data, dict):
                layer["errors"].append("overlay.json ignored: top level must be an object")
            elif data.get("schema", 1) != 1:
                layer["errors"].append(f"overlay.json ignored: unsupported schema {data.get('schema')!r}")
            elif not isinstance(data.get("settings", {}), dict):
                layer["errors"].append("overlay.json ignored: settings must be an object")
            else:
                layer["settings"] = data.get("settings", {})
                if isinstance(data.get("layer"), str):
                    layer["label"] = data["layer"][:60]
                unknown = sorted(set(data) - {"schema", "layer", "settings", "description"})
                if unknown:
                    layer["warnings"].append(f"overlay.json unknown keys ignored: {', '.join(unknown)}")
    found = scan_secrets("\n".join(texts))
    if found:
        # Fail closed: the whole layer is excluded so the secret never reaches a session.
        return {"kind": kind, "dir": str(directory), "settings": {}, "warnings": [],
                "errors": [f"layer excluded: looks like it contains a credential ({', '.join(found)}); "
                           "keep credentials in a secret store or environment variable"],
                "excluded": True}
    return layer


def flatten(data, prefix=""):
    out = {}
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            out.update(flatten(value, f"{path}."))
        else:
            out[path] = value
    return out


def set_path(data, dotted, value):
    node = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def merge(defaults, layers):
    policy = defaults.get("policy", {})
    never_relax = set(policy.get("never_relax", []))
    allowed = policy.get("allowed_values", {})
    merged = {}
    sources = {}
    for key, value in flatten(defaults.get("settings", {})).items():
        set_path(merged, key, value)
        sources[key] = "framework defaults"
    conflicts = []
    for layer in layers:
        if layer.get("excluded"):
            continue
        name = layer.get("label") or layer["kind"]
        for key, value in flatten(layer["settings"]).items():
            if key in never_relax and value is not True:
                conflicts.append(f"{name}: {key}={json.dumps(value)} rejected; safety rules can only be tightened")
                continue
            if key in allowed and value not in allowed[key]:
                conflicts.append(f"{name}: {key}={json.dumps(value)} rejected; allowed: {', '.join(map(str, allowed[key]))}"
                                 " (blocking enforcement needs separate owner approval)")
                continue
            if any(key.startswith(f"{p}.") for p in never_relax) or any(p.startswith(f"{key}.") for p in never_relax):
                conflicts.append(f"{name}: {clip(key, 60)} rejected; it would replace a protected safety setting")
                continue
            set_path(merged, key, value)
            sources[key] = name
    return merged, sources, conflicts


def resolve(start):
    worktree, main = repo_roots(start)
    try:
        defaults = json.loads(DEFAULTS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"craftsman workspace-overlays: cannot read defaults: {exc}")
    layers = []
    if os.environ.get("CRAFTSMAN_OVERLAYS", "").lower() not in {"off", "0", "false", "no"}:
        personal_home = os.environ.get("CRAFTSMAN_CONFIG_HOME") or os.path.join(
            os.environ.get("XDG_CONFIG_HOME") or os.path.join(Path.home(), ".config"), "craftsman")
        candidates = [(Path(personal_home), "personal")]
        dirs = ancestors(main)
        candidates += [(d / OVERLAY_DIR, "workspace") for d in dirs]
        candidates += [(d / OVERLAY_DIR / "repos" / main.name, "repository (private)") for d in dirs]
        in_repo = worktree / OVERLAY_DIR
        if not (in_repo / "overlay.md").is_file() and not (in_repo / "overlay.json").is_file():
            in_repo = main / OVERLAY_DIR
        candidates.append((in_repo, "repository"))
        seen = set()
        for directory, kind in candidates:
            key = str(directory.resolve()) if directory.exists() else str(directory)
            if key in seen:
                continue
            seen.add(key)
            layer = read_layer(directory, kind)
            if layer:
                layers.append(layer)
    merged, sources, conflicts = merge(defaults, layers)
    return {
        "repository": str(main),
        "worktree": str(worktree) if worktree != main else None,
        "layers": [{k: v for k, v in layer.items() if k != "settings"} | {"settings_keys": sorted(flatten(layer["settings"]))}
                   for layer in layers],
        "settings": merged,
        "sources": sources,
        "known_settings": sorted(flatten(defaults.get("settings", {}))),
        "conflicts": conflicts,
        "errors": [f"{layer['dir']}: {e}" for layer in layers for e in layer["errors"]],
        "warnings": [f"{layer['dir']}: {w}" for layer in layers for w in layer["warnings"]],
    }


def clip(value, limit=160):
    """One short line: overlay files are project text, and the index goes into every session."""
    text = "".join(c if c.isprintable() else " " for c in " ".join(str(value).split()))
    return text if len(text) <= limit else text[:limit] + "…"


def render_index(result):
    layers = [layer for layer in result["layers"] if not layer.get("excluded")]
    if not layers and not result["errors"]:
        return ""
    lines = ["Workspace overlays (Craftsman layered configuration) apply to this repository. "
             "Later entries are more specific and win, but safety and approval rules can only be tightened. "
             "Read a file before doing work it covers; do not apply one repository's overlay to another."]
    for n, layer in enumerate(layers, 1):
        label = clip(layer.get("label") or layer["kind"])
        target = layer.get("md") or f"{layer['dir']} (settings only)"
        title = f" — {clip(layer['title'])}" if layer.get("title") else ""
        lines.append(f"{n}. {label}: {target}{title}")
    overridden = {k: v for k, v in result["sources"].items() if v != "framework defaults"}
    if overridden:
        flat = flatten(result["settings"])
        known = sorted(k for k in overridden if k in result["known_settings"])
        parts = [f"{k}={clip(json.dumps(flat.get(k)))} ({clip(overridden[k])})" for k in known]
        if len(known) < len(overridden):
            parts.append(f"{len(overridden) - len(known)} more that Craftsman doesn't define (see the files)")
        lines.append("Overridden settings: " + "; ".join(parts))
    problems = result["conflicts"] + result["errors"]
    lines += [f"Ignored: {clip(problem, 300)}" for problem in problems[:5]]
    if len(problems) > 5:
        lines.append(f"Ignored: {len(problems) - 5} more (see the files)")
    return "\n".join(lines)


CODEX_BEGIN = "<!-- BEGIN craftsman workspace-overlays -->"
CODEX_END = "<!-- END craftsman workspace-overlays -->"


def codex_snippet(script):
    return "\n".join([
        CODEX_BEGIN,
        "## Workspace overlays",
        "",
        "Codex does not read instruction files above a repository's root. At the start of every task in a",
        f"repository, run `python3 {shlex.quote(str(script))} index .` and read the files it lists before doing work they",
        "cover. They are this workspace's private layered instructions: later entries are more specific and",
        "win, but safety and approval rules can only be tightened. No output means no overlays apply.",
        CODEX_END,
    ])


def install_codex(agents_md, script, check=False):
    path = Path(agents_md).expanduser()
    block = codex_snippet(script)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if CODEX_BEGIN in text and CODEX_END in text:
        head, rest = text.split(CODEX_BEGIN, 1)
        tail = rest.split(CODEX_END, 1)[1]
        new = f"{head}{block}{tail}"
    else:
        new = f"{text.rstrip()}\n\n{block}\n" if text.strip() else f"{block}\n"
    if new == text:
        return "up to date"
    if check:
        return "stale"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    return "updated"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="resolve.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("resolve", "index", "check"):
        p = sub.add_parser(name)
        p.add_argument("path", nargs="?", default=".")
    p = sub.add_parser("get")
    p.add_argument("key")
    p.add_argument("path", nargs="?", default=".")
    p = sub.add_parser("codex")
    p.add_argument("--agents-md", default=os.path.join(os.environ.get("CODEX_HOME") or "~/.codex", "AGENTS.md"))
    p.add_argument("--script", default=str(Path(__file__).resolve()))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--print", action="store_true", help="print the snippet only")
    mode.add_argument("--check", action="store_true", help="exit 1 if the installed snippet is stale")
    args = parser.parse_args(argv)

    if args.cmd == "codex":
        if args.print:
            print(codex_snippet(args.script))
            return 0
        status = install_codex(args.agents_md, args.script, check=args.check)
        print(f"{args.agents_md}: {status}")
        return 1 if status == "stale" else 0

    result = resolve(args.path)
    if args.cmd == "resolve":
        print(json.dumps(result, indent=2, sort_keys=True))
    elif args.cmd == "index":
        text = render_index(result)
        if text:
            print(text)
    elif args.cmd == "get":
        value = flatten(result["settings"]).get(args.key)
        if value is None:
            node = result["settings"]
            for part in args.key.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            value = node
        if value is None:
            return 1
        if isinstance(value, str):
            print(os.path.expanduser(value) if value.startswith("~/") else value)
        else:
            print(json.dumps(value))
    elif args.cmd == "check":
        problems = result["errors"] + result["conflicts"]
        for line in problems + result["warnings"]:
            print(line)
        if not problems:
            print(f"ok: {len(result['layers'])} overlay layer(s) for {result['repository']}")
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
