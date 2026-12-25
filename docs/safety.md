---
title: Safety and permissions
---
# Safety and permissions

Craftsman is a developer workflow plugin, not a sandbox or security boundary. Its instructions and hooks guide agent behavior; they do not guarantee that generated code is correct or safe.

## Before installing

- Inspect the source and release history. Review [the manifest](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/.claude-plugin/plugin.json), [hooks](https://github.com/kartikjain-dev/craftsman/tree/main/craftsman-plugin/hooks) and [MCP configuration](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/.mcp.json).
- Try the plugin in a disposable checkout without secrets. Keep normal Claude Code permission prompts enabled.
- Review project setup proposed by /craftsman:init before approving writes. Do not approve unrelated changes.
- Optional graphify integration and MCP servers have their own permissions and data handling. Figma is remote; Chrome DevTools can operate a browser. Review each integration before enabling it. See the [plugin reference](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/README.md).
- Review diffs and execute relevant tests independently. A completion report is not a substitute for evidence.

## Destructive-command guard

The `pretooluse-destructive-guard` hook runs before every Bash tool call. When a command looks destructive it returns Claude Code's `permissionDecision: "ask"` with a one-line reason, so you confirm before it runs. It never denies a command, and it is a convenience check, not a security boundary.

It asks before:

- `rm -r` on `/`, a top-level directory, `~` or `$HOME` (or one level under it), `.`, `..`, a bare `*` or `.git`; and `rm -rf` on anything that is not an obvious build, cache or temp location (`node_modules`, `dist`, `build`, `target`, `.next`, `__pycache__`, `.venv`, `coverage`, paths under `/tmp` or `$TMPDIR`, and similar).
- `git reset --hard`, `git clean -f` (not with `-n`), `git push --force` / `-f` / `--force-with-lease` / `+refspec` / `--delete`, `git branch -D`, `git checkout -- .` / `git checkout -f`, `git restore .` (not `--staged` alone), `git stash drop` / `clear`.
- SQL `DROP TABLE|DATABASE|SCHEMA`, `TRUNCATE` and `DELETE FROM x` without `WHERE`, when the command also runs a SQL client (`psql`, `mysql`, `sqlite3`, `sqlcmd`, `duckdb`, `supabase`, `wrangler` and others).
- `dd of=/dev/…`, `mkfs`, `chmod -R 777`, `kubectl delete`, `terraform destroy` / `apply -destroy`.

Commands chained with `&&`, `||`, `;`, `|` or newlines are checked segment by segment, after skipping `sudo`, `env`, `VAR=value`, `xargs`, `timeout`, `nice` and shell keywords. Payloads of `bash -c`, `sh -c` and `eval` are scanned too. Text in quotes passed to another command (`echo "rm -rf /"`, `grep "DROP TABLE"`, a commit message) does not trigger it.

To turn it off, set `CRAFTSMAN_DESTRUCTIVE_GUARD=off` in the environment Claude Code starts with (for example under `env` in `.claude/settings.json`).

Known limits (matching is pattern-based, so expect both kinds of miss):

- False negatives: commands built at runtime (variables holding the verb, `$(…)` inside double quotes, aliases, scripts and Makefile targets that run these commands), `find -delete` / `find -exec rm`, `ssh host '…'`, `git checkout -- <file>` and `git restore <file>` on single files, `git filter-branch`, `git reflog expire`, SQL sent through ORMs, migration tools or files (`psql -f drop.sql`), and cloud CLIs other than kubectl/terraform (`aws s3 rm --recursive`, `gcloud … delete`).
- False positives: `rm -rf "$tmpdir"` and other unresolved variables, `rm -rf` on any directory not in the build/cache list, `kubectl delete` on throwaway resources, and a SQL keyword appearing anywhere in a command that also runs a SQL client (for example `psql -c "SELECT 1" && echo truncate`).
- Without a working `python3`/`python`, the command is pulled from the JSON with `grep`; escaped quotes are handled, but unusual escapes (`\u…`) are not decoded.
- A quote containing `;`, `&` or `|` that is not closed on the same logical command can shift segment boundaries; the hook then errs towards asking.

## Output trimming (off by default)

The `posttooluse-trim-output` hook does nothing unless `CRAFTSMAN_TRIM_OUTPUT=on` is set in the environment Claude Code starts with. It needs Claude Code 2.1.121 or later, the first version in which a hook can replace a Bash command's output. When it is on, and a successful Bash command wrote more than 10,000 characters to stdout or to stderr and less than 29,000 in all, Claude sees up to 4,000 characters from each end of that stream and the path of a copy. Output Claude Code has saved to a file itself is left alone, as is anything of 29,000 characters or more, and failed commands.

A pipeline or `|| true` can report success for a command that failed. So a result is also left as it is when the part to be cut holds a word such as error, failed, warning, denied, not found, crash, leak, secret, vulnerabilities or timeout, or an exit code other than 0 in a common form such as `exit code 1`, `rc=2` or `returned 1`. A web status doesn't count as one: a number from 200 to 209 after `code` or `status code` and a `:` or `=` (`code: 201`, `status_code=204`), or `returned 200 OK`. So a program's own `code=203` can be cut, while `exit code: 203` and `returncode=203` are kept. A count such as `returned 15 rows` doesn't count either. Leaving a result whole also happens for a harmless file name such as `src/secrets.py`, because a scanner's finding can look the same. The check is a list of words, not a proof: other signs of failure, and ids, can still be in the part that was cut, and the copy has all of it.

- Copies go to a `craftsman-trim-<user id>` folder in the temporary directory, which only your user can open (on Windows the folder is `craftsman-trim-0` in your temporary folder, and relies on that folder being yours). They can hold anything a command printed, secrets included. Each trim removes the copies that are more than 7 days old; delete the folder to remove them sooner, or after you switch the setting off.
- Nothing is trimmed when the temporary directory is inside a Git repository, whichever one, or inside the current folder, so a copy can't be committed by accident. If your home folder is itself a Git repository, for dotfiles for example, and the temporary directory is in it, as it is by default on Windows, nothing is ever trimmed.
- A command can print a line that looks like the hook's own note. The hook therefore also gives Claude the path outside the command's output, and says that any other path is not from Craftsman. When nothing was trimmed there is no such message, so a note that comes without one is not from Craftsman either.
- `trimmed.log` in the same folder records when each trim happened and how many characters it left out, with no output and no command.
- Claude may miss something in the middle of a long diff or log until it reads the copy, and reading a file outside the project can ask for your permission. Leave the setting off for review work and for runs nobody watches.
- If anything goes wrong, the result is left as it was.

## Remove

Use Claude Code's plugin manager to disable or uninstall Craftsman, then restart or reload plugins as appropriate. Review any project configuration created with your approval separately; do not delete existing project files blindly.

## Report security issues

Avoid posting credentials, private code, personal data or exploit details in public issues. Check the repository's [Security tab](https://github.com/kartikjain-dev/craftsman/security) for available private reporting options. If no private channel is enabled, request a private contact without disclosing details.
