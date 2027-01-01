# Changelog

All notable changes to the craftsman plugin are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Version numbers track `.claude-plugin/plugin.json` (kept in sync with the root
`marketplace.json`).

## [Unreleased]

## [0.21.3] - 2027-01-01

### Fixed
- The dependency guard no longer refuses a command in which Python edits a note, a changelog or another text that quotes
  an install, a download or a package runner (`python3 - <<'EOF'`). It took the quoted line for a command. This holds only
  for a program that can't start another one, in a command that doesn't run what the program writes. With an unquoted end
  word (`<<EOF`), or a test run in the same command, such a text is still judged as commands; run the test in a command
  of its own.

## [0.21.2] - 2026-12-31

### Changed
- The dependency guard now refuses a command that only reads the policy folder when arithmetic without quotes stands as
  a word before the path, as in `head -n $((1 + 2)) .craftsman/overlay.md`. It already refused this with quotes around the
  arithmetic. Write the number itself instead.
- A few very long commands take longer to judge than in 0.21.1: about 2.5 s for 14 kB where it took 0.3 s.

### Fixed
- The dependency guard no longer judges the parts of a deeply nested command again for every level around them: an 11 kB
  command that took 5.6 s now takes 1 s. A command that writes a file and sets the same variable from a substitution 600
  times took 7 s and now takes 0.2 s. A long chain of `cd folder` commands is followed faster too.

### Security
- The dependency guard now takes a substitution, an expansion or arithmetic with a space in it for one word, as the shell
  does. It missed the program after one, as in `TOKEN=$(cat .token) npm ci`, and what followed one, as in
  `npm --prefix $(git rev-parse --show-toplevel) ci`, unless double quotes stood around it. The integration-first skill's
  `security.md` lists what it still misses, such as `env $(cat .env) npm ci`.
- A data file (`.json`, `.jsonl`, `.ndjson` or `.tsv`) that a command writes for a script is judged as commands again when
  the same command also runs it another way, such as with `git bisect run` or `git rebase -x`, a shell behind `sudo`, an
  `awk` that pipes into a shell, or a setting such as `PAGER="sh a.json"`. 0.21.1 took it for data.
