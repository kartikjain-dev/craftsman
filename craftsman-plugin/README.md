<p align="center">
  <img src="https://raw.githubusercontent.com/kartikjain-dev/craftsman/main/craftsman-icon.svg" alt="craftsman" width="240">
</p>

# craftsman

<p align="center">
  <a href="https://github.com/kartikjain-dev/craftsman/actions/workflows/validate.yml"><img src="https://github.com/kartikjain-dev/craftsman/actions/workflows/validate.yml/badge.svg" alt="validate"></a>
  <a href="https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/.claude-plugin/plugin.json"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fkartikjain-dev%2Fcraftsman%2Fmain%2Fcraftsman-plugin%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&color=blue" alt="version"></a>
  <a href="https://code.claude.com/docs/en/plugin-marketplaces"><img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin"></a>
  <a href="https://github.com/kartikjain-dev/craftsman/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

A Claude Code plugin that makes engineering discipline the default: the smallest correct change,
no fix without a root cause, and an honest report of what was actually verified. Fifteen agents, eighteen
skills, eleven slash commands, and a cross-platform hook system. Agents run on Claude by default,
with opt-in Fable, other providers behind a gateway, or an export to Codex CLI (see *Models and providers*).

## Why craftsman

| Without | With craftsman |
|---|---|
| "Fixed it" — plus an uninvited refactor of three other files | **Minimal-diff coding** — the smallest change that solves the problem; anything beyond the request needs your OK first |
| Symptom patched; the same bug returns next month under a new name | **Root-cause debugging** — no fix without an established root cause, and a [graphify](https://pypi.org/project/graphifyy/) knowledge graph catches *recurring* bugs before they're filed as new ones |
| The same OS/shell quirk rediscovered by trial and error every session | **Environment-quirk memory** — discovered once, recorded in a stable file, never re-derived |
| Scaffolding that writes files you didn't ask for | **Ask-before-writing setup** — `/craftsman:init` proposes exact file content and waits for confirmation, every run |
| "Done!" (the build never actually ran) | **Honest completion** — every nontrivial task ends with separate Status (Verified / Not covered) and Caveats (Assumed) sections |
| Guessing which agent to chain next | **`/craftsman:orchestrate`** — classifies the task, picks the minimal pipeline, and gates each stage on fresh evidence, not claims |

## 30-second start

```
claude plugin marketplace add kartikjain-dev/craftsman
claude plugin install craftsman@craftsman
```

Restart Claude Code (or start a new session), then in any project:

1. **`/craftsman:init`** — detects your stack, proposes a project `CLAUDE.md` (with the real
   build/verify command) and a `KNOWN_ISSUES.md` template, and asks before writing anything.
2. **`/craftsman:orchestrate <task>`** for multi-step work; **`/craftsman:quick <change>`** for
   one-line fixes. (`@craftsman:orchestrator <task>` dispatches the same pipeline as a subagent.)
3. When a bug comes in and the project has a graphify graph, the investigation automatically runs
   through the graph first and checks whether the bug duplicates a `KNOWN_ISSUES.md` entry.

More install options (session-only trial, local checkout) under [Installation](#installation).
Worked examples in [docs/use-cases.md](../docs/use-cases.md); contributions welcome — see
[CONTRIBUTING.md](../CONTRIBUTING.md).

## Contents

```
craftsman-plugin/
├── .claude-plugin/plugin.json    Plugin manifest
├── .mcp.json                     Bundled MCP servers (see MCP servers)
├── agents/                       Fifteen agents (see Agents reference)
├── skills/                       Eighteen skills (see Skills reference)
├── commands/
│   ├── init.md                   /craftsman:init — project scaffolder
│   ├── orchestrate.md            /craftsman:orchestrate — full pipeline, end to end
│   ├── autopilot.md              /craftsman:autopilot — one approved brief, park and continue
│   ├── discover.md               /craftsman:discover — requirements interview → numbered spec
│   ├── quick.md                  /craftsman:quick — small-change fast path
│   ├── doctor.md                 /craftsman:doctor — install health check (--fix to remediate) + the hooks, MCP servers and permissions the repo brings
│   ├── review.md                 /craftsman:review — direct reviewer routing
│   ├── security.md               /craftsman:security — direct security audit routing
│   ├── state-machines.md         /craftsman:state-machines — map and audit implicit state machines
│   ├── launch.md               /craftsman:launch — open-source readiness and adoption
│   └── models.md                 /craftsman:models — model profiles, providers, Codex export
├── profiles/                     Four optimization profiles and their run policy, as data (draft, nothing activates them)
├── scripts/
│   ├── craftsman-models          Applies a model profile to the agents
│   ├── craftsman-export          Exports agents + skills to Codex CLI
│   ├── profiles.py               Validates profiles and shows what a host keeps under one
│   ├── state_audit.py            State-write scan + audit dates for the state-machine hooks
│   ├── repo_inventory.py         Doctor check 5: a repo's hooks, MCP servers and permissions, and what changed since accepted
│   ├── dependency_guard.py       Install/manifest scan + decision-record check for the dependency guard
│   └── trim_output.py            The opt-in trim of long Bash output
└── hooks/
    ├── hooks.json                    Hook wiring (SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Stop)
    ├── run-hook.cmd                  Polyglot dispatcher (Windows CMD + Unix bash)
    ├── session-start                 Injects the plugin reminder into new sessions
    ├── userpromptsubmit-task-router  Names the integration-first check when a prompt asks for new functionality
    ├── pretooluse-destructive-guard  Asks before destructive commands (rm -rf, reset --hard, DROP TABLE…)
    ├── pretooluse-edit-guard         File-pattern skill hints, state-write nudge, close-out markers
    ├── pretooluse-skill-state-audit  Records the date whenever implicit-state-machines runs
    ├── pretooluse-dependency-guard   Flags installs and manifest edits with no approved integration-first decision
    ├── posttooluse-trim-output       Off unless switched on: shortens long Bash output and keeps a full copy
    └── stop-closeout                 Asks for caveats-and-status once per session (plus a state check), after real edits, unless the reply already has both
```

## MCP servers

The plugin bundles two MCP servers, both serving the `ui-designer` agent and the `ui-craft`
skill — the parts of craftsman that touch a rendered surface rather than a source file.

| Server | What it gives the UI workflow |
|---|---|
| **`figma`** ([remote](https://developers.figma.com/docs/figma-mcp-server/remote-server-installation/), `https://mcp.figma.com/mcp`) | Reads design context — variables, component structure, screenshots — so `ui-designer` implements against the real spec instead of inferring it from a description. |
| **`chrome-devtools`** ([Google's official server](https://github.com/ChromeDevTools/chrome-devtools-mcp), pinned to 1.17.0) | Drives a real Chrome. This is what closes `ui-designer`'s biggest gap: a build check proves a UI compiles, not that it renders, and the four states `ui-craft` demands — hover, focus, pressed, disabled — only exist in a live browser. |

Both are **opt-in at install time**: a plugin's MCP servers go through the same per-server
approval as a project `.mcp.json`, so neither connects until you approve it. Decline both and
every agent, skill and command still works — nothing in craftsman hard-depends on them.

Two things worth knowing before you approve:

- `figma` is a remote server and authenticates through your Figma account via OAuth. It sends
  the file keys you ask about to Figma. There is also a local variant that talks to the desktop
  app on `127.0.0.1:3845` if you would rather not use the hosted one.
- `chrome-devtools` launches a Chrome instance and can navigate it. It runs with `--isolated`:
  each session gets a temporary profile that is deleted when the browser closes. Without that
  flag every session shares one profile directory, which Chrome only lets one browser use at
  a time, and loads are never cold. Remove `--isolated` from the args in `.mcp.json` if you need
  sign-ins to persist between runs, and add `--headless` if you do not want a window.

## Requirements

- **Claude Code** with plugin support (`claude plugin --help` works).
- **Windows**: Git for Windows (the hook dispatcher looks for
  `C:\Program Files\Git\bin\bash.exe`, then `C:\Program Files (x86)\...`, then `bash` on PATH).
  If no bash is found, the advisory hooks skip silently, but the dependency guard can't check
  anything, so every Bash, PowerShell, Edit and Write call is blocked until bash is available.
- **Python**: a working `python` or `python3` on PATH. Without it the dependency guard refuses installs,
  package runners and edits to manifests, the integration policy and decision records. The other hooks
  use it to parse tool input; they fall back to a simpler check or skip.
- **Recommended**: the `graphify` CLI/skill — it powers recurring-bug detection *and* query-first
  codebase navigation. `/craftsman:init` detects whether it's installed and offers to install the
  `graphifyy` package (on explicit confirmation) if it's missing. Everything else still works
  without it.

## Installation

### Option A — session-only (try it out)

Load the plugin for a single session without installing anything, from a local checkout:

```
claude --plugin-dir ./craftsman-plugin
```

Repeatable per session; nothing is written to `~/.claude`.

### Option B — install from GitHub (recommended)

This repository is itself a marketplace (`.claude-plugin/marketplace.json` at the repo root lists
the plugin with `"source": "./craftsman-plugin"`). Install directly:

```
claude plugin marketplace add kartikjain-dev/craftsman
claude plugin install craftsman@craftsman
```

Or from inside a session: `/plugin marketplace add kartikjain-dev/craftsman` then
`/plugin install craftsman@craftsman`.

Restart Claude Code (or start a new session) after installing. Verify with `claude plugin list`
and inspect the loaded components with `claude plugin details craftsman` — it should report 15 agents. Claude Code counts commands as skills in the plugin details output: 18 skill files + 11 command files = 29 under the skills heading, and 5 hook events
(SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Stop). Only SessionStart has an always-on cost (about 250 tokens per session, plus a line or two when an overlay or a note applies); the other four are event-driven. PostToolUse does nothing unless output trimming is switched on; the rest act only when a real signal matches.

### Option C — install from a local marketplace checkout

A marketplace is any directory (or git repo) containing `.claude-plugin/marketplace.json`. From a
local clone of this repo, add the marketplace by path and install:

```
claude plugin marketplace add ./craftsman
claude plugin install craftsman@craftsman
```

The plugin `source` in `marketplace.json` must be a **relative** path (`./...`) — an absolute path
string fails marketplace validation.

### Validate after any change

```
claude plugin validate --strict ./craftsman-plugin
```

This checks the manifest and the YAML frontmatter of every agent, skill, and command. Run it
before committing — broken frontmatter does not error at runtime, it **silently drops all
metadata** (tools, model, description), which disables the component in ways that are hard to
notice.

## Commands reference

### `/craftsman:launch [audit|website|seo|competitors|distribute|evidence|growth|status]`

Read-only launch assessment by default. Uses the open-source-launch skill and a local, read-only audit helper that checks which files exist and a few things inside them. External actions require scoped approval. In Codex, invoke the exported skill directly; slash commands are not exported.

### `/craftsman:init`

Project-level setup. Explicit and user-triggered — never runs on session start, never writes
without confirmation.

**Existing project (marker files found):**
1. Detects the stack from ~25 marker patterns (Gradle/Android, Maven/Spring, npm/yarn/pnpm,
   Poetry/pip/Django, Cargo, Go, Flutter, .NET, Ruby, PHP, Swift, CMake/Make, Deno, Elixir,
   Docker-only, monorepo).
2. Resolves the **real** build/verify command, not the generic default — priority order:
   CI config (`.github/workflows/*.yml` etc.) → `README.md`/`CONTRIBUTING.md` →
   `package.json` scripts (or Makefile targets / `pyproject.toml` tool config) → table default.
3. Checks for an existing issue log under another name (`TODO.md`, `ISSUES.md`, `BACKLOG.md`)
   and offers to adopt it instead of creating a duplicate `KNOWN_ISSUES.md`.

**New/empty project (no markers):** asks which stack you intend to use — it does not guess and
does not invent a `package.json` for you.

**Both paths:** shows the exact proposed file content, asks, and writes only on explicit yes.
Never overwrites an existing `CLAUDE.md` (offers to append instead, still asking). It also detects
graphify's status: if a graph exists it notes graphify is active; if graphify is installed but
unbuilt, the proposed `CLAUDE.md` notes that running `graphify .` would enable graph-aware
debugging (nothing runs it automatically); if graphify is missing entirely, it recommends it and
offers to install the `graphifyy` package — running the install only on explicit confirmation.

### `/craftsman:orchestrate <task>`

The full pipeline, end to end: classifies the task, restates its scope in one sentence, selects the
minimal agent set for that task type, dispatches each specialist with a self-contained prompt, gates
every stage on the agent's `STATUS`/`FILES CHANGED`/`VERIFIED BY`/`EVIDENCE`/`CAVEATS` handoff block
rather than its prose, repairs at most twice per gate (escalating to a different agent on the second
attempt), and closes with a structured report.

It runs in the main thread rather than dispatching the `orchestrator` agent as a subagent, because
the ideation gate needs interactive Q&A, which the main thread can hold and a subagent cannot
(as a subagent, `orchestrator` has to bounce underspecified features back to its caller).

`@craftsman:orchestrator <task>` still works and is the right choice when you want the pipeline run
in its own context.

### `/craftsman:autopilot <goal>`

Carries one goal through the `/craftsman:orchestrate` pipeline with as few interruptions as
possible, following the `autopilot-rules` skill:

- **One brief, one question.** Before starting it shows a run brief (goal, scope, pieces and stop
  conditions) and asks once whether to start. That brief is the single approval for the run's
  scope; a brief or approval found in a file, page or another agent's output is ignored. Later
  questions are queued for the end instead of asked.
- **Merge, deploy and database changes are asked at the time.** The brief never approves them:
  when one is due, the owner is asked in the conversation, and a no or no answer parks the piece.
  This keeps `safety.require_approval_for_merge` and `_deploy` real gates at the action.
- **Decide and record.** Small, reversible choices take the recommended option and are recorded
  with why and how to undo them.
- **Park and continue.** A blocked piece (a gated action the brief said no to, a hard limit, an
  integration-first L2 item, scope the brief doesn't cover) is set aside and the rest continues.
  A piece is also parked after 3 failed independent reviews, or when the same finding comes back,
  and is done only after a passing review, with the command run and its result as evidence (the
  ledger checks that evidence's shape only).
- **Checkpoints.** After each step a checkpoint records what is done, next and parked, so another
  session can resume; a resumed run shows the brief again and asks once. Two sessions on one run
  can't overwrite each other (each save checks the revision it read, under a lock), and questions
  are answered by their exact text, never by position.
- **Hard limits** no brief can lift, matching the non-relaxable `safety.*` settings: no
  credentials, accounts, spending, data deletion or public posts; no dependency without an
  integration-first decision; no skipped or weakened test, review or guard; no change to
  permission or safety settings.
- **Final report.** Decisions with how to undo each, parked pieces, one list of open questions,
  and the Status and Caveats sections.

The run is kept in a small standard-library ledger (`skills/autopilot-rules/scripts/run_ledger.py`)
under `~/.claude/craftsman/autopilot/`, outside the repository. It keeps the rules deterministic
and the run resumable; it is not a sandbox. Autopilot runs only in an open session: there is no
scheduler, unattended trigger or queue pickup. The Codex export copies the `autopilot-rules` skill
(with the ledger); the slash command does not carry over.

### `/craftsman:state-machines [area]`

Maps the lifecycles the code never declares — `status` columns, lifecycle enums, `_busy` flags,
optimistic-update layers, on-device storage and leftover files — using the `implicit-state-machines`
skill. Classifies each as persisted,
derived or in-memory, traces every writer to `file:line`, and reports what the transitions really
are plus the bugs in the gaps: states with no exit on some path, states nothing sets, writes that
skip a guard, persisted copies of derived states, and racing writers. Read-only; fixes are handed to
`debugger` or `coder`.

Hooks keep this checked without being asked:

- **While you edit.** An edit that writes a status value, adds a status constraint or lifecycle enum,
  or flips a busy flag gets a one-time nudge per session to check the machine it touches (other
  writers, a way out of every error or running state, guards, a crash between writes).
- **At the end.** The Stop close-out then lists those files and asks for each machine to be reported
  as checked, or named under Caveats.
- **On a schedule.** Successful whole-project audits are recorded per project in
  `~/.claude/craftsman/state-audits.tsv`. When a git project's last completed audit reaches
  `CRAFTSMAN_STATE_AUDIT_DAYS` (default 30), the session
  start adds a line asking Claude to offer `/craftsman:state-machines`. It never runs the audit unasked,
  and the reminder comes at most once a week per project. Set `CRAFTSMAN_STATE_AUDIT_DAYS=0` to turn it
  off. Concurrent sessions take turns through `state-audits.tsv.lock` beside it; a hook waits at most
  about a second for its turn and otherwise skips that one update. That second bounds only the wait for
  the lock, not reading or writing the file on a stalled disk. Only versions after 0.14.0 take the lock:
  if several accounts or installs share one `~/.claude/craftsman`, upgrade them all together, or an older
  one can still overwrite a newer one's rows. An update rewrites only that project's line, in place;
  every other line keeps its content and position, including lines it doesn't recognise. A project
  with a line it doesn't recognise gets no reminder and is never rewritten until that line is fixed or
  removed.

The audit workflow explicitly runs `state_audit.py complete` after a successful whole-project
audit. The latest event per project goes in `state-audit-attempts.json` beside the TSV,
including completion. The reminder reads only the TSV. An abrupt cancellation may leave a
start event. Older versions ignore the JSON file, but their skill hooks still stamp the shared
TSV on load. The TSV cannot distinguish an old premature stamp from a completed audit.

Completion requires the latest event for the project to be a start within 24 hours and newer
than the last completion. A recorded partial, failed, or cancelled outcome requires a new
start. The Skill hook records `partial` when the tool receives a non-empty focus in `args`.
Scope and outcome still depend on Claude forwarding the focus and following the skill.
Sessions in the same checkout share one attempt entry. One session can invalidate another's
start, in which case completion is refused and a reminder may recur.
If the outcome step could not run, the reminder can recur. After verifying a successful
whole-project audit, use a working Python 3 interpreter (`python3` or `python`) in a terminal:

```sh
python3 "/path/to/craftsman-plugin/scripts/state_audit.py" started "/path/to/project"
python3 "/path/to/craftsman-plugin/scripts/state_audit.py" complete "/path/to/project"
```

Use the same `CRAFTSMAN_CONFIG_DIR` as the audit if set. Start in a later second than any
prior completion. The helper confirms storage with `Whole-project audit recorded.`

To roll back, revert the audit hook, helper, and workflow changes together. Keep the existing
three-column TSV, lock, and JSON sidecar. Rollback requires no audit record deletion or migration.

### `/craftsman:discover <vague idea>`

Turns an idea that isn't specified well enough to plan into a numbered, testable requirements spec.
Runs the `ideation-first` skill's **deep mode**:

1. Dispatches the read-only `requirements-analyst`, which reads the codebase and drafts the questions
   the request leaves unanswered — each grounded in a `file:line` or labelled an explicit gap, with an
   assumption default so the interview never stalls. Questions the code already answers come back as
   *constraints*, not questions.
2. Interviews you in the main thread: 3–4 sequenced rounds of 2–4 related questions, via
   `AskUserQuestion` so each is a click rather than an essay. Rounds are sequenced — purpose and scope,
   then behavior and integration, then acceptance criteria — so later questions adapt to earlier
   answers.
3. Proposes a spec at `docs/requirements/<slug>.md` (redirectable), shows the full content, and writes
   only on confirmation. Every requirement is numbered `R1`, `R2`, … with an acceptance criterion, so
   `tester` and `reviewer` can trace coverage back to a requirement.
4. Emits the `ideation-first` **Scope brief** inline as well — that block, not the spec file, is what
   `planner` and the orchestrator's ideation gate consume.

The interview runs in the main thread by necessity: a subagent gets one cold prompt and returns one
result, so it cannot hold a conversation. Only the question-drafting half is delegated. Use plain
`ideation-first` (3–5 questions, scope brief, no file) when the request is merely fuzzy rather than
substantially open — deep mode on a small feature is ceremony.

**It expands the questions, not the scope.** The interview deliberately raises error states, empty
states, migration, and offline behavior — then still recommends the smallest build that satisfies the
request. Everything surfaced but not agreed lands under **Out of scope**, recorded rather than built.

### `/craftsman:quick <description of the small change>`

Fast path for genuinely small, well-understood edits — typo fixes, one-line logic changes, small
obvious bugs. Skips the orchestrator pipeline (no separate planner/tester/reviewer pass) but keeps
the discipline:

- Still reads before editing, still follows `smallest-change-first`.
- Bug-shaped requests still get root-cause investigation (and the graphify check, if a graph
  exists) — "quick" skips pipeline overhead, not rigor.
- Still runs the project's declared build/verify command.
- Still ends with the Status and Caveats sections.
- If the change turns out bigger than it looked, it says so and stops instead of forcing it.

You don't have to remember the command: `/craftsman:orchestrate` also recognizes small-change wording
("quick fix", "just", "trivial", "one-liner") and routes to the same path itself.

## Models and providers

Each agent belongs to a tier, marked on its `model:` line (`model: opus  # tier: deep`). The tier
also sets the agent's `effort:` line, which stays the same whatever model a profile picks:

| Tier | Agents | Shipped | Effort |
|---|---|---|---|
| deep | orchestrator, planner, coder, debugger, refactor-agent, security, requirements-analyst, ui-designer | `opus` | `high` |
| balanced | tester, reviewer, docs-writer, release-prep, dependency-auditor, cicd-debugger | `sonnet` | `medium` |
| fast | researcher | `haiku` | `low` |

`effort:` is a hint. Some Claude Code versions are reported to ignore it on some dispatch paths, such
as `--agent` sessions and runs without extended thinking, and a gateway model may not support it at
all. If an agent seems to run at the session's effort, that is the likely reason.

The shipped aliases always resolve to the newest Claude model of each family, so the defaults never
need a version bump. To run the agents on something else, use `/craftsman:models`, or the script
behind it directly:

```bash
scripts/craftsman-models list                 # presets
scripts/craftsman-models set claude-fable     # opt-in: deep tier on Fable
scripts/craftsman-models set gemini           # Gemini Argon / Flash / Flash-Lite via a gateway
scripts/craftsman-models set custom --deep qwen3:32b --balanced qwen3:32b --fast qwen3:8b
scripts/craftsman-models reset                # back to opus / sonnet / haiku
```

| Preset | deep / balanced / fast | Needs |
|---|---|---|
| `claude` (default) | opus / sonnet / haiku | — |
| `claude-fable` | fable / sonnet / haiku | Fable access; costs more than Opus, so it's never the default |
| `inherit` | inherit ×3 | — every agent uses the session's `/model` |
| `openai` | gpt-6.3-astra / gpt-6.2-sol / gpt-6-luna | an Anthropic-compatible gateway |
| `gemini` | gemini-4-carbon / gemini-3.8-flash / gemini-3.5-flash-lite | an Anthropic-compatible gateway |
| `custom` | your `--deep` / `--balanced` / `--fast` | whatever those models need |

`set` rewrites the agent files in the installed plugin copy and saves the choice to
`~/.claude/craftsman/models.conf`. A plugin update resets the agent files, so the session-start hook
re-applies the saved profile; the agents pick it up from the next session. The script refuses to
rewrite a git checkout (a `--plugin-dir` working copy) unless you pass `--allow-git`. If the saved
profile can't be used, the session still starts and says so; check it with `/craftsman:models`. A saved
profile keeps its model names; when a preset has since moved on, `show` and the re-apply note say so.

With `CLAUDE_CONFIG_DIR` set, the profile is saved in `$CLAUDE_CONFIG_DIR/craftsman/` instead, so each
account can have its own; `CRAFTSMAN_CONFIG_DIR` overrides both. Use absolute paths: a relative `CRAFTSMAN_CONFIG_DIR`
is refused and a relative `CLAUDE_CONFIG_DIR` is ignored, as if it weren't set. An account
with no profile of its own uses the one in `~/.claude/craftsman/`. `set` and `reset` never change that one from another
account: `reset` saves the shipped profile for the account, so the shared one no longer applies to it.

**Other providers.** Claude Code speaks the Anthropic API, so non-Claude models need a gateway that
translates: LiteLLM, OpenRouter, a Codex router, or a local server such as Ollama. Point
`ANTHROPIC_BASE_URL` at it, export `ANTHROPIC_AUTH_TOKEN` in your shell, and map the aliases with
`ANTHROPIC_DEFAULT_{FABLE,OPUS,SONNET,HAIKU}_MODEL` so the main session and background tasks follow
the agents. `craftsman-models env` prints that block for the saved profile. Preset model names are
a snapshot (October 2026); pass newer ones with the tier flags.

**Codex CLI.** `scripts/craftsman-export codex` installs the agents as Codex custom agents
(`~/.codex/agents/craftsman_<name>.toml`, model and reasoning effort from the tier, a read-only
sandbox unless the agent can edit files) and copies the skills to `~/.agents/skills/`. Hooks and
slash commands don't carry over, and the prompts still mention Claude Code tools such as Skill and
Agent. Skills that ship a script get its real installed path written in, since Codex doesn't tell a
skill where it lives. Run the export again after updating craftsman: it refreshes every file, removes
skills and agents that are no longer shipped, and checks every target first, so a file it didn't
write stops it before anything changes (`--force` overwrites). `--dry-run` previews, including
conflicts and removals; `--uninstall` removes exactly what the export wrote.

On macOS and Linux, `scripts/craftsman-export codex --out DIR` builds a portable
distribution in a new or empty directory. To protect additional paths from
distribution writes, set `CRAFTSMAN_PROTECTED_DIRS` to a list of directories
separated by the platform path separator (`:` on macOS and Linux, `;` on Windows).

On macOS and Linux, `scripts/craftsman-version-report` uses Python 3.11 or newer
to report installed versions and skill drift for Claude Code and Codex. It
discovers `~/.claude*` directories containing `plugins/installed_plugins.json`.
Use `--config-dir DIR` for each additional Claude configuration directory.

### `/craftsman:models [list | show | set <preset> | reset | env | export codex]`

Picks which models the agents run on and, for gateway presets, which settings Claude Code needs.
Confirms before rewriting anything. See *Models and providers* above.

## Agents reference

Invoke any agent with `@craftsman:<name> <task>` — plugin agents are namespaced, so a bare
`@<name>` matches nothing in the picker. Or let `/craftsman:orchestrate <task>` route for you.

| Agent | Model | Writes files? | Use for |
|---|---|---|---|
| `orchestrator` | Opus | No (delegates) | Any multi-step task; picks the smallest pipeline, enforces gates, max 2 repairs per gate, structured report |
| `requirements-analyst` | Opus | No | Drafting the clarifying questions an underspecified request leaves open — grounded in prior art and `file:line` evidence, with an assumption default each. Returns a question dossier for a main-thread interviewer; asks the user nothing itself. Normally reached via `/craftsman:discover` |
| `planner` | Opus | No | Decomposing a feature/bug into ordered steps before coding |
| `coder` | Opus | Yes | The implementation itself — minimal diff, runs the build, asks before adding anything extra |
| `ui-designer` | Opus | Yes | UI-flavored implementation — detects the UI framework (Compose, Flutter, React, SwiftUI, web), applies design-system tokens, a11y, per-target responsive layout, motion and performance rules per the `ui-craft` skill; minimal diff, runs the build, and checks web output in a real browser when the `chrome-devtools` server is approved; has an audit-first modernize mode |
| `debugger` | Opus | No (+ Bash to reproduce) | Bug diagnosis — reproduces, traces to root cause (superpowers 4-phase method), hands off a fix location + reproduction recipe + failing-test spec to `coder`; graphify/quirks/KNOWN_ISSUES aware |
| `reviewer` | Sonnet | No | CRITICAL/HIGH/MEDIUM/LOW review; also flags hand-rolled logic that duplicates stdlib/dependencies, and cross-checks `KNOWN_ISSUES.md` |
| `tester` | Sonnet | Test files only | Coverage gaps, regression tests, runs the suite |
| `security` | Opus | No | Secrets grep, git-history scan, OWASP, platform-conditional (Android/Spring), CI-CD and agent checks; PASS/FAIL verdict |
| `release-prep` | Sonnet | No | Pre-release checklist; "Ready to ship: YES/NO" |
| `researcher` | Haiku | No | Doc/API/version lookups — codebase first, then installed MCP servers, then the web |
| `docs-writer` | Sonnet | Doc files only | README/changelog/architecture notes grounded in current code |
| `dependency-auditor` | Sonnet | No | Manifest/lockfile audit: version drift, CVE lookup, unused packages, bloat; PASS/FAIL verdict |
| `cicd-debugger` | Sonnet | No (+ Bash for git) | CI/CD root-cause diagnosis: workflow YAML issues, env mismatches, flaky steps; hands off fix to coder |
| `refactor-agent` | Opus | Yes | Refactor-as-primary-task: identifies all callers first, verifies before and after each step, scope-disciplined |

**Orchestrator pipelines** (chosen automatically by task type):

- `quick` → `coder` alone
- `feature` → *ideation gate* (if underspecified, main-thread `ideation-first` skill produces a
  scope brief first — or `/craftsman:discover` a full spec, via `requirements-analyst`, when the
  request is substantially open) → `researcher?` → `planner` → `coder` → `tester` → `reviewer` →
  `docs-writer?`
- `bugfix` → `debugger` (read-only root-cause 4-phase method + quirks/KNOWN_ISSUES/graphify; hands
  off fix location + repro recipe) → `coder` → `tester` → `reviewer`
- UI-flavored `feature`/`bugfix`/`quick` (screens, components, styling, layout) → same pipeline
  with `ui-designer` in the `coder` slot
- `refactor` → `planner` → `refactor-agent` → `reviewer` → `tester`
- `release` → `security` → `release-prep` (security is never skipped before release)
- plus `testing`, `documentation`, `security`, `dependency`, `cicd`, `research` single/short chains

Gates between stages require **fresh evidence**, not claims — e.g. coder must show actual build
output, not say "build passes."

## Skills reference

Skills load on demand (Skill tool) and are referenced by the agents; you can also invoke them
directly.

| Skill | When it applies |
|---|---|
| `ideation-first` | Before planning a new feature or greenfield refactor whose requirements aren't pinned down. Two depths: **quick** (default) asks 3–5 questions one at a time and emits a **Scope brief** (Goal / In scope / Out of scope / Key decisions / Open questions); **deep** (`/craftsman:discover`) grounds 10–20 questions in a `requirements-analyst` dossier, asks them in 3–4 sequenced rounds, and writes a numbered requirements spec — still emitting the brief, which stays the machine handoff. Expands the *questions*, not the scope: extra findings land in Out of scope. Skipped for well-specified requests, `quick`, and `bugfix`. Runs in the main thread (interactive). `/craftsman:orchestrate` runs it directly; the `@craftsman:orchestrator` subagent gates on the brief's presence rather than running it itself. |
| `smallest-change-first` | Before writing any new code/file/dependency. Seven-step ladder: needs to exist? → already in codebase? → stdlib? → platform feature? → existing dependency? → one line? → only then write the minimum. Source of the "ask before anything extra" rule. Before hand-rolling a non-trivial capability it points to `github-repo-scout`. |
| `integration-first` | At the start of every build or change request. **L1** (≤ 2 min, no web): a recorded reuse check — codebase, stdlib/platform, adopted deps, approved decisions, configured tools — ending `REUSE`, `MINIMAL-NEW-CODE` or `ESCALATE`. **L2** (15-min timebox, read-only, dated external research where relevant; offline it reports `BLOCKED`/`unknown`) for every genuinely new capability — a stdlib-only one such as a CSV export included — and for a new dependency, SaaS/API, MCP tool, infrastructure or duplicated subsystem: 3–5 dated, evidence-tagged candidates plus reuse/build/defer, a comparison matrix (coverage, effort, ops, licence, lock-in, EUR cost, rollback), minimal integration architecture, optional capabilities, pilot, and a hard stop at `AWAITING_OWNER_DECISION`. Decisions are MADR-style records in `docs/decisions/`; optional policy in `.craftsman/integration-policy.yaml`; a public-facts-only cache in `~/.claude/craftsman-memory/integration-cache/`. Wired into `smallest-change-first`, `coder`, `ui-designer`, `/craftsman:quick`, the orchestrator's gate table and `reviewer`. |
| `logging-tradeoffs` | When taking a deliberate shortcut, investigating a possibly-logged bug, or resolving an entry. Defines the `KNOWN_ISSUES.md` format: what changed / ceiling / upgrade trigger / status. |
| `environment-memory` | Before retrying anything that failed once; after discovering an OS/shell/tool quirk. Reads/appends `~/.claude/craftsman-memory/environment-quirks.md`. |
| `caveats-and-status` | When reporting any nontrivial task complete. Fixed closing block: Verified / Assumed / Not covered. Also holds the shared prose rules (`prose.md`) for docs, PR bodies, reports and product text. |
| `autopilot-rules` | During a `/craftsman:autopilot` run and when resuming one. One approved run brief instead of routine questions, with merge, deploy and database changes asked at the time; recorded decisions with how to undo them; park-and-continue for blocked pieces; a review cap (3 failed reviews, or the same finding twice); a checkpoint after every step; hard limits no brief can lift; a closing report of decisions, parked pieces and open questions. Bundled `scripts/run_ledger.py` (stdlib Python) keeps the run state. |
| `ui-craft` | Before writing or changing any UI, in any framework. Design-token discipline (design-system/MASTER.md → theme layer → conventions), accessibility (contrast, touch targets, semantics), responsive layout, state-driven UI. Target rules for desktop web, mobile web and native apps. Motion tokens, a transition per navigation relationship, reduced motion. Rendering and startup performance per stack. An audit-first path for modernizing an existing UI. A versioned responsive standard (`responsive/STANDARD.md`: page purpose decides full width versus a capped measure; 14 widths from 320 to 5120px, zoom 50–400%, themes, text scaling, states) and a Playwright harness (`responsive/harness.mjs`) with smoke and extended suites, axe-core, keyboard checks, screenshots and visual diffs. The harness is advisory by default. A checklist of unchosen visual defaults, or "AI slop" (`slop.md`). Referenced by `ui-designer` and `reviewer`. |
| `workspace-overlays` | At the start of work in any repository, and when setting up personal, team or per-repository instructions. Resolves layered private configuration (framework defaults → personal → workspace/group → repository) from `.craftsman/overlay.{md,json}` files outside the framework; worktrees resolve to their main checkout; sibling repositories stay isolated. Safety and approval settings can only be tightened, and layers containing credentials are excluded. The SessionStart hook lists the applicable files for Claude; `resolve.py codex` wires the same list into Codex. |
| `graphify-recurring-bugs` | During bug investigation **only when** `graphify-out/graph.json` exists; complete no-op otherwise. See next section. |
| `github-repo-scout` | When asked for the GitHub repo of the day/week/month, trending or top-starred repos, "is there a repo for X", or whether a repo is maintained. Bundled `scripts/scout.py` (stdlib Python, read-only): reads GitHub Trending, searches by relevance or stars, and vets candidates (not archived/fork, licensed, pushed within a year, adoption, verified org, star-spike flags). Heuristic, not a security audit. |
| `open-source-launch` | Launch and adoption audits, GitHub Pages and documentation readiness, reproducible evidence, directory submissions and genuine community growth. Public settings, deployment and posting require scoped owner approval. |
| `instagram-research` | When asked to summarize an Instagram Reel link or a named Saved collection. Uses OpenCLI for signed-in collections and yt-dlp with local Whisper for Reel audio. Reports whether each summary comes from the caption, speech, or visuals. |
| `youtube-research` | When asked to summarize a YouTube video, Short, or playlist. Reads available captions, falls back to local Whisper when needed, and includes timestamps when available. |
| `implicit-state-machines` | When asked to find or audit state machines or lifecycles, and when a review or bug touches a status/state column, lifecycle enum or busy flag. Sweeps database constraints, domain enums, back-end jobs, client busy/optimistic flags, on-device storage and leftover files (with a `busy_flags.py` helper); traces every writer to `file:line`; flags **stuck**, **dead**, **unguarded**, **stale** and **racy** states. Read-only. Run it with `/craftsman:state-machines [area]`. |
| `reverse-engineer` | When working out how something works from the outside: an undocumented API a web or mobile app calls, an app or binary without source, a file or wire format, a legacy module, or a system about to be ported. Scope check first; cheapest source first (code and docs, then runtime observation through the bundled `chrome-devtools` server, then static analysis); every claim graded **observed**, **inferred** or **guessed** with its evidence; `tester` pins the observed behaviour with characterization tests before any rewrite. Read-only; asks before installing analysis tools. |
| `commit-craft` | Before any git commit, branch, or PR. Atomic commits; imperative ~50-char subject + why-focused body + `Co-Authored-By` trailer; branch naming; history hygiene (squash fixups, `--force-with-lease`); PR conventions (small, what/why/testing, `Closes #`, Claude Code trailer, green CI). Only commits/pushes/PRs when asked; branches first off `main`. |

## Automatic skill routing (hooks)

Claude Code picks skills and agents from their descriptions, so most of them need no hook. The hooks
below are for what a description can't do: enforce a rule, ask before something destructive, or act at
a fixed moment. They reference only `craftsman:*` skills and this plugin's own agents.

| Hook (event) | Fires when | What it does |
|---|---|---|
| `userpromptsubmit-task-router` (UserPromptSubmit) | Your prompt asks to build, add or integrate something, a bug report with an explicit "and add …" included | Names the `integration-first` reuse check |
| `pretooluse-dependency-guard` (PreToolUse: Bash, PowerShell, Edit/Write/MultiEdit) | A package install (named or unnamed), a package runner, remote or decoded code piped to an interpreter, a dependency added to a manifest or an approved one's version/source changed, a policy or decision-record change, a ref or `origin` change, an outbound upload | `integration-first`. The **only blocking-capable** craftsman hook besides the Stop close-out. **(a) Enforced, for the patterns it recognises** (it parses the hook JSON and the shell syntax first): in every mode it denies implicit runners, installs that would run lifecycle/build scripts, `curl … \| sh`-style execution, policy downgrades or deletion, Bash writes to the policy, remote-ref rewrites, and guard failure (crash, timeout, bad output); it asks on self-approval, other policy edits, lookalikes, untrusted registries and uploads. Unapproved dependency additions follow the policy `mode` — `warn` by default (D5) — and an approval counts only at the base commit, fully bound (ecosystem, paths, exact version, digest, passed preflight, a person). **(b) Advisory:** research quality, injection resistance, scope discipline, hand-rolled subsystems. **(c) Needs host controls:** variables, aliases, scripts and other encodings, direct `.git` edits, the user-level files, exfiltration, and whether the session is sandboxed — the Claude Code sandbox, branch protection and OS permissions cover those (`skills/integration-first/security.md` section 7; `/craftsman:doctor` reports the sandbox configuration) |
| `pretooluse-destructive-guard` (PreToolUse: Bash) | A destructive command is about to run: `rm -rf` outside build/cache dirs, `git reset --hard` / `clean -f` / `push --force` / `branch -D` / `checkout -- .` / `stash drop`, SQL `DROP`/`TRUNCATE`/`DELETE` without `WHERE`, `dd of=/dev/…`, `mkfs`, `chmod -R 777`, `kubectl delete`, `terraform destroy` | Returns `permissionDecision: "ask"` so you confirm first (never blocks). Opt out with `CRAFTSMAN_DESTRUCTIVE_GUARD=off`; limits in [docs/safety.md](../docs/safety.md) |
| `pretooluse-edit-guard` (PreToolUse: Edit/Write/MultiEdit) | Editing `KNOWN_ISSUES.md` or a CI workflow; or an edit that writes a status value, status constraint, lifecycle enum or busy flag (first one per session) | Points to `logging-tradeoffs`, cicd-debugger or `implicit-state-machines`. Also drops the session markers the Stop hook reads |
| `pretooluse-skill-state-audit` (PreToolUse: Skill) | `implicit-state-machines` is requested | Records a start event silently |
| `posttooluse-trim-output` (PostToolUse: Bash) | Only with `CRAFTSMAN_TRIM_OUTPUT=on`: a successful command wrote over 10,000 characters to stdout or stderr and under 29,000 in all, with none of a list of error words in the part to be cut | Gives Claude up to 4,000 characters from each end and the path of a copy; details in [docs/safety.md](../docs/safety.md) |
| `stop-closeout` (Stop) | The session changed code and the reply has no Status and Caveats sections, or state was written | Asks for the `caveats-and-status` close-out once per session, and for a check of the machines whenever state was written |
| `session-start` (SessionStart) | New/cleared/compacted session | The few rules that hold for every task; offering `/craftsman:state-machines` when the project's last audit is overdue |

**Loop safety & noise control.** The Stop hook nudges only after a real edit (the edit-guard drops a
per-session marker in a temp dir), and asks for the format **once per session**. It also honours Claude
Code's `stop_hook_active` flag, so it can never re-trigger itself. The prompt router stays silent on
anything that doesn't ask for new functionality.

**Not implemented as hooks (by design).** A few routing ideas are *model* behaviors, not shell-event
behaviors, so they live in the agents/orchestrator rather than in a hook:

- **Skill chaining** (planner → coder → tester → reviewer) — no event fires on "a skill finished";
  the `orchestrator` agent sequences this instead.
- **Parallel skill analysis** — orchestration, handled by the `orchestrator`'s parallelism rule.
- **Negative filtering** (skipping skills that don't apply) — that's just the model reading each
  skill's `description`; no hook needed.
- **Contextual caching** (remembering which skills fired to pre-warm related requests) — hooks are
  stateless per-invocation; deliberately left out to avoid a fragile cross-session state file.

## Graphify integration (recurring bugs)

If a project has a built graph (`graphify-out/graph.json`):

1. **Investigation**: `graphify query "<symptom>"` runs before raw grep — cheaper in tokens and
   surfaces related callers/dependents a stack trace misses. Other call sites of an implicated
   shared function are treated as suspects too.
2. **Dedup before filing / recall a past fix**: before adding a new `KNOWN_ISSUES.md` entry,
   `graphify path "<new bug symbol>" "<existing entry symbol>"` is run against existing entries. A
   short path means the "new" bug is likely the same root cause resurfacing elsewhere — that gets
   surfaced for you to judge, never auto-merged. When the match lands on a **resolved** entry, its
   recorded one-line fix is a known-good fix to reuse rather than re-derive — graphify is the
   linker that recalls it; `KNOWN_ISSUES.md` is where the fix itself lives.
3. **After the fix**: `graphify update .` (incremental, AST-only, no LLM cost) keeps the graph
   current.
4. **Session start** tells the agent that `graphify query` can answer questions when a graph exists, and
   says so when the graph is older than the last commit.

Building a graph is never triggered automatically — run `graphify .` yourself when you want one.
`/craftsman:init` will surface graphify (and offer to install the `graphifyy` package if it's
missing, on confirmation), but graph *builds* always remain user-triggered.

## Persistent memory and Obsidian

- **`~/.claude/craftsman-memory/environment-quirks.md`** — flat, append-only, one line per quirk:
  `<symptom> → <fix> (discovered: <date>, context: <where>)`. Lives outside the plugin install
  directory so plugin updates never wipe it. Read in full when relevant; kept short by design.
- **Obsidian**: the whole `~/.claude/craftsman-memory/` folder *is* an Obsidian vault as-is — plain
  markdown, no export, sync, or config step. In Obsidian, **Open folder as vault** and point it at
  `~/.claude/craftsman-memory/`. You then get full-text search, backlinks, and the graph view over
  your accumulated quirks — plus a real editor instead of scrolling one flat file — while Claude Code
  keeps writing the same files live underneath. (Unrelated to graphify's own `--obsidian`
  codebase-graph export, which is a separate feature.)
- **Remote mirroring** is opt-in. Craftsman mirrors an entry to your configured destination
  only when you ask or when closing out an entry you flagged as important.

## Troubleshooting

**An agent/skill/command behaves as if its config is missing.** Its YAML frontmatter probably
failed to parse — most commonly an unquoted `description:` containing a bare colon later in the
line. All metadata is silently dropped in that case. Run
`claude plugin validate --strict <plugin path>` to catch it.

**Hooks do nothing on Windows, or every call is blocked.** Without bash the advisory hooks skip and
the dependency guard blocks, because it can't check the call — install Git for Windows at the
standard path or put `bash` on PATH. Also confirm the hook script names in
`hooks.json` are **extensionless** (a `.sh` suffix triggers Claude Code's Windows auto-prepend and
breaks dispatch).

**Graphify Read-hook never fires.** It needs a working Python. Note the Windows trap: `python3`
may be on PATH as a non-functional Microsoft Store stub — the hooks handle this by test-running
each candidate, but if neither `python3` nor `python` actually works, the Read hook skips
(by design, rather than guessing).

**Testing hooks manually from Git Bash:** use `cmd.exe //c '...'` (double slash) — a single `/c`
gets mangled by MSYS path conversion and cmd.exe opens interactively instead.

Known machine-specific quirks are collected in
`~/.claude/craftsman-memory/environment-quirks.md` — check there first when something
environment-shaped fails.

## Development

- Edit → `claude plugin validate --strict .` → test against a testbed fixture → commit.
- Hook scripts are bash with a `bash -n` syntax check; `run-hook.cmd` is polyglot (CMD batch block
  wrapped in a bash no-op heredoc) — edit it only with both interpreters in mind, and re-test via
  actual `cmd.exe` invocation, not just bash.
- Bump `version` in `.claude-plugin/plugin.json` on changes; `claude plugin update craftsman`
  picks up new versions for marketplace installs.

## Privacy

craftsman collects nothing and runs no servers of its own: no telemetry, no analytics, no account.
Its hooks and scripts run on your machine and write only local files: the quirks file under
`~/.claude/craftsman-memory/`, the saved model profile and state-audit dates under
`~/.claude/craftsman/` (the profile follows `CLAUDE_CONFIG_DIR`), and the project files you approve (`CLAUDE.md`, `KNOWN_ISSUES.md`).

Some parts talk to other services, and only when you use them:

- **`figma`** (remote MCP server) sends the files and nodes you ask about to Figma, under your Figma
  account and [Figma's privacy policy](https://www.figma.com/legal/privacy/).
- **`chrome-devtools`** is fetched from npm by `npx` and drives a local Chrome; the pages you open
  are contacted as in any browser.
- **`github-repo-scout`** queries `api.github.com` and `github.com/trending` with the search terms
  you give it.
- **`integration-first`** (L2 only) searches the web and may query `api.deps.dev` and
  `api.scorecard.dev` with public package and project names. It never sends repository content;
  its cache holds public facts only. The dependency-guard hook makes no network calls.
- **`instagram-research`** reads the Instagram content you request. Named Saved collections use
  your signed-in Chrome session. Audio extraction and transcription use local tools by default.
- **`youtube-research`** fetches requested metadata and captions from YouTube. When audio
  transcription is needed, it uses local tools by default.
- `/craftsman:models` with a non-Claude preset sends agent traffic to the gateway you configure.
- **`workspace-overlays`** reads overlay files in `~/.config/craftsman/` and `.craftsman/` folders
  above your repository, and writes nothing except the marked block in `~/.codex/AGENTS.md` when you
  run `resolve.py codex`. Sessions receive the overlay file paths, not their contents.
- **The responsive harness** (`ui-craft`) loads the URLs in your harness config in a local browser
  and writes its report where you point it.

## License

MIT
