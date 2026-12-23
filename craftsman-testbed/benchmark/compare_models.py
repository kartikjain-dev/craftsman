#!/usr/bin/env python3
"""Compare two arms of run_bench.py records where one variable changed: model, effort or brief.

    python3 compare_models.py results/runs.jsonl --control A --candidate B --vary model|effort|brief [--runs 5]

Offline: reads the records, calls no model. Per task it prints LOWER, NOT LOWER or NOT COUNTED (with every
reason) for tokens per accepted run. A run in either arm that failed a gate, whose models are unknown or
overridden, or whose settings don't match makes the task NOT COUNTED. Every field that isn't a known
outcome counts as a setting, so a new one can't differ unnoticed. Failed runs stay in the totals.
Models and effort are compared as observed, not as requested. Descriptive only: no significance test.

Each record needs details.model_evidence, because aggregate modelUsage can't say which agent ran on what:
    {"parent": CALL, "specialists": [CALL + "agent"], "overrides": [setting names], "fallback": true|false}
    CALL = {"requested", "observed", "effort_requested", "effort_observed"}
details.model_ids must name exactly the models observed. run_bench.py reads effort_observed from the session's saved
replies; where one names none, or two differ, it stays null and the run is NOT COUNTED.
"""
import argparse
import json
import re

ALIASES = ("fable", "opus", "sonnet", "haiku")
VARIES = {"model": "model", "effort": "effort", "brief": "prompt_sha256"}
TOP_KEYS = ("base_sha", "plugin_version", "cli_version", "permissions", "model", "effort")
DETAIL_KEYS = ("budget_usd", "timeout_seconds", "cache_state", "tools", "prompt_sha256", "harness_sha", "os",
               "loaded_plugins", "mcp_servers")
# What a run produces. Any other field is a setting and must match, whether listed above or not.
OUTCOMES = {"run_id", "task_id", "arm", "exit_status", "tests_pass", "regressions", "added_lines", "deleted_lines",
            "changed_files", "unrelated_files", "evidence_score", "input_tokens", "output_tokens", "cache_tokens",
            "duration_seconds", "cost", "artifact_link", "details"}
DETAIL_OUTCOMES = {"timestamp_utc", "model_ids", "model_evidence", "cache_creation_tokens", "cache_read_tokens", "num_turns",
                   "result_subtype", "subagents_used", "skills_used", "commands_run", "commands_failed",
                   "visible_tests_exit_after", "checks_failed_after", "info_checks_after", "reviews", "repairs"}
MAX_COUNT = 10 ** 12  # a larger token count is a broken record
OBSERVED = {"model": "observed parent model", "effort": "observed parent effort"}


def malformed(record):
    """The first field whose type would make scoring meaningless, or None."""
    for key in ("run_id", "task_id", "arm"):
        if not isinstance(record.get(key), str) or not record[key]:
            return key
    details = record.get("details")
    if not isinstance(details, dict):
        return "details"
    if not isinstance(details.get("model_evidence"), (dict, type(None))):
        return "details.model_evidence"
    for key in ("subagents_used", "model_ids", "checks_failed_after", "loaded_plugins", "mcp_servers"):
        if not isinstance(details.get(key), (list, type(None))):
            return f"details.{key}"
    return None


def calls(record):
    ev = record["details"].get("model_evidence") or {}
    specialists = ev.get("specialists")
    return [c for c in [ev.get("parent")] + (specialists if isinstance(specialists, list) else []) if isinstance(c, dict)]


def substituted(call):
    want, got = call["requested"], call["observed"]
    # A request without a release date may be answered by a dated release of the same model.
    return f"-{want}-" not in got if want in ALIASES else got != want and re.sub(r"-20\d{6}$", "", got) != want


def evidence_label(record):
    """(label, reason): parent-only, mixed, overridden or unknown."""
    details = record.get("details") or {}
    ev = details.get("model_evidence")
    if not isinstance(ev, dict):
        return "unknown", "no model evidence"
    parent, specialists = ev.get("parent"), ev.get("specialists")
    if not isinstance(specialists, list) or not isinstance(ev.get("overrides"), list) or not isinstance(ev.get("fallback"), bool):
        return "unknown", "specialists, overrides or fallback not recorded"
    for call in [parent] + specialists:
        if not isinstance(call, dict) or not all(isinstance(call.get(k), str) and call[k] for k in ("requested", "observed")):
            return "unknown", "a model was not observed"
    if parent["requested"] != record.get("model"):
        return "unknown", "the evidence names another parent model than the record"
    if details.get("subagents_used") is None or sorted(str(s.get("agent")) for s in specialists) != \
            sorted(map(str, details["subagents_used"])):
        return "unknown", "the specialists that ran and the model evidence differ"
    if {str(m) for m in details.get("model_ids") or []} != {c["observed"] for c in [parent] + specialists}:
        return "unknown", "the models in the usage totals aren't the ones the agents ran on"
    if ev["overrides"]:
        return "overridden", "set by " + ", ".join(map(str, ev["overrides"]))
    if ev["fallback"] or any(substituted(c) for c in [parent] + specialists):
        return "overridden", "a model was substituted"
    if any(s["observed"] != parent["observed"] for s in specialists):
        return "mixed", ""
    return "parent-only", ""


