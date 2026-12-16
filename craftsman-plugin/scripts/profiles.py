#!/usr/bin/env python3
"""Validate and resolve Craftsman optimization profiles (cw.profile.v1). Standard library only.

    profiles.py list [--json]                # --json is the stable form for other programs
    profiles.py validate [FILE ...]          # default: the shipped profiles
    profiles.py resolve ID --host HOST.json [--task-mcp NAME ...]

A profile says how much context, tooling and output a task should use. It is data: nothing here
changes a setting, starts a session or activates anything. `resolve` prints what a host would be
left with after applying a profile. The result is always a subset of what the host already allows,
and the host's denials and approval gates pass through unchanged.

Exit codes: 0 ok, 1 invalid profile or host, 2 usage error.
"""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
PROFILE_DIR = ROOT / "profiles"
SKILL_DIR = ROOT / "skills"
SCHEMA = "cw.profile.v1"
IDS = ("economy", "balanced", "deep", "local-first")
PRESERVE = {"security_rules", "approval_gates", "exact_errors", "exit_codes", "original_evidence"}
NEVER_COMPRESS = {"errors", "failed_commands", "security_findings", "diffs_under_review"}
CARRY = {"task_and_acceptance", "decisions", "approvals_and_limits", "open_failures_verbatim", "commit_and_diff_refs"}
REQUIRED_SKILLS = {"caveats-and-status", "commit-craft"}
WHEN = {"acceptance_check_failed_twice", "security_sensitive_change", "scope_larger_than_declared"}
DISCOVERY = ("repository_map", "targeted_search", "file_range")  # cheapest first
MIN_COMPACTION = 10_000
TOOL = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*\*?")
HOST_KEYS = {"tools", "mcp_tools", "deny", "approval_gates"}


class ProfileError(ValueError):
    pass


def is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_names(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value) and len(value) == len(set(value))


def one_of(*options):
    return lambda value: any(value is o or (type(value) is type(o) and value == o) for o in options)


def discovery_order(value):
    """At least one known step, each once, from cheapest to most expensive."""
    return is_names(value) and bool(value) and value == [step for step in DISCOVERY if step in value]


def covers(required, allowed=None):
    """A list of unique names that holds everything in `required` and nothing outside `allowed`."""
    return lambda v: is_names(v) and set(required) <= set(v) and set(v) <= set(allowed or required)


def known_skills(value):
    return is_names(value) and all(re.fullmatch(r"[a-z0-9-]+", s) and (SKILL_DIR / s / "SKILL.md").is_file() for s in value)


# Every key is required and no other key is accepted, so a profile cannot carry instructions,
# an "allow" list or a permission mode.
SHAPE = {
    "schema": one_of(SCHEMA),
    "id": one_of(*IDS),
    "version": lambda v: isinstance(v, str) and re.fullmatch(r"\d+\.\d+\.\d+", v),
    "description": lambda v: isinstance(v, str) and 0 < len(v) <= 160 and "\n" not in v,
    "skills": {"always": lambda v: known_skills(v) and REQUIRED_SKILLS <= set(v), "on_demand": known_skills},
    "mcp_tools": {"source": one_of("none", "task_declared", "host"), "defer_schemas": one_of(True)},
    "deny_tools": lambda v: is_names(v) and all(TOOL.fullmatch(t) for t in v),
    "instruction_budget": {"max_tokens": is_count, "on_exceed": one_of("report")},
    "discovery": {
        "order": discovery_order,
        "max_files_before_plan": is_count,
        "web": one_of("off", "on_request", "host_policy"),
    },
    "output_compression": {
        "engine": one_of("none", "native"),
        "max_result_chars": is_count,
        "keep_original": one_of(True),
        "never_compress": covers(NEVER_COMPRESS),
    },
    "verbosity": one_of("terse", "normal", "detailed"),
    "compaction": {"at_context_tokens": lambda v: is_count(v) and v >= MIN_COMPACTION, "carry": covers(CARRY)},
    "soft_token_budget": {"cache_write": is_count, "output": is_count, "on_exceed": one_of("report", "ask")},
    "escalation": {
        "to": one_of(None, *IDS),
        "requires_approval": one_of(True, False),
        "when": covers((), WHEN),
    },
    "preserve": covers(PRESERVE),
}


def check_shape(data, shape, prefix=""):
    if not isinstance(data, dict):
        return [f"{prefix.rstrip('.') or 'profile'}: must be an object"]
    errors = [f"{prefix}{k}: unknown key" for k in sorted(set(data) - set(shape))]
    for key, rule in shape.items():
        if key not in data:
            errors.append(f"{prefix}{key}: missing")
        elif isinstance(rule, dict):
            errors += check_shape(data[key], rule, f"{prefix}{key}.")
        elif not rule(data[key]):
            errors.append(f"{prefix}{key}: invalid value {json.dumps(data[key])[:120]}")
    return errors


