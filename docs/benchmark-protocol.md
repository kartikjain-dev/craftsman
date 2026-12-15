---
title: Benchmark protocol
---
# A reproducible Craftsman benchmark

**Status: protocol, not measured performance.** No improvement percentages are claimed.

## Questions

Does adding Craftsman change task success, regression rate, unrelated edits, cost or evidence quality compared with unmodified Claude Code?

## Design

1. Use public, small, deterministic fixtures with fixed starting commits, tests and a written task. Include a narrow bug, repeated bug, multi-file fix and a misleading completion scenario. Keep hidden acceptance tests outside agent-visible context.
2. Run two arms: Claude Code with no Craftsman plugin, and the same CLI/model with a pinned Craftsman release. Record model ID, effort, versions, OS, tool permissions, token budget, seed if supported, exact task and starting SHA. Disable other plugins in both arms. Record optional integrations separately.
3. Run at least five independent clean sessions per task per arm as an exploratory pilot, alternating order. Use disposable worktrees; no credentials or private repositories. Do not reuse session context. Set identical timeout and budget rules.
4. Save patches, commands and exit codes, test outcomes, token usage and measured duration. Redact secrets and personal information before publishing.
5. Score blind to arm where possible; use predeclared task-specific acceptance checks. Count unsuccessful runs and timeouts, not only successes.

| Metric | Definition |
|---|---|
| Task success | All required acceptance tests pass |
| Regression | Previously passing tests fail |
| Scope creep | Changes outside predeclared relevant files, reviewed for necessity |
| Diff size | Added plus removed lines, with generated files reported separately |
| Evidence quality | Completion claims supported by actual command results |
| Cost | Report actual input/output/cache usage and pricing assumptions |
| Duration | Wall-clock time, including failed attempts |

Publish per-task outcomes, raw sanitized artifacts, medians and ranges; avoid statistical overclaims from a small pilot. Distinguish the existing illustrative examples from controlled measurements.

## Run record

Record: run_id, task_id, arm, base_sha, plugin_version, model, effort, cli_version, permissions, exit_status, tests_pass, regressions, added_lines, deleted_lines, changed_files, unrelated_files, evidence_score, input_tokens, output_tokens, cache_tokens, duration_seconds, cost_currency, cost, artifact_link.

A runnable harness for this protocol (fixtures, hidden checks, runner and summarizer) is in [craftsman-testbed/benchmark](https://github.com/kartikjain-dev/craftsman/tree/main/craftsman-testbed/benchmark); it reports no results by itself.

Start with the existing [testbed](https://github.com/kartikjain-dev/craftsman/tree/main/craftsman-testbed) where applicable. A local validation script is not itself a model benchmark.