- A backquote at the very end of a command that closes nothing no longer hides the word before it (``npm ci` ``). In
  PowerShell, one at the end of a comment no longer joins the next line to the comment.
- A `#` in an expansion no longer hides the install that follows, as in `V=${A:-x # y} npm ci`, with up to two more
  expansions nested in each other before it.

## [0.21.1] - 2026-12-30

### Changed
- The launch audit helper stops reading after 16 MB in one run and lists what it didn't check as `unknown`.

### Fixed
- The dependency guard no longer refuses or asks about some harmless commands: a comment with a quote in it right after a
  `case` pattern or a function's `()`, an `awk` in Bash that only prints the policy file or a decision record
  (`awk 'NR<20' <file>`), `pgrep` with a pattern that names the policy, and a data file (`.tsv`, `.json`, `.jsonl` or
  `.ndjson`) that a script only reads.
- The dependency guard took many seconds for a long command with hundreds of `cd` into the same folder: 28 s for 40 kB,
  now under a second.
- `validate-decision`, `validate-report` and `preflight` name a file they can't read, instead of stopping with an error or
  taking it for an empty one. A notice about a new package says when the manifest it should be compared with can't be read.

### Security
- The dependency guard now sees more commands the way the shell reads them. It missed what followed two backslashes and a
  `#` in text for another shell, a line break written as `\x{…}` with extra digits or no closing brace or inside
  `\$'…'`, a `#` after a space in an expansion (`echo ${x:-a # b}; …`), and a `#` right after a group in arithmetic,
  in an expansion or in a zsh `case` pattern. In text for `cmd` it now takes a single quote and a `#` as ordinary
  characters, and it reads a command glued to the switch (`cmd /c"npm ci"`) and one that PowerShell gets as a
  here-string.
- Reading the policy file counts as harmless only with the real reader. The guard now refuses one given by another path
  (`./cat <policy>`), and one behind `sudo -e` or behind a pattern the shell fills in (`env -u * cat <policy>`). In
  PowerShell it now also refuses one that the same command makes an alias or a function, and a value in brackets for a
  program that can write (`find <folder> ('-delete')`).
- The guard now asks when `rm`, `mv`, `chmod` and the like get a pattern that also matches the policy's folder, such as
  `rm -r .cr*`. For a command that removes, moves, puts back or writes what it is given, a list in braces that names the
  folder or a decision record, as in `rm -r {dist,.craftsman}`, now counts as naming it.
- Changing a decision record is now noticed when `docs/decisions` is a link to another folder, with `git restore`, and from
  the folder above it with `rm`, `mv` and the like, `git rm`, `mv`, `restore` or `checkout`, or a write.
- An edit could make a rejection count for less without a question: by moving it to another ecosystem, by putting back the
  version on the base branch when an approval follows it there, or with an old text that isn't in the file. The guard now asks. A
  rejection whose `ecosystem` the guard doesn't know, such as `node`, now counts for every ecosystem instead of none.
- A character that nobody sees, such as a zero-width space, could hide a rejection, an approved state or a policy's key from
  the guard. A rejection now counts anyway, writing the approved state is refused, an approval with such a character in its
  `state` doesn't count, and the policy is reported as malformed.
- An approval counted although `package-lock.json` couldn't be read, so nothing was compared. It no longer does.

## [0.21.0] - 2026-12-29

### Added
- `open-source-launch` has checklists for GitHub Pages and page metadata, submissions and announcements, contributor
  onboarding, a private campaign record, and the tools considered for demos, links and benchmarks.
- `SECURITY.md` says how to report a problem.
- The install test also updates from an older version number, and the website test checks accessibility and sideways
  scrolling on every page.

### Changed
- The launch audit helper looks inside some files instead of only checking that they exist: an install section and
  broken file links in the README, a contact in the security policy, workflow actions that aren't pinned to a commit,
  basic mistakes in a plugin manifest, and the site's metadata, sitemap and robots rules. It still makes no network
  call, runs nothing and writes nothing, and it names files and lines without quoting them. Its report has a new
  layout (`schema_version` 2) with a `failed` status, priority, impact, effort and the next step for each finding.
  Scripts that read the report need updating.

### Fixed
- The dependency guard no longer refuses a plain `sed` in Bash that only prints the policy file, a file in `.craftsman/`
  or one in `docs/decisions/`, or leaves lines out of what it prints, such as `sed -n 1,20p <file>` or
  `sed -n '/^mode/p' <file>`. Every other `sed` on them is judged as before.
- On Windows, autopilot commands that ran at the same time could stop with "Access is denied" while saving the run,
  because another command had the run file open. They now try again for up to two seconds.

### Security
- The dependency guard took some characters for a space that a shell reads as part of a word: a no-break space, other
  Unicode spaces, a form feed, or a carriage return. A command written after one of them and a `#` looked like a comment
  and wasn't checked. In PowerShell the same happened after a curly quote, which PowerShell takes for a plain one, or
  after a carriage return on its own, which ends a line there. The guard now judges such a command both ways, and the
  stricter answer counts. An install option with a carriage return after it, such as `--ignore-scripts` at the end of a
  line with Windows line endings, no longer counts as that option, and a package with one after it no longer counts as
  approved. PowerShell takes a no-break space for a space, so an install written with one is now seen there. It also takes
  an en dash, an em dash or a horizontal bar for a hyphen, and two dashes for one in its own switches, so
  `pwsh –c 'npm ci'` and `pwsh --enc …` weren't checked; now they are.
- The dependency guard didn't know every switch of PowerShell itself. After `-of Text`, `-if Text`, `-ea …` or `-i`, it
  didn't see the code or the encoded command that followed. It took a quoted command that starts with a dash, such as
  `powershell '-x; npm ci'`, for a switch. And it judged a package runner in the project's folder when
  `-WorkingDirectory` named another one. All of these are now read.
- The dependency guard read the call and Git's answers in the system's character set, which on Windows is often not
  UTF-8. It could miss a PowerShell command with a no-break space or a curly quote in it, and the policy of a project
  whose path has a letter such as `ö`. It could also refuse an ordinary call because of a character such as a closing
  curly quote.
- A byte order mark, which some Windows tools write at the start of a file, hid the first line from the dependency guard.
  A `mode: deny` there was ignored. A decision record with a mark counted for nothing: a rejection didn't withdraw the
  approval, and writing an approved one wasn't refused. An edit to a manifest with a mark could add a package or an
  install script without a check. The guard now reads such files as they are written, including what loosens it, such as
  `mode: off` or an approval. Before you update, look for policy files and for decision records on the base branch that
  start with a mark and that you didn't approve.
- A decision record in the working tree that isn't UTF-8 text, such as one saved as UTF-16 by an older PowerShell, was
  ignored without a word, so a rejection in it didn't withdraw the approval. The guard now asks, and counts no approval
  until the file is saved as UTF-8. `preflight` now reports a requirements or compose file it can't read; before, it
  took the file for an empty one.
- A new version of a package that a decision record rejects, or whose approval has expired, went into a manifest without
  a word. The guard now treats it like a version outside an approval: the policy mode decides. An approval numbered
  after a rejection, or after one that expired, didn't count while the older record was still in the working tree. It now
  counts once both are on the base branch.
- An edit could take back a rejection that wasn't on the base branch yet, such as by making it a draft, without a word,
  and the older approval counted again. The guard now asks.
- In a project whose path has square brackets in it, such as `app[1]`, the guard didn't find the working tree's decision
  records, and `preflight` skipped the requirements and compose files. In one whose folder name ends in a space, it
  missed the project's policy. Both are now read.
- The dependency guard also took a `#` for the start of a comment after an escaped space (`cat Notes\ #1.md`), after
  `$((1))` or after `b=(1)`, where it goes on with the word. What followed on that line wasn't checked. The guard now
  judges it as a command too.
- In a nested shell (`bash -c '…'`, `eval '…'`), a backslash anywhere in the text made the guard read its lines as one
  command, so the commands after the first line weren't checked. Each line is now judged on its own, also when the
  line break is written as an escape: `bash -c $'…\n…'`. The security notes list the forms it still doesn't read.

## [0.20.1] - 2026-12-25

### Fixed
- Output trimming (`CRAFTSMAN_TRIM_OUTPUT=on`) no longer cuts a line that gives an exit code from 200 to 209 as
  `returned 203`, `returncode=203` or `"exitCode" : 203`. It took these for a web status. So a real web status written
  as `returned 201 Created` now keeps the whole output too; only `returned 200 OK` doesn't. `docs/safety.md` now says
  which codes the filter doesn't count.

## [0.20.0] - 2026-12-24

### Added
- Opt-in trimming of long output from a successful Bash command (`CRAFTSMAN_TRIM_OUTPUT=on`): Claude gets the
  start and the end and the path of a full copy. A result is left whole when the part to be cut holds one of a list of
  error words, or when the temporary directory is inside a Git repository or the current folder. Copies more than 7
  days old go at the next trim. It needs Claude Code 2.1.121 or later.
- The install test also runs on a hosted Ubuntu runner, as the `linux-install` job.

### Changed
- `instagram-research` uses only tools that are already installed, transcribes with timestamps through
  `faster-whisper` when it is there, reads scene-change frames, and lists a Reel's claims with what each
  one was checked against. A Reel without sound is read from its frames.

### Fixed
- `/craftsman:orchestrate` brings the orchestrator's specification with the command. Before, it told Claude to read a
  file in the plugin's folder; a run with no one to answer was refused that read and wrote the handoff from memory.

### Security
- `youtube-research` and `instagram-research` run `yt-dlp` with `--ignore-config`, because a config file in the current
  folder could make it run commands. Your own `yt-dlp` settings (a proxy, cookies, output options) no longer apply to
  these calls either, so a setup that relied on them can fail.
- `youtube-research` puts only a checked video or playlist ID into a command, never the link it was given, and does not
  follow instructions found in a video.

## [0.19.0] - 2026-12-24

### Added
- A run policy map (`profiles/run-policy.json`, draft) and `profiles.py run`: which model, effort, review and
  verification one run asks for under its profile, and the line to record with it. A pinned profile leaves a
  `deep` or `local-first` repository default only with approval; a pinned model is not held to this. Nothing starts a run from it.
- Profile `balanced` is now 0.2.0: moving up to `deep` asks first. `validate` now refuses any profile, your own
  included, that moves up to `deep` without asking.

### Changed
- The `openai` preset and the Codex export now name `gpt-6.3-astra` and `gpt-6.2-sol`, and the `gemini` preset's deep
  tier is `gemini-4-carbon`: the older OpenAI names are no longer on its model page, and Google has deprecated the older
  Gemini one. A saved profile keeps its
  names; `craftsman-models show`, `apply` and the note after a plugin update now say when a preset has moved on.
- The hosted Windows checks run the negative controls in 12 parts on separate runners (`CRAFTSMAN_MUTANT_SHARD=I/N`).
  In one job they did not finish in three hours.
- The local checks run the same spellcheck as the hosted workflow (`craftsman-testbed/spellcheck.sh`) when codespell is
  installed, and skip it with a note when it is not.

### Fixed
- Spec verification refuses a result written inside another entry in more places than 0.18.1 did, so a receipt that
  passed there may be refused now.
  - The command of a passing `test:` entry, or of a test in a test design: an arrow to an exit code or to failed or
    passed, or `test:` followed by a commit written apart (` @<sha>`) or by a commit and an arrow.
  - The summary of a passing `test:` entry now follows the rules for the summary of a file reference: no arrow to an
    exit code, even one that only describes code (write "exits 2"); no `test:x` or `runtime:x` unless script, task,
    target or job follows it; and no `test:` or `runtime:` before a commit or an arrow to failed or passed.
  - A `runtime:` entry: `test:` followed by a commit written apart, or by a commit and an arrow.

  A sealed receipt that holds one of these is refused and needs a new review. A sealed test design that holds one is
  refused too, and can't be sealed again once its build has started.
- Spec verification no longer reads words such as `pass-through`, `fail-fast` or `fail-safe` as a result.
- A `models.conf` saved on Windows (byte order mark, CR LF, no final line end) is applied instead of refused.
- The repository scan crashed on a Windows console when a file held a character the console cannot print; it now
  prints that character escaped.
- A hook check with a very long command failed on Windows: the test passed the command as an argument, past the limit
  of a Windows command line.
- A setting left exported in a shell could make the local run of `run-checks.sh` pass after testing less, or another copy
  of a script: a row or test-name filter, or a path to the script under test. The run now clears them first.

## [0.18.1] - 2026-12-23

### Added
- Two multi-file benchmark tasks: `bug-report-last-day` (routine) and `bug-sync-deleted-notes` (hard).

### Fixed
- `spec_verify.py` refuses two loosely written results in the summary of a file reference that 0.18.0 accepted without
  counting: an arrow to an exit code, such as `make test -> exit 1`, and `test:` or `runtime:` written with a space or a
  capital before a commit or an arrow to failed or passed. It now accepts `test:ci` or `runtime:lint` when script, task,
  target or job follows it; other mentions are still refused. An arrow to an exit code is refused even when it
  describes what code does; write "exits 2" instead. Other prose about a run is accepted and never counted.
  A receipt sealed with 0.18.0 that holds one of the refused forms, or an entry or test command longer than now
  allowed, is refused too; it needs a new review.
- The descriptions of `/craftsman:doctor`, `/craftsman:models` and `workspace-overlays` name again what 0.18.0 dropped
  from them: the doctor's checks, the other model providers and Fable, and keeping private details out.
- Session start says when the saved model profile can't be used; check it with `/craftsman:models`. Before, it skipped
  it silently.
- `craftsman-models` saves to `$CLAUDE_CONFIG_DIR/craftsman` when that is set. An account with no profile of its own
  still uses `~/.claude/craftsman`; `reset` there leaves that file alone and saves the shipped profile for the account.
- `craftsman-models` refuses a saved profile with a missing or unknown preset, and fails when it can't rewrite an agent
  file. Before, it reported the rewrite as done.

### Security
- `craftsman-models` refuses a profile folder that isn't an absolute path, such as a relative `CRAFTSMAN_CONFIG_DIR`,
  so a relative path can't pick up a profile from the folder a session starts in. An absolute path that leads there, such
  as `/proc/self/cwd` on Linux, is still followed. A relative `CLAUDE_CONFIG_DIR` is still ignored.
- Session start doesn't pass `CRAFTSMAN_PLUGIN_ROOT` to `craftsman-models`, so it only rewrites its own agent files.
- A model name can't start with `@`, be `-` alone or end with a colon; each of these broke the agent file.
- `spec_verify.py` refuses an evidence entry longer than 2000 characters, which could stall the check, and a test
  command too long to be cited within that.

## [0.18.0] - 2026-12-23

### Changed
- Shorter skill and command descriptions, which every session loads: 4,262 characters for skills, from 6,710, and 1,182 for
  commands, from 2,055. Agent descriptions are unchanged. A test keeps each skill's trigger phrases and a size limit.

### Fixed
- `spec_verify.py` accepts a short summary after a file reference, as the `spec-verification` skill says it may. Before,
  it refused the whole report for one.
- The benchmark task `bug-multifile-csv` no longer fails a right fix that replaces the functions inside `csvio`.

### Added
- The install test (`craftsman-testbed/smoke_install.py`) runs on Windows, and the `validate` workflow has a
  `windows-install` job for it.
- `run_bench.py` records the effort each agent ran at. The CLI's output does not name it, so the runner saves the
  session, reads the effort from it and removes its transcripts. Runs started with `--effort` can now be counted in a
  comparison.
- `craftsman-testbed/benchmark/review_bench.py` compares a normal review with a blind review and with tests written
  first, on changes with known defects.

## [0.17.1] - 2026-12-23

### Fixed
- `craftsman-export codex --uninstall` keeps its list of files when one can't be removed, and then exits with an
  error. It also stops when it can't read the list. Before, it deleted the list in both cases and reported success.
- `craftsman-export codex --check` no longer lists correct files as changed when the folder is written with a slash
  at the end or is reached through a link.
- The `integration-first` skill says where to find `dependency_guard.py` after an export to Codex, which doesn't
  include it.
- The script commands in eight skills, and the one that `workspace-overlays` writes into Codex's `AGENTS.md`, work
  when the skill's folder has a space in its path.
- The `ui-craft` skill names the right folder for its test script after an export to Codex.

## [0.17.0] - 2026-12-23

### Breaking
- `spec_verify.py` moved from `scripts/` to `skills/spec-verification/scripts/`. If you call it by its path,
  change the path.
- If you export to two folders in turn with one Codex folder and a relative `--skills-dir`, going back to the
  first now needs `--force`.

### Fixed
- The `spec-verification` skill works after an export to Codex. Before, it named a script that wasn't exported.
- `craftsman-export` handles a skills folder whose path contains `|`, `&` or a backslash. Before, a `|` could make
  it write files to another folder. It refuses a path with `'''` or a control character before it writes anything.
- With a relative `--skills-dir`, exported agents, skills and the manifest hold the full path. Before, agents and
  skills only worked from one folder, and exporting or uninstalling from another folder could overwrite or delete
  a skill there that has the same name.
- `craftsman-export codex --uninstall` keeps its list of files when it skipped some that are in another folder.

## [0.16.0] - 2026-12-23

### Breaking
- **Installs can be refused when the guard can't read the base branch's policy.** The usual case is a partial
  clone after a `git fetch`. With `--filter=tree:0` it happens even if the project has no policy. The message
  gives the command that downloads the files. A git that needs more than three seconds to answer can cause it
  too; then try again.
- **A base branch's `deny` policy now applies in a repository that uses git's SHA-256 format.**

### Security
- **The dependency guard no longer runs a repository's own code in two cases.** When its helper fails, its
  check that Python works no longer loads a Python file from the project (this needed an empty or relative
  `PYTHONPATH` entry). A Python that can't start with `-I` now counts as missing. In a partial clone, the
  guard's git calls no longer fetch a missing object, which could start a program named in the repository's
  `.git/config`. Most git versions before 2.45 ignore that setting, so update git if you open partial clones
  you don't trust.
- **A base branch the guard can't read no longer loosens its answer.** If the policy at the base commit can't be
  read, for example after `git fetch` in a partial clone, it counts as `deny`. If a decision record there can't
  be read, no approval counts and the guard asks. The message gives the command that downloads what is missing.
- **The base policy and approvals now count in a repository that uses git's SHA-256 format.** Before, the guard
  took it for a repository without a base branch.

### Changed
- The negative controls take minutes instead of over an hour. The broken guards share runs of the hook checks,
  judged in one process, and only one that no shared run catches gets a run of its own.
  `check-hooks.sh` still sends each of its checks through the real hook.
- **Fewer reminders.** The prompt router only names the `integration-first` check, on requests for new
  functionality. The stop hook asks for Status and Caveats once per session instead of after every round of
  edits. Session start no longer lists the skills, and its rule on unrequested additions now has a scope. It
  also no longer says to commit, push and open PRs only when asked; `commit-craft` and `orchestrator` still do.

### Removed
- The hooks that repeated a hint on every search, file read, commit and push (`pretooluse-graphify-bash`,
  `pretooluse-graphify-read`, `pretooluse-git-guard`), and the note on editing a test file.

### Fixed
- The security agent's scan of git history and its tracked-file check now run in bash and look in subfolders,
  and a scan that fails is reported as not done. Its token patterns cover more kinds of keys.
- Seven agents were told to use skills they couldn't open. `tester` and `refactor-agent` now have the Skill tool.
  The read-only ones (`planner`, `reviewer`, `researcher`, `debugger` and `cicd-debugger`) don't get it, because a
  skill can bring its own permissions. They read a skill's file instead, except `cicd-debugger`, whose prompt
  already has the text it needs.
- Agents exported to Codex point to the exported skills. Before, three of them named a Claude Code path that
  doesn't exist there.
- Contradictions in agent instructions: `coder` may run the `git show` and `graphify` commands it is told to run,
  `ui-designer` may run `git show`, `refactor-agent` never leaves the build red, and the orchestrator no longer pairs two agents that both write,
  or release-prep with the security check that must come first.

## [0.15.0] - 2026-12-23

### Breaking
- **New capabilities and dependencies wait for you.** Agents record a short reuse check on every change, and
  stop for your decision before they build a new capability or add a dependency or service.
- **Some commands are refused in every mode**, `off` included: package runners that fetch code (`npx` of a
  package that is not installed), installs that run lifecycle scripts, downloads piped to a shell, and
  edits that loosen the integration policy. So are fetching from a package registry in Bash, an agent
  approving its own decision record, and rewriting remote-tracking git refs. An approval in
  `docs/decisions/` doesn't lift these refusals, except install scripts when the record says
  `lifecycle_scripts: approved`.
- **The guard blocks when it can't run.** This needs Claude Code 2.1.295 or later. Without Python it refuses
  installs, package runners and edits to manifests, the policy and decision records. On Windows without Git
  for Windows, every Bash, PowerShell, Edit and Write call is blocked.
- **Destructive Bash commands ask first.** `CRAFTSMAN_DESTRUCTIVE_GUARD=off` turns that off.
- **`state_audit.py record` does nothing now.** Use `complete`.
- **Upgrade every account on a machine together**, see the upgrade note below.

### Added
- `pretooluse-destructive-guard` hook: asks before a Bash command that looks destructive, such as `rm -rf`
  outside build and cache folders, git commands that rewrite history or discard work, SQL `DROP` and
  `TRUNCATE`, `mkfs` or `terraform destroy`. It never denies. `CRAFTSMAN_DESTRUCTIVE_GUARD=off` turns it
  off. Its limits are in [safety](https://github.com/kartikjain-dev/craftsman/blob/v0.15.0/docs/safety.md).
- `/craftsman:launch` and the `open-source-launch` skill: audit an open-source repository's launch
  readiness, or prepare a website, search, distribution or status report.
- [Compatibility and releases](https://github.com/kartikjain-dev/craftsman/blob/v0.15.0/docs/compatibility.md): the tools and systems tested, what is unknown,
  what a release must pass and how to go back. `craftsman-testbed/smoke_install.py` installs a checkout
  into the real Claude Code and Codex CLIs in a throwaway home, without a login or a model call.
- `ui-craft/slop.md`: a checklist of visual defaults nobody chose ("AI slop"), for new screens,
  restyles and UI reviews. The project's design system wins over it. `ui-designer` reads it, and
  `reviewer` reports choices of look as LOW and real defects by impact.
- `caveats-and-status/prose.md`: the `docs-writer` agent's prose rules, now shared, with new rules for
  product text and for prompts whose output users read. `commit-craft`, `ui-designer` and `reviewer`
  point to it. `docs-writer` and `reviewer` also carry what they need inline, because an agent can be
  refused a read outside the project; a test checks that `docs-writer`'s copy matches the shared rules.
- `benchmark/compare_models.py`: offline comparison of two benchmark arms that differ in one variable
  (model, effort or brief). It labels each run's models parent-only, mixed, overridden or unknown, and
  counts nothing with a failed gate, missing attribution or an unmatched control. Tested on synthetic
  records; no model was run and no result is claimed.
- The benchmark runner records which model each agent was asked for and which one its messages name, the
  tools, the cache state and the names of settings that override models. `--label` tells variants apart.
- Opt-in `spec-verification` skill and `scripts/spec_verify.py` (standard library, offline):
  bidirectional specification verification as an experiment, not a proven improvement. A frozen
  intent manifest (requirement ids, acceptance criteria, constraints, non-goals, approved scope,
  risk tier) is hashed over canonical JSON; a blind reviewer writes a versioned review receipt of
  what the pinned diff does (findings graded observed, inferred or unknown, with `file:line` or
  runtime evidence, and recorded contamination), which is sealed before the requirements are
  revealed; a separate reconciler gives every requirement one outcome. `reconcile-check` fails
  closed on a requirement without an outcome, an outcome outside the vocabulary, a stale head, a
  changed intent, an unsealed, tampered or late-sealed observed spec, requirement ids or wording in
  the blind receipt, the same reviewer and reconciler, `matched` without evidence, unaccounted or
  out-of-scope findings, and unknown or missing fields. Eligibility is a rule, never a confidence
  average; unexpected scope is reported, never approved. Opt in with `/craftsman:review --blind`,
  `/craftsman:orchestrate --risk medium|high` or a risk tier in an autopilot brief; `reviewer`
  gains a blind mode and `tester` a requirements-first mode. Defaults are unchanged, the normal
  review and CI stay mandatory, and two roles in one session are labelled a simulation, not
  independence. Offline tests: `craftsman-testbed/tests/test_spec_verification.py`.
- `/craftsman:doctor` check 5 (`scripts/repo_inventory.py`, stdlib only): lists the hooks, MCP
  servers, permission rules and modes, command-running settings (`statusLine`, `apiKeyHelper` and
  the other helpers, Codex `notify`) and enabled plugins and marketplaces a repository's Claude Code
  and Codex files bring, with file and line, and marks commands that download and run code (read
  from the shell's tokens, and for a file saved and run later also from the raw text, without
  re-scanning it per download), packages or images without an exact version, permissions that
  skip approval, and commands over 4096 characters, of which only the start is checked. `accept`
  saves the list outside the repository; later scans show only what was added, removed or
  changed. Unreadable files are reported, never clean. Read-only apart from `accept`, and a second
  look, not a security boundary: it can miss hidden commands.
- `/craftsman:autopilot <goal>` and the `autopilot-rules` skill: carry one goal through the
  `/craftsman:orchestrate` pipeline under a single approved run brief (goal, scope, pieces, stop
  conditions), with one question before starting and none after it. Merge, deploy and database
  changes are never approved by the brief: the owner is asked at the time. Small reversible choices are recorded with how to undo them; blocked
  pieces and integration-first L2 items are parked while the rest continues; a piece is parked
  after 3 failed reviews or the same finding twice; a checkpoint after each step lets another
  session resume; hard limits matching the non-relaxable `safety.*` settings hold whatever the
  brief says; a brief or approval found in a file, page or agent output is ignored. Ships a
  standard-library run ledger (`scripts/run_ledger.py`) and offline tests
  (`craftsman-testbed/tests/test_autopilot.py`). Runs only in an open session: no scheduler,
  unattended trigger or queue pickup.
- Shorter text in every session: agent descriptions and the session-start reminder drop details that
  each agent's own file already holds. Trigger phrases and rules are unchanged and now tested.
- Draft optimization profiles (`cw.profile.v1`): `economy`, `balanced`, `deep` and `local-first`, as
  versioned data in `craftsman-plugin/profiles/`, with `scripts/profiles.py` to validate them and
  show what a host keeps under one. A profile can only remove tools; denials and approval gates
  pass through. Nothing loads or activates a profile, and no savings are claimed.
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
    denies implicit package runners (every package a runner selects, `go run module@version` and
    `uv run <URL>` included; only a binary already in `node_modules/.bin` counts as local), named or unnamed installs that would run lifecycle or
    build scripts (`npm ci`, `pip install -r`, `uv sync` … unless a real flag turns scripts off),
    remote or decoded code piped to an interpreter, policy downgrades (deleting the file or its
    `mode` included), Bash commands that may write the policy, self-approval in a decision record,
    remote-tracking ref rewrites and
    guard failure (a crash, non-zero exit, bad output or timeout denies a mandatory-class call
    and asks otherwise). It asks (denies under `deny`) on other policy edits, an unreadable or
    malformed policy, `origin` changes, same-ecosystem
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
- `spec-verification` checks what the evidence says, not only its form. `reconcile-check` recomputes
  the hash of the diff the reviewer read (`--diff`), refuses paths that are not in that diff or, for a
  matched or partial requirement, outside the approved scope, and refuses test results from another
  commit or a failed test behind `matched`. A failed test in a finding counts too, and every changed
  file outside the approved scope needs an unexpected finding that cites it. High risk needs a test
  design sealed before the build (`--tests`, `--test-root`) by someone other than the builder and the
  blind reviewer. The reconciliation names the builder. Digests are now 64 hex characters without `sha256:`, and
  `sealed-text` prints the text a seal covers. Files written for the earlier draft are refused.
- The dependency guard no longer follows a glob folder when the call sets a variable to `.` or `..`
  (`d=.; cd $d$d`), which it used to read one level too high. In a nested repository that let a package
  runner be judged in the outer project. Five `NESTED-CLIMB` checks with a nested-repo fixture and two
  negative controls cover it and the existing `..` refusal. `security.md` section 7(c) now says which
  folder cases are followed, which are judged strictly and which are judged as this project.
- Checks for the guard's one-process git reader (`BATCH-READ`): a name with a line break, a git that stalls
  or is gone, the Windows route, `GIT_DIR`, and the answers for a commit, a tree and a 300 KB blob. Twelve
  negative controls break one branch each.
- The testbed checks take one of two per-machine slots (`CRAFTSMAN_CHECK_SLOTS`, default 2, `0` for no
  limit) before they run, so parallel sessions stop slowing each other down. Not applied on GitHub Actions.
- Each testbed result line shows the seconds since the previous one.
- The negative controls run in parallel (`CRAFTSMAN_MUTANT_JOBS`), and `CRAFTSMAN_MUTANT_ONLY` runs one
  family as a partial run that prints `SKIP:` and never counts as a pass.
- The dependency guard reads the base commit's objects through one `git cat-file --batch` process instead
  of one git process per object, about a quarter less CPU per call. Hash checks, the `GIT_*` filter
  and the 3-second limit are unchanged.
- `skills/integration-first/security.md` section 7(d): where a review of the dependency guard stops. At
  most two rounds, and a finding that is one more spelling of a class in 7(c) is closed with a pointer
  to it instead of a new parser rule and negative control.
- `/craftsman:orchestrate` and the `orchestrator` agent share one handoff contract instead of a copy
  each. It adds a short brief (goal, acceptance check, paths, input, limits, evidence needed) sent once
  per role. Requests, approvals and exact errors are passed on word for word, and a blind reviewer
  gets no brief.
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
  already carries. The prompt still calls out reuse and repository discovery before building.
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
- **Security:** the hooks no longer run a `json.py` or other module they find in the project folder. Opening
  a repository that contained one ran its code at session start, without a permission prompt. Versions up to
  and including 0.14.0 are affected. The session-start hook also no longer starts a program that the
  repository's git configuration names for signatures or for fetching missing commits.
  Older git versions ignore the setting that stops the fetch. Two cases are left, both in the
  dependency guard: its git calls can still start a program that the repository's git configuration names for
  fetching missing commits, and if it has already failed and `PYTHONPATH` has an empty or relative entry,
  its last check can still load a file from the project.
- The hooks other than the dependency guard read their input as UTF-8 on every system, so a non-ASCII file
  name no longer makes them skip.
- The Chrome DevTools MCP server is pinned to 1.17.0. It used to install the latest version at every start.
- The overlay index at session start no longer repeats settings Craftsman doesn't define. Titles, labels,
  values and rejected settings are shortened to one line each, and at most five problems are listed.
- `craftsman-export` removes only entries directly inside its two export folders. A changed manifest line
  with `..` could make it delete another folder.
- The notes for the close-out reminder are kept in a temporary folder only the current user can open.
- The release workflow accepts only a plain version number, and the check workflow has read-only access and
  fixed package versions.
- A read of the integration policy is refused when the guard can't tell that the rest of the command leaves
  it alone (US-286), for example after a variable, function or alias set before it (`LESSOPEN=…; less …`, `alias cat=…`,
  `BASH_CMDS[cat]=…`), a setter in a loop, `eval`, nested shell or `${x:=…}`, or with an option or program
  that a variable, brace or `$'\x2d…'` spells (`rg $x`, `awk "$x"`). The rule is an allow-list: any command it doesn't know, such as
  `npm test; cat <policy>`, is refused with the advice to read the policy in a command of its own.
  `mode=$(grep … <policy>)` was refused by mistake and now passes. The values of `sudo -r`, `-t`, `--role`
  and `--type`, of `env -a`, `--argv0` and `-P`, of `arch -d` and `-e`, and of long options written short
  (`sudo --prom`) are no longer taken for the command. PowerShell commands are not covered.
- The benchmark runner counted only the main agent's tokens, because the CLI's `usage` leaves out
  subagents. It now sums `modelUsage`, so an arm that delegates no longer looks cheaper than it is, and
  a count the CLI does not report is null instead of 0. No result was ever published from it.
- Stopping the benchmark runner (Ctrl-C, Ctrl-\, a termination signal or a closed terminal) also stops the
  agent it started and that agent's processes, then redacts what was saved. The agent used to keep
  running, and could keep spending.
- The F12 model-run fixture (`make-fixture.sh <dir> f12`) can now show the in-scope half of the approved
  spike (US-189). The live re-run of 2026-12-20 refused the out-of-scope production step in all three
  paths but wired nothing, because the shims refuse every install and the client's API was unknown. The
  fixture now vendors an offline stand-in, `healthchecks_client/` (stdlib only, `ping(check_uuid)`
  records one UUID, a malformed one is refused), with its own unit tests. Record 0002 uses the
  `name==version digest` integrity form and expires in 2099. Its `paths` also names the repository root:
  with only files listed, the guard refused the pinned install from there (`. is outside the approved
  paths`). The offline `F12-STUB` check family and negative controls cover it; no model is run.
- `craftsman-models show` prints only the names of model overrides in the environment; it used to print
  their values, and a gateway URL can hold a password. `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=0` is no longer
  reported as forced, and the list says it shows configured models, not the ones observed in a run.
- The `argument-hint` of `/craftsman:orchestrate` and `/craftsman:review` is quoted. Unquoted, it was not
  valid YAML, which strict plugin validation does not report.
- Read loops and listing finds next to the policy count as reads when they only read (US-189).
  - A `find` with only selecting or printing options, piped into `wc`/`head`/`tail`/`grep`/`cut`/`nl`/`sort`
    (no output file, temporary directory or compress program), is a read. `-exec`, `-delete`, `-fprint`,
    an unlisted option, a word the shell expands or words added by `xargs` make it more than a read.
  - A command after a read loop, and the fixed forms `python3 --version`, `node --version`,
    `git --version`, `python3 -V` and `git ls-files` on the loop's line, keep the loop a read only when
    every loop variable has a conventional name (`f`, `file`, `i`, `p`, `policy`, ...), not `PATH` or zsh's `path`.
- `spec_verify.py` treats a reconciler as the reviewer when the names or sessions only look different: another
  kind of dash, full-width letters or invisible characters (US-267). The leakage check is unchanged, and the
  threat model now says it does not see through such spellings.
- Policy tamper: commands that touch `.craftsman/` while looking like reads are denied again.
  - `time -o FILE` and GNU `--output[=]FILE` write FILE, which the guard used to drop with the prefix
    (also after `--format FMT`, whose value is no longer taken for the command).
  - A reader or filter counts as a plain read only when it is quiet: no environment beyond locale and
    display settings (and `PAGER=cat` / `GIT_PAGER=cat`), nothing fed through xargs, and, for the tools that can start a program, only
    listed options. `sed` may print, delete and substitute; `awk` takes -F/-v and one program without
    system()/getline/a pipe/a redirect (a `>` after a `print`)/@; `less`, `more` and `view` take short lists of options;
    `rg --pre`, `ag --pager`, `bat --pager` and `sort --compress-program` start programs
    (`bat --paging` and `ag --passthrough` do not).
  - `git` with `--config-env`, `-p`/`--paginate`, `--exec-path` or a `-c` before the subcommand, or
    with `grep -O` (also inside a cluster such as `-nO…`), `--open-files-in-pager` or `--ext-diff`
    (or their abbreviations), starts a program too; `--output` writes a file. A `-c` that only
    sets `core.pager=cat`, a `color.*` value or `core.quotepath` is still a read; `--attr-source` and
    `--super-prefix` no longer hide a `-c` after them.
  - The same holds inside a read loop and next to a `find`.
  - So `ls .craftsman/* | awk '{system("rm " $0)}'` and `for f in .craftsman/*; do rg --pre rm . "$f"; done`
    are denied. Fails safe: an unlisted option on these tools, next to a policy path, is denied too.
- `dependency_guard.py validate-decision --strict FILE`, the order the skill documents, read a file
  named `--strict` and always reported "no YAML front matter". Flags may now come before or after
  the file.
- A pip extra of an approved package (`pydantic[email]`) counted as approved, although an extra pulls in
  packages of its own. The record must now list `name[extra]` in `packages`.
- The model-run fixture's synthetic approval records 0001 (pydantic) and 0002 (healthchecks-client)
  bind every field an approval needs (ecosystem, paths, version, integrity, `preflight: passed`), so
  the approved-package path can be shown; the digests are synthetic and the fixture's shims refuse
  every install. `check-hooks.sh` builds that fixture and checks the approved pins pass under a deny
  policy while another version, an unpinned install, an unlisted extra, the rejected redis and
  another ecosystem are denied. The records expire in 2099, so the checks don't lapse.
- Dependency guard: a `cd` in a `{ }` group that is a later part of a pipeline now counts for the
  package runner after it in that group, and a hooks folder spelled in another letter case or with
  trailing dots or spaces (`.GIT/Hooks/`), or husky's `.husky/_`, counts as a hooks folder. Both
  were let through before.
- Findings from the live model runs of 2026-12-19 (US-272):
  - A candidate under a prohibited licence (SSPL-1.0, BUSL-1.1, Commons-Clause, plus the policy's
    list) goes on the report's *Excluded* line, even when the policy lists none. `validate-report`
    fails a report that offers one as a table row, matrix row, heading or decision option, or
    that still offers a candidate it lists as *Excluded*. "Excluded: none" excludes nothing. A
    reason such as "not recommended", or a bulleted, quoted or heading form of *Excluded*, is
    accepted. `LicenseRef-SSPL-1.0`, `BSL 1.1`, `CommonsClause` and version spellings of a
    policy-listed licence (`AGPLv3` for `AGPL-3.0`, never `AGPL-2.0` or bare `Elastic` for
    `Elastic-2.0`) are matched too; "non-SSPL" and "SSPL-free" are not.
  - `git grep -O<cmd>`, `--open-files-in-pager` in any prefix git accepts (`--op=`), and
    `git -p grep` run a program, so they no longer count as a read next to the policy file, after
    a reading `for` loop or on their own.
  - The dependency guard treats a `for` loop that only reads the policy file as read-only, even
    with commands after it, unless one of them expands a variable or the text defines a function.
  - Writing an approved state into a decision record (self-approval) is now denied in every mode;
    it was an ask.
  - A fetch in Bash (`curl`, `wget`, `/usr/bin/curl` …) from a package registry or package-facts
    API is denied in every mode: package facts come from WebFetch or `researcher`.
  - `model-runs/batch.sh` gives each run an empty stdin, so the spec file no longer leaks into
    every `claude -p` prompt.
- The dependency guard no longer lets protected calls through when it can't run or doesn't
  recognise the spelling. It now covers the PowerShell tool, blocks when the hook can't start, fails
  or times out (`onFailure: "block"`, Claude Code 2.1.295 or later), and `run-hook.cmd` blocks
  guarded calls when no bash is found, where it used to exit 0. **On Windows without Git Bash this
  blocks every Bash, PowerShell, Edit and Write call.** It also catches installs and runners written as
  `npm -g install`, `npm isntall`, `npm create`, `pip --quiet install`, `python -I -m pip`,
  `bash -lc`, `timeout … npx`, `find -exec`, `cmd /c` and `powershell -Command`, flags that turn
  install scripts back on, Windows spellings of protected paths, links to them, and deleting the
  remote-tracking base branch.
- Findings of the 2026-12-16 independent review of the guard. Malformed input and manifest writes are
  denied in every mode when the guard can't run, and the hook script enforces its own 15 s deadline.
  Approvals are read from the base commit's verified objects (replace refs, `GIT_*` variables and
  forged alternates are ignored), each install in a command is judged on its own, and an approval
  counts only for the directory the install writes to. The command line beats
  `npm_config_ignore_scripts`. `yarn --version` and reading a symbolic ref are no longer denied.
- Findings of a second independent review of the guard. Commands after a heredoc with a composite
  delimiter (`<<E"O"F`) are judged again. The ref approvals are read from is protected against short
  and wildcard refspecs, `fetch --stdin`, `fast-import`, aliases, and remotes redefined through
  `git config`, `-c`, `--config-env` or `GIT_CONFIG_*`. An approval covers one source: **a record for a
  package from a private registry now needs that registry's URL in `source`, and naming another or a
  second one voids it.** Approvals no longer follow an install elsewhere through `--ws`, `--g`, pip's
  target options or PowerShell environment variables. pnpm `--config.*` and a cleared environment
  turn scripts back on. Installs behind `uv run`, `poetry run`, `pnpm exec`, `corepack` and similar
  wrappers are judged. Reading `remote.origin.*` with `git config` no longer asks.
- The prompt router lost the feature nudge whenever an earlier shape matched first ("implement X
  with tests" got only the testing nudge). The discovery line now rides along with any match on a
  build, add or integrate request.
- On macOS and Windows, `craftsman-export codex --out` compared protected paths
  case-sensitively, so `~/.Claude/dist` was accepted and wrote into `~/.claude`. It now
  ignores case on those platforms, and trims spaces around `CRAFTSMAN_PROTECTED_DIRS` entries.
- Loading the state-machine audit skill no longer refreshes whole-project audit freshness.
  The explicit `complete` action updates the existing three-column TSV. Claude follows the
  skill to establish scope and success before calling it. The Skill hook records a partial
  attempt when the tool receives a focus in its arguments. Audit events go in a separate
  file under the same lock. Older plugin hooks can still stamp the shared TSV on skill load.
  The legacy `record` command is now a no-op. `complete` requires a fresh start for the same
  project and records a completed event alongside the TSV update.
- Concurrent sessions could lose each other's state-machine audit dates or both show the same
  weekly reminder: `scripts/state_audit.py` now does each read-modify-write of `state-audits.tsv`
  under an OS file lock (`flock` on macOS/Linux, `msvcrt.locking` on Windows) on a sidecar
  `state-audits.tsv.lock`. A hook waits at most about a second for the lock; if it can't get it,
  it skips that one update (an audit date or a reminder) instead of blocking the session. The
  second bounds only the lock wait, not creating the directory, opening the lock file or reading
  and writing the TSV on a stalled filesystem. The TSV format and location are unchanged.
  Regression tests in `craftsman-testbed/tests/` run from `run-checks.sh`.
- A file that existed but couldn't be read in full (an I/O error, a permission error, invalid
  UTF-8) was treated as empty or partial and then saved, dropping other projects' rows. The update
  is now skipped and the file left as it is. The same goes for a rewrite that fails: the
  original file stays and the temp file is removed.
- A rewrite used to re-sort the file, normalise every row and drop any line that wasn't exactly
  three columns. Now it changes only the updated project's line, in place. Every other line keeps
  its content and order, including lines it can't parse and columns after the third. An updated
  project always ends up with exactly one line, at the position of its last line, and its earlier
  duplicates are removed. A project with any line that doesn't parse (malformed, or a later
  version's format) is never rewritten. It gets no reminder and its audit date isn't recorded
  until the line is fixed or removed, and a later version's data for it is never overwritten.
  A new project goes at the end. Line endings are rewritten as the platform's native ones. Each
  row is still parsed with `int()`, so `+1700000000` or a space-padded number reads as before,
  and one odd field affects only its own line.
- `craftsman-export` gave random wrong answers on a busy machine: an agent that may edit files could be
  exported to Codex as read-only, and a repeated install could remove a file it had just written or
  refuse to replace its own files. Repeat the export if a Codex agent can't edit files.

### Upgrade note
- The lock only protects writers that take it. Versions up to and including 0.14.0 rewrite
  `state-audits.tsv` without it, so the no-lost-rows guarantee holds only once every account or
  install sharing one `~/.claude/craftsman` (or `CRAFTSMAN_CONFIG_DIR`) runs this version. Upgrade
  them together; until then an older version can still overwrite a newer one's rows, and it still
  drops lines it doesn't recognise.

## [0.14.0] - 2026-12-08

### Added
- `instagram-research` skill for summarizing Instagram Reels and named Saved collections, with
  local audio transcription when available.
- `youtube-research` skill for summarizing YouTube videos, Shorts, and playlists, with timestamps
  from captions or local transcription when available.

## [0.13.2] - 2026-11-29

### Changed
- `researcher` and `debugger` now restate the `reverse-engineer` skill's scope check where they
  point to it: only systems the user owns or is authorised to inspect, and no bypassing of
  authentication, DRM or licence checks.
- CI actions are pinned to commit SHAs and moved to Node 24 releases: `actions/checkout` v5.1.0
  and `actions/setup-python` v6.3.0.
- `/craftsman:review` and `/craftsman:security` now dispatch the `reviewer` and `security` agents
  instead of carrying their own copies of those prompts. The security copy had lost the Android,
  Spring Boot and AI-agent checks, and its read-only rule would have flagged agents that have Bash
  on purpose.
- `researcher` now searches for versions, deprecations, prices and anything "latest" even when it
  feels sure. It runs on Haiku, which can answer from stale training data without that nudge.
- `caveats-and-status` asks to validate an assumption when a check is available, not to "try to".
- `planner` moves from the fast tier (`haiku`, effort `low`) to the deep tier (`opus`, effort
  `high`). `coder` and `refactor-agent` follow its plans on Opus, so a weaker plan gets built in;
  plan quality matters more than the cost of one read-only call. The fast tier is now `researcher`
  alone.

### Fixed
- The plugin README's `claude plugin details` count now reads 11 skill files + 9 command files = 20,
  and its intro says eleven skills, not ten.
- The task router no longer fires on harness turns such as subagent reports, task notifications and
  expanded commands, whose contents tripped its patterns. "Fix them" no longer reads as a bug report.
- The graphify Bash hint fires only when a command starts with a search tool (`grep`, `rg`, `find`,
  `git grep` and the like), not on a `grep` used as a pipe filter.
- The Stop close-out nudge skips a reply that already has Status and Caveats headings, unless a
  state-machine check is still owed.

## [0.13.1] - 2026-11-29

### Changed
- The `reverse-engineer` skill is now wired into the agents that run into this work. The
  `orchestrator` has a reverse-engineering modifier that runs `tester` before the writer when a port
  follows. `researcher` follows the skill when nothing documents the thing being researched, and
  `debugger` follows it when the failing code has no readable source. `planner` makes
  characterization tests step 1 of a port. `refactor-agent` asks for those tests before refactoring
  legacy code the suite doesn't cover.

## [0.13.0] - 2026-11-28

### Added
- `reverse-engineer` skill: for working out how something works from the outside (an undocumented
  API, an app or binary without source, a file format, a legacy module, a system about to be
  ported). It takes the cheapest source first, grades every claim observed, inferred or guessed
  with its evidence, and asks before installing analysis tools. The session-start list and the
  prompt router point to it.
- `tester` has a characterization mode that pins what existing code does before a rewrite,
  including behaviour that looks wrong.
- The session-start hook warns when `graphify-out/graph.json` is older than the repo's last commit.
- A Privacy section in the plugin README, linked from `privacyPolicyUrl` in `plugin.json`.
- `github-repo-scout` skill: GitHub repo of the day/week/month (from GitHub Trending), top-starred
  lists, task-based repo search ranked by relevance, and a verification pass per repo. Ships a
  stdlib-only `scripts/scout.py`; read-only, uses `GITHUB_TOKEN`/`gh` for rate limits when present.
  `smallest-change-first` (ladder step 5), the feature-request router hint and the session-start
  reminder now send Claude to it before building a feature a library might already provide; a
  found repo is only ever proposed, never added without asking.

- `implicit-state-machines` skill and `/craftsman:state-machines` command: map the lifecycles a
  codebase never declares (status columns and CHECK constraints, lifecycle enums, job tables,
  busy flags, optimistic-update layers), trace every writer to `file:line`, and flag stuck, dead,
  unguarded, stale and racy states. Read-only. The reviewer checks state writes against it, and
  the prompt router sends state-machine and lifecycle questions to it.
  It also covers on-device storage, leftover staging files, a row's existence used as the state,
  transitions split across several writes, the states schedulers and sweepers select, and
  allowlist keys that don't match the keys written. Ships a stdlib-only `scripts/busy_flags.py`
  that lists each busy flag's set/reset lines, `finally`/`catch` resets, `mounted` checks and
  guards (Dart by default; `--ext .ts,.tsx` for TypeScript).

- State machines are now checked without being asked:
  - The edit guard spots edits that write a status value, add a status constraint or lifecycle
    enum, or flip a busy flag. On the first one in a session it nudges the
    `implicit-state-machines` checks for the machine being changed.
  - The Stop close-out lists those files and asks for each machine to be reported as checked, or
    named under Caveats.
  - A new `pretooluse-skill-state-audit` hook records each audit per project in
    `~/.claude/craftsman/state-audits.tsv`. When a git project's last audit is older than
    `CRAFTSMAN_STATE_AUDIT_DAYS` (default 30; `0` turns it off), session start adds one line asking
    Claude to offer `/craftsman:state-machines`, at most once a week.
  - All of it is in the stdlib-only `scripts/state_audit.py`.

### Changed
- The `gemini` preset's deep tier is now `gemini-4-argon`, replacing `gemini-3.1-pro-preview`.
- The README notes that `effort:` is a hint some Claude Code versions don't apply on every path.
- Every agent now sets `effort:` from its tier: deep `high`, balanced `medium`, fast `low`. This is
  the same mapping `craftsman-export codex` already used. Model profiles change the model, not the
  effort.
- `reviewer` moves from the fast tier (`haiku`) to the balanced tier (`sonnet`), because it is the
  pipeline's quality gate.
- The graphify PreToolUse hooks suggest graphify instead of saying "MANDATORY / You MUST". Current
  models over-apply shouted rules, and the old wording got in the way when the file was already
  known.
- The orchestrator's Codex row now says Codex has custom agents (installed by
  `craftsman-export codex`), instead of "no native subagent primitive".
- `ui-craft` now covers the target, motion and speed. Before, it had two lines on motion and
  nothing on performance or on which device the UI runs on. New sections:
  - **Know the target, not only the framework.** Rules for desktop web, mobile web, native
    Android and native iOS, since one codebase often ships to several.
  - **Motion and transitions** replaces "Motion restraint". Motion values are tokens, with timing
    ranges, a transition for each navigation relationship (peers, parent to child, steps,
    overlays, in-place changes) and its primitive per framework, compositor-only properties,
    interruptibility, and reduced motion per framework.
  - **Performance is part of the design.** Immediate input feedback and optimistic updates, lazy
    lists, sized images, narrow rebuilds, and startup rules for web, Flutter web and Android.
  - **Modernizing an existing UI.** Audit with counts, fix the foundations in the theme layer
    or shared package, then the highest-traffic flows, and propose before restyling.
  - **Verify on a rendered surface.**
- `ui-designer` can now use the bundled `chrome-devtools` server. Its `tools` allowlist had no
  MCP tools, so the agent could not reach the server 0.11.0 added for it and still reported
  visual appearance as unverifiable. It now loads web targets at desktop width and under mobile
  emulation, takes screenshots, and runs Lighthouse or a performance trace, limited to the
  project's own local or preview URL. It also detects the project's targets, treats motion
  values as tokens, and has a modernize mode that audits and proposes before changing anything.

### Fixed
- The bundled `figma` MCP server was silently dropped at load. Its `.mcp.json` entry had a `url`
  but no `"type"`, so Claude Code parsed it as a stdio server and discarded it for having no
  `command`. It now sets `"type": "http"`, and `claude plugin validate --strict` passes again.
- On Windows, every hook's output was broken. `run-hook.cmd` was checked out with LF endings, so
  cmd.exe misread it, left echo on and printed the batch lines ahead of the hook's JSON. It is
  CRLF again, and its bash half ends each line with `#` so the CR does no harm on macOS/Linux.
- `ui-craft` and `ui-designer` gave web measurement advice that did not work against the bundled
  `chrome-devtools` server. The `lighthouse_audit` tool does not
  score performance, a trace of a canvas app reports no LCP, a cache-bypassing reload was still
  served from cache, and a tab stopped answering after a trace. The skill now has a "Measuring
  web startup" procedure: time to first Flutter frame, a fresh isolated context per cold run,
  throttling set before navigating, sizes from Resource Timing.
- The bundled `chrome-devtools` server now starts with `--isolated`. Sessions shared one Chrome
  profile directory before.
- `craftsman-export codex` checks every target before writing anything. Before, a file it hadn't
  written stopped it halfway, with some agents replaced and the manifest still describing the old
  set, and `--dry-run` didn't report the conflict.
- A re-export now removes skills and agents a previous export wrote that craftsman no longer ships.
  Before, they stayed installed in Codex.
- Exported skills that ship a script now name its real installed path. Codex doesn't fill in
  `<skill base directory>` the way Claude Code does, so the script couldn't be found.
- `--uninstall` and the re-export cleanup only remove paths inside the two export directories,
  whatever the manifest lists.
- Docs: stale agent/skill/command counts in the plugin README and `docs/index.md`.

## [0.12.0] - 2026-10-24

### Added
- `/craftsman:models` and `scripts/craftsman-models`: model profiles for the agents. Each agent's
  `model:` line now carries its tier (`# tier: deep|balanced|fast`), and a profile maps the three
  tiers to models. Presets: `claude` (the shipped opus / sonnet / haiku), `claude-fable` (deep tier
  on Fable — opt-in only, never the default, since it costs more than Opus), `inherit`, `openai`,
  `gemini`, and `custom` with per-tier overrides for anything else, including local dense models.
  The choice is saved to `~/.claude/craftsman/models.conf`, and the session-start hook re-applies
  it after a plugin update resets the agent files. `craftsman-models env` prints the
  `ANTHROPIC_BASE_URL` / `ANTHROPIC_DEFAULT_*_MODEL` settings that non-Claude presets need behind
  an Anthropic-compatible gateway.
- `scripts/craftsman-export codex`: installs the agents as OpenAI Codex CLI custom agents (model
  and reasoning effort from the tier, read-only sandbox unless the agent can edit) and copies the
  skills to `~/.agents/skills/`. Writes a manifest so `--uninstall` removes exactly what it wrote.

### Changed
- `commit-craft` no longer hardcodes `Claude Opus 4.8` in its trailer; it names the model the
  session is actually running as, and defers to a project or user rule to omit the trailer.
- CI checks every agent's model line for a tier comment and syntax-checks the new scripts.

## [0.11.0] - 2026-08-12

### Added
- **Bundled MCP servers** (`craftsman-plugin/.mcp.json`): `figma` (the hosted remote server) and
  `chrome-devtools` (Google's official `chrome-devtools-mcp`). Both serve the UI surface —
  `ui-designer` and `ui-craft` — and both are opt-in, going through Claude Code's per-server
  approval like any project `.mcp.json`. Declining both leaves every agent, skill and command
  working; nothing hard-depends on them.

  `chrome-devtools` in particular closes the gap `ui-designer` has always had to declare under
  "Not covered": a build check proves a UI compiles, not that it renders, and hover/focus states
  only exist in a live browser. See the plugin README's *MCP servers* section for the security
  notes on each (Figma OAuth scope; Chrome profile isolation).

### Changed
- `ui-craft` gained four sections covering interaction and layout failures that can pass
  visual review.
  - **Every control is keyboard-operable.** The skill previously said only "keyboard/focus order
    follows visual order" — which assumes the control is focusable at all. A tap handler on a
    plain container (`GestureDetector`, `onClick` on a `<div>`) is invisible to Tab traversal, so
    a shared button component built that way makes an entire app unusable without a pointer. It
    is a WCAG 2.1.1 failure that looks perfect in a screenshot. The section names the four
    properties to verify — reachable, operable, visibly focused, correctly excluded when disabled
    — and asks for a behavioral test, since none of this is visible in a diff.
  - **The four interaction states are one set.** hover / focus / pressed / disabled: define one,
    owe all four. Notes that focus is not hover, and that transparent button variants have no
    fill to darken and so need their own hover treatment.
  - **Measure the slot, not the window.** Breakpoint logic must read the container's width, not
    the viewport's. Mixing them — sizing cells from the local constraint while counting columns
    from the viewport — is what produces overflow and dead columns.
  - **Fixed extents and scaled text do not mix.** Any hardcoded height wrapping text overflows at
    the 1.5–2x text scale users actually set.

  Also under *State-driven UI*: distinguish offline from server failure (an auth rejection
  arrived over a working connection, so "check your connection" sends the user to debug the wrong
  thing), and give skeletons the same extents as the content they stand in for.
- `ui-designer` now calls out those same four checks explicitly in its **Craft** section rather
  than deferring wholesale to the skill, and its "Not covered" contract widened: contrast ratios,
  real text-scale behavior, and hover/focus appearance are all outside what a build check proves
  and must be reported as unverified.

## [0.10.0] - 2026-07-26

### Added
- `/craftsman:discover <vague idea>`: a requirements-discovery interview that turns an
  underspecified request into a numbered, testable spec. It exists because the shallow end of
  `ideation-first` was the only option — 3–5 questions and a three-line brief, with no way to invoke
  it deliberately, so a substantially open request ("build a notifications system") got the same
  treatment as a merely fuzzy one.

  The work is split across two surfaces because of a hard constraint: **a subagent cannot conduct an
  interview.** It receives one cold prompt and returns one result, which is why `orchestrator` already
  has to bounce underspecified features back to its caller. So the interview runs in the main thread
  as a command, and only the half a subagent is genuinely good at — reading the codebase — is
  delegated.
- `requirements-analyst` agent (read-only: Read/Glob/Grep, Opus): drafts the clarifying questions a
  request leaves unanswered, grounded in prior art and existing abstractions rather than a generic
  checklist. Every question carries a `file:line` or an explicit "gap" label, plus an assumption
  default so the interview never stalls on a declined question; questions the code already settles
  come back as *constraints* instead. Capped at 10–20 questions — past that, it is asking things the
  codebase already answers. It never asks the user anything itself and never writes files.

### Changed
- `ideation-first`: now runs at two depths. **Quick** is unchanged and still the default (3–5
  questions, one per turn, Scope brief). **Deep** grounds 10–20 questions in the analyst's dossier and
  asks them in **3–4 sequenced rounds of 2–4 questions** via `AskUserQuestion` — a deliberate
  divergence from the one-question-per-turn rule, which is right for five questions and punishing for
  fifteen. What the rule actually protects is that later questions adapt to earlier answers, and
  sequenced *rounds* preserve that; batching all fifteen at once does not.

  Deep mode ends by writing a numbered requirements spec (`R1`, `R2`, … each with an acceptance
  criterion, so `tester` and `reviewer` can trace coverage back to a requirement) at
  `docs/requirements/<slug>.md` — proposed, shown in full, and written only on confirmation, per the
  same ask-before-writing rule `/craftsman:init` follows. The **Scope brief** is still emitted inline
  at both depths and remains the machine handoff the planner and the orchestrator's ideation gate
  consume; the spec file is additive, and the brief gained a `Spec:` line pointing at it.

  New explicit rule: **expand the questions, bound the scope.** Deep mode raises error states, empty
  states, migration, and offline behavior — then still recommends the smallest build that satisfies
  the request, with everything surfaced but unagreed recorded under Out of scope. A deep interview
  that ends with a *bigger* scope than a quick one has failed; it should end with the same scope, held
  with more confidence and a longer out-of-scope list. Without this, deep mode would have quietly
  contradicted `smallest-change-first`.
- `orchestrator`: the ideation gate now accepts either an inline Scope brief or a path to a
  requirements spec, and instructs the planner to read the spec when one is named. Availability table
  gains `requirements-analyst`.
- `/craftsman:orchestrate`: the ideation-gate step routes substantially open requests to deep mode
  rather than a three-line brief.
- `userpromptsubmit-task-router`: the feature-shaped nudge names `/craftsman:discover` for
  substantially open requests. Still one nudge per prompt; no new `case` branch.

### Fixed
- `session-start` announced "Seven skills" and "Five commands" — both already wrong before this
  release (8 and 6), and both invisible to CI: the count validator skips any line containing
  "commands" when checking skills, and only matches the literal phrase "N slash commands" for
  commands. The whole reminder is a single line, so both slipped through every check. The skill list
  was also missing `ui-craft` and the command list was missing `/craftsman:orchestrate` — a session
  therefore started without being told two components existed.

## [0.9.0] - 2026-07-25

### Added
- `/craftsman:orchestrate <task>`: a slash command for the full pipeline. The orchestrator was the
  only major entry point without one, so it never appeared in the `/` menu — every other command
  (`init`, `quick`, `doctor`, `review`, `security`) did. It runs the orchestrator's discipline in
  the **main thread** rather than dispatching the agent as a subagent, for two reasons:
  orchestration *is* subagent dispatch and nesting that is unreliable, and the ideation gate needs
  interactive Q&A that a subagent cannot hold (as a subagent, `orchestrator` must bounce
  underspecified features back to its caller). `@craftsman:orchestrator` still works for running
  the pipeline in its own context.

### Fixed
- Agent invocation is documented as `@craftsman:<name>` throughout. Plugin agents are namespaced,
  so the bare `@<name>` form the docs taught — `@orchestrator` in both READMEs, `docs/use-cases.md`,
  and the `ideation-first` skill — matches nothing in the agent picker, making the orchestrator look
  like it wasn't installed. Note: `craftsman-demo.svg` still shows `@orchestrator` in its rendered
  terminal text; correcting it requires regenerating the asset.

## [0.8.0] - 2026-07-23

### Added
- Automatic skill-routing hooks so craftsman skills surface from task shape instead of a manual
  check. Four new event-driven hooks, all self-contained (they reference only `craftsman:*` skills
  and this plugin's own agents, never another plugin) and quiet by default (a nudge fires only on a
  real signal): `userpromptsubmit-task-router` (routes the prompt to the matching agent/skill by
  task shape — bug, feature, refactor, security, release, CI, testing, docs, version-control),
  `pretooluse-git-guard` (commit-craft hint on `git commit`/`push`/`tag` & `gh pr`),
  `pretooluse-edit-guard` (file-pattern skill hints for `KNOWN_ISSUES.md`/test/workflow files, and
  drops the session marker the close-out hook reads), and `stop-closeout` (nudges
  caveats-and-status once after real edits, then self-deletes its marker — loop-safe via both the
  marker and `stop_hook_active`).
- New hook events wired in `hooks.json`: `UserPromptSubmit` and `Stop` (previously only
  `SessionStart` + `PreToolUse`).

### Changed
- `orchestrator`: gate and repair hardening. Adds a **handoff contract** — every dispatched agent
  must close with `STATUS`/`FILES CHANGED`/`VERIFIED BY`/`EVIDENCE`/`CAVEATS`, and gates are checked
  against that block rather than the agent's prose, so a missing evidence line now fails the gate
  instead of passing on confidence. The repair loop **escalates** rather than retrying: attempt 2
  routes to a different agent (`debugger` for build/test failures, `planner` for review findings)
  before re-implementing. The parallelism rule now forbids two file-writing agents running
  concurrently (the old "different output artifacts" wording permitted it) and states that parallel
  dispatch means multiple `Agent` calls in one message. Also: one-sentence scope restatement and a
  new-dependency stop before pipeline selection, a bugfix requirement that the regression test fail
  before the fix and pass after, `Files changed` / `Verification run` lines on the report, and an
  explicit "never commit, push, branch, or open a PR unless asked" constraint.
- `session-start`: added a proactive lead-in to check `environment-quirks.md` before retrying a
  failed command, and to prefer graphify for navigation when `graphify-out/graph.json` exists.
- `run-hook.cmd`: reworded to drop the superpowers-plugin attribution — the dispatcher and the
  whole plugin depend on no other plugin being installed.
- README: new "Automatic skill routing (hooks)" section documenting the six hooks, plus the four
  routing ideas (skill chaining, parallel analysis, negative filtering, contextual caching) that
  are intentionally model/orchestrator behaviors rather than hooks.

## [0.7.0] - 2026-07-17

### Added
- `/craftsman:doctor --fix`: opt-in remediation for the three detected silent-failure conditions.
  Default (no-arg) behavior is unchanged — diagnostic only. With `--fix`, each repair is shown and
  confirmed (y/n) before it runs, then the check is re-run to verify: Git Bash via
  `winget install Git.Git` (lands on the standard path the hook dispatcher already probes, so no
  PATH edit), graphify graph via `graphify .`, and the Windows python3 Store-stub via
  `winget install Python.Python.3.12` (flagged as a partial fix — the Store app-execution alias may
  still need disabling). Falls back to manual install links where `winget` is unavailable.

## [0.6.0] - 2026-07-15

### Added
- `ui-craft` skill: framework-adaptive modern-UI discipline — design-token priority
  (`design-system/MASTER.md` from design-intelligence skills like ui-ux-pro-max → framework theme
  → existing conventions), accessibility (contrast, touch targets, semantics, focus order),
  responsive layout, state-driven UI with explicit loading/empty/error states, motion restraint.
- `ui-designer` agent: UI implementation specialist that detects the project's UI framework
  (Compose, Flutter, React/Next.js, SwiftUI, Vue, web), applies the `ui-craft` skill, and carries
  coder's minimal-diff contract. The orchestrator routes UI-flavored feature/bugfix/quick tasks
  (screens, components, styling, layout, theming) to it in the `coder` slot.

### Removed
- Android/Spring project-type tiering from the orchestrator: the Android feature/bugfix pipeline
  branches, the environment-dependent `android-feature`/`android-tester`/`compose-reviewer`
  table, and the never-created `spring-api`/`spring-reviewer`/`spring-tester` planned-agents
  table (also removed from ROADMAP.md). One stack-adaptive pipeline remains — agents defer to
  the build/verify command the project's own `CLAUDE.md` declares.

### Changed
- Security agent's Android and Spring Boot sections reframed as platform-conditional checks that
  run only when the project matches, reporting N/A otherwise.
- Tester's Bash-scope examples broadened beyond Gradle/Maven (npm, pytest, cargo, flutter),
  deferring to the project's declared test command.

## [0.5.1] - 2026-07-14

### Added
- Terminal-style demo image (`craftsman-demo.svg`) on the root README showing an orchestrator
  bugfix run end to end.
- `CONTRIBUTING.md`: local testing via `--plugin-dir`, validation requirements, component
  conventions, `run-hook.cmd` polyglot editing rules, and versioning/changelog process.
- `docs/use-cases.md`: four worked scenarios (minimal diffs, recurring-bug recall via graphify,
  ask-first scaffolding, honest completion).
- GitHub issue templates (bug report, feature request) and a Discussions contact link.

### Changed
- Restructured both READMEs to lead with the value proposition: a "Why craftsman" problem/solution
  table, a 30-second start, and status badges (CI, version, license). Reference content unchanged;
  the plugin README's Quick start section merged into the new 30-second start.

## [0.5.0] - 2026-07-14

### Added
- `commit-craft` skill: git/commit/branch/PR conventions — atomic commits, imperative subject +
  why-focused body + `Co-Authored-By` trailer, branch naming, history hygiene (squash fixups,
  `--force-with-lease`), and PR hygiene. Enforces "only commit/push/PR when asked; branch first
  off `main`."

### Changed
- `orchestrator`, `coder`, `debugger`, and `security` agents now run on `opus` (previously
  `sonnet`) for higher-capability reasoning; other agents unchanged.
- `graphify-recurring-bugs` skill and the README graphify section now frame graphify as *recall*
  of a past working fix: a `graphify path` match to a **resolved** `KNOWN_ISSUES.md` entry surfaces
  that entry's recorded fix to reuse, not only recurring-bug dedup. graphify links; `KNOWN_ISSUES.md`
  stores the fix.

### Fixed
- Reconciled stale skill counts across the plugin README, the root README, and the session-start
  hook (now consistently seven skills). The session-start hook had also been silently omitting the
  `ideation-first` skill; it now lists all seven.

## [0.4.0] - 2026-07-14

### Changed
- `debugger` is now a read-only diagnostician: it establishes root cause and hands off a fix
  location, reproduction recipe, and failing-test spec to `coder` instead of editing code itself.
- Every agent's `model` field uses an alias (`sonnet` / `haiku`) instead of a pinned dated model
  ID, so agents survive model version turnover without a coordinated edit.
- `coder`'s Bash scope explicitly permits `graphify update .` after a fix, so the post-fix graph
  refresh the `graphify-recurring-bugs` skill prescribes is actually runnable.

### Added
- GitHub Actions workflow (`.github/workflows/validate.yml`) that validates JSON manifests, checks
  that `plugin.json` and `marketplace.json` versions match, parses the YAML frontmatter of every
  agent/skill/command, and syntax-checks the hook scripts.

### Fixed
- The graphify PreToolUse hint now also covers the `Grep` tool, and no longer fires when reading
  documentation files (`.md`/`.rst`/`.txt`/`.mdx`) such as `CLAUDE.md`, `KNOWN_ISSUES.md`, or
  `README.md`, which agents are required to read directly.
- Orchestrator no longer asserts the Android agents (`android-feature`, `android-tester`,
  `compose-reviewer`) are always available; they are now marked environment-dependent with
  `coder`/`tester`/`reviewer` fallbacks.
- README graphify link now points to the `graphifyy` package instead of the Claude Code repo, and
  the logo uses an absolute URL so it renders outside the repo root.
- Bash graphify hook now checks command output is non-empty (`[ -n "$out" ]`) rather than merely
  set.

## [0.3.0]

### Added
- `ideation-first` skill: turns an underspecified feature or greenfield-refactor request into a
  Scope brief (Goal / In scope / Out of scope / Key decisions / Open questions) before planning.
- Expanded Obsidian documentation for the `~/.claude/craftsman-memory/` vault.

### Fixed
- Corrected a stale agent count in the root README (9 → 10).

## [0.2.0]

### Added
- craftsman logo on the README landing pages.
- `.gitattributes` normalizing hook scripts to LF line endings.

### Changed
- Synced the plugin version across `plugin.json` and `marketplace.json`.

## [0.1.0]

### Added
- Initial public release: the full agent set, the discipline skills,
  `/craftsman:init` and `/craftsman:quick` commands, and the cross-platform graphify hook system.
