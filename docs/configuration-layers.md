---
title: Configuration layers
---

# Configuration layers, discovery and precedence

craftsman is a generic framework. It must work for a developer who has never configured
anything, and it must never ship one person's or one organization's details. Everything specific
lives in private overlay files that craftsman discovers at runtime. The `workspace-overlays` skill
implements this; this page explains the design.

## Layers

| Layer | Owner | Where | Shipped with craftsman? |
|---|---|---|---|
| 1. Framework defaults | craftsman | `craftsman-plugin/skills/workspace-overlays/defaults.json`, the skills, agents and standards | Yes |
| 2. Personal | one developer | `~/.config/craftsman/` (or `$CRAFTSMAN_CONFIG_HOME`), and/or `<workspace-root>/.craftsman/` | No |
| 3. Workspace / group | a team or product family | `<group-folder>/.craftsman/` for each ancestor folder of the repository | No |
| 4. Repository | one repository | `<ancestor>/.craftsman/repos/<repo-dir>/` (private, outside the repo) or `<repo>/.craftsman/` | No |

A layer directory holds `overlay.md` (instructions) and/or `overlay.json` (settings). The
repository's own `AGENTS.md` and `CLAUDE.md` stay where they are and keep working; overlays add
to them, they do not replace them.

### What goes where

| Kind of knowledge | Layer | Example |
|---|---|---|
| Generic engineering method | 1 | "Decide the page purpose before choosing full width" |
| Personal preference or machine detail | 2 | Preferred browser channel, local tool directory |
| Shared rules of a product family | 3 | Naming rules, shared package pins, which apps exist |
| Repository or application knowledge | 4 | Routes to test, responsive exceptions, audit findings |
| Secrets | none | Stay in a secret store or environment variable; overlays name the variable only |

## Precedence

Later layers override earlier ones key by key (`overlay.json` settings are merged as nested
objects; lists are replaced). Two kinds of setting can never be loosened by any layer:

- `safety.*`: approval for merges, deploys, paid services and blocking gates, and keeping
  secrets in secret stores. A layer may only set these to `true`.
- Values with an allowed list, such as `quality_gates.responsive.mode` (`off` or `advisory`).
  Turning on blocking enforcement is an owner decision outside the overlays.

A rejected value is reported in the session index and by `resolve.py check`; the stricter value
stays in force. That is the fail-closed rule for ambiguous permission changes.

For prose instructions (`overlay.md`), the more specific file wins when two disagree, except
against a safety or approval rule. The agent is told to surface the conflict rather than pick
silently.

## Discovery

Neither tool can be assumed to inherit parent-directory instructions:

| Tool | What it loads natively | Gap |
|---|---|---|
| Claude Code | `CLAUDE.md` in the working directory and its parents, plus the user-level file | A worktree or clone outside the workspace folder has different parents, so workspace files are silently skipped. |
| Codex CLI | `~/.codex/AGENTS.md`, then `AGENTS.md` from the repository root down to the working directory | Nothing above the repository root is read. |

So discovery is explicit:

1. `resolve.py` finds the repository's **main checkout** through git's common directory. A
   worktree anywhere on disk therefore resolves to the same ancestors as its main checkout.
2. It walks the ancestors from the outermost (bounded by the home directory) to the repository,
   collecting `.craftsman/` layers, then `repos/<repo-dir>/` layers, then the repository's own
   `.craftsman/`.
3. **Claude Code:** the SessionStart hook prints the resulting index (file paths, titles and
   overridden settings), never file contents. Nothing is printed when no overlay applies, so an
   unconfigured install sees no change.
4. **Codex:** `resolve.py codex` writes a marked block into `~/.codex/AGENTS.md` that tells Codex to
   run `resolve.py index .` at the start of each task. The command is idempotent, and `--check`
   detects a stale block.

Only file paths enter the session, and the agent opens a file when the task needs it. That keeps
prompts small and avoids loading every instruction into every session.

## Isolation and privacy guarantees

These are tested by `craftsman-testbed/tests/test_workspace_overlays.py`:

- With no configuration, only framework defaults apply and the session index is empty.
- Sibling repositories never see each other's layer-4 files or settings.
- A malformed `overlay.json` is ignored and reported; the layer's `overlay.md` still applies.
- A layer that looks like it contains a credential is excluded entirely and never printed.
- `CRAFTSMAN_OVERLAYS=off` runs with framework defaults only.
- Output is deterministic for identical inputs.

`craftsman-testbed/privacy_scan.py` scans the tracked files (and any export directory) for home
paths, e-mail addresses, credentials and tracked overlay files. Owners pass their own private
terms with `--denylist <file>`, kept outside the repository.

`.craftsman/` is Craftsman's project configuration folder. Overlay files in it
(`overlay.md`, `overlay.json`, `repos/`) are private and git-ignored. Other files there, such as a
committed project policy, keep their own rules and are not overlays.

## Migrating an existing setup

Typical starting points, and where each piece moves:

| Existing | Move to | Notes |
|---|---|---|
| A workspace-root `AGENTS.md` that sessions only see when started inside the workspace | Keep it. Add `<workspace>/.craftsman/overlay.md` that points to it. | The overlay makes it discoverable from worktrees and from Codex. |
| A `CLAUDE.md` that duplicates `AGENTS.md` | Replace its body with `@AGENTS.md` | One source of truth; Claude Code expands the import. |
| A script that copies shared rules into every repository | Keep it | Copies survive clones, CI and cloud sessions, which overlays cannot reach. Point the group overlay at the canonical file instead of duplicating it. |
| App-specific notes in a framework's skills or examples | `<group>/.craftsman/repos/<repo>/overlay.md` | Replace the framework example with a neutral one. |
| Credentials in Markdown | A secret store or environment variable | Rotate any credential that was ever committed. |

Back up any file before changing it. A migration that preserves behavior adds overlays and
imports; it does not delete instructions that sessions rely on today.

## Rollback

- Remove an overlay: delete its `.craftsman/` directory. Nothing else references it.
- Remove the Codex wiring: delete the block between `BEGIN craftsman workspace-overlays` and
  `END craftsman workspace-overlays` in `~/.codex/AGENTS.md`.
- Disable everything for a session: `CRAFTSMAN_OVERLAYS=off`.
- Revert the framework change: revert the commit that added `skills/workspace-overlays` and the
  `session-start` block. Existing `AGENTS.md`/`CLAUDE.md` files keep working throughout.
