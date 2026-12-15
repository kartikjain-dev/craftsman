# Changelog

All notable changes to the craftsman plugin are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Version numbers track `.claude-plugin/plugin.json` (kept in sync with the root
`marketplace.json`).

## [Unreleased]

### Added
- `integration-first` skill: a recorded **L1 reuse check** (≤ 2 min, no web) on every build or
  change request, and a read-only **L2 discovery gate** (15-minute timebox) for a new capability,
  dependency, SaaS/API, MCP tool, infrastructure or duplicated subsystem. L2 compares reuse /
  integrate / buy / build / defer with dated, evidence-tagged sources and stops at
  `AWAITING_OWNER_DECISION`; approvals are separate per level (discovery, spike, implementation,
  adoption) and recorded as MADR-style `docs/decisions/` files. Ships a report template and an
  example policy (`.craftsman/integration-policy.yaml`: sources, approved tools, prohibited
  licences, timebox, freshness, owner-only overrides).
- `pretooluse-dependency-guard` hook (defense in depth, not a sandbox). It parses the hook JSON
  and the shell syntax (quotes, escapes, chains, `$(…)`, `<(…)`, `bash -c`, `eval`, Windows paths)
  before classifying.
  - **Enforced for the patterns it recognises, in every mode (`warn` and `off` included):** it
    denies implicit package runners (every package a runner selects; only a binary already in
    `node_modules/.bin` counts as local), named or unnamed installs that would run lifecycle or
    build scripts (`npm ci`, `pip install -r`, `uv sync` … unless a real flag turns scripts off),
    remote or decoded code piped to an interpreter, policy downgrades (deleting the file or its
    `mode` included), Bash commands that may write the policy, remote-tracking ref rewrites and
    guard failure (a crash, non-zero exit, bad output or timeout denies a mandatory-class call
    and asks otherwise). It asks (denies under `deny`) on other policy edits, an unreadable or
    malformed policy, self-approval in a decision record, `origin` changes, same-ecosystem
    lookalikes (calibrated against real near-name pairs), private names from a public index,
    non-default registries, direct URL installs, new `package.json` lifecycle scripts and
    outbound uploads.
  - **By policy mode (D5):** a dependency added, or an approved one's version or source changed,
    with no fully bound approval is notified in `warn` (the default), asked in `ask`, refused in
    `deny`. The base is resolved once to a commit from trusted config only; policy and approvals
    both come from it. An approval binds ecosystem, paths, an exact version, its integrity digest
    (checked against `package-lock.json`), a passed preflight and a person.
  - **Advisory:** research quality, injection resistance, scope discipline, hand-rolled subsystems.
  - **Not enforced by the hook:** run-time variables, aliases, scripts, other encodings, direct
    `.git` edits, the user-level files, exfiltration beyond obvious uploads, and whether the session
    is sandboxed. The Claude Code sandbox, branch protection and OS permissions are the controls.
- `dependency_guard.py preflight`: read-only supply-chain check before an approved install
  (new transitive packages, install scripts, off-registry sources, missing integrity, mutable refs,
  approved digest and versions; missing integrity blocks). `validate-l1` (duplicate fields
  rejected), `validate-report` (each external candidate needs its own dated source or an explicit
  unknown/BLOCKED) and `validate-decision` check the skill's structured outputs.
  `sandbox-status` reports what Claude Code's settings configure for the sandbox, read-only;
  `/craftsman:doctor` gains it as check 4.