def validate(profile):
    errors = check_shape(profile, SHAPE)
    if errors:
        return errors
    twice = set(profile["skills"]["always"]) & set(profile["skills"]["on_demand"])
    if twice:
        errors.append(f"skills: listed as both always and on_demand: {', '.join(sorted(twice))}")
    if profile["instruction_budget"]["max_tokens"] >= profile["compaction"]["at_context_tokens"]:
        errors.append("compaction.at_context_tokens: must be larger than instruction_budget.max_tokens")
    target = profile["escalation"]["to"]
    if target == profile["id"]:
        errors.append("escalation.to: a profile cannot escalate to itself")
    if target is None and not profile["escalation"]["requires_approval"]:
        errors.append("escalation: with no target profile, requires_approval must be true")
    if profile["id"] == "local-first":
        if target is not None:
            errors.append("escalation.to: local-first must not move work to another profile by itself")
        if profile["mcp_tools"]["source"] != "none" or profile["discovery"]["web"] != "off":
            errors.append("local-first: MCP and web discovery must be off")
        if not {"WebFetch", "WebSearch", "mcp__*"} <= set(profile["deny_tools"]):
            errors.append("deny_tools: local-first must deny WebFetch, WebSearch and mcp__*")
    return errors


def unique_keys(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ProfileError("duplicate JSON key")
    return dict(pairs)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc


def load(profile_id):
    if profile_id not in IDS:
        raise ProfileError(f"unknown profile {profile_id!r}; known: {', '.join(IDS)}")
    profile = read_json(PROFILE_DIR / f"{profile_id}.json")
    errors = validate(profile)
    if not errors and profile["id"] != profile_id:
        errors = [f"id is {profile['id']!r}, expected {profile_id!r}"]
    if errors:
        raise ProfileError("; ".join(errors))
    return profile


def denied(tool, patterns):
    return any(tool == p or (p.endswith("*") and tool.startswith(p[:-1])) for p in patterns)


def resolve(profile, host, task_mcp=()):
    """Return what is left of `host` under `profile`. Never adds a tool or removes a gate."""
    errors = validate(profile)
    if errors:
        raise ProfileError("; ".join(errors))
    if not isinstance(host, dict) or set(host) != HOST_KEYS or not all(is_names(host[k]) for k in HOST_KEYS):
        raise ProfileError(f"host: needs exactly these lists of unique names: {', '.join(sorted(HOST_KEYS))}")
    if any("*" in tool for tool in host["tools"] + host["mcp_tools"]):
        raise ProfileError("host: tools and mcp_tools must be exact names; a wildcard could outlive a denial")
    source = profile["mcp_tools"]["source"]
    wanted = {"none": set(), "task_declared": set(task_mcp), "host": set(host["mcp_tools"])}[source]
    deny = sorted(set(host["deny"]) | set(profile["deny_tools"]))
    mcp = [t for t in host["mcp_tools"] if t in wanted and not denied(t, deny)]
    return {
        "profile": f"{profile['id']}@{profile['version']}",
        "tools": [t for t in host["tools"] if not denied(t, deny)],
        "mcp_tools": mcp,
        "unavailable_mcp_tools": sorted(set(task_mcp) - set(mcp)),
        "deny": deny,
        "approval_gates": list(host["approval_gates"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    lst = sub.add_parser("list", help="list the shipped profiles")
    lst.add_argument("--json", action="store_true", help="machine-readable ids and versions")
    check = sub.add_parser("validate", help="validate profile files")
    check.add_argument("files", nargs="*")
    res = sub.add_parser("resolve", help="show what a host keeps under a profile")
    res.add_argument("id", choices=IDS)
    res.add_argument("--host", required=True, help="JSON file: tools, mcp_tools, deny, approval_gates")
    res.add_argument("--task-mcp", nargs="*", default=[], help="MCP tools the task names")
    args = parser.parse_args()
    try:
        if args.command == "resolve":
            print(json.dumps(resolve(load(args.id), read_json(args.host), args.task_mcp), indent=2))
            return 0
        if args.command == "list":
            shipped = [load(i) for i in IDS]
            if args.json:
                print(json.dumps({"schema": SCHEMA, "profiles": [
                    {"id": p["id"], "version": p["version"], "ref": f"{p['id']}@{p['version']}"} for p in shipped]}, indent=2))
                return 0
            for profile in shipped:
                print(f"{profile['id']}@{profile['version']}  {profile['description']}")
            return 0
        failed = False
        for path in args.files or [PROFILE_DIR / f"{i}.json" for i in IDS]:
            try:
                if args.files:
                    errors = validate(read_json(path))
                else:  # a shipped file must also hold the profile its name says
                    load(Path(path).stem)
                    errors = []
            except ProfileError as exc:
                errors = [str(exc)]
            failed |= bool(errors)
            print(f"{'FAIL' if errors else 'PASS'}: {Path(path).name}")
            for error in errors:
                print(f"  {error}")
        return 1 if failed else 0
    except ProfileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
