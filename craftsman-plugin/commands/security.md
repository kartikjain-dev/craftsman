---
description: Route a security audit directly to the security agent for the current project — no full orchestrator pipeline.
argument-hint: (no arguments — audits the current project)
---

The user wants a security audit of the current project without the full orchestrator pipeline.

Focus, if given: $ARGUMENTS

Dispatch the `security` agent with one `Agent` call (`subagent_type: craftsman:security`). It starts
cold, so pass the project root, the focus above if there is one, and the stack if you already know
it. The agent's own definition carries the full checklist (secrets, git history, OWASP, Android and
Spring Boot when detected, CI/CD, AI-agent permissions, `.gitignore`) and the output format, so
don't restate them in the prompt.

Relay its findings to the user as it reported them, with the severity count table and the
**Verdict** line. Do not edit files: if a finding needs fixing, offer to hand it to the `coder`
agent.
