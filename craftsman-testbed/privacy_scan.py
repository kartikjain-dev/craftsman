#!/usr/bin/env python3
"""Scan Craftsman's tracked files (or any directory) for private data.

    python3 craftsman-testbed/privacy_scan.py                 # tracked files of this repo
    python3 craftsman-testbed/privacy_scan.py --dir OUT       # e.g. an export distribution
    python3 craftsman-testbed/privacy_scan.py --self-test     # negative controls

Generic checks always run: absolute home-directory paths, credentials (the same
patterns the workspace-overlays resolver refuses), e-mail addresses outside an
allowlist, tracked private overlay directories and env files.

Owner-specific terms (product names, account names, hostnames) are never
committed here. Put them, one per line, in a private file and pass it with
--denylist or CRAFTSMAN_PRIVACY_DENYLIST. Lines starting with # are comments.
A line "allow:<path-glob>:<term>" exempts a term in matching files (for
example the publisher name in a manifest).

Exit 0 when clean, 1 when findings exist, 2 on usage errors.
"""
import argparse
import fnmatch
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
RESOLVE = REPO / "craftsman-plugin/skills/workspace-overlays/scripts/resolve.py"

HOME_PATH = re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)(?!<|\$|\{|you\b|me\b|name\b|user\b|username\b|runner\b|example\b|alice\b|dev\b)[A-Za-z0-9._-]{2,}")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
EMAIL_ALLOW = re.compile(r"(?i)(@example\.(?:com|org|net)|\.invalid$|@users\.noreply\.github\.com$|^noreply@anthropic\.com$|^git@github\.com$)")
# Publisher metadata is intentionally public.
EMAIL_ALLOW_FILES = [".claude-plugin/marketplace.json", "craftsman-plugin/.claude-plugin/plugin.json"]
PRIVATE_PATHS = [re.compile(p) for p in (r"(^|/)\.craftsman/(overlay\.|repos/)", r"(^|/)\.env(\.|$)(?!example)", r"(^|/)overlay\.local\.")]
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".pdf", ".zip"}


def secret_patterns():
    spec = importlib.util.spec_from_file_location("resolve", RESOLVE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SECRET_PATTERNS


def load_denylist(path):
    terms, allows = [], []
    if not path:
        return terms, allows
    for raw in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("allow:"):
            _, glob, term = line.split(":", 2)
            allows.append((glob, term.lower()))
        else:
            terms.append(line)
    return terms, allows


def tracked_files(root):
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in out.stdout.decode().split("\0") if p]


def scan(root, files, denylist_terms=(), allows=()):
    findings = []
    patterns = secret_patterns()
    deny = [(t, re.compile(rf"(?i)(?<![A-Za-z0-9]){re.escape(t)}(?![A-Za-z0-9])")) for t in denylist_terms]
    for rel in files:
        for pat in PRIVATE_PATHS:
            if pat.search(rel):
                findings.append(f"{rel}: private file is tracked")
        path = Path(root) / rel
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for m in HOME_PATH.finditer(line):
                findings.append(f"{rel}:{n}: absolute home path {m.group(0)!r}")
            for m in EMAIL.finditer(line):
                if not EMAIL_ALLOW.search(m.group(0)) and rel not in EMAIL_ALLOW_FILES:
                    findings.append(f"{rel}:{n}: e-mail address {m.group(0)!r}")
            for pattern, label in patterns:
                if pattern.search(line):
                    findings.append(f"{rel}:{n}: possible {label}")
            for term, rx in deny:
                if rx.search(line) and not any(fnmatch.fnmatch(rel, g) and term.lower() == t for g, t in allows):
                    findings.append(f"{rel}:{n}: private term {term!r}")
    return findings


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        home, mail = "/Us" + "ers/somebody", "owner" + "@" + "corp.test"
        (root / "a.md").write_text(f"see {home}/projects and mail {mail}\n")
        (root / "b.md").write_text("token ghp_" + "Ab1" * 12 + "\nAcmeWidget ships Friday\n")
        (root / "c.md").write_text("clean: /Users/<you>/x, ops@example.com, $HOME/.config\n")
        (root / ".craftsman").mkdir()
        (root / ".craftsman/overlay.md").write_text("# private\n")
        (root / ".craftsman/integration-policy.yaml").write_text("mode: warn\n")
        files = ["a.md", "b.md", "c.md", ".craftsman/overlay.md", ".craftsman/integration-policy.yaml"]
        found = scan(root, files, ["AcmeWidget"], [])
        joined = "\n".join(found)
        expected = ["absolute home path", f"e-mail address '{mail}'", "possible GitHub token",
                    "private term 'AcmeWidget'", ".craftsman/overlay.md: private file is tracked"]
        missing = [e for e in expected if e not in joined]
        false_positive = [f for f in found if f.startswith("c.md") or "integration-policy" in f]
        allowed = scan(root, ["b.md"], ["AcmeWidget"], [("b.md", "acmewidget")])
        if missing or false_positive or any("AcmeWidget" in f for f in allowed):
            print("FAIL: privacy scan self-test", missing, false_positive, allowed)
            return 1
    print("PASS: privacy scan detects home paths, e-mails, credentials, private terms and tracked overlays")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", help="scan every file under this directory instead of tracked files")
    parser.add_argument("--denylist", default=os.environ.get("CRAFTSMAN_PRIVACY_DENYLIST"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    terms, allows = load_denylist(args.denylist)
    if args.dir:
        root = Path(args.dir)
        files = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]
    else:
        root = REPO
        files = tracked_files(REPO)
    findings = scan(root, files, terms, allows)
    for f in findings:
        print(f)
    label = f"{len(files)} files, {len(terms)} private terms"
    print(f"{'FAIL' if findings else 'PASS'}: privacy scan ({label}): {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
