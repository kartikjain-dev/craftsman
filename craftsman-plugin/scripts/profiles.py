#!/usr/bin/env python3
"""Validate and resolve Craftsman optimization profiles (cw.profile.v1). Standard library only.

    profiles.py list [--json]                # --json is the stable form for other programs
    profiles.py validate [FILE ...]          # default: the shipped profiles and their run policy map
    profiles.py resolve ID --host HOST.json [--task-mcp NAME ...]
    profiles.py run [--pin ID] [--repo-default ID] [--model NAME] [--unclear] [--leave-approved]

A profile says how much context, tooling and output a task should use. It is data: nothing here
changes a setting, starts a session or activates anything. `resolve` prints what a host would be
left with after applying a profile. The result is always a subset of what the host already allows,
and the host's denials and approval gates pass through unchanged.

The run policy map (cw.run-policy.v1) says which model, effort, review and verification go with each
profile version. `run` prints that choice for one run and the line to record with it. It cannot name
a gate, a permission or a spending limit, and it starts nothing.

Exit codes: 0 ok, 1 invalid profile, map, host or model name, or a refused choice; 2 usage error.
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
POLICY_FILE = "run-policy.json"
POLICY_SCHEMA = "cw.run-policy.v1"
DEFAULT_ID = "balanced"
KEPT_DEFAULTS = ("deep", "local-first")  # a pin leaves one of these only with approval
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,80}(?:\[[A-Za-z0-9]{1,8}\])?")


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


# The same closed shape as a profile: there is no key for a gate, a permission or a spending limit.
RUN_SHAPE = {
    "model": one_of("sonnet", "opus", "local"),
    "model_when_unclear": one_of(None, "opus"),
    "effort": one_of(None, "medium", "high"),
    # each is at least one independent review
    "review": one_of("independent", "blind_reconciled", "independent_local"),
    "verification": one_of("focused", "focused_and_receipts", "cited_lines"),
    "runs_on": one_of("cloud", "local"),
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
    if target == "deep" and not profile["escalation"]["requires_approval"]:
        errors.append("escalation: moving up to deep needs approval")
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


def ref(profile):
    return f"{profile['id']}@{profile['version']}"


def validate_policy(policy):
    """The map must cover each shipped profile at its current version, and nothing else."""
    refs = {i: ref(load(i)) for i in IDS}
    errors = check_shape(
        policy,
        {
            "schema": one_of(POLICY_SCHEMA),
            "version": SHAPE["version"],
            "runs": lambda v: isinstance(v, dict),
        },
    )
    if errors:
        return errors
    missing = sorted(set(refs.values()) - set(policy["runs"]))
    errors = [f"runs: missing {', '.join(missing)}"] if missing else []
    errors += [f"runs: {k} is not a shipped profile version" for k in sorted(set(policy["runs"]) - set(refs.values()))]
    if errors:
        return errors
    for profile_id, key in refs.items():
        run = policy["runs"][key]
        wrong = check_shape(run, RUN_SHAPE, f"runs.{key}.")
        errors += wrong
        if wrong:
            continue
        local = profile_id == "local-first"
        if (run["runs_on"] == "local") != local or (run["model"] == "local") != local:
            errors.append(f"runs.{key}: local-first, and only it, has runs_on local and model local")
        if (run["effort"] is None) != local or (local and run["model_when_unclear"] is not None):
            errors.append(f"runs.{key}: a cloud run names an effort; a local one has none and no cloud fallback")
        if (run["review"] == "independent_local") != local or (run["verification"] == "cited_lines") != local:
            errors.append(f"runs.{key}: local-first, and only it, is reviewed locally and verified by cited lines")
        if profile_id == "deep" and (run["review"], run["verification"]) != ("blind_reconciled", "focused_and_receipts"):
            errors.append(f"runs.{key}: deep keeps the blind review and the stage receipts")
    return errors


def load_policy():
    policy = read_json(PROFILE_DIR / POLICY_FILE)
    errors = validate_policy(policy)
    if errors:
        raise ProfileError("; ".join(errors))
    return policy


def choose_run(pin=None, repo_default=None, model=None, unclear=False, leave_approved=False):
    """What one run asks for: a pinned profile, else the repository's default, else balanced."""
    leaving = repo_default if pin and pin != repo_default and repo_default in KEPT_DEFAULTS else None
    if leaving and not leave_approved:
        raise ProfileError(f"the repository default is {leaving}: a pin leaves it only with the owner's approval "
                           "(--leave-approved)")
    chosen_by = "pin" if pin else "repository" if repo_default else "default"
    profile = load(pin or repo_default or DEFAULT_ID)
    policy = load_policy()
    run = dict(policy["runs"][ref(profile)])
    why = ""
    if model is not None:
        if run["runs_on"] == "local":
            raise ProfileError("a model cannot be pinned on a local run: that could move private work to a cloud")
        if not MODEL.fullmatch(model):
            raise ProfileError("model: not a model name")
        if model.lower().split("[")[0] == "local" or model.lower().startswith("ollama/"):
            raise ProfileError("model: a cloud run cannot be pinned to a local model; pin the local-first profile")
        run.update(model=model, model_when_unclear=None)
        why = " (pinned)"
    elif unclear and run["model_when_unclear"]:
        run.update(model=run["model_when_unclear"], model_when_unclear=None)
        why = " (task unclear)"
    effort = f", effort {run['effort']}" if run["effort"] else ""
    left = f"; left the repository default {leaving} with approval" if leaving else ""
    return {
        "profile": ref(profile),
        "chosen_by": chosen_by,
        "run_policy": policy["version"],
        **run,
        "record": f"profile {ref(profile)} ({chosen_by}); run-policy {policy['version']}; "
                  f"requested model {run['model']}{why}{effort}; {run['runs_on']} run{left}",
    }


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
    run = sub.add_parser("run", help="show what one run asks for, and the line to record")
    run.add_argument("--pin", choices=IDS, help="the profile the owner or the ticket pins")
    run.add_argument("--repo-default", choices=IDS, help="the repository's default profile")
    run.add_argument("--model", help="a pinned model, which beats the map")
    run.add_argument("--unclear", action="store_true", help="the task is unclear: use the map's stronger model")
    run.add_argument("--leave-approved", action="store_true",
                     help="the owner approved leaving a deep or local-first repository default")
    args = parser.parse_args()
    try:
        if args.command == "run":
            chosen = choose_run(args.pin, args.repo_default, args.model, args.unclear, args.leave_approved)
            print(json.dumps(chosen, indent=2))
            return 0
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
                    data = read_json(path)
                    is_map = isinstance(data, dict) and data.get("schema") == POLICY_SCHEMA
                    errors = validate_policy(data) if is_map else validate(data)
                else:  # a shipped file must also hold the profile its name says
                    load(Path(path).stem)
                    errors = []
            except ProfileError as exc:
                errors = [str(exc)]
            failed |= bool(errors)
            print(f"{'FAIL' if errors else 'PASS'}: {Path(path).name}")
            for error in errors:
                print(f"  {error}")
        if not args.files:
            try:
                load_policy()
                print(f"PASS: {POLICY_FILE}")
            except ProfileError as exc:
                failed = True
                print(f"FAIL: {POLICY_FILE}\n  {exc}")
        return 1 if failed else 0
    except ProfileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
