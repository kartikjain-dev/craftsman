#!/usr/bin/env python3
"""Read-only local launch inventory. No network, subprocesses or file writes."""
import argparse
import json
from pathlib import Path

CHECKS = (
    ("readme", "high", ("README.md", "README.rst", "README", "README.txt")),
    ("license", "high", ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")),
    ("contributing", "medium", ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md")),
    ("security_policy", "medium", ("SECURITY.md", ".github/SECURITY.md", "docs/SECURITY.md")),
    ("changelog", "medium", ("CHANGELOG.md", "CHANGES.md", "HISTORY.md")),
    ("issue_templates", "medium", (".github/ISSUE_TEMPLATE", ".github/ISSUE_TEMPLATE.md")),
    ("ci_config", "medium", (".github/workflows", ".gitlab-ci.yml", "azure-pipelines.yml", "Jenkinsfile")),
    ("site_source", "medium", ("docs/index.md", "docs/index.html", "docs/_config.yml", "mkdocs.yml", "website", "site")),
)

def inspect_path(root, relative):
    current = root
    for part in Path(relative).parts:
        current = current / part
        try:
            if current.is_symlink():
                return "unknown"
            if not current.exists():
                return "missing"
        except OSError:
            return "unknown"
    if relative in (".github/workflows", ".github/ISSUE_TEMPLATE"):
        try:
            if not current.is_dir():
                return "missing"
            allowed = (".yml", ".yaml") if relative.endswith("workflows") else (".yml", ".yaml", ".md")
            return "observed" if any(p.suffix in allowed and not p.is_symlink() and p.is_file() for p in current.iterdir()) else "missing"
        except OSError:
            return "unknown"
    return "observed" if current.is_file() or current.is_dir() else "missing"

def audit(root):
    root = Path(root)
    if not root.is_dir():
        raise ValueError("repository directory is unavailable")
    findings = []
    for key, priority, candidates in CHECKS:
        results = [(p, inspect_path(root, p)) for p in candidates]
        observed = [p for p, status in results if status == "observed"]
        status = "observed" if observed else ("unknown" if any(s == "unknown" for _, s in results) else "missing")
        findings.append(dict(id=key, priority=priority, status=status,
                             evidence=observed, checked=list(candidates),
                             caveat="Presence only; content, correctness and runtime behavior not verified."))
    for key in ("visibility", "stars", "forks", "release", "ci_status", "pages_deployment",
                "anonymous_site", "installation", "benchmark_results", "directory_eligibility"):
        findings.append(dict(id=key, priority="unassigned", status="unknown", evidence=[],
                             checked=[], caveat="Requires separate authorized verification."))
    return {"schema_version": 1, "scope": "local-presence-only", "findings": findings}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".")
    args = parser.parse_args()
    try:
        report = audit(args.root)
    except (ValueError, OSError):
        parser.exit(2, "Audit failed: directory unavailable.\n")
    print(json.dumps(report, indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