- `integration-first/security.md`: the owner-approved security rules (untrusted content as data,
  output validation, read-only least-privilege discovery with sanitized queries, supply-chain
  preflight, sandbox-only execution, approval bound to version/digest/scope on a protected base
  branch, the hook's blind spots, incident and rollback steps).
- `craftsman-testbed/integration-first/`: 12 documented scenarios, deterministic hook checks
  (synthetic-canary adversarial fixtures and one check per security-review finding included) and
  `negative-controls.sh`, which requires each deliberately broken guard to be caught by the checks
  for its own boundary; all run from `run-checks.sh`. `latency.py` measures the hook per Bash
  call, and `model-runs/` holds the sandboxed harness for headless scenario runs.
- Generate a versioned Codex distribution from canonical Craftsman skills and agents,
  and check installed skill drift without modifying the target.
- Report installed Craftsman versions and skill drift with a read-only local command.
- `craftsman-version-report --config-dir DIR` (repeatable) reports Claude configuration
  directories outside `~/.claude*`.
- `CRAFTSMAN_PROTECTED_DIRS` lists extra directories that `craftsman-export codex --out`
  refuses to write into, separated by the platform path separator.
- `workspace-overlays` skill: layered private configuration (framework defaults → personal →
  workspace/group → repository) in `.craftsman/overlay.{md,json}` files outside the framework.
  Worktrees resolve to their main checkout and sibling repositories stay isolated. Safety and
  approval settings can only be tightened, and layers that contain credentials are excluded. The
  SessionStart hook lists the applicable files for Claude Code; `resolve.py codex` wires the same
  list into Codex.
- `ui-craft` responsive standard v1.0.0 (`responsive/STANDARD.md`): page purpose decides
  between full width and a capped measure, with region rules, zoom and text-scaling rules, and a
  14-width, 8-zoom test matrix.
- Responsive layout harness (`ui-craft/responsive/harness.mjs`): smoke and extended suites over
  widths, simulated zoom, themes, text scale, orientation, states and views. It measures
  overflow, sideways-scrolling panels, clipping, overlap, touch targets, line length, unused
  width and keyboard focus, runs optional axe-core and visual diffs, and labels the zoom method.
  Playwright is resolved from the project, `CRAFTSMAN_PLAYWRIGHT_DIR` or
  `~/.cache/craftsman-responsive-tools`, and not bundled. Advisory by default.
- `ui-designer` runs the harness smoke suite for layout changes; `reviewer` flags a layout
  diff without a responsive report as a MEDIUM, non-blocking finding.
- `craftsman-testbed/privacy_scan.py` checks tracked files and export output for home paths,
  e-mail addresses, credentials, tracked overlay files and an optional private denylist.
- Docs: configuration layers and discovery, capability inventory, standalone example.

### Changed
- Prompts tuned for Claude 5-generation models. The reviewer reports every finding with a
  high/medium/low confidence, lists low ones as possible issues and ends with a `BLOCKING:` count.
  The orchestrator's review gate reads the findings and that count rather than the handoff
  `STATUS`, blocks on CRITICAL/HIGH at high or medium confidence, and carries possible issues into
  the report's Caveats. The orchestrator keeps subagent counts low and doesn't dispatch agents only
  to re-check verified work. All-caps emphasis is now plain wording. The coder's read-before-edit
  rule moves from its principles into process step 1.
- The docs-writer agent has concrete prose rules (lead with the point, no contrast framing,
  colon reveals, puffery, weasel attribution or recap endings); PR bodies and Status/Caveats
  reports point to them.
- The session-start context drops the per-skill and per-command descriptions the skill listing
  already carries, from about 3.6 KB to 1.4 KB. Every rule it stated is kept, including the cue to
  scout for an existing library before building a feature. It names all thirteen skills instead of
  a stale "Eleven skills" count.

- `smallest-change-first` step 5 hands a missing capability to `integration-first` instead of
  straight to `github-repo-scout`, which is now one L2 evidence source.
- Every genuinely new capability needs L2, including one the standard library alone can build
  (owner decision D1): the L1 `Introduces:` line gains `new-capability`, and a `y` forces
  `ESCALATE`. Small fixes and trivial edits stay at a recorded L1; adopted dependencies and
  approved decisions are reused within their scope.
- `coder` and `ui-designer` load `integration-first` with the Skill tool (newly granted), record
  the L1 block and return `STATUS: BLOCKED` on `ESCALATE` unless their prompt cites an approved
  decision or owner exception; they never run discovery themselves.
- `/craftsman:quick` loads the skill, prints the L1 block and stops on `ESCALATE`; it never
  installs anything.
- L2 requires dated, verified external research where it is relevant, with sanitized queries;
  offline it marks gaps `unknown` / `BLOCKED` instead of inventing candidates.
- The orchestrator's new-dependency stop now includes a discovery gate with its own gate-table row
  and a `Discovery` line on the report; `/craftsman:orchestrate` runs L2 in the main thread and
  records the owner's decision before dispatching. A BLOCKED on an L2 escalation is not a repair
  case: it goes back to the caller.
- `reviewer` rates an unapproved dependency, service, MCP tool or duplicated subsystem HIGH.

### Fixed
- On macOS and Windows, `craftsman-export codex --out` compared protected paths
  case-sensitively, so `~/.Claude/dist` was accepted and wrote into `~/.claude`. It now
  ignores case on those platforms, and trims spaces around `CRAFTSMAN_PROTECTED_DIRS` entries.
