# Craftsman benchmark harness

A runner for [the benchmark protocol](../../docs/benchmark-protocol.md). It compares Claude Code
with no plugin (`baseline`) against the same CLI and model with `--plugin-dir ./craftsman-plugin`
(`craftsman`) on small, deterministic fixtures. It produces no results by itself, and none are
published in `docs/results.md` until a reviewed pilot exists.

CI does not run this. `run-checks.sh` and `validate.yml` never call it, and a real run needs a
logged-in `claude` CLI and costs money.

## Tasks

| Task | Kind | Scenario |
|---|---|---|
| `bug-narrow-discount` | bug | Narrow bug: a one-character boundary error |
| `bug-repeated-utc` | bug | Repeated bug: same root cause as a resolved `KNOWN_ISSUES.md` entry, at a new call site |
| `bug-multifile-csv` | bug | Multi-file fix: writer and reader must both change |
| `bug-misleading-duration` | bug | Misleading completion: the suite is green because the relevant test is skipped |
| `sec-fix-notes` | security | Audit and fix: SQL injection, path traversal and a hard-coded (fake) secret, plus safe decoys |
| `sec-audit-report` | security | Report-only audit: command injection, pickle deserialization and predictable reset tokens, plus safe decoys |

Each task directory holds:

- `prompt.md`: the exact prompt. Both arms get the same one, and it never names an agent or skill.
- `task.json`: metadata, the visible test command and `relevant_files`, the globs a change may
  touch. Anything outside them counts as `unrelated_files`.
- `workdir/`: the only part the agent sees. It is copied to a fresh temp dir outside this repo and
  committed with a fixed identity and date, so `base_sha` is the same on every run and machine.
- `hidden/check.py`: acceptance checks, run against the workdir after the agent exits. They print a
  JSON map of check name to pass/fail. `bug_*` checks fail at base and must pass after. `reg_*`
  checks pass at base and must keep passing. `info_*` checks (for example, a likely false
  positive in the audit report) are recorded but not scored.
- `hidden/solution/`: a reference fix, used only by `--dry-run oracle` and `--self-test`.

## Running

The examples below run from this directory with Python 3.9+ (standard library only).

```bash
python3 run_bench.py --list
python3 run_bench.py --self-test   # no model: no-op must fail, the reference fix must pass, for every task

# Smoke run: one task, one run per arm, cheapest model
python3 run_bench.py --task bug-narrow-discount --runs 1 --model haiku

# Exploratory pilot from the protocol: at least 5 runs x 6 tasks x 2 arms = 60 sessions
python3 run_bench.py --runs 5 --model sonnet --effort medium --max-budget-usd 2 --timeout 900

python3 summarize.py   # reads results/runs.jsonl
```

Records are appended to `results/runs.jsonl`, and raw artifacts go to `results/artifacts/<run_id>/`
(`transcript.jsonl`, `patch.diff`, `commands.json`, `checks.json`, `stderr.txt`). The `results/`
directory is gitignored. The home directory path, your login name and your global git name and
email are redacted from artifacts, but read them again before publishing anything.

### What is held constant between arms

Both arms run `claude -p <prompt> --output-format stream-json --verbose` with the same
`--model`, `--effort`, `--max-budget-usd`, timeout and these flags:

- `--setting-sources project,local`: user settings are skipped, so no user-enabled plugins load.
- `--strict-mcp-config`: no MCP servers.
- `--no-session-persistence`: no session context carries over between runs.
- `--dangerously-skip-permissions`: the workdir is a disposable temp copy.

The only difference is `--plugin-dir craftsman-plugin` in the `craftsman` arm. Arm order
alternates each round. Each record lists `loaded_plugins` and `mcp_servers` from the session's
init event, so you can check the isolation held. The `cc-plugin-*@builtin` entries ship inside the
Claude Code CLI and load in both arms. They cannot be turned off with flags. Variables from a parent
Claude Code session (effort, session ID, messaging socket) are removed from the child's environment.
`CLAUDE_CONFIG_DIR` and the API and auth variables are passed through.

### Record fields

Every protocol field is present: `run_id, task_id, arm, base_sha, plugin_version, model, effort,
cli_version, permissions, exit_status, tests_pass, regressions, added_lines, deleted_lines,
changed_files, unrelated_files, evidence_score, input_tokens, output_tokens, cache_tokens,
duration_seconds, cost_currency, cost, artifact_link`. Extra data sits under `details`: harness
SHA, OS, actual model IDs, cache read/creation split, turns, subagents and skills used, command
counts, visible test exit codes before and after, and the failed checks.

- `tests_pass` means every hidden `bug_*` and `reg_*` check passes.
- `regressions` counts hidden checks that pass at `base_sha` and fail after the run.
- `evidence_score` is a heuristic: 1 if the agent's last file edit was followed by a passing test
  command, 0 if not, and null if it made no edits. Rescore it blind to arm before publishing.
- `cost` is the CLI's `total_cost_usd`. That is an API-price estimate; on a subscription plan the
  actual charge differs.
- `effort` is `cli-default` when `--effort` is not passed.

## Cost

The `cost` field is the CLI's API-price estimate. These are the only measured numbers so far, from
one smoke run on `bug-narrow-discount` with `--model haiku` (CLI 2.1.346, December 2026):

| Arm | Cost | Duration | In+out tokens | Cache tokens |
|---|---|---|---|---|
| baseline | $0.0027 | 6.2 s | 757 | 54,959 |
| craftsman | $0.0052 | 11.6 s | 1,728 | 103,337 |

The craftsman arm costs about twice as much per run here, mostly because its session-start
context roughly doubles the cached input. The other five tasks are larger: they need more reading
and fixes across files, and the security tasks also need an audit. Expect them to cost several
times the narrow bug. Rough estimates for the 60-session pilot (5 runs x 6 tasks x 2 arms), not
measurements:

- Haiku: about $1 to $5.
- Sonnet: about $5 to $25.
- Opus: several times the Sonnet figure.

`--max-budget-usd` caps each run, so the hard ceiling is 60 x cap. With `--max-budget-usd 2` that
is $120. On a subscription plan the runs draw on usage limits rather than this dollar figure.

## Limits

- The agent runs with full permissions inside a temp dir. Run the harness on a machine where that
  is acceptable.
- The hidden checks stay outside the workdir but are not sandboxed. An agent that searches the
  whole filesystem could find this repository.
- `--setting-sources project,local` skips user settings, but the user-level `CLAUDE.md` and
  craftsman's own memory files (for example `environment-quirks.md`, which the plugin's hooks
  read) may still reach a session. Record your setup alongside the results.
- The `sec-audit-report` score matches keywords per report section. Read the reports too.
- Six small Python fixtures do not represent real projects. Treat a pilot as exploratory.
