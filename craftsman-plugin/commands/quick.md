---
description: Route a small, explicitly-scoped change straight to the coder agent, skipping the full plan/test/review pipeline.
argument-hint: <description of the small change>
---

The user wants a small, explicitly-scoped change made quickly, without the overhead of the full
orchestrator pipeline (no separate planner/tester/reviewer pass). This is for changes genuinely
scoped to one small, well-understood edit — typo fixes, one-line logic changes, small obvious bug
fixes — not a substitute for proper process on anything bigger.

Request: $ARGUMENTS

Do this directly, following the `coder` agent's principles even though you are not dispatching to
it as a separate subagent call:

1. Read the relevant file(s) before editing.
2. Follow the `smallest-change-first` skill: don't add anything beyond the literal request; if
   satisfying it turns out to need more than a small, well-understood edit, say so and stop rather
   than forcing it — this command is for genuinely small changes, not a shortcut around planning
   a bigger one. **Load the `craftsman:integration-first` skill with the Skill tool** and print
   its **L1 reuse check** block before editing. If it says `ESCALATE` — the change is a genuinely
   new capability (an export, import, sync, search, notification, endpoint, job — even one only the
   standard library is needed for, such as "add CSV export to the reports page"), or would add a
   dependency, service, infrastructure or a duplicate of an existing subsystem — make no edit:
   stop, show the L1 block, and say the L2 discovery gate is required (run it with
   `/craftsman:orchestrate`). Quick never skips that gate; only the owner can waive it, with a
   recorded reason and date. Bug fixes, typos and small changes to existing behaviour proceed on
   the recorded L1; reusing a dependency already in the manifest is `REUSE`.
3. If this reads as a bug fix rather than a small feature tweak, still establish root cause
   before changing anything — "quick" means skipping
   pipeline overhead, not skipping root-cause investigation. Check
   `~/.claude/craftsman-memory/environment-quirks.md` for a known fix before retrying anything that
   might have failed before. If the project has `graphify-out/graph.json`, use the
   `graphify-recurring-bugs` skill during investigation.
4. Make the change.
5. Run the project's declared build/verify command (from its `CLAUDE.md`; ask if none is declared
   — do not guess).
6. If you take a deliberate shortcut, log it via the `logging-tradeoffs` skill rather than leaving
   a silent TODO.
7. Close with the `caveats-and-status` skill's Status and Caveats sections.

Never add a file, dependency, or scope beyond the literal request without asking first.
Never install a package, add an MCP tool, or start a service from this command.
