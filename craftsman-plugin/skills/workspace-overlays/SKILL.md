---
name: workspace-overlays
description: Use at the start of work in any repository, and whenever setting up or changing personal, team or per-repository agent instructions — resolves Craftsman's layered private configuration (framework defaults → personal → workspace/group → repository), lists which overlay files apply, and keeps personal or organization details out of the generic framework. Also use to wire the same layers into Codex, which does not read instruction files above a repository's root.
---

# Workspace overlays

## Overview

Craftsman itself stays generic. Anything specific to a person, a team, a product group or one
repository lives in small private Markdown and JSON files **outside** the framework, in layers:

| # | Layer | Location | Typical content |
|---|---|---|---|
| 1 | Framework defaults | `defaults.json` in this skill | Advisory quality gates, non-relaxable safety rules |
| 2 | Personal | `$CRAFTSMAN_CONFIG_HOME` or `~/.config/craftsman/` | Your own preferences, tool locations |
| 3 | Workspace / group | `<ancestor>/.craftsman/` for each ancestor of the repository, outermost first | Workspace conventions; a product group's shared rules |
| 4 | Repository | `<ancestor>/.craftsman/repos/<repo-dir>/` (private, outside the repo), then `<repo>/.craftsman/` | App routes, test targets, responsive exceptions, audit notes |

Each layer directory may hold `overlay.md` (instructions) and `overlay.json`:

```json
{ "schema": 1, "layer": "product group", "settings": { "quality_gates": { "responsive": { "suite": "extended" } } } }
```

Later layers win, except that **safety and approval rules can only be tightened**. A layer
cannot make merges, deploys, paid services or blocking gates approval-free, and cannot switch a
quality gate from advisory to blocking. A rejected setting is reported and ignored.

## How it is discovered

Claude Code loads `CLAUDE.md` files from the session's directory and its parents, but a
worktree or clone outside the workspace has different parents. Codex reads `AGENTS.md` only from
the repository root down. Neither inheritance can be relied on, so discovery is explicit:

- **Claude Code:** the craftsman SessionStart hook runs `scripts/resolve.py index` and adds the
  list of applicable overlay files (paths and titles only) to the session. Nothing is added when
  no overlay applies.
- **Codex:** run `python3 "<skills-dir>/workspace-overlays/scripts/resolve.py" codex` once. It adds
  a marked block to `~/.codex/AGENTS.md` telling Codex to run the same `index` command at the
  start of each task. Re-running it is idempotent; `--check` exits 1 when the block is stale.

Worktrees resolve through git's common directory, so a worktree anywhere on disk gets its main
checkout's layers. A repository never sees another repository's layer-4 files.

## Using the overlays in a task

1. Read the index at the top of the session (or run `resolve.py index .`).
2. Open only the overlay files that cover the work at hand. An overlay should be short and link
   to smaller purpose-specific files rather than inline everything.
3. When an overlay conflicts with the repository's own `AGENTS.md`/`CLAUDE.md`, the more
   specific one wins, but never against a safety or approval rule. Surface the conflict to the
   user; do not pick silently.
4. Read structured values with `resolve.py get <dotted.key> .` (for example
   `responsive.config`, which names a project's responsive harness config).

## Writing overlays

- **No credentials.** Overlay files are plain text. Refer to a secret by the environment variable
  or secret-store entry that holds it. A layer that looks like it contains a credential is
  excluded entirely and reported.
- Keep each `overlay.md` under 8 KB. Link to topic files instead of growing one big file.
- Keep personal and organization details here, never in a public repository, a framework
  package, an example fixture or generated output. In a public repository, ignore only the
  overlay files (`.craftsman/overlay.*` and `.craftsman/repos/`). `.craftsman/` is Craftsman's
  project configuration folder and may hold committed files, such as a project policy.
- Reuse existing instruction files instead of duplicating them: an overlay can point to an
  existing `AGENTS.md` and say when to read it.

## Commands

```sh
python3 scripts/resolve.py index [path]      # what a session sees; empty when nothing applies
python3 scripts/resolve.py resolve [path]    # full JSON: layers, merged settings, sources, conflicts
python3 scripts/resolve.py get KEY [path]    # one merged value; exit 1 if unset
python3 scripts/resolve.py check [path]      # exit 1 on malformed layers, credentials or rejected settings
python3 scripts/resolve.py codex [--print|--check] [--agents-md FILE]
```

Set `CRAFTSMAN_OVERLAYS=off` to run with framework defaults only, for example to check that a
project works without any private configuration.
