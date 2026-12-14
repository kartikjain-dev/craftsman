You are an implementation worker for the public repo kartikjain-dev/craftsman (a generic Claude Code plugin). The owner's instruction (2026-12-14): "make sure this craftsman repo only has generic advice. Anything related to my projects belongs in my local MD files, not committed to GitHub." A lead orchestrator reviews your report.

## Setup
Fresh Herder worktree from origin/main (6c6a79b or later). Branch `chore/generic-only`. Read CONTRIBUTING.md first.

## Find
`git grep -n -i -E 'nook|herder|brew|kurio|synapse|ledgr|wealth|command.center|thousand sunny|bufferr|claude-second|claude-claude|asus|laptop-|lijzeb|torjnuo|US-[0-9]+|owner decision|\bD[0-9]{1,2}\b|notion|merge\.sh|deploy-vercel|P1 BREW'` over the whole tree including CHANGELOG, docs/, tests, fixtures and comments. Homebrew (`brew install`) references are fine. The plugin author/email in plugin.json and marketplace.json are normal public metadata: leave them.

## Change
1. `workforce/` (entire folder) is the owner's private worker-profile setup. Move it OUT of the repo to `/Users/kartikjain/Desktop/code/.agent-work/craftsman-private/workforce/` (create the folder; it is a local, non-git folder) and delete it from the repo, along with its run-checks.sh block and CHANGELOG entry.
2. `craftsman-plugin/scripts/craftsman-idle-report` and `docs/craftsman-skill-rollout.md` are specific to the owner's Herder setup: move both to the same private folder and remove them (plus their tests/fixtures in craftsman-testbed/distribution_checks.py, README/docs mentions and CHANGELOG lines).
3. `craftsman-version-report`: replace the hardcoded profile names with generic discovery: every `~/.claude*` directory that contains `plugins/installed_plugins.json`, plus an optional `--config-dir` (repeatable). Keep Codex reporting. Update tests.
4. `craftsman_distribution.py` guard: drop the Herder-specific path; protect `~/.claude*`, `~/.codex`, `~/.agents/skills` generically, plus extra paths from an optional `CRAFTSMAN_PROTECTED_DIRS` (os.pathsep-separated). Keep the negative controls.
5. `skills/reverse-engineer/SKILL.md` and any other skill/agent/command example naming the owner's apps: rewrite with a neutral example.
6. CHANGELOG (all sections) and testbed check labels: remove story IDs (US-xxx) and owner project names; describe the change itself.
7. Write `/Users/kartikjain/Desktop/code/.agent-work/craftsman-private/README.md`: what was moved, from which commit, and how to run it from there (local use only).

## Limits
- Don't change plugin behaviour beyond the items above; no version bump, no release, no new dependency.
- Don't rewrite git history. Don't merge. Don't touch the owner's live ~/.claude*, ~/.codex or Herder config.
- Commit with the global git identity, atomic commits, never a Co-Authored-By trailer. No story IDs or private names in commit messages.
- Run craftsman-testbed/run-checks.sh, the validate.yml steps and `claude plugin validate --strict`. Open a PR against main, wait for both CI jobs (validate, windows) to pass.
- If the account hits its limit, stop and report.

## Final message
PR URL and head SHA; the re-run grep output (should be empty except allowed items, list each remaining hit with why); what moved to the private folder; test/CI results; Status and Caveats.

## Status

Completed on 2026-12-14. The owner authorized the merge after CI passed.
[PR #33](https://github.com/kartikjain-dev/craftsman/pull/33) merged into
`main` at `c309f75065863357b5e05795278e1bba7525e413`.
Both `validate` and `windows` passed on the merge commit.
[Post-merge CI](https://github.com/kartikjain-dev/craftsman/actions/runs/49262729137)
