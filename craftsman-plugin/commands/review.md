---
description: Route a code-review request directly to the reviewer agent — no full orchestrator pipeline.
argument-hint: "[--blind] <file path, diff, or description of what to review>"
---

The user wants a code review without the overhead of the full orchestrator pipeline.

Request: $ARGUMENTS

Dispatch the `reviewer` agent with one `Agent` call (`subagent_type: craftsman:reviewer`). It starts
cold, so pass the request verbatim, the project root, and what to review: the named file, or for a
recent change the diff (`git diff`, or `git diff <base>...HEAD` for a branch) and the files it
touches. The agent's own definition carries the severity definitions, review focus and output
format, so don't restate them in the prompt.

**Opt-in blind mode.** Only when the request starts with `--blind`, load the
`craftsman:spec-verification` skill with the Skill tool and run its blind observed-spec review
instead: pin the base and head SHAs, and pass the reviewer the repository path, the two SHAs and
the requirement hash only — not the request text, ticket, PR description or your own notes. Then
follow the skill's seal, reveal and reconcile steps. A blind review never replaces the normal one:
offer the normal review afterwards. Without `--blind`, this command works exactly as described
above.

Relay its findings to the user as it reported them, grouped by severity, with its Summary line. Do
not edit files: if the user wants a finding fixed, offer to hand it to the `coder` agent.
