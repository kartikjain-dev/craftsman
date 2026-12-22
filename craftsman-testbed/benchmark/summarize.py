#!/usr/bin/env python3
"""Per-task, per-arm summary of run_bench.py records: success counts, medians and ranges.

    python3 summarize.py [results/runs.jsonl] [--include-dry-runs]

Descriptive only. A pilot of a few runs per arm cannot support significance claims.
"""
import argparse
import collections
import json
import pathlib
import statistics

HERE = pathlib.Path(__file__).resolve().parent


def med_range(values, digits=0):
    values = [v for v in values if isinstance(v, (int, float))]
    if not values:
        return "n/a"
    fmt = f"{{:.{digits}f}}".format
    return f"{fmt(statistics.median(values))} [{fmt(min(values))}-{fmt(max(values))}]"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("jsonl", nargs="?", default=str(HERE / "results" / "runs.jsonl"))
    ap.add_argument("--include-dry-runs", action="store_true")
    args = ap.parse_args()

    records = [json.loads(ln) for ln in open(args.jsonl) if ln.strip()]
    if not args.include_dry_runs:
        records = [r for r in records if not (r.get("details") or {}).get("dry_run")]
    groups = collections.defaultdict(list)
    for r in records:
        groups[(r["task_id"], r["arm"])].append(r)
        groups[("ALL TASKS", r["arm"])].append(r)

    cols = ["task", "arm", "n", "success", "timeouts", "regressions", "unrelated", "evidence",
            "duration_s med [range]", "cost_usd med [range]", "in+out tokens med [range]", "diff lines med [range]"]
    rows = []
    for (task, arm), rs in sorted(groups.items(), key=lambda kv: (kv[0][0] == "ALL TASKS", kv[0])):
        ev = [r["evidence_score"] for r in rs if r.get("evidence_score") is not None]
        rows.append([
            task, arm, str(len(rs)),
            f"{sum(bool(r['tests_pass']) for r in rs)}/{len(rs)}",
            str(sum(r["exit_status"] == "timeout" for r in rs)),
            str(sum(r["regressions"] or 0 for r in rs)),
            str(sum(len(r["unrelated_files"]) for r in rs)),
            f"{sum(ev)}/{len(ev)}" if ev else "n/a",
            med_range([r["duration_seconds"] for r in rs], 1),
            med_range([r["cost"] for r in rs], 4),
            med_range([r["input_tokens"] + r["output_tokens"] for r in rs if None not in (r["input_tokens"], r["output_tokens"])]),
            med_range([r["added_lines"] + r["deleted_lines"] for r in rs]),
        ])
    widths = [max(len(c), *(len(row[i]) for row in rows)) if rows else len(c) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    for row in rows:
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)))
    print(f"\n{len(records)} run(s). success = all hidden bug_/reg_ checks pass; regressions = hidden checks "
          "passing at base_sha that fail after; evidence = runs whose last edit was followed by a passing "
          "test command (heuristic; rescore blind before publishing). Medians and ranges only, no significance.")


if __name__ == "__main__":
    main()
