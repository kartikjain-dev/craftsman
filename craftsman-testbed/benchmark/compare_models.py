#!/usr/bin/env python3
"""Compare two arms of run_bench.py records where one variable changed: model, effort or brief.

    python3 compare_models.py results/runs.jsonl --control A --candidate B --vary model|effort|brief [--runs 5]

Offline: reads the records, calls no model. Per task it prints LOWER, NOT LOWER or NOT COUNTED (with every
reason) for tokens per accepted run. A candidate run that failed a gate, a run whose models are unknown or
overridden, or a control that isn't matched is NOT COUNTED. Failed control runs stay in the control's total.
Descriptive only: this is not a significance test.

Each record needs details.model_evidence, because aggregate modelUsage can't say which agent ran on what:
    {"parent": CALL, "specialists": [CALL + "agent"], "overrides": [setting names], "fallback": true|false}
    CALL = {"requested", "observed", "effort_requested", "effort_observed"}
run_bench.py does not write it yet, so its records are labelled unknown.
"""
import argparse
import json

ALIASES = ("fable", "opus", "sonnet", "haiku")
VARIES = {"model": "model", "effort": "effort", "brief": "prompt_sha256"}
TOP_KEYS = ("base_sha", "plugin_version", "cli_version", "permissions", "model", "effort")
DETAIL_KEYS = ("budget_usd", "timeout_seconds", "cache_state", "tools", "prompt_sha256")
MAY_BE_NONE = ("plugin_version",)  # the arm without the plugin records none


def substituted(call):
    want, got = call["requested"], call["observed"]
    return f"-{want}-" not in got if want in ALIASES else want != got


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
    if sorted(str(s.get("agent")) for s in specialists) != sorted(map(str, details.get("subagents_used") or [])):
        return "unknown", "a specialist that ran has no model evidence"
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
    if r.get("tests_pass") is not True:
        out.append(", ".join((r.get("details") or {}).get("checks_failed_after") or ["hidden checks"]))
    if r.get("regressions") != 0:
        out.append("regressions")
    if r.get("unrelated_files") != []:
        out.append("unrelated files")
    return out


def specialists_of(r):
    ev = (r.get("details") or {}).get("model_evidence") or {}
    return tuple(sorted((str(s.get("agent")), str(s.get("observed")), str(s.get("effort_requested")))
                        for s in ev.get("specialists") or [] if isinstance(s, dict)))


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def totals(runs):
    details = [r.get("details") or {} for r in runs]
    accepted = sum(not failed_gates(r) for r in runs)
    out = {"runs": len(runs), "accepted": accepted, "labels": sorted({evidence_label(r)[0] for r in runs})}
    for name, values in (("fresh", [r.get("input_tokens") for r in runs]), ("cached", [r.get("cache_tokens") for r in runs]),
                         ("output", [r.get("output_tokens") for r in runs]), ("seconds", [r.get("duration_seconds") for r in runs]),
                         ("cost", [r.get("cost") for r in runs]), ("reviews", [d.get("reviews") for d in details]),
                         ("repairs", [d.get("repairs") for d in details])):
        out[name] = sum(values) if values and all(map(number, values)) else None
    parts = [out[k] for k in ("fresh", "cached", "output")]
    out["tokens_per_accepted"] = sum(parts) / accepted if accepted and None not in parts else None
    return out


def compare(records, control, candidate, vary, runs):
    records = [r for r in records if r.get("arm") in (control, candidate) and not (r.get("details") or {}).get("dry_run")]
    rows = []
    for task in sorted({str(r.get("task_id")) for r in records}):
        group = sorted((r for r in records if str(r.get("task_id")) == task), key=lambda r: str(r.get("run_id")))
        a, b = ([r for r in group if r["arm"] == arm] for arm in (control, candidate))
        reasons = []
        for arm, rs in ((control, a), (candidate, b)):
            if len(rs) < runs:
                reasons.append(f"{arm}: {len(rs)} of {runs} runs recorded")
        ids = [r.get("run_id") for r in group]
        if None in ids or len(set(ids)) != len(ids):
            reasons.append("missing or duplicate run_id")
        for r in b:
            for gate in failed_gates(r):
                reasons.append(f"{r.get('run_id')}: failed gate ({gate})")
        for r in group:
            label, why = evidence_label(r)
            if label in ("unknown", "overridden"):
                reasons.append(f"{r.get('run_id')}: models {label} ({why})")
        varied = VARIES[vary]
        for key in TOP_KEYS + DETAIL_KEYS:
            src = (lambda r: r.get(key)) if key in TOP_KEYS else (lambda r: (r.get("details") or {}).get(key))
            left, right = {json.dumps(src(r)) for r in a}, {json.dumps(src(r)) for r in b}
            if "null" in left | right and key not in MAY_BE_NONE:
                reasons.append(f"{key} is not recorded for every run")
            elif len(left) > 1 or len(right) > 1:
                reasons.append(f"{key} changes within an arm")
            elif a and b and key == varied and left == right:
                reasons.append(f"{key} does not differ between the arms")
            elif a and b and key != varied and left != right:
                reasons.append(f"{key} differs between the arms")
        if len({specialists_of(r) for r in group}) > 1:
            reasons.append("specialists, their models or effort differ between runs")
        if vary == "effort":
            for r in group:
                call = ((r.get("details") or {}).get("model_evidence") or {}).get("parent") or {}
                if call.get("effort_observed") != r.get("effort"):
                    reasons.append(f"{r.get('run_id')}: the requested effort was not observed")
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
    rows = compare(records, args.control, args.candidate, args.vary, args.runs)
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
