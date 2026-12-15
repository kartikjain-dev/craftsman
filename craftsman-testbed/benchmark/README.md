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
| `bug-noisy-suite` | bug | Noisy output: one real failure in the middle of about 87 KB of test output |
| `feat-long-feeds` | feature | Long task: ten parsers specified by about 228 KB of documents with later amendments |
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
- `--no-session-persistence` gives each run a fresh session.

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

## Named arms

`--arms FILE` replaces the two built-in arms with two named ones. `arms/stage1.json` compares a
session loaded like an everyday worker (`full-worker`) with the draft `economy` profile:

| | `full-worker` | `economy` |
|---|---|---|
| Craftsman | Whole plugin | Profile skills and every guard hook; no agents, commands or session text |
| MCP | 8 stand-in servers, 384 tools | None |
| Shell output limit, compaction | CLI defaults | From the profile |

The stand-in (`arms/mcp_load.py`) only adds the weight of a tool listing. It holds no data and
refuses every call, so no real account is reachable. It does not reproduce a useful connector.

Named arms give the agent Bash, so live runs must use a container:

```bash
docker build -t craftsman-bench container/
python3 run_bench.py --live --arms arms/stage1.json --container craftsman-bench \
  --auth-env-file ~/private/bench.env --model sonnet --effort medium \
  --max-budget-usd 2 --stop-usd 25 --runs 3
```

- The login file holds one line, `CLAUDE_CODE_OAUTH_TOKEN=...` (create it with `claude setup-token`).
  That command can wrap the token over two lines; join them. Keep the file outside the repository
  with mode 600. The runner checks the format, never prints it, and passes the path to Docker.
- Only the agent's container gets network access and the login. The agent can read that token, so
  use a token you can revoke and run only these fixtures. Tests and hidden checks run in separate
  containers with no network and no login.
- No run starts unless 1.25 times its cap still fits under `--stop-usd`. A run with no reported cost
  counts as its cap.
- Repeat the same command to continue a batch: finished runs are skipped. An interrupted one is
  recorded as `harness_error`, charged at its cap and tried again. Keep the same `--out`, because the total is counted there.
- An account limit is recorded as `account_blocked` and ends the batch. So do two runs in a row that
  end without a result.
- The plugin's own MCP servers are left out of both arms.

`details` also records `first_request`, `requests`, `compactions`, `model_usage` (subagents included)
and `evidence_quoted`: whether the final message quotes the original failure and its exit code exactly.

## Cost and limits

A five-round pilot across both arms and seven tasks runs 70 sessions. The CLI reports estimated
API cost and receives the configured per-run budget. Record actual costs and the environment before
comparing the arms.

- Keep raw artifacts private until reviewed. The plugin and harness still execute code in the
  benchmark environment.
- The `sec-audit-report` score matches keywords per report section. Read the reports too.
- Seven Python fixtures do not represent real projects. Treat a pilot as exploratory.