def failed_gates(r):
    out = []
    if r.get("exit_status") != "ok":
        out.append(f"exit {r.get('exit_status')}")
    failed = r["details"].get("checks_failed_after")
    if r.get("tests_pass") is not True or failed != []:
        out.append(", ".join(map(str, failed or ["hidden checks"])))
    if r["details"].get("visible_tests_exit_after") != 0:
        out.append("visible tests")
    if r.get("regressions") != 0:
        out.append("regressions")
    if r.get("unrelated_files") != []:
        out.append("unrelated files")
    return out


def specialists_of(r):
    return tuple(sorted((str(c["agent"]), str(c.get("observed")), str(c.get("effort_observed")))
                        for c in calls(r) if "agent" in c))


def count(v):
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= MAX_COUNT


def cache_tokens(r):
    """The cached tokens, or None unless both parts were recorded and add up."""
    parts = [r["details"].get(k) for k in ("cache_creation_tokens", "cache_read_tokens")]
    return r.get("cache_tokens") if all(map(count, parts)) and sum(parts) == r.get("cache_tokens") else None


def effort_seen(r):
    """Every agent ran at the effort it was given, and the parent's is the one the record names."""
    cs = calls(r)
    return bool(cs) and cs[0].get("effort_requested") == r.get("effort") and all(
        c.get("effort_observed") not in (None, "", "cli-default") and c["effort_observed"] == c.get("effort_requested") for c in cs)


def number(v):
    return count(v) or isinstance(v, float) and 0 <= v <= MAX_COUNT


def totals(runs):
    details = [r["details"] for r in runs]
    accepted = sum(not failed_gates(r) for r in runs)
    out = {"runs": len(runs), "accepted": accepted, "labels": sorted({evidence_label(r)[0] for r in runs})}
    for name, values in (("fresh", [r.get("input_tokens") for r in runs]), ("cached", [cache_tokens(r) for r in runs]),
                         ("output", [r.get("output_tokens") for r in runs]), ("seconds", [r.get("duration_seconds") for r in runs]),
                         ("cost", [r.get("cost") for r in runs]), ("reviews", [d.get("reviews") for d in details]),
                         ("repairs", [d.get("repairs") for d in details])):
        valid = (lambda v: count(v) and v > 0) if name == "output" else count if name in ("fresh", "cached", "output") else number
        out[name] = sum(values) if values and all(map(valid, values)) else None
    parts = [out[k] for k in ("fresh", "cached", "output")]
    out["tokens_per_accepted"] = sum(parts) / accepted if accepted and None not in parts else None
    return out


