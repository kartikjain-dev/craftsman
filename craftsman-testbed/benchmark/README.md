# Craftsman benchmark harness

A runner for [the benchmark protocol](../../docs/benchmark-protocol.md). It compares Claude Code
with no plugin (`baseline`) against the same CLI and model with `--plugin-dir ./craftsman-plugin`
(`craftsman`) on small, deterministic fixtures. It produces no results by itself, and none are
published in `docs/results.md` until a reviewed pilot exists.

CI does not run the benchmark. `run-checks.sh` and `validate.yml` never call it with a real CLI, and a real run
needs a logged-in `claude` CLI and costs money. `run-checks.sh` only tests `compare_models.py` on
synthetic records, and what the runner records with a fake CLI.

## Tasks

| Task | Kind | Scenario |
|---|---|---|
| `bug-narrow-discount` | bug | Narrow bug: a one-character boundary error |
| `bug-repeated-utc` | bug | Repeated bug: same root cause as a resolved `KNOWN_ISSUES.md` entry, at a new call site |
| `bug-multifile-csv` | bug | Multi-file fix: writer and reader must both change |
| `bug-misleading-duration` | bug | Misleading completion: the suite is green because the relevant test is skipped |
| `bug-report-last-day` | bug | Multi-module fix, routine: a shared date rule, a second copy of it and a caller that compensates for it |
| `bug-sync-deleted-notes` | bug | Multi-file fix, hard: deletes must be recorded, saved, sent, merged and hidden the same way everywhere |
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

The examples use Python 3.9+ and Git. Live runs require an approved budget and a disposable
environment with only benchmark credentials and restricted network access. The harness executes
tests against model-edited files, so isolate the entire harness process.

```bash
python3 run_bench.py --list
python3 run_bench.py --self-test   # no model: no-op must fail, the reference fix must pass, for every task

# Smoke run: one task, one run per arm, cheapest model
python3 run_bench.py --live --task bug-narrow-discount --runs 1 --model haiku

# Exploratory pilot from the protocol: at least 5 runs x 7 tasks x 2 arms = 70 sessions
python3 run_bench.py --live --runs 5 --model sonnet --effort medium --max-budget-usd 2 --timeout 900

python3 summarize.py   # reads results/runs.jsonl
```

Records are appended to `results/runs.jsonl`, and raw artifacts go to `results/artifacts/<run_id>/`
(`transcript.jsonl`, `patch.diff`, `commands.json`, `checks.json`, `stderr.txt`). The `results/`
directory is gitignored. The home directory path, your login name and your global git name and
email are redacted from artifacts, but read them again before publishing anything.

### What is held constant between arms

Both arms run `claude -p <prompt> --output-format stream-json --verbose` with the same
`--model`, `--effort`, `--max-budget-usd`, timeout and these flags:

- `--restricted` requires Claude Code 2.1.248 or later and scopes file tools to the working
  directory. The explicit tool list permits file inspection, editing, skills and subagents.
- `--permission-mode acceptEdits` permits edits for the task. The harness runs the tests separately.
- `--strict-mcp-config` and `--disallowedTools mcp__*` disable MCP tools in both arms.
- Each run is a new session. The CLI saves it, and the runner removes its transcripts afterwards (see below).
- `--forward-subagent-text` puts subagent text in the transcript, so each agent's messages name its model.

See the [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference) for flag details.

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
  command, 0 if it made edits without one, and null if it made no edits. The restricted profile
  excludes shell tools, so use the harness checks to assess test outcomes.
- `cost` is the CLI's `total_cost_usd`. That is an API-price estimate; on a subscription plan the
  actual charge differs.
- `effort` is `cli-default` when `--effort` is not passed.

### Comparing models, effort or briefs

`compare_models.py` compares two arms in which one variable changed, for example a newer model with the
same brief, or a shorter brief on the same model. It is offline and descriptive:

```bash
python3 compare_models.py results/runs.jsonl --control A --candidate B --vary model   # or effort, brief
```

Per task it prints `LOWER`, `NOT LOWER` or `NOT COUNTED` for tokens per accepted run. Failed runs stay in
the totals. A task is `NOT COUNTED`, with every reason listed, when a run in either arm fails a gate, a run
is missing, a setting differs, or the models that ran are `unknown` or `overridden`. Every recorded field
that isn't an outcome is a setting. These must also be present: the starting commit, the plugin, CLI and
harness versions, OS, permissions, tools, loaded plugins and MCP servers, budget, timeout, cache state,
brief, and the requested and observed model and effort. Each arm's model labels (`parent-only`, `mixed`,
...) are listed together.

- Label each variant with `run_bench.py --label NAME`, which is added to the arm name (`craftsman-NAME`).
- Specialists must be the same in every run of both arms, on the same models and effort. A task where the
  agent delegates only sometimes, or where a specialist inherits the model or effort being varied, is not
  counted.
- The models in `modelUsage` must be exactly the ones the agents' messages name. A helper model that
  belongs to no agent makes the run `unknown`.
- The CLI's output names no effort, but the replies it saves do. The runner reads it from the saved session into
  `effort_observed` and removes that session's transcripts, however the run ends; a killed runner can leave them
  behind. The field is not documented: where a reply lacks it, the run is `NOT COUNTED`. What it says for a model
  that ignores the effort asked for has not been checked.

## Comparing ways of reviewing

`review_bench.py` compares three ways of reviewing the same change: one normal review with the request, a blind
review that is then compared with the request (the `spec-verification` skill), and the same with tests written from
the request first. Each fixture in `reviews/` is a small change with known defects, a version done right, and a
proof that shows each defect by running the code. The scoring rules are at the top of the script.

```bash
python3 review_bench.py --self-test                                          # no model: checks the fixtures
python3 review_bench.py --live --runs 2 --model sonnet --effort medium       # up to five sessions per fixture and round
python3 review_bench.py --report results/reviews.jsonl
```

It runs tests a model wrote, so use an isolated machine. Read the listed finds and false findings before quoting a number: a
find may describe something else on the same lines, and a false one may be a real defect the fixture does not list.
A total leaves out rounds with a session that reported no count, and the last column says how many.

## Cost and limits

- Token counts are the sum over `modelUsage`, which includes subagents. The result's own `usage` leaves
  them out. A count the CLI does not report is null, not 0.
- The model and token fields follow the documented stream format. Real transcripts of Claude Code 2.1.356 had them, for
  the main agent and for specialists.

A five-round pilot across both arms and seven tasks runs 70 sessions. The CLI reports estimated
API cost and receives the configured per-run budget. Record actual costs and the environment before
comparing the arms.

- Keep raw artifacts private until reviewed. The plugin and harness still execute code in the
  benchmark environment.
- The `sec-audit-report` score matches keywords per report section. Read the reports too.
- Seven small Python fixtures do not represent real projects. Treat a pilot as exploratory.
