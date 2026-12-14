---
title: craftsman
---

# Craftsman: smaller diffs, root-cause fixes, verified results

Engineering discipline as the default in [Claude Code](https://code.claude.com): the smallest
correct change, no fix without a root cause, and an honest report of what was actually verified.
An installable toolkit of agents, skills, commands and cross-platform hooks. The agents and skills can also be exported to Codex CLI.

## Install

```
claude plugin marketplace add kartikjain-dev/craftsman
claude plugin install craftsman@craftsman
```

Restart Claude Code (or start a new session), then run `/craftsman:init` in any project.

## Common problems this solves

- **Claude Code minimal diff** — a fix comes back with an uninvited refactor. `smallest-change-first`
  and minimal-diff coding stop that: anything beyond the request needs your OK first.
- **Claude Code keeps refactoring** — a one-line ask turns into three files touched. The `coder`
  agent runs a seven-step ladder before writing anything new, and stops at the minimum.
- **Claude Code says done but didn't test** — "Done!" with no build ever run. Every nontrivial task
  ends with a Verified / Assumed / Not covered status block, backed by fresh build/test evidence at
  each pipeline gate.
- **Bugs hide in states nobody wrote down** — a job stuck in `running`, an `error` only a manual
  action clears. `/craftsman:state-machines` maps every status column, enum and busy flag, traces
  who writes each state, and flags the ones you can enter but never leave.
- **Claude Code re-fixes the same bug under a new name** — a [graphify](https://pypi.org/project/graphifyy/)
  knowledge graph lets the `debugger` agent recognize a recurring bug and recall its resolved fix
  instead of re-deriving it.

## Take it for a test drive

In a disposable project, run `/craftsman:doctor`, then `/craftsman:init`. Use `/craftsman:quick` for a small fix or `/craftsman:orchestrate` for a task requiring investigation and testing. Review the resulting diff and evidence before accepting the change.

[Inspect the source and star Craftsman on GitHub](https://github.com/kartikjain-dev/craftsman) if you find it useful.

## Documentation

- [Safety and permissions](./safety.html) — understand the hooks and optional integrations before installation.
- [Benchmark protocol](./benchmark-protocol.html) — how to compare against unmodified Claude Code without inventing performance claims.
- [Use cases](./use-cases.html) — five worked scenarios showing when each piece earns its keep.
- [Results](./results.html) — real, verifiable before/after evidence, honestly scoped to what exists so far.
- [Full plugin reference](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/README.md) —
  agents, skills, commands, hooks, installation options, troubleshooting.
- [Changelog](https://github.com/kartikjain-dev/craftsman/blob/main/CHANGELOG.md)
- [Contributing](https://github.com/kartikjain-dev/craftsman/blob/main/CONTRIBUTING.md)
- [Source on GitHub](https://github.com/kartikjain-dev/craftsman)

## License

[MIT](https://github.com/kartikjain-dev/craftsman/blob/main/LICENSE)