def compare(records, control, candidate, vary, runs):
    for i, r in enumerate(records, 1):
        if malformed(r):
            raise ValueError(f"record {i}: {malformed(r)} is missing or has the wrong type")
    records = [r for r in records if r["arm"] in (control, candidate) and not r["details"].get("dry_run")]
    rows = []
    for task in sorted({r["task_id"] for r in records}):
        group = sorted((r for r in records if r["task_id"] == task), key=lambda r: r["run_id"])
        a, b = ([r for r in group if r["arm"] == arm] for arm in (control, candidate))
        reasons = []
        for arm, rs in ((control, a), (candidate, b)):
            if len(rs) < runs:
                reasons.append(f"{arm}: {len(rs)} of {runs} runs recorded")
        if len({r["run_id"] for r in group}) != len(group):
            reasons.append("duplicate run_id")
        for r in group:
            for gate in failed_gates(r):
                reasons.append(f"{r['run_id']}: failed gate ({gate})")
            label, why = evidence_label(r)
            if label in ("unknown", "overridden"):
                reasons.append(f"{r['run_id']}: models {label} ({why})")
            if not effort_seen(r):
                reasons.append(f"{r['run_id']}: the requested effort was not observed")
            loaded = [str(p).split("@")[0] for p in r["details"].get("loaded_plugins") or []]
            if ("craftsman" in loaded) != bool(r.get("plugin_version")):
                reasons.append(f"{r['run_id']}: the loaded plugins don't fit plugin_version")
            if str(r["details"].get("harness_sha")).endswith("+dirty"):
                reasons.append(f"{r['run_id']}: harness_sha is not a clean commit")
        # The arm without the plugin records null for it; a record without the key says nothing.
        sources = {k: (lambda r, k=k: r.get(k)) for k in TOP_KEYS}
        sources["plugin_version"] = lambda r: r["plugin_version"] or "none" if "plugin_version" in r else None
        sources.update({k: (lambda r, k=k: r["details"].get(k)) for k in DETAIL_KEYS})
        sources[OBSERVED["model"]] = lambda r: (calls(r) or [{}])[0].get("observed")
        sources[OBSERVED["effort"]] = lambda r: (calls(r) or [{}])[0].get("effort_observed")
        required = set(sources)
        for key in sorted({k for r in group for k in r} - OUTCOMES - set(TOP_KEYS)):
            sources["top-level " + key] = lambda r, k=key: r.get(k)
        for key in sorted({k for r in group for k in r["details"]} - DETAIL_OUTCOMES - set(DETAIL_KEYS)):
            sources["details." + key] = lambda r, k=key: r["details"].get(k)
        for key, src in sources.items():
            varied = key if key in (VARIES[vary], OBSERVED.get(vary)) else None
            left, right = ({json.dumps(sorted(map(str, v)) if isinstance(v, list) else v, sort_keys=True)
                            for v in map(src, rs)} for rs in (a, b))
            if key in required and {"null", '""'} & (left | right):
                reasons.append(f"{key} is not recorded for every run")
            elif len(left) > 1 or len(right) > 1:
                reasons.append(f"{key} changes within an arm")
            elif a and b and key == varied and left == right:
                reasons.append(f"{key} does not differ between the arms")
            elif a and b and key != varied and left != right:
                reasons.append(f"{key} differs between the arms")
        if len({specialists_of(r) for r in group}) > 1:
            reasons.append("specialists, their models or effort differ between runs")
        ta, tb = totals(a), totals(b)
        if not ta["accepted"] or not tb["accepted"]:
            reasons.append("an arm has no accepted run")
        elif ta["tokens_per_accepted"] is None or tb["tokens_per_accepted"] is None:
            reasons.append("tokens are not recorded for every run")
        verdict = "NOT COUNTED" if reasons else "LOWER" if tb["tokens_per_accepted"] < ta["tokens_per_accepted"] else "NOT LOWER"
        rows.append({"task": task, "verdict": verdict, "reasons": reasons, "control": ta, "candidate": tb})
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("jsonl")
    ap.add_argument("--control", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--vary", required=True, choices=sorted(VARIES))
    ap.add_argument("--runs", type=int, default=5, help="runs each arm must have per task (default 5, as in the protocol)")
    args = ap.parse_args()
    if args.runs < 1:
        ap.error("--runs must be at least 1")
    try:
        with open(args.jsonl, encoding="utf-8") as f:
            records = [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError) as exc:
        ap.error(f"cannot read {args.jsonl}: {exc}")
    if not records or not all(isinstance(r, dict) for r in records):
        ap.error("the file must hold one JSON object per line")
    try:
        rows = compare(records, args.control, args.candidate, args.vary, args.runs)
    except ValueError as exc:
        ap.error(str(exc))
    if not rows:
        ap.error("no real runs for these arms")
    for row in rows:
        print(f"{row['task']}: {row['verdict']}")
        for arm, t in ((args.control, row["control"]), (args.candidate, row["candidate"])):
            per = "n/a" if t["tokens_per_accepted"] is None else f"{t['tokens_per_accepted']:.0f}"
            print(f"  {arm}: accepted {t['accepted']}/{t['runs']}, models {'/'.join(t['labels']) or 'none'}, "
                  f"tokens per accepted run {per} (fresh {t['fresh']}, cached {t['cached']}, output {t['output']}), "
                  f"seconds {t['seconds']}, API-price estimate {t['cost']}, reviews {t['reviews']}, repairs {t['repairs']}")
        for reason in row["reasons"]:
            print(f"  - {reason}")
    print("Descriptive totals of the recorded runs; not a significance test and no quality claim beyond the hidden checks.")


if __name__ == "__main__":
    main()
