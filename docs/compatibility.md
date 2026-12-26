---
title: Compatibility and releases
description: Which tools and systems Craftsman is tested on, what is unknown, and what a release must pass.
---
# Compatibility and releases

"Tested" means the check named here ran and passed on the date shown. Everything else is listed as untested or unknown, not assumed to work.

## Tools

| Tool | Status | What works | What does not |
|---|---|---|---|
| Claude Code | Supported. Install, component list, uninstall and update tested with 2.1.356 on hosted Windows Server 2025 and Ubuntu runners, 2026-12-26; the same without the update on macOS 27.2.1, 2026-12-23 | Agents, skills, slash commands, hooks and MCP servers are all registered. Hook behavior has its own tests. Connecting to the MCP servers is not tested | |
| Codex CLI | Supported through an export. Export, skill loading and uninstall tested with 0.179.0 on hosted Windows Server 2025 and Ubuntu runners, 2026-12-26, and on macOS 27.2.1, 2026-12-23 | Skills, and agents as custom agent files. The test confirms the agent files are written, not that Codex runs them | Hooks and slash commands, so none of the guards run |
| OpenCode, GitHub Copilot, Gemini CLI | Not supported, not tested | Their documentation says they read skills from `~/.agents/skills`, where the Codex export puts them | Agents, hooks and commands are not exported |
| Cursor | Not supported, unknown | | |

The third row was read on 2026-12-22 in the documentation of [OpenCode](https://opencode.ai/docs/skills/), [GitHub Copilot](https://docs.github.com/en/copilot/concepts/agents/about-agent-skills) and [Gemini CLI](https://geminicli.com/docs/cli/skills/). Reading a skill file is not the same as following it well: many skills name Claude Code tools.

## Systems

| System | Install | Hooks and scripts |
|---|---|---|
| macOS | Tested, see above | Tested on every change |
| Linux | Tested on a hosted Ubuntu runner, 2026-12-26 | Last passing hosted run: 2026-12-25 |
| Windows | Tested on a hosted Windows Server 2025 runner, 2026-12-26. Needs Git for Windows | Last passing hosted run: 2026-12-25 |

## Repeat the install test

~~~sh
python3 craftsman-testbed/smoke_install.py
~~~

It installs your checkout into the real command-line tools in a temporary home folder, compares what they list with what the repository ships, uninstalls, and checks that Craftsman is no longer listed and that no exported file is left. For Claude Code it then installs the same files under an older version number, updates, and checks the version that is listed; it reads a local folder, so it covers neither an older release nor a download from GitHub. It has been run on macOS, and on Linux and Windows by the `linux-install` and `windows-install` jobs of the `validate` workflow. On Windows, Codex takes the user's skills folder from the system, so the test cannot move it: it loads the exported skills from the project folder, and the job separately checks that an export to the default folder is listed. The test checks that Codex lists the skills, and counts the exported agent files itself; it does not check that Codex can open the file paths written inside them. It needs no login and calls no model. A tool that is missing counts as a failure; name the tools you have to check only those, for example `smoke_install.py claude`.

## What a release must pass

All of these, on the exact commit that is released:

1. `claude plugin validate --strict ./craftsman-plugin`
2. `craftsman-testbed/run-checks.sh`, `craftsman-testbed/integration-first/check-hooks.sh` and `craftsman-testbed/integration-first/negative-controls.sh`, with no failures
3. `craftsman-testbed/smoke_install.py` for both tools, with this page updated to the versions tested
4. An independent review with no open critical or high finding, and a security review when a hook or guard changed
5. A changelog section for the version, naming every change that can break an existing setup
6. The maintainer's approval to publish

The version follows [semantic versioning](https://semver.org/). Until 1.0, a breaking change raises the minor version. Version 1.0 also needs an install test passing on Linux and Windows. It passes on both.

## Going back to an earlier version

Every release has a tag. To return to one, install from a checkout of it, with the tag you want in place of `v0.20.0`:

~~~sh
git clone --branch v0.20.0 https://github.com/kartikjain-dev/craftsman craftsman-previous
claude plugin uninstall craftsman@craftsman
claude plugin marketplace remove craftsman
claude plugin marketplace add ./craftsman-previous
claude plugin install craftsman@craftsman
~~~

Version 0.15.0 and earlier can run code from the project you open in some cases; see the 0.15.0 and 0.16.0 security entries in the [changelog](https://github.com/kartikjain-dev/craftsman/blob/main/CHANGELOG.md). Use them only with projects you trust.

Versions before 0.18.1 ignore `$CLAUDE_CONFIG_DIR` and keep one model profile in `~/.claude/craftsman`. After going
back, set the profile again if an account had saved its own.

For Codex, run `craftsman-previous/craftsman-plugin/scripts/craftsman-export codex` again. A faulty release is fixed by a new version. Published tags are never moved.
