---
title: Capability inventory
---

# Capability inventory

Where each generic engineering capability lives in craftsman, and what is still missing.
"Agent" and "skill" names refer to `craftsman-plugin/agents/` and `craftsman-plugin/skills/`.

| Capability | Provided by | Status |
|---|---|---|
| Requirements analysis | `ideation-first` skill, `requirements-analyst` agent, `/craftsman:discover` | Available |
| Planning | `planner` agent, `/craftsman:orchestrate` | Available |
| Agent orchestration | `orchestrator` agent, `/craftsman:orchestrate`, `/craftsman:quick`, `/craftsman:autopilot` (`autopilot-rules` skill), `/craftsman:models` (model routing, Codex export) | Available; autopilot runs only in an open session |
| Implementation, minimal diff | `coder` agent, `smallest-change-first` skill | Available |
| Refactoring | `refactor-agent` | Available |
| Repository discovery | `graphify-recurring-bugs` skill and hooks, `/craftsman:init`, `reverse-engineer` skill | Available |
| Integration-first development | `smallest-change-first` and `github-repo-scout` skills | Available. A mandatory discovery gate is proposed separately (integration-first pull request); this inventory does not duplicate it. |
| Architecture | `planner` agent, `implicit-state-machines` skill, `reverse-engineer` skill | Partial: no dedicated architecture-decision template |
| Private and layered configuration | `workspace-overlays` skill | **New**: layers, discovery for Claude and Codex, fail-closed safety rules |
| UI/UX engineering | `ui-craft` skill, `ui-designer` agent | Available |
| Responsive and adaptive layout | `ui-craft` → `responsive/STANDARD.md` (v1.0.0) and `responsive/harness.mjs` | **New**: versioned standard and executable harness |
| Accessibility | `ui-craft` checklist; harness runs axe-core, keyboard, focus, touch-target and reflow checks | Available for web; native targets use platform tools (see the standard) |
| Visual regression | Harness `--baseline` (in-browser pixel diff, no extra dependency) | **New** |
| Automated testing | `tester` agent (unit, integration, regression, characterization) | Available |
| Code review | `reviewer` agent, `/craftsman:review`; responsive report check for layout diffs | Available |
| Security and privacy | `security` agent, `/craftsman:security`, edit, git and destructive-command guard hooks, `craftsman-testbed/privacy_scan.py` | Available; privacy scan **new** |
| Bug discovery and debugging | `debugger`, `cicd-debugger` agents, `graphify-recurring-bugs`, `implicit-state-machines` | Available |
| Dependency health | `dependency-auditor` agent | Available |
| Performance | `ui-craft` (rendering and web startup measurement) | Partial: front-end only; no back-end profiling guidance |
| Deployment and release | `release-prep` agent, `commit-craft` skill | Available as checklists; craftsman deploys nothing |
| Quality gates | Orchestrator stage gates; responsive gate (advisory by default, `quality_gates.responsive.mode`) | Available; blocking enforcement needs owner approval |
| Documentation | `docs-writer` agent | Available |
| Evidence-based acceptance | `caveats-and-status` skill; harness reports with method labels | Available |
| Environment knowledge | `environment-memory` skill | Available |
| Research | `researcher` agent, `youtube-research`, `instagram-research`, `github-repo-scout` | Available |

## Known gaps

- No architecture-decision-record template or skill.
- No back-end performance profiling guidance.
- The responsive harness covers web targets. Native Android, iOS and Flutter use their platform
  test tools, as the standard describes; craftsman ships no native harness.
- Real browser zoom cannot be automated. Zoom rows are simulated and labelled as such.
