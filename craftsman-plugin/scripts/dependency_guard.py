#!/usr/bin/env python3
"""Dependency guard for the craftsman hooks (integration-first skill). Stdlib only.

    dependency_guard.py            hook JSON on stdin (PreToolUse: Bash, PowerShell, Edit,
                                   Write, MultiEdit); prints hook JSON on stdout, or nothing
    dependency_guard.py validate-l1|validate-report|validate-decision FILE|-
    dependency_guard.py preflight [DIR] [--base REF]
    dependency_guard.py sandbox-status [DIR]

It parses the hook JSON and the shell syntax of a Bash command (quotes, escapes,
; && || | chains, $(...), backticks, <(...), bash -c, eval, cmd /c,
powershell -Command, Windows paths) before classifying anything.

1. Notifications, judged by the policy mode (D5: warn by default). A package
   install, a dependency an edit adds, a version or source change of an
   approved or rejected package, or a manifest written through Bash, when no fully bound
   approval covers it:

    off   nothing
    warn  a note in the context; the call runs (default)
    ask   Claude Code asks the user to confirm the call
    deny  the call is refused

   The base is resolved once to a commit (user-level `base_ref:`, else
   origin/HEAD, origin/main, origin/master); the policy floor and the approvals
   both come from it. $CRAFTSMAN_APPROVAL_REF counts only if it names that same
   commit. A record covers a package only when it binds ecosystem, paths, an
   exact version inside `versions`, an integrity digest for that version (equal
   to package-lock.json's when present), `preflight: passed`, scope and a person
   in approved_by. A mutable spec is never covered. A manifest written through
   Bash is denied in ask/deny (the result can't be checked).

2. Mandatory boundaries, whatever the mode (warn and off included):
    deny  implicit package runners (every selected package; only a binary in
          node_modules/.bin is local); named or unnamed installs that would run
          lifecycle/build scripts (only a real flag turns them off; a fully bound
          implementation/adoption record may grant lifecycle_scripts: approved,
          and a trusted policy project_install_scripts: approved); remote or
          decoded code fed to an interpreter; a fetch in Bash from a package
          registry or package-facts API (use WebFetch); writing an approved
          state into a decision record (self-approval); a policy downgrade
          (deleting the file or the mode key included) or unknown mode; a Bash
          command that touches the policy and isn't read-only; rewriting
          remote-tracking refs; unreadable hook input; a crash or a timeout of
          this script (deny for a mandatory-class call, ask otherwise)
    ask   any other policy-file change; an unreadable or malformed policy file;
          a Bash change under docs/decisions/; changing origin; an env base ref
          that isn't the base commit; a lookalike in the same ecosystem; a
          private_packages name without a named registry, or any non-default
          registry; a direct URL install; a new package.json lifecycle script;
          an outbound upload

Limits (defense in depth, not a sandbox): no run-time variable expansion,
aliases, functions, script files, other encodings, `npm pkg set`, vendored
copies, unrecognised installers or hand-rolled subsystems; `.git` edited
directly; and it cannot see whether the session is sandboxed. See
skills/integration-first/security.md section 7 for the host control that
covers each, and 7(d) for where a review of this file stops.
"""

import copy
import functools
import itertools
import json
import os
import posixpath
import re
import shlex
import sys
import threading
import time

APPROVED_STATES = {"APPROVED_SPIKE", "APPROVED_IMPLEMENTATION", "APPROVED_ADOPTION"}
REVOKING_STATES = {"REJECTED", "EXPIRED", "DEFERRED"}  # drafts (AWAITING_…) revoke nothing
MODES = {"off", "warn", "ask", "deny"}
RANK = {"off": 0, "warn": 1, "ask": 2, "deny": 3}
BASE_REFS = ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master")

# Package runners: (prefix, ecosystem). Every package a runner selects counts:
# the first positional token, and each value of -p/--package/--from/--spec/--with.
RUNNERS = [
    (["npx"], "npm"), (["bunx"], "npm"), (["pnpx"], "npm"), (["pnpm", "dlx"], "npm"),
    (["yarn", "dlx"], "npm"), (["npm", "exec"], "npm"), (["npm", "x"], "npm"), (["uvx"], "pypi"),
    (["pipx", "run"], "pypi"), (["uv", "tool", "run"], "pypi"), (["uv", "tool", "install"], "pypi"),
    (["uv", "run"], "pypi"),  # only its --with packages are fetched
    (["bun", "x"], "npm"),
    (["go", "run"], "go"),  # only module@version is fetched
    # `create foo` / `init foo` fetch and run the package create-foo.
    (["npm", "init"], "npm"), (["yarn", "create"], "npm"), (["pnpm", "create"], "npm"), (["bun", "create"], "npm"),
]
RUNNER_PKG_FLAGS = {"npm": {"-p", "--package"},
                    "pypi": {"--from", "--spec", "--with", "--with-editable", "-w", "--with-requirements"}, "go": set()}
RUNNER_VALUE_FLAGS = {"--python", "--index-url", "--registry", "--cache", "--userconfig", "--prefix", "-C",
                      "--dir", "--project", "--directory", "--extra", "--group", "--env-file", "-w", "--workspace",
                      "--scope", "--only-group", "--no-group", "--no-extra", "--package"}
GO_RUN_VALUE_FLAGS = {"-" + f for f in ("C", "tags", "ldflags", "gcflags", "asmflags", "gccgoflags", "mod", "modfile", "overlay",
                                        "p", "pkgdir", "toolexec", "exec", "buildmode", "compiler", "covermode",
                                        "coverpkg", "o", "pgo", "installsuffix")}
MUTABLE_TAGS = {"latest", "next", "canary", "beta", "alpha", "nightly", "dev", "*", "x", ""}
HEX40 = re.compile(r"^[0-9a-f]{40}$")
OBJECT_ID = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")  # 64 in a repository that uses git's SHA-256 format

# --------------------------------------------------------------------------
# Bash: shell syntax first, then installs, runners and writes
# --------------------------------------------------------------------------

# (command prefix as tokens, ecosystem). Matched after leading env assignments,
# `sudo`, `env`, `command` and shell keywords; the remaining non-flag tokens
# are packages.
INSTALLERS = [
    (["npm", "install"], "npm"), (["npm", "i"], "npm"), (["npm", "add"], "npm"), (["npm", "ci"], "npm"),
    (["npm", "rebuild"], "npm"), (["npm", "install-test"], "npm"), (["npm", "it"], "npm"),
    (["pnpm", "add"], "npm"), (["pnpm", "install"], "npm"), (["pnpm", "i"], "npm"), (["pnpm", "rebuild"], "npm"), (["pnpm", "it"], "npm"),
    (["yarn", "add"], "npm"), (["yarn", "install"], "npm"), (["bun", "add"], "npm"), (["bun", "install"], "npm"),
    (["bun", "i"], "npm"), (["npm", "update"], "npm"), (["pnpm", "update"], "npm"), (["yarn", "upgrade"], "npm"),
    (["bun", "update"], "npm"), (["bun", "pm", "trust"], "npm"),
    (["pip", "install"], "pypi"), (["pip", "wheel"], "pypi"), (["pip", "download"], "pypi"),
    (["uv", "add"], "pypi"), (["uv", "pip", "install"], "pypi"), (["uv", "pip", "sync"], "pypi"),
    (["uv", "sync"], "pypi"), (["poetry", "add"], "pypi"), (["poetry", "install"], "pypi"),
    (["pipenv", "install"], "pypi"), (["pipenv", "sync"], "pypi"), (["pdm", "install"], "pypi"),
    (["pdm", "sync"], "pypi"), (["pdm", "add"], "pypi"), (["pipx", "install"], "pypi"),
    (["pipx", "inject"], "pypi"), (["pipx", "upgrade"], "pypi"), (["poetry", "update"], "pypi"), (["poetry", "sync"], "pypi"),
    (["flutter", "pub", "add"], "pub"), (["dart", "pub", "add"], "pub"),
    (["flutter", "pub", "global-activate"], "pub"), (["dart", "pub", "global-activate"], "pub"),
    (["cargo", "add"], "cargo"), (["cargo", "install"], "cargo"),
    (["go", "get"], "go"), (["go", "install"], "go"),
    (["gem", "install"], "gem"), (["bundle", "add"], "gem"), (["bundle", "install"], "gem"),
    (["bundle", "update"], "gem"),
    (["brew", "install"], "brew"),
    (["composer", "require"], "composer"), (["composer", "install"], "composer"), (["composer", "update"], "composer"),
    (["dotnet", "add", "package"], "nuget"),
    (["claude", "mcp", "add"], "mcp"),
]

# Flags whose next token is a value, not a package. Per ecosystem: `-s` is
# --silent for npm but --scope for `claude mcp add`.
VALUE_FLAGS_COMMON = {
    "--registry", "--prefix", "--target", "--version", "--scope", "--source", "--group",
    "--filter", "--features", "--git", "--path", "--branch", "--tag", "--rev",
    "--workspace", "--transport", "--env", "--header", "--index-url", "--extra-index-url",
    "--requirement", "--constraint", "--editable", "--only-binary", "--no-binary", "--python",
    "--mode", "--extra", "--only", "--with", "--without",
}
VALUE_FLAGS = {
    "npm": {"-w", "-C", "--omit", "--include", "--loglevel", "--cache", "--userconfig", "--globalconfig", "--before",
            "--install-strategy", "--os", "--cpu", "--libc"},   # npm itself: -w <workspace>
    "npm-other": {"-F", "-C"},  # pnpm/yarn/bun: -w/-W means the workspace root, no value
    "pypi": {"-r", "-c", "-e", "-i", "-t", "-G", "-p"},
    "cargo": {"-F"},
    "mcp": {"-s", "-e", "-H", "-t"},
    "gem": {"-v"},
}
# The Node tools' own long options that take a value. Any other leaves the next word a package.
NODE_VALUE_FLAGS = {
    "npm": {"--registry", "--scope", "--tag", "--workspace", "-w", "--only"},
    "npx": {"--registry", "--scope", "--workspace", "-w"},
    "pnpm": {"--registry", "--filter"},
    "yarn": {"--registry", "--mode"},
    "bun": {"--registry", "--filter"},
}
# Other spellings of a subcommand, mapped to the one the tables above use.
SUB_ALIASES = {
    "npm": dict({a: "install" for a in ("in", "ins", "inst", "insta", "instal", "isnt", "isnta", "isntal", "isntall")},
                **{a: "ci" for a in ("clean-install", "ic", "install-clean", "isntall-clean")},
                **{a: "it" for a in ("cit", "install-ci-test", "clean-install-test", "sit")},
                **{a: "update" for a in ("up", "upgrade", "udpate")}, rb="rebuild", create="init", innit="init"),
    "pnpm": {"up": "update", "upgrade": "update", "rb": "rebuild", "install-test": "it"},
    "yarn": {"up": "upgrade"},
    "bun": {"a": "add"},
    # These two also take any start of a subcommand's name.
    "bundle": dict({w[:n]: w for w in ("install", "update") for n in range(3, len(w))}, i="install", u="update", up="update"),
    "composer": dict({w[:n]: w for w in ("install", "update", "require") for n in range(3, len(w))},
                     i="install", u="update", up="update", upgrade="update", r="require"),
}
# Subcommands that are no install; listed so a global flag before one isn't
# mistaken for a flag that takes it as a value (`npm --silent run install`).
OTHER_SUBS = {"run", "run-script", "test", "t", "start", "stop", "exec", "view", "info", "show", "list", "ls", "audit",
              "outdated", "publish", "pack", "version", "config", "why", "build", "check", "lock", "freeze", "cache",
              "uninstall", "remove", "rm", "search", "workspace", "workspaces", "tree", "login", "whoami", "doctor"}
# Global flags that always take the next word, even one that looks like a subcommand.
LEAD_VALUE_FLAGS = {"--prefix", "--cwd", "-C", "--dir", "--filter", "-F", "--registry", "--userconfig", "--loglevel",
                    "--cache", "--directory", "--project", "--workspace", "--log", "--proxy", "--index-url", "--timeout"}
PREFIX_WORDS = {"sudo", "env", "command", "then", "do", "else", "elif", "!", "{", "(", "time", "exec",
                "if", "while", "until", "nohup", "nice", "builtin", "xargs", "doas", "stdbuf", "timeout", "gtimeout",
                "setsid", "caffeinate", "ionice", "unbuffer", "chronic", "start", "start-process", "saps", "winpty",
                "cross-env", "arch"}
PREFIX_VALUE_FLAGS = {"sudo": {"-u", "-g", "-C", "-h", "-p", "-U", "-D", "-R", "-T", "--user", "--group", "--chdir",
                               "--host", "--prompt", "--chroot", "--other-user", "--close-from",
                               "-r", "-t", "--role", "--type"}, "arch": {"-d", "-e", "-arch"}, "doas": {"-u", "-C"},
                      "xargs": {"-I", "-n", "-P", "-L", "-d", "-s", "-E", "-a", "--max-args", "--max-procs",
                                                            "--delimiter", "--arg-file", "-J", "-R", "-S"},
                      "exec": {"-a"},
                      "nice": {"-n", "--adjustment"}, "time": {"-f", "-o"},
                      "env": {"-u", "-C", "--unset", "--chdir", "-a", "--argv0", "-P"}, "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"}, "ionice": {"-c", "-n", "-p"},
                      "timeout": {"-s", "--signal", "-k", "--kill-after"},
                      "gtimeout": {"-s", "--signal", "-k", "--kill-after"}, "caffeinate": {"-t", "-w"},
                      "start-process": {"-workingdirectory", "-verb", "-windowstyle", "-credential"}}
# Prefix flags that change the directory; group 1 is an attached value.
CHDIR_FLAGS = {"env": r"^(?:-C|--chdir=?)(.*)$", "sudo": r"^(?:-D|--chdir=?|-[A-Za-z]*i$|--login$)(.*)$",
               "start-process": r"^-workingdirectory()$"}
ASSIGNMENT = re.compile(r"^(?:\$env:)?[A-Za-z_][A-Za-z0-9_]*=", re.I)
IGNORE_SCRIPTS_ENV = re.compile(r"^npm_config_ignore_scripts=", re.I)
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "csh", "tcsh", "fish", "ash", "busybox"}
INTERPRETERS = SHELLS | {"python", "python3", "py", "node", "deno", "bun", "perl", "ruby", "php", "pwsh",
                         "powershell", "iex", "invoke-expression", "source", ".", "eval", "osascript", "lua"}
FETCHERS = {"curl", "wget", "fetch", "http", "https", "aria2c", "iwr", "irm", "invoke-webrequest",
            "invoke-restmethod", "nc", "ncat", "socat"}
DECODERS = {"base64", "base32", "openssl", "xxd", "uudecode", "gunzip", "zcat", "rev", "tr"}
READ_ONLY_CMDS = {"cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "ag", "wc", "ls",
                  "stat", "file", "diff", "cmp", "sha256sum", "sha1sum", "shasum", "md5sum", "md5",
                  "test", "[", "[[", "realpath", "readlink", "dirname", "basename", "bat", "view", "nl",
                  "jq", "yq", "echo", "printf", "get-content", "gc", "type", "select-string", "sls", "test-path",
                  "get-item", "gi", "get-childitem", "gci", "dir", "get-filehash", "write-output", "write-host", "pgrep"}
# The only environment a quiet reader or filter may be given: locale and display settings. Anything else
# (LESSOPEN, PAGER, BAT_OPTS, LD_PRELOAD, RIPGREP_CONFIG_PATH ...) can name a program for it to start.
# zsh evaluates COLUMNS and LINES as arithmetic, which can assign: numbers only.
SAFE_ENV = re.compile(r"^(LC_\w+|LANG|LANGUAGE|TZ|TERM|NO_COLOR|GREP_COLOR\w*)=|^(COLUMNS|LINES)=\d*$|^(GIT_)?PAGER=(cat)?$")
# Options a reader that could start a program may still take, all spelled out (getopt abbreviations,
# such as ag --pag, are not on these lists).
QUIET_READER_OPTS = {
    "less": re.compile(r"^-[RSNFXrnimeEJKsw]+$"),
    "more": re.compile(r"^-[dlfpcsu]+$"),
    "view": re.compile(r"(?!)"),
}
# One sed address: a line number, $ or /regex/.
_SED_ADDR = r"(?:\d+|\$|/(?:\\.|[^/\\\n])*/)"
# Matched on a stripped part, with no two whitespace runs side by side: no backtracking blow-up on spaces.
SED_SAFE = re.compile(r"^(?:" + _SED_ADDR + r"(?:\s*,\s*" + _SED_ADDR + r")?)?\s*(?:!\s*)?(?:[pdqn=]?|"
                      r"s(?P<d>[^\\\n\w\s])(?:\\.|(?!(?P=d))[^\\])*(?P=d)(?:\\.|(?!(?P=d))[^\\])*(?P=d)[gpiI0-9]*)$", re.S)
SED_OPTS = re.compile(r"^(-[nErszu]+|--(quiet|silent|regexp-extended|separate|null-data|unbuffered))$")
# What makes an awk program start a program or write a file: system(), getline, close/fflush, a pipe
# (| or |&, not ||), a print redirect, or a gawk @ directive or indirect call.
AWK_RUNS = re.compile(r"\bsystem\b|\bgetline\b|\bclose\b|\bfflush\b|@|(?<!\|)\|(?!\|)")
AWK_PRINT = re.compile(r"\bprintf?\b")


def awk_writes(prog):
    """A > anywhere after the first print/printf: a print redirect (or a comparison, a safe false deny).
    Checked from the first print only, in linear time: any later print's > comes after it too."""
    m = AWK_PRINT.search(prog)
    return bool(m) and ">" in prog[m.end():]


def runs_program(toks, assigns=()):
    """True unless a reader or filter, as written, can only read and print: rg --pre, ag --pager,
    bat --pager, less/more/view options beyond a short list, awk beyond -F/-v and one program with
    no system()/getline/pipe/redirect, sed beyond print/delete/substitute with listed options, and
    sort --compress-program all count as starting a program (or writing)."""
    cmd, args = toks[0].lower(), toks[1:]
    if cmd == "rg":
        return any(re.match(r"^--(pre|hostname-bin|pre-glob)(=|$)", a) for a in args)
    if cmd == "ag":
        return any(re.match(r"^--pag", a) for a in args)
    if cmd == "bat":
        return any(re.match(r"^--(pag|page|pager)(=|$)|^--config-f", a) for a in args)  # not --paging
    if cmd == "git":
        # Before the subcommand: -c / --config-env set a pager, fsmonitor or alias; -p/--paginate
        # start the pager; --exec-path moves the subcommands. Anywhere: grep -O opens files in a
        # program, --ext-diff runs the configured diff program.
        # A -c that only turns the pager off or sets colours or quoting runs nothing.
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i].startswith("-c"):
                value = args[i][2:] or (args[i + 1] if i + 1 < len(args) else "")
                if not re.match(r"^(core\.pager=(cat)?|color\.[a-z.]+=[a-z]*|core\.quotepath=[a-z]*)$", value):
                    return True
                i += 1 if args[i][2:] else 2
                continue
            if re.match(r"^(--config-env|-p$|--paginate$|--exec-path)", args[i]):
                return True
            i += 2 if args[i] in ("-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix",
                                  "--attr-source") else 1
        # git grep -O / --open-files-in-pager (git_runs_program); --ext-diff and --output anywhere, in any
        # unique abbreviation.
        return git_runs_program(git_subcommand(toks)[0], toks) or \
            any(re.match(r"^(--ext(-|=|$)|--ou(t(p(ut?)?)?)?(=|$))", a) for a in args)
    if cmd in QUIET_READER_OPTS:
        return any((a.startswith("-") or a.startswith("+")) and a != "-" and not QUIET_READER_OPTS[cmd].match(a)
                   for a in args)
    if cmd in ("sort", "gsort"):
        return any(re.match(r"^--co", a) for a in args)
    if cmd in ("awk", "gawk", "mawk", "nawk"):
        i, progs = 0, []
        while i < len(args):
            a = args[i]
            if a in ("-F", "-v"):
                i += 2
                continue
            if re.match(r"^-[Fv].", a):
                i += 1
                continue
            if a.startswith("-") and a != "-":
                return True  # -f, -e, --source, --include, -W exec ...: a program from elsewhere
            progs.append(a)
            break
        # Judged as written: stripping strings can be fooled (a " inside a /regex/), so a > or |
        # inside a string is a false deny, never a hidden redirect.
        return not progs or any(AWK_RUNS.search(p) or awk_writes(p) for p in progs)
    if cmd in ("sed", "gsed"):
        scripts, i, given = [], 0, False
        while i < len(args):
            a = args[i]
            if a in ("-e", "--expression"):
                scripts.append(args[i + 1] if i + 1 < len(args) else "")
                given, i = True, i + 2
                continue
            if a.startswith("--expression="):
                scripts.append(a.partition("=")[2]); given = True
            elif a.startswith("-") and a != "-":
                if not SED_OPTS.match(a):
                    return True  # -i, -f, -l N, --in..., --debug ...
            elif not given:
                scripts.append(a); given = True
            i += 1
        return not scripts or not all(SED_SAFE.match(part.strip()) for sc in scripts for part in re.split(r"[;\n]", sc))
    return False


def quiet(toks, assigns=()):
    """A reader or filter that only reads and prints: no environment beyond locale and display
    settings, nothing fed through xargs or moved by a prefix, and nothing that starts a program."""
    return all(SAFE_ENV.match(a) for a in assigns) and not runs_program(toks, assigns)



# Harmless after a read-only command in a pipeline; their own file writes
# (tee, sed -i, sort -o) are judged separately.
FILTERS = {"sort", "uniq", "cut", "tr", "awk", "sed", "column", "tee", "fold", "paste", "measure-object", "select-object",
           "sort-object", "out-string", "convertfrom-json", ".length", ".count", ".trim", ".split", ".tostring"}
# Commands that only store or show what a heredoc feeds them.
HEREDOC_SINKS = READ_ONLY_CMDS | {"tee", "git", "gh", "sort", "sed", "patch", "read"}
# Next to a heredoc that writes a file, these never run that file.
NEVER_RUN = HEREDOC_SINKS | FILTERS | {"mkdir", "touch", "chmod", "chown", "cd", "pushd", "popd", "rm", "rmdir", "true", "false",
                                       ":", "sleep", "set", "export", "local", "unset", "exit", "wait", "pwd", "date",
                                       "for", "done", "fi", "esac", "}"}
# Files a shell (or make, or git) reads as commands; a name with no extension counts too.
SCRIPT_EXT = {"", ".sh", ".bash", ".zsh", ".ksh", ".dash", ".fish", ".command", ".mk", ".bats", ".ps1", ".cmd", ".bat", ".envrc"}
GIT_HOOKS = """applypatch-msg pre-applypatch post-applypatch pre-commit pre-merge-commit prepare-commit-msg commit-msg post-commit
    pre-rebase post-checkout post-merge pre-push pre-receive post-receive post-update push-to-checkout reference-transaction
    pre-auto-gc post-rewrite sendemail-validate fsmonitor-watchman post-index-change update proc-receive
    p4-changelist p4-prepare-changelist p4-post-changelist p4-pre-submit""".split()
HOOKS_DIR = re.compile(r"(^|[\\/=])([\w.-]*hooks|\.husky(?:[\\/]+_)?)[. ]*(?:[\\/]+\.?)*$", re.I)  # macOS and Windows ignore case and trailing dots
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php", ".lua"}  # run by an interpreter of their own
CODE_RUNNERS = {"python", "python3", "py", "node", "ruby", "perl", "php"}
DATA_EXT = {".json", ".jsonl", ".ndjson", ".tsv"}  # what a script of one's own is given to read
# Files that are read, not run, unless a command below or a shell gets them.
DOC_EXT = {".md", ".markdown", ".mdx", ".txt", ".rst", ".adoc", ".html", ".css", ".csv", ".log", ".svg"}
RUNS_ANY_FILE = {"make", "gmake", "just", "at", "batch", "parallel", "crontab", "ssh", "act"}
RUNS_ANY_TEXT = {"at", "batch", "parallel", "ssh"}
TAKES_CODE = {"npm", "npx", "pnpm", "su", "runuser", "script", "flock"}  # -c 'shell code'
ASSISTANTS = {"claude", "codex", "gemini"}  # Bash after --allowedTools is a tool's name
CONTAINERS = {"docker", "podman", "nerdctl", "kubectl"}
COPIES = {"cp", "mv", "install", "ln", "rsync"}
FIND_EXEC = ("-exec", "-execdir", "-ok", "-okdir", "-x", "-X", "--exec", "--exec-batch")
MAX_DEPTH = 8
MAX_DIRS = 64
FILLED = "\ue001"  # stands for text that find, xargs or the shell fills in
OUTSIDE = "\ue002"  # stands for a variable that this call doesn't set
STRICT = "\ue003"  # a folder this call sets in a way the guard can't follow: never read as the start
GLOB = re.compile(r"(?:%s|\{[^{}]*(?:,|\.\.)[^{}]*\}|\$\(.*\)|\$\(.*|`.*`|`.*|\$\{[^}]*\}|\$\w+|\$.|[*?]|\[[^\]]*\])+" % FILLED, re.S)
VARIABLE = re.compile(r"\$(?:\{=?(\w+)(?::?-([\w./ -]*))?\}|(\w+))")
SETS = re.compile(r"^\W*(?:\w+\s+(?:-\w+\s+)*)?(\w+)\+?=(.*)|^\W*printf\s+-v\s+(\w+)(.*)", re.S)
SHOWS = {"cat", "wc", "head", "tail", "grep", "ls", "echo", "diff", "cmp", "file", "stat", "jq", "test", "["}
READ_ONLY_GIT = {"diff", "log", "show", "status", "blame", "ls-files", "ls-tree", "grep", "cat-file",
                 "rev-parse", "whatchanged", "shortlog"}


def git_runs_program(sub, toks):
    """`git grep` that hands the matches to a program: `-O<cmd>` (also bundled, `-iO<cmd>`),
    `--open-files-in-pager` in any prefix git accepts (`--op=`), or a pager forced with
    `git -p` / `--paginate`. Values of -e/-f and pathspecs after `--` are not options."""
    if sub != "grep":
        return False
    rest = git_subcommand(toks)[1]
    skip = False
    for t in rest:
        if skip:
            skip = False
            continue
        if t == "--":
            break
        if t in ("-e", "-f"):
            skip = True
            continue
        if re.match(r"^-[A-Za-z]*O", t):
            return True
        opt = t[2:].split("=", 1)[0] if t.startswith("--") else ""
        if len(opt) >= 2 and "open-files-in-pager".startswith(opt):
            return True
    return False


def _balanced(cmd, i):
    """(body, index after the matching ')') for a '(' that opened just before i."""
    depth, q, start, n = 1, None, i, len(cmd)
    while i < n:
        c = cmd[i]
        if q == "'":
            q = None if c == "'" else q
        elif c == "\\":
            i += 1
        elif q == '"':
            q = None if c == '"' else q
        elif c in "'\"":
            q = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return cmd[start:i], i + 1
        i += 1
    return cmd[start:], n


OP = "\ue000"  # marks a real redirect operator, so a quoted ">" is never mistaken for one
REDIRECT = re.compile(r"(?:\d+|&|\*)?(?:>>|>\||>&|<<<|<<-?|<>|<&|>|<)")
EXPANSION = re.compile(r"\$\{[^{}'\"\n]*<<[^{}'\"\n]*\}|\$\[[^\]'\"\n]*\]")  # a `<<` in here opens no heredoc


def _heredoc_word(cmd, i):
    """(delimiter, was any of it quoted?, index after it) for the shell word at
    i, with quotes and escapes removed. The delimiter is None when shells read
    the word differently ($'...', substitutions, a newline in it)."""
    out, quoted, odd, n = [], False, False, len(cmd)
    while i < n and cmd[i] not in " \t\n;&|<>()":
        c = cmd[i]
        if c == "\\":
            if cmd[i + 1:i + 2] != "\n":
                quoted = True
                out.append(cmd[i + 1:i + 2])
            i += 2
        elif c in "'\"":
            m = re.compile(r"'([^']*)'" if c == "'" else r'"((?:[^"\\]|\\.)*)"', re.S).match(cmd, i)
            if not m:
                return None, True, n
            text = m.group(1)
            if c == '"':
                odd = odd or "`" in text or "$(" in text
                text = re.sub(r'\\([$`"\\\n])', lambda e: e.group(1).strip("\n"), text)
            quoted, i = True, m.end()
            out.append(text)
        else:
            odd = odd or c == "`" or re.match(r"\$['\"({\[]", cmd[i:i + 2]) is not None
            out.append(c)
            i += 1
    word = "".join(out)
    return None if odd or "\n" in word else word, quoted, i


CR = "\u240d"  # a carriage return in the second reading of a Bash command: part of a word, as Bash takes it


def _heredoc_end(cmd, i, dash, word, quoted, nested):
    """(start, end, certain?) of the line that closes a heredoc whose body starts
    at i, or None when none does. Not certain: a shell may or may not stop at
    that line (a CR, a line continuation), and something follows it."""
    join = "" if quoted else r"(?:\\\n)*"
    name = word.rstrip("\r")
    close = re.compile("^%s%s%s%s" % ("\t*" if dash else "", join.join([""] + [re.escape(c) for c in name]), join,
                                      r"(?:\r?$|(?=\)))" if nested and name else r"\r?$"), re.M)
    m = close.search(cmd, i)
    if not m:
        return None
    before = cmd[i:max(i, m.start() - 1)]
    joined = not quoted and (len(before) - len(before.rstrip("\\"))) % 2
    certain = (m.group(0).lstrip("\t") if dash else m.group(0)) == word and not joined and \
        (cmd[m.end():m.end() + 1] != ")" or not close.search(cmd, m.end()))
    return m.start(), m.end(), certain or not cmd[m.end():].strip()


@functools.lru_cache(maxsize=512)
def split_heredocs(cmd):
    """(command text without heredoc bodies, [(text of the line that opens it,
    delimiter quoted?, body)]). A body is data to the parser: one apostrophe in
    it must not hide the commands after it. A delimiter that never comes
    (or `<<` in arithmetic) leaves the text as it is. "quoted?" is None when the
    text doesn't settle where the heredoc ends."""
    out, docs, pending, stack = [], [], [], []
    i, n, q, start, word_end = 0, len(cmd), None, 0, -1
    while i < n:
        c = cmd[i]
        if q in ("'", "$'"):
            if c == "\\" and q == "$'":
                out.append(cmd[i:i + 2])
                i += 2
                continue
            q = None if c == "'" else q
        elif c == "\\":
            out.append(cmd[i:i + 2])
            i += 2
            continue
        elif c == "$" and cmd[i + 1:i + 3] == "((" or q is None and cmd[i:i + 2] == "((":
            j = _balanced(cmd, i + (3 if c == "$" else 2))[1]
            if cmd[j:j + 1] == ")":
                out.append(cmd[i:j + 1])
                i = j + 1
                continue
        elif c == "$" and EXPANSION.match(cmd, i):
            m = EXPANSION.match(cmd, i)
            out.append(m.group(0))
            i = m.end()
            continue
        elif c == "$" and cmd[i + 1:i + 2] == "(":
            stack.append((q, start))
            out.append("$(")
            i, q = i + 2, None
            start = len(out)
            continue
        elif q == '"':
            q = None if c == '"' else q
        elif c == "$" and cmd[i + 1:i + 2] == "'":
            out.append("$'")
            i, q = i + 2, "$'"
            continue
        elif c in "'\"":
            q = c
        elif c == ")" and stack:
            q, start = stack.pop()
            word_end = i + 1
        elif c == "#" and i != word_end and (i == 0 or cmd[i - 1] in " \t\n;&|()<>"):
            j = cmd.find("\n", i)
            j = n if j < 0 else j
            out.append(cmd[i:j])
            i = j
            continue
        elif c == "<" and cmd[i:i + 3] == "<<<":
            out.append("<<<")
            i += 3
            continue
        elif c == "<" and cmd[i:i + 2] == "<<":
            m = re.compile(r"<<(-?)(?:[ \t]|\\\n)*").match(cmd, i)
            word, quoted, j = _heredoc_word(cmd, m.end())
            if j > m.end():
                pending.append((m.group(1), word, quoted))
                out.append(cmd[i:j])
                i = j
                continue
        elif c == "\n":
            head, i = "".join(out[start:]), i + 1
            for dash, word, quoted in pending:
                if word is None or dash and word[:1] == "\t":
                    docs.append((head, None, ""))
                    break
                end = _heredoc_end(cmd, i, dash, word, quoted, bool(stack))
                if end:
                    docs.append((head, quoted if end[2] else None, cmd[i:end[0]]))
                    i = end[1] + (cmd[end[1]:end[1] + 1] == "\n")
            pending = []
            out.append("\n")
            start = len(out)
            continue
        out.append(c)
        i += 1
    return "".join(out), docs


CASE_HEAD = re.compile(r"^(case\s+\S+\s+in)\s+\S", re.S)


# The escapes of $'...' a reading decodes: none, "all", or "old" for a shell without \u and \U (Bash 3.2, as on macOS).
# "exact" and "exact-old" also take no backslash for a Windows separator, and \x{...} the way Bash does: any number of
# digits, of which the last two count, with or without the closing brace.
ESCAPES = [""]
ANSI_C = re.compile(r"\\(x\{0*[0-9A-Fa-f]{1,2}\}|x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|C-.|.)", re.S)
ANSI_C_EXACT = re.compile(ANSI_C.pattern.replace(r"x\{0*[0-9A-Fa-f]{1,2}\}", r"x\{[0-9A-Fa-f]+\}?"), re.S)
ANSI_LETTERS = dict(zip("abeEfnrtv\\'\"?", "\a\b\x1b\x1b\f\n\r\t\v\\'\"?"))


def ansi_c(m):
    """What one escape in a $'...' string stands for, as it is written inside plain quotes."""
    code = m.group(1)
    if code[0] in "uU" and ESCAPES[0].endswith("old"):
        return m.group(0)
    if code[0] in "xuU01234567" and code not in ("x", "u", "U"):
        value = int(code[1:].strip("{}"), 16) if code[0] in "xuU" else int(code, 8) & 255
        value = value & 255 if code[0] == "x" else value
        char = chr(value) if 0 < value < 0xD800 else m.group(0)
    elif code[0] in "cC" and len(code) > 1:
        char = chr(ord(code[-1]) & 31 or 1)
    else:
        char = ANSI_LETTERS.get(code, m.group(0))
    return "'\\''" if char == "'" else char


GROUP_WORDS = {"while", "until", "if", "then", "else", "elif", "do", "!", "time", "{"}  # may stand before a ( ) group


# What stands in a command's text, while it is split into words, for a substitution or an expansion with a space in it.
HELD = re.compile("[\U000f0000-\U000ffffd]")
ANSI_QUOTED = re.compile(r"\$'(?:[^'\\]|\\.)*'", re.S)
BRACE_NEXT = re.compile(r"[\\}\"'`$]")
SQUARE = re.compile(r"[\[\]]")


def expansion_end(cmd, i, quoted):
    """The index after the ${...}, $((...)) or $[...] that starts at i; None when there is none or it never closes."""
    if cmd.startswith("$((", i):
        body, j = _balanced(cmd, i + 2)
        return j if j > i + 2 + len(body) else None
    if cmd.startswith("$[", i):
        depth = 0
        for m in SQUARE.finditer(cmd, i):
            depth += 1 if m.group() == "[" else -1
            if not depth:
                return m.end()
        return None
    if not cmd.startswith("${", i):
        return None
    ends, m = ["}"], BRACE_NEXT.search(cmd, i + 2)  # what closes each part that is open
    inside = int(quoted)  # the double quotes around this part, in which a ' is only a letter
    while m:
        c, at = m.group(), m.start()
        if c == ends[-1]:
            inside -= ends.pop() == '"'
            at += 1
            if not ends:
                return at
        elif c == "\\":
            at += 2
        elif c == '"':
            ends.append(c)
            inside, at = inside + 1, at + 1
        elif c == "`" or c == "'" and not inside:
            at = cmd.find(c, at + 1) + 1 or len(cmd)
        elif cmd.startswith("$'", at) and not inside:
            quote = ANSI_QUOTED.match(cmd, at)
            at = quote.end() if quote else len(cmd)
        elif cmd.startswith("$(", at):
            at = _balanced(cmd, at + 2)[1]
        elif cmd.startswith("${", at):
            ends.append("}")
            at += 2
        else:
            at += 1
        m = BRACE_NEXT.search(cmd, at)
    return None


def shell_parts(cmd, powershell=False, state=None):
    """Parse shell syntax before anything is classified. Returns a list of
    pipelines; each pipeline is a list of (simple command text, [bodies of the
    $(...), `...`, <(...) and >(...) inside it]). Splits on ; & && || | |&, ( )
    and newlines only outside quotes ({ } too in PowerShell); comments are
    dropped and redirects are marked. state["open"] is set when a quote never
    closes, so the text can't be trusted to mean what was parsed; state["and"]
    says per pipeline whether it runs only after the one before it succeeded,
    in the same shell; state["subshell"] names the ( ) groups it stands in, and
    state["where"] the groups of each of its commands. A case pattern is not a
    command: `case x in a|b) cmd;; esac` gives `case x in`, `cmd` and `esac`.
    state["whole"] holds, by (pipeline, command), each command with a substitution
    or an expansion that tokens_of() would split at a space: see whole_words().
    state["split"] says where the other pieces of such a command stand."""
    pipelines, pipe, cur, nested, where = [], [], [], [], []
    i, n, q = 0, len(cmd), None
    ands, joined, closed, piped = [], False, False, False
    groups, group, standing, opened, wheres = [], (), (), 0, []
    cases, pattern = 0, False  # open case statements; True while a pattern is being read
    # Pipelines with ((, an expanding case pattern before them, a ( after a word (a function, a zsh glob)
    # or a $'\\x2d' the text hides.
    odd = set()
    braces, braced = [], set()  # open { } groups: True for one that is a later part of a pipeline
    # For state["whole"]: the text so far with a mark for each substitution, what the marks stand for, how much of `cur`
    # that text holds, and where the ${...} or $((...)) being read ends.
    whole, pieces, held, taken, span = {}, [], [], 0, None
    later, unclosed = False, 0  # a later part of a pipeline; how many ${, $(( or $[ never close
    cut, split = [], set()  # where the pieces of a command split inside a span stand; those of every such command

    def hold(literal, bodies):
        """Let one mark stand for `literal`, which comes next and runs `bodies`."""
        nonlocal later
        if span:
            held[-1][1].extend(bodies)
            return
        later = later if held else bool(pipe)
        pieces.extend([HELD.sub("\u2423", "".join(cur[taken:])), chr(0xf0000 + min(len(held), 0xfff0))])
        held.append((literal, list(bodies)))

    def close_span():
        nonlocal span, taken
        span, taken = None, len(cur)

    def keep_whole():
        nonlocal taken
        at = (len(pipelines), len(pipe) - 1) if pipe else (len(pipelines) - 1, len(pipelines[-1]) - 1) if pipelines else None
        if span:
            cut.append(at)
            return
        if held and at and len(held) < 0xfff0 and (cut or any(re.search(r"\s", text) for text, _ in held)):
            whole[at] = (("".join(pieces) + HELD.sub("\u2423", "".join(cur[taken:]))).strip(), list(held), later)
            split.update(place for place in cut if place not in (at, None))
        del held[:], pieces[:], cut[:]
        taken = 0

    def last():
        return cur[-1][-1:] if cur else ""

    def in_pattern():
        text = "".join(cur).strip()
        return not powershell and (pattern and text != "esac" or bool(CASE_HEAD.match(text)) and cur[-1:] != [")"])

    def flush_cmd():
        nonlocal standing, cases, pattern
        text = "".join(cur).strip()
        if text or nested:
            standing = standing if pipe else group
            pipe.append((text, list(nested)))
            where.append(group)
        if not powershell and re.match(r"^case\s+\S+\s+in$", text):
            cases, pattern = cases + 1, True
        elif not powershell and re.match(r"^esac\b", text):
            cases, pattern = max(0, cases - 1), False
        keep_whole()
        del cur[:], nested[:]

    def flush_pipe(is_and=False):
        nonlocal joined, closed, piped
        flush_cmd()
        piped = False
        if pipe:
            pipelines.append(list(pipe))
            ands.append(joined)
            groups.append(standing)
            wheres.append(list(where))
            joined = is_and and not closed  # a subshell's cd ends with it
        closed = False
        del pipe[:], where[:]

    while i < n:
        c = cmd[i]
        if span and i >= span:
            close_span()
        if q == "'":
            cur.append(c)
            if c == "'":
                q = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            if cmd[i + 1] == "\n":
                i += 2
                continue
            cur.append(cmd[i:i + 2])
            i += 2
            continue
        if c == "$" and cmd[i + 1:i + 2] == "(" and cmd[i + 2:i + 3] != "(":
            body, j = _balanced(cmd, i + 2)
            nested.append(body)
            hold(cmd[i:j], [body])
            cur.append(cmd[i:j])
            i, taken = j, len(cur)
            continue
        if c == "`":
            j = cmd.find("`", i + 1)
            j = n if j < 0 else j
            nested.append(cmd[i + 1:j])
            hold(cmd[i:j + 1], [cmd[i + 1:j]])
            cur.append(cmd[i:j + 1])
            i, taken = j + 1, len(cur)
            continue
        if c == "$" and not span and unclosed < 8 and cmd[i + 1:i + 2] in ("{", "(", "["):
            j = expansion_end(cmd, i, q == '"')
            unclosed += not j
            if j:
                hold(cmd[i:j], [])
                span = j
        if q == '"':
            cur.append(c)
            if c == '"':
                q = None
            i += 1
            continue
        if c == "$" and cmd[i + 1:i + 2] == "'" and not powershell:
            m = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.S).match(cmd, i)
            if m:  # ANSI-C quoting: \' does not close it
                if re.search(r"\\[xuUcC0-7M]", m.group(1)):
                    odd.add(len(pipelines))
                cur.append("'%s'" % ((ANSI_C_EXACT if ESCAPES[0].startswith("exact") else ANSI_C).sub(ansi_c, m.group(1)) if ESCAPES[0]
                                     else m.group(1).replace("\\'", "")))
                i = m.end()
                continue
        if c in "<>" and cmd[i + 1:i + 2] == "(":
            body, j = _balanced(cmd, i + 2)
            nested.append(body)
            hold("/dev/fd/63", [body])
            cur.append("/dev/fd/63")
            i, taken = j, len(cur)
            continue
        if c in "'\"":
            q = c
            cur.append(c)
            i += 1
            continue
        qualifier = not powershell and cmd[i:i + 2] == "#q" and re.match(r"[^\s;&|(){}!=]\(", cmd[max(0, i - 2):i])
        if c == "#" and (not cur or last().isspace()) and not qualifier:  # zsh: *(#q...) is no comment
            j = cmd.find("\n", i)
            i = n if j < 0 else j
            continue
        m = REDIRECT.match(cmd, i) if c in "<>&*" or c.isdigit() and (not cur or last().isspace()) else None
        if m:
            cur.append(" %s%s " % (OP, m.group(0)))
            i = m.end()
            continue
        if c in "|(" and (in_pattern() or c == "(" and re.match(r"^case\s+\S+\s+in$", "".join(cur).strip())):  # a|b) or (a)
            cur.append(c if c == "|" else "")
            i += 1
            continue
        if c == ")" and in_pattern():  # a case pattern ends: what came before it is not a command
            head = CASE_HEAD.match("".join(cur).strip())
            if re.search(r"[$`]", "".join(cur)[head.end(1) if head else 0:]):  # and the shell expands it
                odd.add(len(pipelines))
            cur[:] = [head.group(1)] if head else []
            del held[:], pieces[:], cut[:]
            taken, span = 0, None
            flush_pipe()
            pattern = False
            i += 1
            continue
        if c == ";" and cases and cmd[i + 1:i + 2] in (";", "&"):  # ;; ;& ;;& end an arm
            flush_pipe()
            pattern = True
            i += 3 if cmd[i + 1:i + 3] == ";&" else 2
            continue
        if c == "|":
            if cmd[i + 1:i + 2] == "|":
                flush_pipe()
                i += 2
                continue
            flush_cmd()
            if not pipe:
                pipe.append(("", []))  # a group that ended on its own line
                where.append(group)
            piped = True
            i += 2 if cmd[i + 1:i + 2] == "&" else 1
            continue
        if c == "\n" and piped and not "".join(cur).strip():  # the pipeline goes on after a trailing |
            i += 1
            continue
        if c == "&":
            flush_pipe(cmd[i + 1:i + 2] == "&")
            i += 2 if cmd[i + 1:i + 2] == "&" else 1
            continue
        if c == "(":  # a subshell keeps its pipeline; after a word it starts a new command
            if "".join(cur).strip():
                if set("".join(cur).split()) - GROUP_WORDS:
                    odd.add(len(pipelines))
                flush_pipe()
            if re.compile(r"(?:\\\n)*\(").match(cmd, i + 1):  # ((...)) calculates, and can assign
                odd.add(len(pipelines))
            opened += 1
            group += (opened,)
            i += 1
            continue
        if c == ")":
            flush_cmd()
            closed, group = True, group[:-1]
            i += 1
            continue
        if c in ";\n" or powershell and c in "{}":
            flush_pipe()
            i += 1
            continue
        if not powershell and c == "{" and not "".join(cur).strip() and re.match(r"\s", cmd[i + 1:i + 2]):
            braces.append(bool(piped))
            if piped:  # echo | { cd /; npx x; }: bash runs the part in a subshell, zsh (the last part) in this shell
                opened += 1
                group += (opened,)
                braced.add(opened)
                i += 1
                continue
        elif not powershell and c == "}" and braces and not "".join(cur).strip() and re.match(r"^$|[\s;&|)<>]", cmd[i + 1:i + 2]):
            if braces.pop():
                flush_cmd()
                group = group[:-1]
                i += 1
                continue
        cur.append(c)
        i += 1
    if span:
        close_span()
    flush_pipe()
    if state is not None:
        state["open"], state["and"], state["subshell"], state["where"] = q is not None, ands, groups, wheres
        state["braced"], state["odd"], state["whole"], state["split"] = braced, odd, whole, split
    return pipelines


WINPATH = re.compile(r"^(?:[A-Za-z]:\\|\.{1,2}\\|[^\s\\]*\\[^\s\\]*\\)")
QUOTED = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*\"""", re.S)
DOLLAR_ESCAPE = re.compile(r"\\(.)", re.S)


def tokens_of(text):
    """shlex tokens of one simple command (quote-aware). Windows paths keep their
    separators; a lone backslash escape (n\\px) is unescaped like the shell does."""
    return list(_tokens(text, ESCAPES[0].startswith("exact")))


@functools.lru_cache(maxsize=4096)
def _tokens(text, exact):
    if "\\" in text and exact:  # every backslash as the shell takes it: \$ and \` are escapes in double quotes too
        text = QUOTED.sub(lambda m: DOLLAR_ESCAPE.sub(lambda e: e.group(1) if e.group(1) in "$`" else e.group(0), m.group(0))
                          if m.group(0)[0] == '"' else m.group(0), text)
    elif "\\" in text:  # the spaces stay as they are: a new line inside quotes separates commands of a nested shell
        text = re.sub(r"\S+", lambda w: w.group().replace("\\", "/") if WINPATH.match(w.group()) else w.group(), text)
    try:
        toks = shlex.split(text, comments=False)
    except ValueError:
        toks = text.split()
    toks = [t for t in toks if t]
    while toks and toks[0] in ("(", "{"):
        toks.pop(0)
    if toks:
        toks[0] = toks[0].lstrip("({")
    while toks and toks[-1] in (")", "}"):
        toks.pop()
    return [t for t in toks if t]


def cmd_name(tok):
    """`C:/Program Files/nodejs/NPX.cmd` -> npx."""
    base = re.split(r"[\\/]", tok)[-1].lower()
    base = re.sub(r"\.(exe|cmd|bat|ps1|com)$", "", base)
    return re.sub(r"^(python3|pip3)\.\d+$", r"\1", base)


# The folders a system, a package manager or a language's own installer puts programs in.
SYSTEM_PROGRAM = re.compile(
    r"^(?:(?:/usr|/usr/local|/opt/homebrew|/opt/local|/home/[\w.-]+/\.linuxbrew|/snap|/run/current-system/sw"
    r"|/nix/var/nix/profiles/default|/mingw64|/ucrt64|/clang64|/Library/Developer/CommandLineTools/usr"
    r"|/Applications/Xcode[\w.-]*\.app/Contents/Developer/usr)?/s?bin"
    r"|(?:/opt/homebrew|/usr/local|/home/[\w.-]+/\.linuxbrew)/(?:opt|Cellar)/[\w@.+/-]+/(?:bin|gnubin)"
    r"|/nix/store/[\w.+-]+/bin|/usr/lib(?:exec)?/git-core"
    r"|(?:~|\$HOME|\$\{HOME\}|/Users/[\w.-]+|/home/[\w.-]+)/(?:(?:\.cargo|\.local|\.nix-profile|go)/bin|(?:\.asdf|\.pyenv|\.local/share/mise)/shims|\.volta/bin)"
    r"|(?:[a-z]:|/[a-z])/(?:windows/system32(?:/[\w.]+)*|program files/(?:git/(?:(?:usr|mingw64)/)?bin|powershell/\d+)))/[^/]+$",
    re.I)


def stray(tok):
    """A program given by a path outside the folders programs are installed in: ./cat need not be cat."""
    tok = tok.replace("\\", "/")
    return "/" in tok and not SYSTEM_PROGRAM.match(re.sub(r"^//+", "/", posixpath.normpath(tok)))


def runs_stray(text, nested):
    """Does this command, or a prefix in front of it, come from such a path?"""
    told = []
    for body in nested:  # judged on its own
        text = text.replace(body, "", 1)
    if "/" in text or "\\" in text:
        strip_prefix(split_redirects(tokens_of(text))[0], told)
    return bool(told)


def split_redirects(toks):
    """(words, [(operator, target)]): redirects may stand anywhere in a command."""
    words, redirs, i = [], [], 0
    while i < len(toks):
        if toks[i].startswith(OP):
            redirs.append((toks[i][1:], toks[i + 1] if i + 1 < len(toks) else ""))
            i += 2
            continue
        words.append(toks[i])
        i += 1
    return words, redirs


def short_value(flag, takes):
    """(option, attached value) for the first option in a cluster such as -nu or
    -ubob that takes a value; ("", "") when none does."""
    for i, c in enumerate(flag[1:] if re.match(r"^-[A-Za-z0-9]", flag) else "", 2):
        if "-" + c in takes:
            return "-" + c, flag[i:]
    return "", ""


def strip_prefix(toks, told=None):
    """Drop env assignments, sudo/env/xargs and shell keywords (and their flags). `told` gets the programs
    that a stray() path names."""
    toks = list(toks)
    assigns = []
    told = [] if told is None else told
    while toks and (ASSIGNMENT.match(toks[0]) or cmd_name(toks[0]) in PREFIX_WORDS):
        word = toks.pop(0)
        if ASSIGNMENT.match(word):
            assigns.append(word)
            continue
        told += [word] if stray(word) else []
        word = cmd_name(word)
        word = "start-process" if word in ("start", "saps") else word
        takes_value = PREFIX_VALUE_FLAGS.get(word, set())
        cleared = word in ("sudo", "doas")  # they reset the environment
        while toks and toks[0].startswith("-") and (toks[0] != "-" or word == "env"):
            flag = toks.pop(0)
            cleared = cleared or word == "env" and re.match(r"^(-$|-\w*i|--i)", flag) is not None or \
                word == "exec" and re.match(r"^-\w*c", flag) is not None
            split = re.match(r"^(?:-\w*S|--split-string=?)(.*)$", flag, re.S) if word == "env" else None
            if split:  # env -S 'cmd args' is a command line of its own
                toks = tokens_of(split.group(1) or (toks.pop(0) if toks else "")) + toks
                continue
            name, value = short_value(flag, takes_value) if word != "arch" else ("", "")
            if re.match(r"^--\w[^=]*$", flag):  # a long option may be shortened: sudo --prom is --prompt
                name = next((f for f in sorted(takes_value) if f.startswith(flag)), name)
            if word == "time" and re.match(r"^--f", flag):  # --format FMT (any unique abbreviation) takes a word
                if "=" not in flag and toks:
                    toks.pop(0)
                continue
            if word == "time" and re.match(r"^--o", flag):  # GNU time --output[=]FILE (any unique abbreviation)
                name, value = "-o", flag.partition("=")[2] or (toks.pop(0) if toks and "=" not in flag else "")
            if word == "time" and name == "-o":
                assigns.append("--writes=" + (value or (toks.pop(0) if toks else "$unknown")))
                continue
            if word == "start-process":  # PowerShell takes any unambiguous start of a name
                name, value = next((f for f in takes_value if f.startswith(flag.lower())), ""), ""
            if toks and not value and (name or flag) in takes_value:
                value = toks.pop(0)
            if re.search(r"[*?\[]", flag + value):  # the shell fills in file names: `env -u * cat x` runs one of them
                assigns.append("--unsure")
            if word == "sudo" and re.match(r"^(--e|-[A-Za-z]*e)", flag.split(name[1:] or "=", 1)[0]):
                assigns.append("--edits")  # sudoedit: the words that follow are files
            if word == "arch" and flag == "-e":
                assigns.append(value)
            if word == "xargs" and re.match(r"^(-[IJi]|--rep)", name or flag):
                mark = value or (re.sub(r"^(-i|--[a-z]+=?)", "", flag) if not name else "") or "{}"
                assigns.append("--placeholder=" + mark)
            if word == "sudo" and (flag == "--preserve-env" or re.match(r"^-[A-Za-z]*E", flag.split(name[1:] or "=", 1)[0])):
                cleared = False
            if word == "env" and (name == "-u" or flag.startswith("--u")):
                cleared = cleared or IGNORE_SCRIPTS_ENV.match((value or flag.partition("=")[2]) + "=") is not None
            moved = re.match(CHDIR_FLAGS.get(word, r"(?!)"), name or flag, re.I if word == "start-process" else 0)
            if moved:
                assigns.append("--chdir=" + (moved.group(1) or value or "$unknown"))
        if cleared:
            assigns = [a for a in assigns if not IGNORE_SCRIPTS_ENV.match(a)]
        if word == "xargs":
            assigns.append("--xargs")  # more arguments follow than the text shows
        if word == "start-process":
            words, toks = toks, []
            while words:
                t = words.pop(0)
                if re.match(r"^(-wo[a-z]*|/d)$", t, re.I):
                    assigns.append("--chdir=" + (words.pop(0) if words else "$unknown"))
                elif not re.match(r"^(-(argumentlist|args|wait|nonewwindow|passthru|filepath)|/[a-z]+)$", t, re.I):
                    toks += [x for x in re.split(r"[,\s]+", t) if x]
        while word == "env" and toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
            assigns.append(toks.pop(0))
        if word in ("timeout", "gtimeout") and toks and re.search(r"[*?\[]", toks.pop(0)):  # the duration
            assigns.append("--unsure")
    if toks:
        told += [toks[0]] if stray(toks[0]) else []
        toks[0] = cmd_name(toks[0])
    return canonical(toks), assigns


# --------------------------------------------------------------------------
# Where an install lands. Every directory it may use is tracked; None means it
# can't be told, and then no approval covers the package.
# --------------------------------------------------------------------------

NODE_TOOLS = {"npm", "npx", "pnpm", "pnpx", "yarn", "bun", "bunx"}
DIR_FLAGS = dict({t: ("--prefix", "-C") for t in NODE_TOOLS}, pnpm=("--prefix", "-C", "--dir"), pnpx=("--prefix", "-C", "--dir"),
                 yarn=("--prefix", "-C", "--cwd"), bun=("--prefix", "-C", "--cwd"), bunx=("--prefix", "-C", "--cwd"),
                 pip=("-t", "--target", "--prefix", "--root", "--src", "-d", "--dest", "-w", "--wheel-dir"),
                 uv=("--directory", "--project", "-t", "--target", "--prefix", "--root"), uvx=("--directory", "--project"),
                 poetry=("-C", "--directory", "-P", "--project"), pdm=("-p", "--project"),
                 cargo=("-C", "--manifest-path", "--root"), go=("-C",), composer=("-d", "--working-dir"),
                 gem=("-i", "--install-dir"), flutter=("-C", "--directory"), dart=("-C", "--directory"),
                 conda=("--cwd",), mise=("-C", "--cd"))
# A global install, workspaces picked by name, or a configuration file that may move it.
ELSEWHERE_FLAGS = ("--global", "--location", "--workspace", "--workspaces", "--filter", "--recursive", "--ws", "--iwr",
                   "--include-workspace-root", "--workspace-root", "--filter-prod", "--modules-dir", "--modules-folder",
                   "--virtual-store-dir", "--lockfile-dir", "--userconfig", "--globalconfig")
OTHER_ENVIRONMENT = {"pip": ("--user", "--python"), "pipenv": ("--system", "--python"), "pdm": ("-g", "--global", "--venv"),
                     "uv": ("-p", "--python", "--system", "--package", "--script"), "composer": ("--global",)}
# The same through the environment (PowerShell: $env:NAME = ...).
TARGET_NAMES = (r"(?:npm_config_(?:prefix|local_prefix|global|location|workspaces?|include_workspace_root|dir|(?:user|global)config)"
                r"|pip_(?:target|prefix|root|user|src|python|config_file)|pythonuserbase"
                r"|uv_(?:project|project_environment|working_directory|directory|python|system_python|config_file)"
                r"|bundle_gemfile|bundle_path|gem_home|composer|cargo_install_root)")
TARGET_ENV = re.compile(r"^(\$env:)?" + TARGET_NAMES + r"(=|$)", re.I)
# However the command text sets one: Set-Item Env:NAME, ${env:NAME} = ..., SetEnvironmentVariable('NAME', ...).
TARGET_SET = re.compile(r"\benv:/?%s\b|(?<![\w$-])%s['\"]?\s*[=,]" % (TARGET_NAMES, TARGET_NAMES), re.I)
# Variables that choose the registry, and the registries that are the default.
SOURCE_NAMES = (r"(npm_config_(?:@[^=\s:]+:)?registry|yarn_(?:npm_)?registry(?:_server)?|bun_config_registry"
                r"|pip_(?:extra_)?index_url|pip_find_links|uv_(?:default_index|index|index_url|extra_index_url"
                r"|find_links)|goproxy|pub_hosted_url|cargo_registries_\w+_index|cargo_source_\w+)")
SOURCE_SET = [re.compile(form % SOURCE_NAMES + r"[ \t]*(\"[^\"\n]*\"|'[^'\n]*'|[^\s'\";)&|]+)", re.I)
              for form in (r"(?<![\w${-])%s['\"}]?[ \t]*[=,]", r"\benv:/?%s[ \t]")]
SOURCE_ENV = {"npm": ("npm", "yarn", "bun"), "pypi": ("pip", "uv"), "go": ("goproxy",), "pub": ("pub",), "cargo": ("cargo",)}
DEFAULT_SOURCE = re.compile(r"^(https://(registry\.npmjs\.org|registry\.yarnpkg\.com|pypi\.org/simple|rubygems\.org"
                            r"|proxy\.golang\.org(,direct)?|pub\.dev|api\.nuget\.org/v3/index\.json)|crates-io)/?$", re.I)
# Flags that name a package source: {ecosystem: (instead of the default one, next to it)}.
SOURCE_FLAGS = {"npm": (("--registry",), ()),
                "pypi": (("-i", "--index-url", "--default-index"),
                         ("--extra-index-url", "--index", "-f", "--find-links", "--source", "--trusted-host")),
                "cargo": (("--registry", "--index", "--git", "--path"), ()),
                "gem": ((), ("-s", "--source", "--git", "--github", "--path")),
                "pub": (("--hosted-url", "--git-url", "--path"), ()),
                "composer": ((), ("--repository", "--repository-url")), "nuget": (("-s", "--source"), ())}
PROJECT_FILES = dict({t: ("package.json", "node_modules") for t in NODE_TOOLS}, uv=("pyproject.toml",),
                     poetry=("pyproject.toml",), pdm=("pyproject.toml",), cargo=("Cargo.toml",), go=("go.mod",))
CD_CMDS = {"cd", "chdir", "pushd", "popd", "set-location", "sl", "push-location", "pop-location"}
CD_FIRST = re.compile(r"^(?:(?:\{|then|else|do)\s+)*(?:%s)\b" % "|".join(CD_CMDS), re.I)
LOOP_FIRST = re.compile(r"^(?:(?:\{|then|else|do|if|!)\s+)*(?:for|while|until|select|function|repeat|foreach\S*|%)(?:\s|$)", re.I)
FUNCTION = re.compile(r"(?:^|[;&|{\n])\s*[\w-]+\s*\(\s*\)")


REAL = {}


def real_folder(path):
    """os.path.realpath, which looks at a folder once, however many paths go through it."""
    up = path = os.path.normpath(path) if os.name == "nt" else path
    left = []
    while up not in REAL:
        if len(left) == 50 or os.path.dirname(up) == up:
            REAL[up] = os.path.realpath(up)
        else:
            left.append(up)
            up = os.path.dirname(up)
    for path in reversed(left):
        up, name = os.path.split(path)
        real = REAL[up]
        if name == "..":
            real = os.path.dirname(real)
        elif name not in ("", "."):
            up, real = real, os.path.join(real, name)
            if os.path.exists(up) if os.name == "nt" else os.path.islink(real):  # no link and no short name in what isn't there
                real = os.path.realpath(real)
        REAL[path] = real
    return REAL[path]


@functools.lru_cache(maxsize=8192)
def resolve_dir(base, path):
    """`path` as `cd` or a --prefix flag sees it from `base`, links resolved;
    None when the text doesn't settle it."""
    if re.match(r"^\$\(git rev-parse --show-toplevel\)$", path or "") and base:
        return real_folder(find_root(base))
    if base is None or base == STRICT or not path or path == "-" or re.search(r"[$`*?\[{%]", path):
        return None
    if os.name == "nt":  # Git Bash spells C:\\x as /c/x
        path = re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:", path) + ("/" if re.match(r"^/[A-Za-z]$", path) else "")
    path = os.path.join(base, os.path.expanduser(path))
    real = real_folder(path)
    # `link/..` is one place to a shell's cd and another to everything else.
    return real if ".." not in path or real == real_folder(os.path.normpath(path)) else None


PROJECTS = {}


def project_dir(d, tool):
    """The project a package manager started in `d` works on: the nearest
    directory up the tree with its project file, else `d`."""
    here, passed = d, []
    while here and tool in PROJECT_FILES and (here, tool) not in PROJECTS:
        passed.append(here)
        if any(os.path.exists(os.path.join(here, f)) for f in PROJECT_FILES[tool]):
            PROJECTS[here, tool] = here
        elif os.path.dirname(here) == here:
            PROJECTS[here, tool] = None
        else:
            here = os.path.dirname(here)
    found = PROJECTS.get((here, tool))
    PROJECTS.update(((p, tool), found) for p in passed)
    return found or d


def flag_is(flag, names):
    """`flag` is one of `names`, or an abbreviation of a long one (npm and pip
    accept those, however short). pip --pre and npm --include are flags of their own."""
    return flag in names or len(flag) > 2 and flag not in ("--pre", "--include") and any(n.startswith(flag) for n in names if n.startswith("--"))


def settle(found, unknown, keep=False):
    """`found` with each place the text doesn't settle (None) read as `unknown`.
    A place the text itself sets in a way the guard can't follow (STRICT) stays unknown:
    None, or STRICT itself with `keep`, for a place a later folder option starts from."""
    return list(dict.fromkeys(x for d in found for x in ([STRICT if keep else None] if d == STRICT else [d] if d else unknown)))


def glob_folder(base, word, said=""):
    """The folder a relative glob without `..` stays under (packages/* is under packages),
    or None when the word isn't one. A part that may match `..` (.*, .?, [.]) or a `..`
    anywhere in the call (cd ..), or a variable set to `.` or `..` to build one (d=.; for d in .; cd $d$d),
    may climb out of it."""
    m = re.search(r"[*?\[]", word)
    if not m or os.path.isabs(os.path.expanduser(word)) or re.search(r"(^|/)\.\.(/|$)", word) \
            or re.search(r"(^|/)[.\[]", word[word.rfind("/", 0, m.start()) + 1:]) or "$'" in said \
            or re.search(r"(^|[\s/=])\.\.([\s/;&|)]|$)", re.sub(r"\\\n|[\\'\"]", "", said)) \
            or re.search(r"(^|[\s;&|(])(\w+=|for\s+\w+\s+in\s+([^;&|\s]+[ \t]+){0,20})\.\.?(/\.\.?)*(?=[\s;&|)]|$)",
                         re.sub(r"\\\n|[\\'\"]", "", said)):  # any quoting of ..; a variable set to . or .. (d=.; for d in .)
        return None
    return resolve_dir(base, word[:m.start()].rpartition("/")[0] or ".")


def places(base, word, said=""):
    """The folders `word` names from `base`, its variables filled in from the call's own
    text (`said`). One only the environment sets is a place the text doesn't settle (None);
    one the text sets in a way the guard can't follow is STRICT."""
    if base == STRICT:
        return [STRICT]
    named = [m.group(1) or m.group(3) for m in VARIABLE.finditer(word or "")]
    if said and re.search(r"\$\{(?!=?\w+(?::?-[\w./ -]*)?\})", word or "") and any(
            values(said, n) != (OUTSIDE,) for n in re.findall(r"\$\{?[#!]?([A-Za-z_]\w*)", word)):
        return [STRICT]  # ${d%/*} of a d the text sets: a form the guard doesn't fill in
    if not said or not named or re.search(r"\$\(|`", word) or not all(re.match(r"^[A-Za-z_]\w*$", n) for n in named):
        found = resolve_dir(base, word)  # $0, $1 and command output come from outside the text
        # ... but /tmp/$1 is somewhere under /tmp, not here
        return [STRICT if said and not found and re.match(r"^(/|~/)[^$`]", word or "") else found]
    out = []
    for w in spellings(said, word):
        full = os.path.isabs(os.path.expanduser(w))
        out.append(STRICT if FILLED in w else None if OUTSIDE in w else resolve_dir("/" if full else base, w)
                   or glob_folder(base, w, said) or (STRICT if full or base else None))
    return out


def moved_by(assigns, dirs, unknown=(None,), said=""):
    """Where a command behind these prefixes and variables may run or install.
    A folder the text doesn't settle counts as `unknown`."""
    for a in assigns:
        if a.startswith("--chdir="):  # env -C, sudo -D
            dirs = settle([x for d in dirs for x in places(d, a[8:], said)], unknown, keep=bool(said))
        elif a == "--xargs" or TARGET_ENV.match(a):
            return [None]
    return dirs


def find_starts(toks):
    """The folders `find` starts from: the words between its options and its expression."""
    i = 1
    while i < len(toks) and re.match(r"^-[HLP]+$|^-O\d$|^-D$", toks[i]):
        i += 2 if toks[i] == "-D" else 1
    starts = []
    for t in toks[i:]:
        if t.startswith("-") or t in ("(", "!", ","):
            break
        starts.append(t)
    return starts or ["."]


def target_dirs(toks, assigns, dirs, runner=False, project=True, unknown=(None,), said=""):
    """The directories a package manager call installs into; with project=False,
    the ones it runs another command in. A folder option the text doesn't settle
    counts as `unknown`: a package runner passes the starting folder, as for cd."""
    dirs = moved_by(assigns, dirs, unknown, said)
    tool, named = toks[0], []
    for i, t in enumerate(toks[1:], 1):
        if t == "--":
            break
        flag, eq, val = t.partition("=")
        names = DIR_FLAGS.get(tool, ())
        if not flag.startswith("-"):
            continue
        if tool in NODE_TOOLS and re.match(r"^--[A-Za-z]$", flag):
            flag = flag[1:]  # npm reads --g as -g
        if not project and re.match(r"^(--proj|-[pP])", flag):
            return [None]  # names the wrapper's project, not where its command runs
        if flag_is(flag, names):
            val = val if eq else (toks[i + 1:] or [""])[0]
            named.append(os.path.dirname(val) or "." if flag == "--manifest-path" else val)
        elif flag[:2] in names and not flag.startswith("--"):  # -Cdir
            named.append(t[2:])
        elif tool in NODE_TOOLS and not runner and (
                flag_is(flag, ELSEWHERE_FLAGS) or re.match(r"^-[A-Za-z]*[gwrF]", flag)):
            return [None]
        elif flag_is(flag, OTHER_ENVIRONMENT.get(tool, ())) or tool == "uv" and flag[:2] == "-p":
            val = val if eq else flag[2:] if flag[1] != "-" and flag[2:] else (toks[i + 1:] or [""])[0]
            if not (flag.startswith(("-p", "--p")) and re.match(r"^(python)?\d+(\.\d+)*$", val)):  # a version, not a place
                return [None]
    if named:
        found = settle([x for d in dirs for v in dict.fromkeys(named) for x in places(d, v, said)], unknown)
        return found if len(found) <= MAX_DIRS else [None]
    # A place the text sets but the guard can't follow is unknown where it is judged; a wrapper
    # (project=False) hands it on as it is, so the command it runs is not judged at the start.
    return [None if d == STRICT else project_dir(d, tool) for d in dirs] if project else dirs


def sets_target(toks, assigns):
    """True when a command may redirect the installs after it: a variable, a
    package manager's saved configuration, an alias or a trap."""
    if not toks:
        return any(TARGET_ENV.match(a) for a in assigns)
    if toks[0] in MANAGERS:
        return "set" in [t for t in toks[1:] if not t.startswith("-")][:2]
    return toks[0] in ("alias", "trap") or any(TARGET_ENV.match(t) for t in toks)


def sets_git_config(toks, assigns, network):
    """True when a command gives git configuration through the environment that
    can redefine a remote or an alias; a whole file matters to network commands."""
    words = list(assigns) + list(toks) + (["=".join(toks[:1] + toks[2:3])] if toks[1:2] == ["="] else [])
    for w in words:
        m = re.match(r"^\$?\{?(?:env:)?GIT_CONFIG_(KEY_\d+|PARAMETERS|GLOBAL|SYSTEM)\}?=(.+)$", w, re.I | re.S)
        if m and (re.match(r"alias\.", m.group(2), re.I) or GIT_SOURCE.match(m.group(2))
                  if m.group(1)[:3].upper() == "KEY" else
                  network and m.group(2).lower() not in ("/dev/null", "nul", "$null")):
            return True
    return False


def moves_to(toks, assigns, base, powershell, said=None):
    """The directory a cd-like command leaves the shell in; with `said`, every
    folder it may be, as places() gives them."""
    args = [t for t in toks[1:] if not t.startswith("-") or t == "-"]
    if toks[0] in ("popd", "pop-location") or len(args) > 1 or any(a.startswith("CDPATH=") for a in assigns) \
            or not args and (powershell or toks[0] != "cd"):
        return None if said is None else [STRICT] if base == STRICT else [None]
    return resolve_dir(base, args[0] if args else "~") if said is None else places(base, args[0] if args else "~", said)


PIP_SHORT = {"-r", "-c", "-e", "-t", "-i", "-f", "-d", "-w", "-C", "-b", "-p"}


def canonical(toks):
    """One spelling for a package-manager call, so the tables match however it
    is written: `python -I -m pip`, `npm -g install`, `npm --prefix x i`,
    `pnpm -C dir add`, `yarn workspace web add`, `npm isntall`. Flags before the
    subcommand move behind it, in --flag=value form when they take a value."""
    if toks[:1] == ["busybox"]:
        toks = toks[1:]
    if not toks:
        return toks
    if re.match(r"^(python[\d.]*|py)$", toks[0]):
        i = 1
        while i < len(toks) and toks[i].startswith("-") and toks[i] != "-":
            m = re.match(r"^-[A-Za-z]*?m(.*)$", toks[i])
            if m and not toks[i].startswith("--"):
                mod, rest = (m.group(1), toks[i + 1:]) if m.group(1) else ((toks[i + 1:] or [""])[0], toks[i + 2:])
                return canonical([mod] + rest) if mod in MANAGERS else toks
            if re.match(r"^-[A-Za-z]*c", toks[i]):
                return toks
            i += 2 if toks[i] in ("-W", "-X") else 1
        return toks
    toks = [re.sub(r"^pip[\d.]+$", "pip", toks[0])] + toks[1:]
    tool = toks[0]
    if tool not in MANAGERS:
        return toks
    if tool == "pnpm":  # --config.ignoreScripts=false is --ignore-scripts=false
        toks = [re.sub(r"^--config\.([\w-]+)", lambda m: "--" + re.sub(r"(?<=[a-z])([A-Z])", r"-\1", m.group(1)).lower(), t)
                for t in toks]
    if tool == "pip" or [t for t in toks[1:] if t[0] != "-"][:1] == ["pip"]:  # -Ut dir, -ihttps://..., -e.
        toks = [x for t in toks for name, value in [short_value(t, PIP_SHORT)]
                for x in ([t[:-len(value) - 1] if value else t[:-1], name, value] if name and t != name else [t]) if x not in ("", "-")]
    if tool == "yarn" and toks[1:2] == ["global"]:
        toks = [tool, "--global"] + toks[2:]
    elif tool == "yarn" and toks[1:2] == ["workspace"]:
        toks = [tool, "--workspace=" + (toks[2:] or [""])[0]] + toks[3:]
    elif tool == "yarn" and toks[1:3] == ["workspaces", "foreach"]:
        toks = [tool, "--workspaces"] + toks[3:]
    aliases = SUB_ALIASES.get(tool, {})
    subs = {p[1] for p, _ in INSTALLERS + RUNNERS if p[0] == tool and len(p) > 1} | set(aliases) | OTHER_SUBS
    if tool == "dotnet":  # dotnet add [project] package X, dotnet package add X
        at = next((k for k in (2, 3) if toks[1:2] == ["add"] and toks[k:k + 1] == ["package"]), 0)
        toks = [tool, "add", "package"] + toks[at + 1:] if at else \
            [tool, "add"] + toks[1:2] + toks[3:] if toks[1:3] == ["package", "add"] else toks
    if tool == "composer" and "global" in toks[1:]:
        toks = [tool, "--global"] + [t for t in toks[1:] if t != "global"]
    lead, i = leading_options(toks, 1, subs)
    if i >= len(toks):
        if tool == "bundle" and not {"--version", "-v", "--help", "-h"} & set(toks):
            return [tool, "install"] + lead  # bare `bundle` installs the project
        return toks
    sub = aliases.get(toks[i], toks[i])
    if tool == "npm" and sub == "audit" and "fix" in toks[i + 1:]:
        sub, toks = "update", [t for t in toks if t != "fix"]
    rest = toks[i + 1:]
    if [tool, sub] in (["uv", "pip"], ["uv", "tool"], ["flutter", "pub"], ["dart", "pub"], ["claude", "mcp"], ["bun", "pm"]):
        more, j = leading_options(rest, 0, {p[2] for p, _ in INSTALLERS + RUNNERS if p[:2] == [tool, sub] and len(p) > 2} |
                                  OTHER_SUBS | {"global", "get", "activate"})
        if sub == "pub" and rest[j:j + 1] == ["global"]:
            after, k = leading_options(rest, j + 1, {"activate", "deactivate", "list", "run"})
            return [tool, sub] + ["global-" + t for t in rest[k:k + 1]] + lead + more + after + rest[k + 1:]
        return [tool, sub] + rest[j:j + 1] + lead + more + rest[j + 1:]
    return [tool, sub] + lead + rest


def leading_options(toks, i, subs):
    """(options, index of the first word after them) from toks[i] on. An option
    that takes the next word comes back as --option=word."""
    lead = []
    while i < len(toks) and re.match(r"^[-+]\S", toks[i]):
        flag, i = toks[i], i + 1
        if flag.startswith("-") and "=" not in flag and i < len(toks) and not toks[i].startswith("-") and \
                (flag in LEAD_VALUE_FLAGS and not (flag in ("--dir", "--cwd") and toks[0] in NODE_TOOLS and
                                                   flag not in DIR_FLAGS[toks[0]]) or toks[i] not in subs):
            flag, i = "%s=%s" % (flag, toks[i]), i + 1
        lead.append(flag if flag.startswith("-") else "-" + flag)  # cargo's +toolchain
    return lead, i


# Tools whose first word is not yet the whole command (npx and uvx already are).
MANAGERS = {p[0] for p, _ in INSTALLERS + RUNNERS if len(p) > 1}


def strip_version(eco, name):
    if eco == "npm":
        at = name.rfind("@")
        return name[:at] if at > 0 else name
    if eco == "pypi":
        return re.split(r"[\[<>=!~;@ ]", name, maxsplit=1)[0]
    if eco == "pub":
        name = re.sub(r"^(dev|override):", "", name)
        return name.split(":", 1)[0]
    if eco in ("cargo", "go", "gem"):
        return name.split("@", 1)[0]
    return name


# Installers whose packages (or whose project install) can run install-time
# code. The only accepted proof that scripts are off is a real flag token (or
# an inline npm_config_ignore_scripts=true); substrings never count.
SCRIPTED_PREFIXES = {
    ("npm", "install"), ("npm", "i"), ("npm", "add"), ("npm", "ci"), ("npm", "rebuild"), ("npm", "install-test"),
    ("npm", "it"), ("pnpm", "add"), ("pnpm", "install"), ("pnpm", "i"), ("pnpm", "rebuild"), ("pnpm", "it"), ("yarn", "add"),
    ("yarn", "install"), ("yarn",), ("bun", "install"), ("bun", "i"), ("npm", "update"), ("pnpm", "update"),
    ("yarn", "upgrade"), ("bun", "update"),
    ("pip", "install"), ("pip", "wheel"), ("pip", "download"), ("uv", "add"), ("uv", "pip", "install"), ("uv", "pip", "sync"), ("uv", "sync"),
    ("poetry", "add"), ("poetry", "install"), ("pipenv", "install"), ("pipenv", "sync"), ("pdm", "install"),
    ("pdm", "sync"), ("pdm", "add"), ("pipx", "install"), ("pipx", "inject"), ("pipx", "upgrade"),
    ("poetry", "update"), ("poetry", "sync"), ("bundle", "install"), ("bundle", "update"),
    ("composer", "install"), ("composer", "update"), ("bun", "pm", "trust"),
}


def scripts_disabled(prefix, rest, assigns):
    """True only when install-time scripts are verifiably off for this command:
    the command line beats the environment, and one value that turns them on
    (or that can't be read) is enough."""
    tool = prefix[0]
    rest = rest[:rest.index("--")] if "--" in rest else rest
    if prefix[1:] == ("pm", "trust"):  # its whole purpose
        return False
    if tool == "composer":
        return "--no-scripts" in rest and "--no-plugins" in rest
    if prefix == ("poetry", "update") and "--lock" in rest:  # writes the lockfile, installs nothing
        return True
    if any(re.match(r"^--(no-bi|only-b[a-z-]*=(?!:all:$))", t) for t in rest) or any(
            re.match(r"^--only-b[a-z-]*$", t) and rest[i + 1:i + 2] != [":all:"] for i, t in enumerate(rest)):
        return False
    if tool in ("pnpm", "bun") and any(re.match(r"^--(trust|allow-build|dangerously|only-built|(global-)?pnpmfile)", t) for t in rest):
        return False
    if tool in ("npm", "pnpm", "yarn", "bun"):
        cli = []
        for i, t in enumerate(rest):
            m = re.match(r"^--(no-)?(ignore-s[a-z-]*)(?:=(.*))?$", t)
            if m and "ignore-scripts".startswith(m.group(2)):  # npm also takes abbreviations
                value = m.group(3) if m.group(3) is not None else "false" if rest[i + 1:i + 2] == ["false"] else "true"
                cli.append(not m.group(1) and m.group(2) == "ignore-scripts" and value.lower() in ("true", "1"))
        if cli:
            return all(cli)
        env = [a.split("=", 1)[1].lower() in ("true", "1") for a in assigns
               if re.match(r"^npm_config_ignore_scripts=", a, re.I)]
        if env and tool != "bun":  # bun has no such variable
            return all(env)
        if tool == "yarn":  # yarn berry: --mode skip-build
            return "--mode=skip-build" in rest or any(
                rest[i] == "--mode" and rest[i + 1:i + 2] == ["skip-build"] for i in range(len(rest)))
        return False
    local = any(t in (".", "..") or t.startswith(("./", "../", "/", "~")) or t in ("-e", "--editable")
                or t.startswith("--editable=") for t in rest)
    only_binary = any(t == "--only-binary=:all:" for t in rest) or any(
        rest[i] == "--only-binary" and rest[i + 1:i + 2] == [":all:"] for i in range(len(rest)))
    no_build = "--no-build" in rest
    if tool == "pip":
        return only_binary and not local
    if prefix[:2] == ("uv", "sync"):
        return no_build and "--no-install-project" in rest
    if tool == "uv":
        return (no_build or only_binary) and not local
    return False  # poetry, pipenv, pdm, pipx, bundle: no flag turns build scripts off


def courses_along(pipes, state, entry, start, powershell=False, said=""):
    """For each command of each pipeline (as packages_from_bash builds them), the
    folder a package runner is judged in: where the cds before it lead when each
    works. A cd ends with its ( ) group, and in a pipeline of several parts with
    the part it stands in. A place the text doesn't settle counts as `start`."""
    courses, rows, deep = {(): entry}, [], {0}  # deep: how many groups the keys of courses stand in
    for parsed, group, where in zip(pipes, state["subshell"], state["where"]):
        row = []
        for (text, _, toks, assigns, _), g in zip(parsed, where):
            course = next(courses[g[:n]] for n in sorted(deep, reverse=True) if g[:n] in courses)
            row.append(start if course == [None] else course)
            moves = toks and (toks[0] in CD_CMDS or toks[0] == "eval" and re.search(r"\b(cd|pushd|popd)\b", text))
            if moves and (len(parsed) == 1 or len(g) > len(group)):
                full = any(os.path.isabs(os.path.expanduser(t)) for t in toks[1:])  # settles the place wherever it was
                deep.update(range(len(g) + 1))
                courses[g] = list(dict.fromkeys(x for d in course for x in (
                    moves_to(toks, assigns, start[0] if full else d, powershell, said) if toks[0] in CD_CMDS
                    else [STRICT] if d == STRICT else [None])))
                for n in range(len(g), 0, -1):  # a piped { } group: zsh keeps its cd after it, bash doesn't
                    if g[n - 1] not in state.get("braced", ()):
                        break
                    was = next(courses[g[:m]] for m in range(n - 1, -1, -1) if g[:m] in courses)
                    both = list(dict.fromkeys(list(start if was == [None] else was) + courses[g]))
                    courses[g[:n - 1]] = both if len(both) <= MAX_DIRS else [None]
        rows.append(row)
    return rows


class Scan:
    """What a tool call would do. `pkgs` are judged by the policy mode;
    `floors` are mandatory boundaries that apply whatever the mode."""

    def __init__(self, cwd=None):
        self.dirs = [os.path.realpath(cwd or os.getcwd())]  # where the command being read may run; None: unknown
        self.start = self.course = self.dirs  # where it runs when every cd works
        self.said = ""  # the whole text of the call, for the values its variables can hold
        self.pkgs = []     # (eco, name, spec, flags, dirs), one per invocation
        self.floors = []   # (decision "ask"|"deny", message)
        self.runners = []  # (eco, name, spec, how, dirs) how: "bin" | "pkg"
        self.project_installs = []  # (command, dirs): installs of the whole project with scripts on
        self.judged = set()  # commands behind a wrapper already judged: (words, environment, dirs)
        self.read = set()  # texts already judged, with all that decides the answer; reading one again finds nothing new
        self.reading = False  # every command in the text being read only reads
        self.steady = True  # nothing so far in the call can change what a later command word runs
        self.defined = set()  # names this call gives a function or an alias
        self.sources = []  # (variable, value): registries named through the environment

    def floor(self, decision, msg):
        if (decision, msg) not in self.floors:
            self.floors.append((decision, msg))


def is_mutable_spec(eco, spec):
    """True when an install spec names no fixed version: a dist-tag, a range
    marker, a branch, or a git/URL ref that is not a full commit SHA."""
    s = spec.strip()
    if re.match(r"^(git\+|git:|github:|gitlab:|bitbucket:|https?://)", s) or ".git#" in s or ".git@" in s:
        ref = re.split(r"[#@]", s.split("://", 1)[-1])[-1] if re.search(r"[#@]", s.split("://", 1)[-1]) else ""
        return not HEX40.match(ref.replace("commit=", ""))
    if eco == "npm":
        at = s.rfind("@")
        if at <= 0:
            return False  # no version given at all: judged by version binding, not here
        tag = s[at + 1:].lower()
        return tag in MUTABLE_TAGS or not re.match(r"^[~^<>=v]*\d", tag)
    return False


def spec_version(eco, spec):
    """The version an install spec pins, or '' when it pins none."""
    s = spec.strip()
    if eco in ("npm", "composer"):
        at = s.rfind("@")
        return s[at + 1:] if at > 0 else ""
    if eco == "pypi":
        m = re.search(r"==\s*([^\s,;]+)", s)
        return m.group(1) if m else ""
    if eco in ("cargo", "go", "gem"):
        return s.split("@", 1)[1] if "@" in s else ""
    if eco == "pub":
        parts = re.sub(r"^(dev|override):", "", s).split(":", 1)
        return parts[1] if len(parts) > 1 else ""
    return ""


def git_subcommand(toks):
    """(subcommand, args) for a git command, skipping global options."""
    i = 1
    while i < len(toks):
        t = toks[i]
        if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix", "--attr-source"):
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        return t, toks[i + 1:]
    return "", []


# Configuration that says where a remote's commits come from.
GIT_SOURCE = re.compile(r"^(remote|url|include|includeif)\.", re.I)
GIT_VALUE_FLAGS = {"fetch": {"--depth", "--deepen", "--shallow-since", "--shallow-exclude", "-j", "--jobs", "--refmap",
                             "--upload-pack", "-o", "--server-option", "--negotiation-tip"},
                   "push": {"-o", "--push-option", "--repo", "--receive-pack", "--exec"},
                   "config": {"-f", "--file", "--blob", "--type", "--default", "--value", "--comment", "--url"}}


def operands(args, takes=()):
    """The arguments that are neither options nor an option's value."""
    return [a for i, a in enumerate(args) if not a.startswith("-") and not (i and args[i - 1] in takes)]


def writes_tracking_ref(dest, push=False):
    """"deny" when a refspec's destination is, or through a pattern may be, a
    remote-tracking ref; "ask" when a variable hides it. git completes
    remotes/x, and a push also finds an existing refs/remotes/origin/x as origin/x."""
    dest = dest.lower()
    dest = "refs/" + dest if dest.startswith("remotes/") else dest
    fixed = re.split(r"[*?{$`]", dest)[0]
    if dest.startswith("refs/remotes/") or push and re.match(r"origin(/|$)", dest):
        return "deny"
    if fixed != dest and "refs/remotes/".startswith(fixed):
        return "ask" if dest[len(fixed)] in "$`" else "deny"
    return None


def config_change(args):
    """(name, value) a `git config` call sets or removes, None when it only
    reads; the name is "" when the call doesn't show it."""
    ops = operands(args, GIT_VALUE_FLAGS["config"])
    verb = ops[0] if ops and ops[0] in ("get", "list", "set", "unset", "edit", "rename-section", "remove-section") else ""
    if verb in ("get", "list") or any(re.match(r"^(--get|--list$|-l$)", a) for a in args):
        return None
    if verb == "edit" or any(a in ("-e", "--edit") for a in args):
        return "", ""
    if verb:
        ops = ops[1:]
    elif len(ops) < 2 and not any(re.match(r"^--(unset|remove-section|add|replace-all)", a) for a in args):
        return None
    if verb == "rename-section" or "--rename-section" in args:
        return next((o for o in ops if GIT_SOURCE.match(o)), (ops + [""])[0]) + ".", ""
    return (ops + [""])[0], (ops[1:] + [""])[0]


def check_git(toks, scan, assigns=(), depth=0):
    """Rewriting the refs or the remote that approvals are read from."""
    sub, args = git_subcommand(toks)
    options = toks[1:len(toks) - len(args) - 1]
    settings = [v for t, v in zip(options, options[1:]) if t == "-c"]
    for name, value in [c.partition("=")[::2] for c in settings]:
        if name.lower() == "alias." + sub.lower():  # what this call really runs
            check_git_alias(value, args, scan, assigns, depth)
    if sub == "symbolic-ref" and "--xargs" not in assigns and len(args) - sum(
            a in ("--short", "-q", "--quiet", "--recurse", "--no-recurse") for a in args) == 1 and \
            re.match(r"^[\w./]+$", args[-1]):
        return sub  # one plain ref name and no value or -d: prints where it points
    hidden = [v for t, v in zip(options, options[1:]) if t == "--config-env"] + [
        t[13:] for t in options if t.startswith("--config-env=")]
    if any(GIT_SOURCE.match(v) for v in settings + hidden) or any(re.match(r"alias\.", v, re.I) for v in hidden):
        scan.floor("ask", "approval-source change: this git call sets remote.*, url.* or include.* (or hides an alias), "
                          "which changes where the base branch (and so every owner approval) comes from")
    if sub == "replace" and any(a not in ("-l", "--list") for a in args) or sub == "fast-import" or \
            sub in ("update-ref", "fetch", "send-pack") and any(re.match(r"^--s(t(d(in?)?)?)?$", a) for a in args):
        scan.floor("deny", "approval-ref tampering: `git %s` can swap the commit approvals are read from" % sub)
    if sub in ("filter-branch", "filter-repo"):
        scan.floor("ask", "approval-source change: `git %s` can rewrite remote-tracking refs" % sub)
    if "--xargs" in assigns and (sub in ("fetch", "pull", "update-ref", "config", "remote", "send-pack") or
                                 sub == "push" and not {"-d", "--delete"} & set(args)):
        scan.floor("ask", "approval-source change: `git %s` gets arguments from xargs that the guard can't see" % sub)
    if sub in ("fetch", "pull", "push", "send-pack"):
        push = sub in ("push", "send-pack")
        ops = operands(args, GIT_VALUE_FLAGS["push" if push else "fetch"])
        local = re.match(r"^([./~]|file:|[A-Za-z]:[\\/])", (ops + [""])[0])
        specs = ops[1:] + [a for a in args if a.startswith("--")] + [v for t, v in zip(args, args[1:]) if t == "--refmap"]
        dests = [a.rsplit(":", 1)[1] for a in specs if ":" in a]
        if push and any(re.match(r"^(-[A-Za-z]*d|--de[a-z]*)$", a) for a in args):
            dests += ops[1:]
        # A pattern or variable pushed to another repository changes nothing here.
        found = {writes_tracking_ref(d, push) for d in dests if local or not push or not re.search(r"[*?{$`]", d)}
        if "deny" in found:
            scan.floor("deny", "approval-ref tampering: `git %s` with a refspec that can write refs/remotes/" % sub)
        elif found - {None} or push and local and any(re.match(r"^--mi", a) for a in args):
            scan.floor("ask", "approval-source change: the guard can't tell whether this `git %s` writes refs/remotes/" % sub)
    args = [re.sub(r"refs/remotes/", "refs/remotes/", a, flags=re.I) for a in args]  # case-insensitive filesystems
    if sub == "push" and any(":refs/remotes/" in a for a in args):
        scan.floor("deny", "approval-ref tampering: `git push` with a refspec that writes refs/remotes/")
    elif sub == "branch" and any(re.match(r"^-[a-zA-Z]*r|^--rem", a) for a in args) and \
            any(re.match(r"^-[a-zA-Z]*[dDfmM]|^--(de|forc|mo)[a-z]*$", a) for a in args):
        scan.floor("deny", "approval-ref tampering: `git branch` deletes or moves a remote-tracking branch, "
                           "which is where the policy floor and owner approvals are read from")
    elif sub in ("update-ref", "symbolic-ref") and any("refs/remotes/" in a for a in args):
        scan.floor("deny", "approval-ref tampering: `git %s` rewrites a remote-tracking ref, which is "
                           "where owner approvals are read from" % sub)
    elif sub in ("fetch", "pull") and any(re.search(r":\+?refs/remotes/", a) or a.startswith("+refs/remotes/") or ":refs/remotes/" in a for a in args):
        scan.floor("deny", "approval-ref tampering: `git %s` with a refspec that writes refs/remotes/" % sub)
    elif sub == "remote" and operands(args)[:1] == ["set-head"]:
        scan.floor("deny", "approval-ref tampering: `git remote set-head` moves origin/HEAD, the base "
                           "branch approvals are read from")
    elif sub == "remote" and operands(args)[:1] and (
            operands(args)[0] in ("set-url", "add", "remove", "rm", "rename") and "origin" in args or
            operands(args)[0] == "add" and any(re.match(r"^--mi[a-z]*(=f.*)?$", a) for a in args)):
        scan.floor("ask", "approval-source change: `git remote %s` changes where the base branch "
                          "(and so every owner approval) comes from" % " ".join(operands(args)[:2]))
    elif sub == "config" and config_change(args):
        name, value = config_change(args)
        if name.lower().startswith("alias."):
            check_git_alias(value, [], scan, (), depth)
        m = re.match(r"^remote\.(.+)\.(\w+)$", name, re.I)
        if m and m.group(1) != "origin":  # another remote matters when it writes outside its own refs
            dest = value.rsplit(":", 1)[-1]
            risky = m.group(2).lower() in ("fetch", "push") and not dest.startswith("refs/remotes/%s/" % m.group(1)) and \
                writes_tracking_ref(dest, m.group(2).lower() == "push")
        else:
            risky = not name or GIT_SOURCE.match(name)
        if risky:
            scan.floor("ask", "approval-source change: `git config %s` can change where the base branch (and so "
                              "every owner approval) comes from" % (name or "--edit"))
    return sub


def check_gh(toks, scan, assigns):
    """gh commands that rename origin or add a remote to this clone."""
    ops = operands(toks[1:], {"-R", "--repo", "--hostname"})[:2]
    def has(names):
        return any(re.match(r"^(%s)(=(?!(false|f|0)$)|$)" % names, t, re.I) for t in toks)
    if ops == ["repo", "new"]:
        ops = ["repo", "create"]
    if ops in (["repo", "fork"], ["repo", "rename"], ["repo", "create"]) and (
            "--xargs" in assigns or ops[1] == "rename" or ops[1] == "fork" and has("--remote") or
            ops[1] == "create" and (has("--source|--remote") or any(re.match(r"^-c?[sr]", t) for t in toks))):
        scan.floor("ask", "approval-source change: `gh %s` can change what origin points to, which is where the base "
                          "branch (and so every owner approval) comes from" % " ".join(ops))


def check_git_alias(value, args, scan, assigns, depth):
    """Judge what a git alias runs: shell code after !, a git command otherwise."""
    if value.startswith("!") or depth > MAX_DEPTH:
        packages_from_bash(value[1:] + " " + " ".join(shlex.quote(a) for a in args), scan, depth + 1)
    else:
        check_git(["git"] + tokens_of(value) + args, scan, assigns, depth + 1)


def shell_code(toks):
    """What a POSIX shell runs: ("code", text) for -c (also -lc, -xec), else
    ("stdin", None) when it reads its script from stdin, else ("file", None)."""
    has_c = has_s = False
    i, args = 1, toks[1:]
    while i < len(toks):
        t = toks[i]
        if t == "--":
            i += 1
            break
        if not re.match(r"^[-+]\S", t):
            break
        if t.startswith("--"):
            i += 2 if t in ("--rcfile", "--init-file", "--emulate") else 1
            continue
        has_c = has_c or "c" in t[1:] and t[0] == "-"
        has_s = has_s or "s" in t[1:] and t[0] == "-"
        i += 2 if re.search(r"[oO]", t) else 1
    rest = toks[i:]
    if has_c:
        return "code", rest[0] if rest else ""
    if has_s or not rest or rest[0] in ("-", "/dev/stdin", "/dev/fd/63"):
        return "stdin", None
    if "-c" in toks:  # an option this parser doesn't know stood in the way
        return "code", (toks[toks.index("-c") + 1:] or [""])[0]
    return "file", None


# PowerShell takes an en dash, an em dash or a horizontal bar for a hyphen, and its own switches take two.
PS_SWITCH = re.compile(r"\s*[-/\u2013-\u2015][-\u2013-\u2015]?([A-Za-z]*)")
# Its own switches that take a value. Each can be cut short; the short names below aren't the start of one.
PS_VALUES = ("executionpolicy", "windowstyle", "inputformat", "outputformat", "version", "workingdirectory",
             "settingsfile", "psconsolefile", "custompipename", "configurationname", "configurationfile",
             "encodedarguments", "token", "utctimestamp")
PS_SHORT = {"ep", "wd", "of", "if", "ea"}


def windows_shell_code(toks):
    """The same for `cmd /c ...` and `powershell -Command ...`. An
    -EncodedCommand is ("encoded", None): decoded code is never readable here."""
    args = toks[1:]
    if toks[0] == "cmd":
        for i, a in enumerate(args):
            if re.match(r"^/+[ckr]$", a, re.I):
                return "code", " ".join(args[i + 1:]).replace("^", "")
            glued = re.match(r"^/+(?:[a-z](?::\w+)?/+)*[ckr](.*)$", a, re.I | re.S)
            if glued:  # /c"dir", /s/c dir
                return "glued", " ".join([glued.group(1)] + args[i + 1:]).replace("^", "")
        return ("stdin", None) if not args else ("file", None)
    return powershell_call(args)[:2]


def powershell_call(args):
    """(how, body) of a `powershell` or `pwsh` call, and the folders its -WorkingDirectory names."""
    folders, i = [], 0
    while i < len(args):
        found = PS_SWITCH.match(args[i])
        if not found:
            return "code", " ".join(args[i:]), folders  # Windows PowerShell runs it as a command
        name, after, i = found.group(1).lower(), args[i][found.end():].strip(), i + 1
        value = args[i] if i < len(args) else ""
        if name and "encodedcommand".startswith(name) or name == "ec":
            return "encoded", None, folders
        if re.search(r"[\s;|&]", after):  # "-x; npm ci" in quotes is no switch, but a command as well
            return "code", " ".join(args[i - 1:]) + "\n" + " ".join(args[i:]), folders
        if name and "command".startswith(name):
            return ("stdin", None, folders) if value == "-" else ("code", " ".join(args[i:]), folders)
        if name and "file".startswith(name):
            return ("stdin" if value == "-" else "file"), None, folders
        if after or not (name in PS_SHORT or name and any(v.startswith(name) for v in PS_VALUES)):
            continue
        # -i is -InputFormat in Windows PowerShell and -Interactive, which takes no value, in pwsh.
        switch = re.match(r"\s*[-/\u2013-\u2015]" if name in ("i", "in") else r"\s*[-\u2013-\u2015]", value)
        if name == "wd" or name.startswith("wo"):
            folders.append("" if switch else value)
        if not switch:
            i += 1
    return "stdin", None, folders


def powershell_text(cmd):
    """PowerShell (or cmd) text in the shape the POSIX parser reads: backtick is
    an escape or a line continuation there, and a backslash only separates paths."""
    cmd = re.sub(r"<#|#>", "\n", cmd)  # a block comment's text is scanned too, so none can hide a command
    return re.sub(r"`(.)", r"\1", re.sub(r"`\r?\n", " ", cmd)).replace("\\", "/")


def split_here_strings(cmd):
    """(PowerShell text without @'...'@ and @"..."@ bodies, the bodies)."""
    bodies, out, i = [], [], 0
    opening = re.compile(r"@(['\"])[ \t]*\r?\n")
    while True:
        m = opening.search(cmd, i)
        end = cmd.find("\n%s@" % m.group(1), m.end() - 1) if m else -1
        if end < 0:
            return "".join(out) + cmd[i:], bodies
        out.append(cmd[i:m.start()] + "''")
        bodies.append(cmd[m.end():end])
        i = end + 3


PS_RISKY = re.compile(r"(?<![\w./-])(?:g?find|rg|ag|bat|git|less|more|view|jq|yq|[gmn]?awk|g?sed)(?:\.exe)?(?=\s)", re.I)
PS_SORT = re.compile(r"(?<![\w./-])g?sort(?:\.exe)?(?=\s)", re.I)
PS_AT = re.compile(r"(?<![\w.+-])@")  # the one in me@example.com is plain text
PS_RUNS_TEXT = re.compile(r"\b(iex|invoke-expression)\b|\[scriptblock\]::create|\binvokescript\b", re.I)
PS_FETCHES = re.compile(r"\b(iwr|irm|curl|wget|invoke-webrequest|invoke-restmethod|start-bitstransfer)\b"
                        r"|\.download(string|data|file)\b|frombase64string", re.I)


def ps_built(text):
    """Is a program with a risky option next to a value PowerShell works out first: find x ('-delete') or find x @more?"""
    for m in re.finditer(r"([^\n;|&(){}]+)([({]?)", text):
        part, opens = m.groups()
        first = PS_RISKY.search(part)
        if first and (opens or PS_AT.search(part, first.end())) or opens == "(" and PS_SORT.search(part):
            return True
    return False


def _kind_of(toks, depth=0, cache={}):
    key = (tuple(toks), depth)
    if key not in cache:
        cache[key] = _kind(toks, depth)
    return cache[key]


def _kind(toks, depth):
    """fetch | decode | code-from-stdin | None, for remote/decoded execution."""
    if not toks:
        return None
    for words in wrapped_commands(toks) if depth < MAX_DEPTH else ():  # uv run python -
        kind = _kind_of(strip_prefix(words)[0], depth + 1)
        if kind:
            return kind
    if toks[:2] == ["uv", "run"] and "-" in first_operands(toks[2:], RUNNER_VALUE_FLAGS | RUNNER_PKG_FLAGS["pypi"]):
        return "code-from-stdin"
    c = toks[0]
    if c in FETCHERS:
        return "fetch"
    if c in ("base64", "base32") and any(t in ("-d", "--decode", "-D") or re.match(r"^-\w*d", t) for t in toks[1:]):
        return "decode"
    if c == "openssl" and ("-d" in toks or "base64" in toks and "-d" in toks):
        return "decode"
    if c == "xxd" and "-r" in toks or c in ("uudecode", "gunzip", "zcat"):
        return "decode"
    if c in SHELLS:
        return "code-from-stdin" if shell_code(toks)[0] == "stdin" else None
    if c in ("powershell", "pwsh", "cmd"):
        return "code-from-stdin" if windows_shell_code(toks)[0] == "stdin" else None
    if c in INTERPRETERS:
        args = toks[1:]
        if c in ("eval", "iex", "invoke-expression", "source", "."):
            return "code-from-stdin" if not args or args in (["/dev/stdin"], ["-"]) or "/dev/fd/63" in args else None
        if any(a in ("-c", "-m", "-e", "--eval", "-p", "--print", "-Command", "-command") for a in args):
            return None  # the code is in argv; stdin is data
        pos = [a for a in args if not a.startswith("-") or a == "-"]
        if not pos or pos[0] in ("-", "/dev/stdin", "/dev/fd/63") or "-s" in args:
            return "code-from-stdin"
    return None


def simple(text):
    """(words, inline assignments, redirects) of one simple command."""
    words, redirs = split_redirects(tokens_of(text))
    toks, assigns = strip_prefix(words)
    return toks, assigns, redirs


def simple_part(text, nested):
    """simple() for one part of shell_parts(): `name=$(...)` alone is an assignment, not a command named by the
    substitution's second word."""
    whole = re.match(r"""^\s*([A-Za-z_]\w*=)("?)\$\(""", text) if len(nested) == 1 else None
    if whole and text.strip() == whole.group(0).strip() + nested[0] + ")" + whole.group(2):
        return [], [whole.group(1) + "$()"], []
    return simple(text)


def whole_words(marked, held, later):
    """simple() for a command of state["whole"], in which each substitution is one word or a part of one, as it is for the
    shell: (text, all bodies, words, assignments, redirects, the bodies whose output it runs, is it a later part of a
    pipeline)."""
    def fill(word):
        return HELD.sub(lambda m: held[ord(m.group()) - 0xf0000][0], word)
    toks, assigns, redirs = simple(marked)
    runs = [body for word in code_words(toks, redirs) for m in HELD.finditer(word) for body in held[ord(m.group()) - 0xf0000][1]]
    toks = [cmd_name(fill(t)) if not i and HELD.search(t) else fill(t) for i, t in enumerate(toks)]
    return (fill(marked), [body for _, bodies in held for body in bodies], toks, [fill(a) for a in assigns],
            [(op, fill(t)) for op, t in redirs], runs, later)


def code_words(toks, redirs):
    """The words of a command that may hold code it runs. A script gets the words after its own name as data."""
    if not toks or not (toks[0] in INTERPRETERS or HELD.match(toks[0])):
        return []
    words = toks + [t for _, t in redirs]
    if toks[0] in ("eval", "iex", "invoke-expression", "source", ".") or toks[0] in SHELLS and shell_code(toks)[0] != "file":
        return words
    for i, t in enumerate(toks[1:], 1):
        if HELD.search(t) or toks[0] not in SHELLS and re.match(r"^(-\w*[ceEp]|--(eval|print)|-command)$", t) or (
                toks[0] == "php" and re.match(r"^-\w*r$", t)):
            return words
        if toks[0] not in SHELLS and toks[i - 1] in ("-r", "--require", "--import"):  # node -r dotenv/config
            continue
        if not t.startswith("-") and re.search(r"[./\\]", t) or toks[i - 1] == "-m":
            return toks[:i]
    return words


# What whole_words() leaves of the other pieces of a command that was split inside $((...)) or ${...}.
NOTHING = ("", [], [], [], [], [], False)


def readings(cmd, powershell=False, state=None, words=simple):
    """shell_parts() with the words of each command: the pipelines, and those of whole_words() that read differently, by
    (pipeline, command)."""
    state = {} if state is None else state
    pipes = [[(text, nested) + (words(text, nested) if words is simple_part else words(text)) for text, nested in pipe]
             for pipe in shell_parts(cmd, powershell, state)]
    again = {(i, n): whole_words(*found) for (i, n), found in state["whole"].items()}
    again = {at: found for at, found in again.items() if found[2:5] != pipes[at[0]][at[1]][2:]}
    return pipes, {**dict.fromkeys(state["split"], NOTHING), **again}


def with_whole(pipes, whole):
    """The pipelines as readings() gives them, with the words of whole_words() where there are any."""
    return [[whole.get((i, n), part)[:5] for n, part in enumerate(parsed)] for i, parsed in enumerate(pipes)] if whole else pipes


def reading_pipes(others, whole, exact):
    """only_reads() for each pipeline of with_whole(). The pieces of a command that $((...)) split stand in more than one:
    those are one pipeline."""
    out, joined = [], []
    for i, parsed in enumerate(others):
        joined.append(parsed)
        if whole.get((i, len(parsed) - 1)) is not NOTHING or i + 1 == len(others):
            out += [only_reads(list(itertools.chain(*joined)), exact)] * len(joined)
            joined = []
    return out


def _has_fetch_or_decode(body, depth):
    return fetches(body, depth, ESCAPES[0])


@functools.lru_cache(maxsize=4096)
def fetches(body, depth, _):
    """Does a substitution download or decode? Each level around it asks, so the answer is kept for each reading of `$'...'`."""
    if depth > MAX_DEPTH:
        return True
    pipes, whole = readings(split_heredocs(body)[0])
    return any(_kind_of(part[2]) in ("fetch", "decode") for part in whole.values()) or any(
        _kind_of(toks) in ("fetch", "decode") or any(_has_fetch_or_decode(b, depth + 1) for b in nested)
        for pipe in pipes for _, nested, toks, _, _ in pipe)


def uploads(toks, redirs, piped):
    """True when a command sends local data out: a file or stdin as a request
    body or upload (heuristic; the real control is the sandbox's network)."""
    c, args = toks[0], toks[1:]
    if c in ("nc", "ncat") and any(op.endswith("<") for op, _ in redirs):
        return True
    if c in ("curl", "wget", "nc", "ncat", "socat") and piped:
        return True
    if c not in ("curl", "wget"):
        return False
    for i, a in enumerate(args):
        flag, eq, val = a.partition("=") if a.startswith("--") else (a, "", "")
        val = val if eq else (args[i + 1] if i + 1 < len(args) else "")
        if flag in ("--upload-file", "--post-file", "--body-file") or re.match(r"^-\w*T", a) and c == "curl":
            return True
        if flag.startswith("--data") and val.startswith("@") or flag == "--form" and re.search(r"=[@<]", val):
            return True
        m = re.match(r"^-\w*?([dF])(.*)$", a) if c == "curl" and not a.startswith("--") else None
        if m:
            v = m.group(2) or (args[i + 1] if i + 1 < len(args) else "")
            if m.group(1) == "d" and v.startswith("@") or m.group(1) == "F" and re.search(r"=[@<]", v):
                return True
    return False


def all_pipes(cmd, depth=0):
    """Every pipeline in the text, those inside substitutions included:
    [(text, words, redirects)] each."""
    pipes, whole = readings(cmd) if depth <= MAX_DEPTH else ([], {})
    for i, (pipe, other) in enumerate(zip(pipes, with_whole(pipes, whole))):
        for parsed in (pipe, other) if any((i, n) in whole for n in range(len(pipe))) else (pipe,):
            yield [(text, toks, redirs) for text, _, toks, _, redirs in parsed]
        for body in [b for _, nested, _, _, _ in pipe for b in nested]:
            yield from all_pipes(split_heredocs(body)[0], depth + 1)


def names_file(name, words):
    """Is the file `name` in these words, once quotes and escapes are gone?"""
    return any(name in w for w in words)


def fits(parts, name):
    """Does `name` consist of these parts, in order, with anything between them?
    Linear, unlike a pattern with many .* in it."""
    if len(parts) == 1:
        return name == parts[0]
    if len(name) < len(parts[0]) + len(parts[-1]) or not name.startswith(parts[0]) or not name.endswith(parts[-1]):
        return False
    at, end = len(parts[0]), len(name) - len(parts[-1])
    for part in parts[1:-1]:
        at = name.find(part, at, end)
        if at < 0:
            return False
        at += len(part)
    return True


def name_shape(word):
    """A file name as its fixed parts, with anything possible between them."""
    for w in (OUTSIDE, FILLED):
        word = word.replace(w, FILLED)
    return tuple(re.split(r"[\\/]", GLOB.sub(FILLED, word.lower()))[-1].split(FILLED))


def may_meet(one, two):
    """Can two name shapes stand for the same name?"""
    if len(one) == 1 or len(two) == 1:
        return fits(one, two[0]) if len(two) == 1 else fits(two, one[0])
    return all(a.startswith(b) or b.startswith(a) for a, b in [(one[0], two[0]), (one[-1][::-1], two[-1][::-1])])


def listed_names(toks):
    """The name patterns that every file this command lists must match, if they are sure."""
    if toks[:1] == ["ls"] and any(re.match(r"^(-I|--ignore|--hide)", w) for w in toks):
        return []
    if toks[:1] == ["find"] and not {"!", "-not", "-o", "-or", ",", "-prune"} & set(toks):
        return [v.lower() for t, v in zip(toks, toks[1:]) if t in ("-name", "-iname")]
    listed = [w for t, w in zip(toks[1:], toks[2:]) if not w.startswith(("-", ":!", ":^", ":(exclude)")) and not re.match(
        r"^(-\w*[xX]|--exclude|--exclude-from|--exclude-per-directory)$", t)] if toks[:2] == ["git", "ls-files"] else \
        operands(toks[1:]) if toks[:1] == ["ls"] else []
    names = [re.split(r"[\\/]", w)[-1].lower() for w in listed]
    sure = not any(w.startswith(":") for w in listed) and all("*" in n and os.path.splitext(n)[1] and (toks[0] != "ls" or os.path.splitext(n)[1] in SCRIPT_EXT) for n in names)
    return names if sure else []


@functools.lru_cache(maxsize=4096)
def values(said, name):
    """What a variable can hold, as far as the commands `said` tell: plain text
    (FILLED where a command's output goes), OUTSIDE when only the environment can
    set it, None when it can't be told."""
    used = {n for n in re.findall(r"\$(?:\{=?)?(\w+)", said) if n.lower() == name.lower()}
    name = used.pop() if len(used) == 1 else name  # a command's first word comes in small letters
    if used or not re.match(r"^[a-z]\w*$", name, re.I) or name.upper() in ("REPLY", "MAPFILE", "COPROC") or re.search(
            r"\$\{%s:?=|\b(?:read|mapfile|readarray|getopts|let|select|printf\s+-v|(?:declare|local|typeset)\s+-\w*n)\b"
            r"[^\n;|&]*(?<![\w$-])%s\b|\(\([^\n)]*(?<![\w$])%s\b" % (name, name, name), said):
        return None
    out = []
    loops = re.findall(r"\bfor\s+%s\b(?:\s+in\s+([^\n;]*))?" % name, said)
    for v in loops:
        inner = re.match(r"^\$\(([^()$`\\|&;]*)\)\s*$", v)
        found = listed_names([w.strip("\"'") for w in inner.group(1).split()]) if inner else []
        out += found or v.replace('"', "").replace("'", "").split() or [FILLED]
    sets = re.findall(r"(?:^|[\s;&|'\"(])%s=((?:\"[^\"]*\"|'[^']*'|\$\([^()]*\)|[^\s;&|\"'])*)" % name, said, re.M)
    if len(sets) != len(re.findall(r"(?<![\w$-])%s(?:\[[^\]\n]*\])?\+?=" % name, said)):
        return None
    for v in sets:
        v = re.sub(r"\$\((?:command -v|which) ([\w.-]+)\)", r"\1", re.sub("[\"']", "", v))
        out.append(re.sub(r"\$\([^()]*\)", FILLED, v))
    if any(re.search(r"[\\`(){}]", re.sub(r"\$\{\w+(:?-[\w./ -]*)?\}", "", w)) for w in out):
        return None
    return tuple(out) if loops or sets else (OUTSIDE,)


@functools.lru_cache(maxsize=4096)
def spellings(said, word, depth=0):
    """The word with its variables filled in, every way these commands allow."""
    m = VARIABLE.search(word)
    if not m:
        return (word,)
    if depth > 3:
        return (VARIABLE.sub(FILLED, word),)
    found = values(said, m.group(1) or m.group(3))
    if found is None or len(found) > (4 if depth else 40):
        found = (FILLED,)
    if m.group(2):  # ${PYTHON:-python3}
        found += (m.group(2),)
    return tuple(w for v in found for w in spellings(said, word[:m.start()] + v + word[m.end():], depth + 1))


def braces(word):
    """s.{txt,sh} as the words the shell makes of it; a word with too many is left alone."""
    words = [word]
    while len(words) < 100:
        m = re.search(r"(?<!\$)\{([^{}\s]*,[^{}\s]*)\}", words[0])
        if not m:
            return words
        words = [w[:m.start()] + part + w[m.end():] for w in words for m in [re.search(r"(?<!\$)\{([^{}\s]*,[^{}\s]*)\}", w)] if m
                 for part in m.group(1).split(",")]
    return [word]


def changed_names(name, how):
    """The names that `how` ("${f%.tpl}", "$(echo "$f" | sed s/.tpl//)") can make of a
    file's name: a part of it, or with one text replaced. Any name when it does more."""
    part = r"\$\{\w+/[/#%]?([\w.-]+)/([\w./-]*)\}"
    script = r"\bs([/|#,:])\^?((?:\\.|(?!\1)[\w./-])+)\$?\1((?:(?!\1)[\w./-])*)\1g?"
    swaps = re.findall(part, how) + [(re.sub(r"\\", "", old), new) for _, old, new in re.findall(script, how)]
    one = r"\btr (?:-s )?([\"']?)(.)\1 ([\"']?)(.)\3(?=[\s)`|\"'])|\btr ([\"']?)(?:A-Z|\[:upper:\]|a-z|\[:lower:\])\5 ([\"']?)(?:A-Z|\[:upper:\]|a-z|\[:lower:\])\6"
    swaps += [(m.group(2), m.group(4)) for m in re.finditer(one, how) if m.group(2)]
    how = re.sub(one, "echo", how)
    rest = re.sub(script, "", re.sub(part, "", how))
    used = set(re.findall(r"(?:\$\(|`(?=[^`]*`)|\|)\s*(\w+)", rest))
    if re.search(r"\$\{\w+/|\bsed\b[^|)`]*[{}$^*\[]", rest) or len(swaps) > 4 or used - {"basename", "dirname", "mktemp", "pwd", "date", "echo", "printf", "cut", "sed"}:
        return {"*"}
    names = {name}
    for old, new in swaps:
        old, new = (re.split(r"[\\/]", w.lower())[-1] for w in (old, new))  # s|^docs/|site/|
        names |= {w for n in names for w in (n.replace(old, new), n.replace(old, new, 1), new.join(n.rsplit(old, 1)))} if old else {new + n for n in names}
    starts = {n: [0] + [m.end() for m in re.finditer(r"[._-]", n)][:8] for n in names}
    return {n[i:j] for n in names for i in starts[n] for j in range(i + 1, min(len(n), i + 60) + 1)}



def joined(toks):
    """The words, with an unquoted $(basename $f .tpl) as one word."""
    out = []
    for t in toks:
        if out and (out[-1].count("(") > out[-1].count(")") and "$(" in out[-1] or out[-1].count("`") % 2):
            out[-1] += " " + t
        else:
            out.append(t)
    return out


def filled_pipes(everything, said):
    """The pipelines, with a command that a variable names written out: CMD="npm test"; $CMD."""
    def ways(text, toks, redirs):
        toks = [x for t in toks for x in (braces(t) if "{" in t and t in text.split() else [t])]
        only_sets = re.match(r"^[\s({!]*(?:(?:if|then|while|until|do|else|elif)\s+)?\w+\+?=\"?\$\(", text)
        if only_sets and not text[_balanced(text, only_sets.end())[1]:].strip("\"; \t\n"):
            return [(text, [], redirs)]  # F=$(dirname $(which x)): what is inside comes as commands of its own
        if re.match(r"^[\s({!]*(?:(?:if|then|while|until|do|else|elif)\s+)?\w+\+?=\"?`[^`]*`\"?\s*$", text):
            return [(text, [], redirs)]
        found = re.match(r"^(?:\$\(|`)(?:command -v|which) ([\w.-]+)[)`] ?(.*)$", " ".join(toks), re.S)
        if found:  # $(command -v sh) file
            return [(text, [cmd_name(found.group(1))] + found.group(2).split(), redirs)]
        if not any("$" in t for t in toks):
            return [(text, toks, redirs)]
        out = []
        for w in spellings(said, toks[0]) if toks[0].startswith("$") else [toks[0]]:
            args = []
            for t in toks[1:]:  # bash $FLAGS file
                one = spellings(said, t) if t.startswith("$") else ()
                shells = [w for w in one if w.split() and cmd_name(w.split()[0]) in SHELLS]
                plain = (shells or one)[0].split() if shells or len(one) == 1 and one[0].split() else [t]
                args += plain if plain[0].startswith("-") and toks[0] in SHELLS or cmd_name(plain[0]) in SHELLS else [t]
            words = w.split()
            sure = words and not (FILLED in re.split(r"[\\/]", words[0])[-1] or OUTSIDE in re.split(r"[\\/]", words[0])[-1])
            out.append((text, strip_prefix(words + args)[0] if sure else [toks[0]] + args, redirs))
        return out
    out = []
    for p in everything:
        stages = [ways(*stage) for stage in p]
        out += [[w[min(k, len(w) - 1)] for w in stages] for k in range(max([len(w) for w in stages] or [0]))]
    return out


def runs_nothing(toks):
    """bash -n, node --test, python3 --version: these don't run what is on stdin.
    Only for text stored in the same call; downloaded code gets no such benefit."""
    if not toks:
        return False
    c, flags = toks[0], list(itertools.takewhile(lambda w: w.startswith("-") and w not in ("-", "--"), toks[1:]))
    if c in SHELLS:
        if toks[1:] in (["--version"], ["--help"]):
            return True
        flags = list(itertools.takewhile(lambda w: re.match(r"^-[a-z]+$", w) and not re.search(r"[csi]", w), flags))
        return any("n" in w for w in flags) and not any(w.startswith("+") or re.match(r"^-\w*i", w) for w in toks[1:])
    return c in INTERPRETERS and (toks[1:] in (["--version"], ["--help"], ["-V"], ["-VV"], ["-h"]) or
                                  toks[1:] == ["-v"] and not c.startswith("py") or c == "node" and "--test" in flags)


def shells_in(toks):
    """The shells this command starts itself or behind wrappers the guard knows."""
    return [["sh"] + c[1:] if c[0] not in SHELLS else c for c in commands_in(toks)
            if c[0] in SHELLS or re.match(r"^\$\{?(shell|bash)\b", c[0])]


def reads_code(toks):
    """Does this command run what it reads on stdin?"""
    return (_kind_of(toks) == "code-from-stdin" or any(shell_code(c)[0] == "stdin" for c in shells_in(toks))) and \
        not any(runs_nothing(c) for c in commands_in(toks) + shells_in(toks))


def shell_calls(toks):
    """The shells a command starts: itself, behind wrappers it knows, and after
    ones it doesn't (docker exec app sh -c ..., su app -c ...)."""
    out = shells_in(toks)
    code = [v for t, v in zip(toks, toks[1:]) if t in ("-c", "--call", "--command")] if toks[0] in TAKES_CODE else \
        toks[1:2] if toks[0] == "trap" else []
    out += [["sh", "-c", body] for body in code]
    if toks[0] in ASSISTANTS and not {"mcp", "sandbox"} & set(toks):
        return out
    for i, w in enumerate(toks[1:], 1):
        call = [cmd_name(w)] + toks[i + 1:]
        option_value = re.match(r"^(--(?!(?:command|cmd|exec|run)$).|-l$)", toks[i - 1]) and toks[0] not in CONTAINERS | TAKES_CODE and \
            not re.match(r"^-[a-z]*[cs]$", "".join(call[1:2]))  # --lang bash, but --command bash -c ...
        if call[0] in SHELLS and not option_value and call not in out:
            out.append(call)
    return out


def script_of(c):
    """The word a shell takes as its script file, in a list, or []."""
    return [w for i, w in enumerate(c) if i and not w.startswith(("-", "+")) and
            not re.match(r"^([-+]\w*[oO]|--rcfile|--init-file)$", c[i - 1])][:1]


def commands_in(toks):
    """This command and those it starts: behind wrappers, one after another,
    and after find's -exec."""
    out = []
    todo = [toks]
    while todo:
        toks = todo.pop()
        if toks and toks not in out:
            out.append(toks)
            inner = [toks[i + 1:] for i, t in enumerate(toks) if t in FIND_EXEC] if toks[0] in ("find", "fd", "gfind") else []
            inner = [w if toks[0] != "fd" or any("{" in t for t in w) else w + ["{}"] for w in inner]
            todo += [strip_prefix(words)[0] for words in inner + wrapped_commands(toks)]
    return out


# Settings that name a program, and those of git that only hold a value.
RUNS_SETTING = re.compile(r"(PAGER|EDITOR|VISUAL|BROWSER|[RS]SH|SSH_COMMAND|ASKPASS|EXTERNAL_DIFF)$|^LESS(OPEN|CLOSE)$|^(BASH_)?ENV$|"
                          r"^PROMPT_COMMAND$")
GIT_VALUES = re.compile(r"^(-c)?(user|author|committer|commit|advice|color)\.", re.I)
# What starts another program in awk: these anywhere, a pipe after a print. And the sed commands that do.
AWK_STARTS = re.compile(r"\bsystem\s*\(|(?<!\|)\|&?\s*getline\b")
# In awk "a|b", /a|b/ and /[/|]/ are text. A / starts a pattern where no value came before it; one that doesn't end stays.
_AWK_SET = r"\[\^?\]?(?:\[:\w{1,9}:\]|\\.|[^\]\\\n]){0,99}\]"
AWK_TEXT = re.compile(r'\\.|"(?:\\.|[^"\\\n])*"|((?:^|[({\[},;:?!~&|=<>*%^\n]|(?<![-+])[-+]|\b(?:printf?|return|case|else|do|in)\b)'
                      r'(?:[ \t]|\\\n)*)/(?:\\.|(?=(' + _AWK_SET + r'))\2|(?!' + _AWK_SET + r')[^/\\\n])*(/?)', re.S)
AWK_PIPE = re.compile(r"(?<!\|)\|(?!\|)&?\s*[\"\w($]")
SED_STARTS = re.compile(r"^(?:" + _SED_ADDR + r"(?:\s*,\s*" + _SED_ADDR + r")?)?\s*(?:!\s*)?(?:e(?:\s|$)|"
                        r"s(?P<d>[^\\\n\w\s])(?:\\.|(?!(?P=d))[^\\])*(?P=d)(?:\\.|(?!(?P=d))[^\\])*(?P=d)[gpiImM0-9]*e)", re.S)


def git_code(toks):
    """What git may run as a command: the values of its settings, and what some subcommands are given to run."""
    sub, args = git_subcommand(toks)
    settings = [w.partition("=")[::2] for w in toks[1:len(toks) - len(args)] if "=" in w]
    if sub == "config":
        settings += [(k, v) for k, v in zip(args, args[1:]) if "." in k and not k.startswith("-")]
    out = [value.lstrip("!") for name, value in settings if not GIT_VALUES.match(name)]
    start = {"bisect": "run", "submodule": "foreach"}.get(sub)
    if start in args:
        rest = args[args.index(start) + 1:]
        out.append(rest[0] if len(rest) == 1 else " ".join(map(shlex.quote, rest)))
    if sub in ("rebase", "difftool"):  # -x CMD, --exec=CMD, --extcmd CMD
        for word, after in zip(args, args[1:] + [""]):
            m = re.match(r"^(?:-\w*?x|--ex\w*(=)?)(.*)$", word, re.S)
            out += [m.group(2) if m.group(1) or m.group(2) else after] if m else []
    return out + (args if sub == "filter-branch" else [])


def starts_programs(toks):
    """Can this reader, filter or git command start a program that its own words name?"""
    if toks[0] in ("awk", "gawk", "mawk", "nawk"):
        progs = [AWK_TEXT.sub(lambda m: m.group() if m.group()[0] == "\\" or m.group(3) == "" else (m.group(1) or "") + '""', w)
                 for w in toks[1:]]
        return any(AWK_STARTS.search(p) for p in progs) or any(
            m and AWK_PIPE.search(part, m.end()) for p in progs for part in re.split(r"[;}\n]", p) for m in [AWK_PRINT.search(part)])
    if toks[0] in ("sed", "gsed"):
        return any(SED_STARTS.match(part.strip()) for w in toks[1:] for script in [re.sub(r"^(-e|--expression=)", "", w)]
                   for part in [script] + re.split(r"[;\n]", script))
    return git_runs_program(git_subcommand(toks)[0], toks) if toks[0] == "git" else runs_program(toks)


def settings_given(text, toks):
    """The words in front of a command, and the ones that export and local set."""
    return simple(text)[1] + (toks[1:] if toks[:1] in (["export"], ["local"]) else [])


def may_run(head, everything):
    """Can the text of a heredoc opened on the line `head` run as commands? Yes,
    unless that line only stores or shows it and nothing else in the same call
    (`everything`: its pipelines) runs the file or variable it ends up in."""
    def opens(redirs):
        return any("<<" in op and op != "<<<" for op, _ in redirs)

    def base(path):
        return re.split(r"[\\/]", path)[-1]

    def may_be_stored(word, marks=(), names=(), command=False):
        """Can this word, once filled in, name one of the stored files?"""
        if base(word) in bases:
            return True
        limited = any(m in word for m in marks) or re.search(r"\$\{?[\d@*]", word)
        for m in marks:
            word = word.replace(m, FILLED)
        for w in spellings(said, word):
            if command and w == OUTSIDE:  # "$PYTHON" -m pytest
                continue
            if command and len(w.split()) > 1 and SHELLS & {cmd_name(t) for t in w.split()}:
                return True
            for shape in {name_shape(t) for t in [w] + re.sub(r"\$\([^()]*\)", FILLED, w).split()}:
                if any(may_meet(shape, b) and (not names or not limited or any(may_meet(name_shape(n), b) for n in names))
                       for b in stored):
                    return True
        return False

    def runs_stored(c, marks, names, words, fed, depth=0):
        """Does this command run a stored file: as its own name, as the script of a
        shell, or through the code a shell or eval is given? `words` are those of
        its pipeline, `fed` those that can name what it reads."""
        if may_be_stored(c[0], marks, names, command=True):
            return True
        if c[0] in ("source", "."):
            return any(may_be_stored(w, marks, names) for w in c[1:2])
        if c[0] == "eval":
            inside = " ".join(c[1:]).replace("$(", "", 1)
            spelled = spellings(said, inside)
            return any(GLOB.search(w) or any(names_file(b, [w]) for b in bases) for w in spelled)
        if c[0] not in SHELLS or runs_nothing(c):
            return False
        how, body = shell_code(c)
        if how == "stdin":
            return "/dev/fd/63" in fed or any(names_file(b, words) for b in bases) or any(may_be_stored(w) for w in fed if not re.search(r"\s", w))
        if how == "file":
            return any(may_be_stored(w, marks, names) for w in script_of(c))
        if any(b in body for b in bases) and (">" in body or any(
                toks and toks[0] not in SHOWS for p in all_pipes(body) for _, toks, _ in p)):
            return True
        for m in marks:
            body = body.replace(m, FILLED)
        unsure = GLOB.search(body) and may_be_stored(FILLED, (), names)
        return depth < MAX_DEPTH and any(
            unsure and reads_code(toks) or any(runs_stored(inner, [FILLED], names, words, fed, depth + 1) for inner in commands_in(toks))
            for p in all_pipes(body) for _, toks, _ in p if toks and toks[0] != "*")

    def may_run_data(text, toks, words):
        """Can this command do more with a data file than read, copy or store it, or give it to a script to read?"""
        if toks and toks[0] not in COPIES | NEVER_RUN:
            return not (toks[0] in CODE_RUNNERS and os.path.splitext((toks + [""])[1])[1].lower() in CODE_EXT) or runs_setting(text, toks, words)
        if not toks:  # sudo -s: a shell that runs what it reads
            given = split_redirects(tokens_of(text))[0]
            if any(cmd_name(w) in ("sudo", "doas") for w in given) and any(re.match(r"^(-\w*[si]|--(sh|lo))", w) for w in given):
                return True
        return bool(toks) and (starts_programs(toks) or toks[0] == "git" and any(
            runs_stored(c, (), (), words, ()) for code in git_code(toks) for c in calls_in(code))) or runs_setting(text, toks, words)

    def calls_in(code):
        return [c for p in all_pipes(code) for _, toks, _ in p if toks for c in commands_in(toks)]

    def runs_setting(text, toks, words):
        """Does a setting in this command name code that runs a stored file: PAGER="sh a.json" git log?"""
        given = settings_given(text, toks)
        for name, value in [w.partition("=")[::2] for w in given if ASSIGNMENT.match(w)]:
            program = RUNS_SETTING.search(name)
            if any((program or c[0] in SHELLS | {"eval", "source", "."}) and runs_stored(c, (), (), words if program else (), ())
                   for c in calls_in(value)):
                return True
        return False

    def found_names(toks, pipe):
        """The name patterns that the files reaching a placeholder must match, if they are sure."""
        if len(pipe) == 2 and re.search(r"\s-\w*a(\s|$)|--arg-file|<", pipe[1][0]):
            return []
        return listed_names(toks if toks[0] == "find" else pipe[0][1] if len(pipe) == 2 else [])
    built = {}  # how the name of a written file was put together: "${f%.tpl}", "$(basename "$f" .tpl)"

    def written(toks, redirs):
        """The files this command writes, with the variables whose value is known filled in."""
        out = []  # > $(basename $f .tpl): the rest of the name stands among the words
        redirs = [(op, t + " " + " ".join(toks) if re.match(r"^[^)`]*(\$\([^)]*|`[^`]*)$", t) else t) for op, t in redirs]
        for f in bash_write_targets(joined(toks) or [":"], redirs):
            known = spellings(said, f) if not re.search(r"\$\(|`", f) else [f]
            out += [f] if any(FILLED in base(w) or OUTSIDE in base(w) for w in known) else known
            if re.search(r"[$`]", f):
                built.update((base(w), f) for w in ([f] if f in out else known))
        return out
    opening = list(all_pipes(head))
    own = [p for p in opening if any(opens(redirs) for _, _, redirs in p)] or opening
    if any(toks and toks[0] not in HEREDOC_SINKS for p in own for _, toks, _ in p):
        return True
    if any(toks and toks[0] not in NEVER_RUN and "/dev/fd/63" in toks + [t for _, t in redirs]
           for p in opening for _, toks, redirs in p):  # make -f <(cat <<EOF ...)
        return True
    said = []
    read_again = any("<" in op for p in everything for _, toks, redirs in p if toks[:1] == ["done"] for op, _ in redirs)
    for p in everything:  # git ls-files '*.sh' | while read -r f: the same as a for loop
        loop = re.match(r"^\W*while\s+(?:IFS=\S*\s+)?read\s+(?:-r\s+)?(\w+)\s*$", p[1][0]) if len(p) == 2 else None
        names = listed_names(p[0][1]) if loop and not read_again else []
        said += ["for %s in %s" % (loop.group(1), " ".join(names))] if names else [text for text, _, _ in p]
    said = "\n".join(said)
    everything = filled_pipes(everything, said)
    commands = [(text, toks, redirs) for p in everything for text, toks, redirs in p]
    # An interpreter that reads a pipe, a group's input or <(...): what it gets can't be told apart.
    if any(reads_code(toks) and not opens(redirs) for text, toks, redirs in commands if not re.match(
            r"^[\s({!]*(?:(?:if|then|while|until|do|else|elif)\s[\s({!]*)?command\s+-[vV]\s", text)):
        return True
    closes_group = any(not toks and opens(redirs) for p in own for _, toks, redirs in p)  # { sh; } <<EOF
    continued = head.rstrip().endswith("|")
    files = [f for p in own + (everything if continued else []) for _, toks, redirs in p
             for f in written(toks, redirs)]
    groups = {"}", "done", "fi", "esac"}  # what ends a group, or calls one: { ...; } > file, f | tee file
    groups |= {toks[1] for _, toks, _ in commands if toks[:1] == ["function"] and len(toks) > 1}
    groups |= {p[0][1][0] for p, q in zip(everything, everything[1:])  # f() { ...; }
                  if len(p) == 1 and len(p[0][1]) == 1 and not p[0][2] and q and q[0][0].lstrip().startswith(("{", "("))}
    variable = any(toks[:1] == ["read"] for p in own for _, toks, _ in p) or \
        any(re.match(r"^(\w+ +(-\w+ +)*)?\w+\+?=.*(\$\(|`).*<<", text, re.S) for text, _, _ in commands)
    fed = any("/dev/fd/63" in [t for _, t in redirs] or opens(redirs) for _, toks, redirs in commands if toks[:1] == ["done"])
    names = {w for p in (everything if fed else own) for _, toks, _ in p if toks[:1] == ["read"] for w in operands(toks[1:])}
    names |= {m.group(1) for text, _, _ in commands for m in [re.match(r"^(?:\w+ +(?:-\w+ +)*)?(\w+)\+?=.*(?:\$\(|`).*<<", text, re.S)] if m}
    sets = [(m.group(1) or m.group(3), set(re.findall(r"\$\{?(\w+)", m.group(2) or m.group(4) or "")))
            for text, _, _ in commands for m in [SETS.match(text)] if m]
    sets += [(w, set(re.findall(r"\$\{?(\w+)", t))) for _, toks, redirs in commands if toks[:1] == ["read"]
             for op, t in redirs if "<<<" in op for w in operands(toks[1:])]
    grown = None
    while grown != len(names):  # T="$S" holds the text too
        grown = len(names)
        names |= {name for name, uses in sets if uses & names}
    used = re.compile(r"\$\{?(%s)\b" % "|".join(map(re.escape, sorted(names))) if names else r"(?!)", re.I)
    for text, toks, redirs in commands:
        if not toks or toks[0] in NEVER_RUN:
            continue
        if any("<<<" in op and used.search(t) for op, t in redirs) and (
                toks[0] in RUNS_ANY_FILE or any(shell_code(c)[0] == "stdin" for c in shell_calls(toks))):
            return True  # make -f - <<<"$S"
        if not used.search(text) and not (re.search(r"\$\(.*<<", text, re.S) and head.strip() in text):
            continue
        if toks[0] in RUNS_ANY_TEXT or any(used.match(c[0]) or c[0] == "eval" for c in commands_in(toks)):
            return True  # ssh host "$S", uv run $S
        if any(toks[0] in CONTAINERS or shell_code(c)[0] != "file" for c in shell_calls(toks)):
            return True  # docker exec app sh -c "$S" or "$(cat <<EOF ...)"
    if variable:  # echo "$S" > file
        files += [f for text, toks, redirs in commands if "$" in text for f in written(toks, redirs)]
    # The text stays in its own file: cat > file <<EOF. Otherwise a later group may print it too.
    kept = not continued and all(any(re.match(r"^(1|&)?>>?\|?$", op) and re.match(r"^(?!/dev/|/proc/)", t)
                                     for op, t in redirs) for p in own for _, _, redirs in p if opens(redirs))
    # while read -r l; do ...; done < s.txt, cat s.txt | while read -r l; do ...
    looped = [t for _, toks, redirs in commands if toks[:1] == ["done"] for op, t in redirs if op.endswith("<")]
    if "/dev/fd/63" in looped:  # done < <(ls *.tpl)
        looped += [w for _, toks, _ in commands for w in toks]
    looped += [w for p in everything for q in range(1, len(p)) if re.match(r"^\W*while\b.*\bread\b", p[q][0]) for c in p[:q] for w in c[1]]
    held = {}  # what a variable was read from: X=$(cat s.txt), mapfile -t L < s.txt
    for text, toks, redirs in commands:
        m = SETS.match(text)
        if m and re.search(r"\$\(|`", m.group(2) or m.group(4) or ""):
            held.setdefault(m.group(1) or m.group(3), []).extend(re.split(r"[\s\"'()`;|&<>]+", m.group(2) or m.group(4)))
        elif toks[:1] in (["read"], ["mapfile"], ["readarray"]):
            for name in re.findall(r"\w+", " ".join(toks[1:])):
                held.setdefault(name, []).extend([t for _, t in redirs] + looped)
        elif toks[:1] == ["for"] and re.search(r"\$\(|`", text):  # for f in $(ls *.tpl)
            held.setdefault(toks[1], []).extend(re.split(r"[\s\"'()`;|&<>]+", text.split(" in ", 1)[-1]))
    held = {name: list(dict.fromkeys(found)) for name, found in held.items()}
    more = True
    while more:  # Y="$X"
        more = False
        for name, uses in {(name, frozenset(uses)) for name, uses in sets if uses}:
            new = {w for v in uses for w in held.get(v, [])} - set(held.get(name, []))
            if new:
                held.setdefault(name, []).extend(new)
                more = True
    held = {name: {x for w in found if w for x in {w, *spellings(said, w)}} for name, found in held.items()}
    moves, before, shown, unsure = [], [], set(), False  # what each pipeline that writes a file can have read
    for p in everything:
        words = [] if any(opens(redirs) for _, _, redirs in p) else [w for _, toks, redirs in p for w in toks + [t for _, t in redirs]]
        printed = {t for _, toks, _ in p if toks[:1] in (["echo"], ["printf"]) for t in toks[1:]}  # text, not a file it reads
        targets = [f for _, toks, redirs in p for f in written(toks, redirs)]
        for _, toks, _ in p:
            if toks and toks[0] in SHELLS and shell_code(toks)[0] == "code":
                inner = [(t, r) for q in all_pipes(shell_code(toks)[1]) for _, t, r in q]
                words += [w for t, r in inner for w in t + [source for _, source in r]]
                targets += [f for t, r in inner for f in written(t, r)]
        spelled = {(w, x) for w in words if w not in printed for x in spellings(said, w) if not re.search(r"\s", x)}
        shapes = {name_shape(x) for w, x in spelled if x != w or FILLED in x or re.search(r"[*?\[]", x)}
        sure = {name_shape(x) for w, x in spelled if FILLED not in x and OUTSIDE not in x and (x != w or re.search(r"[*?\[]", x))}
        uses = {v for w in words if w not in targets for v in re.findall(r"\$\{?(\w+)", w)}
        inside = [w for v in uses for w in held.get(v, []) if w]
        if inside and targets:  # echo "$X" > file
            moves.append((inside, {name_shape(x) for w in inside for x in spellings(said, w) if re.search(r"[*?\[]", x)}, False, targets, True))
            words = words + inside
        before += words
        shown |= shapes
        unsure = unsure or any(toks[:1] == ["xargs"] or {"-exec", "-execdir"} & set(toks) or re.match(r"^\W*(\w+\s+)?xargs\b", text) or
                               toks[:1] == ["grep"] and any(re.match(r"^-\w*[rR]|^--recursive", t) for t in toks) or
                               any(re.search(r"\$\(|`", t) for t in toks) for text, toks, _ in p)
        if not targets:
            continue
        if any(not toks or toks[0] in groups for _, toks, _ in p):
            if not kept:
                files += targets
            if re.match(r"^\W*exec\b", p[0][0]):  # exec > file: what every later command prints
                everything_read = [w for q in everything if not any(opens(r) for _, _, r in q) for _, t, r in q for w in t + [f for _, f in r]]
                moves.append((everything_read, set(shown), unsure, targets, True))
            else:
                moves.append((list(before), set(shown), unsure, targets, True))
        else:
            moves.append((words[:len(words) - len(inside)], sure, False, targets, False))
    loose, known, maybe = [], set(), set()  # loose: files that may hold the text, which count when a later command names them
    while True:  # copies, and copies of copies; each pass looks only for the names that the last one added
        new, perhaps = {base(f) for f in files} - {""} - known, {base(f) for f in loose} - {""} - maybe
        if not new and not perhaps and known | maybe:
            break
        known |= new
        maybe |= perhaps
        shaped = {name_shape(b) for b in new | perhaps}
        for words, shapes, unsure, targets, group in moves:
            if not group and any(names_file(b, words) for b in new):
                files += [f for f in targets if f not in files]
            elif unsure or any(may_meet(x, b) for x in shapes for b in shaped) or any(names_file(b, words) for b in new | perhaps):
                loose += [f for f in targets if f not in loose]
        if not known | maybe:
            break
    bases = {base(f) for f in files} - {""}
    stored = {name_shape(b) for b in bases}
    docs = {b for b in bases if os.path.splitext(b)[1].lower() in DOC_EXT or re.match(r"(docker|container)file", b, re.I)}
    docs |= {base(f) for f in files if re.search(r"(^|[\\/])\.github[\\/]workflows[\\/][^\\/]+\.ya?ml$", f)}
    script = any(re.search(r"[$*?`\[{]", b) or os.path.splitext(b)[1].lower() in SCRIPT_EXT for b in bases - docs)
    targets = files + loose + [f for move in moves for f in move[3]]
    loose = {base(f) for f in loose} - bases - {""}
    bases |= loose
    docs |= {b for b in loose if os.path.splitext(b)[1].lower() not in SCRIPT_EXT - {""} | CODE_EXT}
    stored |= {shape for b in loose for w in spellings(said, base(built.get(b, b))) for shape in [name_shape(w)] if any(shape)}
    # A copy under a name made from that of the stored file: t.sh.tpl without its suffix, with one part
    # replaced, or, when the change can't be followed, any name.
    literal = {b for b in bases if not re.search(r"[$`*?\[{]", b)}
    shapes = {name_shape(b) for b in literal}
    carriers = {v for v in re.findall(r"\$\{?(\w+)", said) if any(names_file(b, held.get(v, ())) for b in literal) or any(
        may_meet(name_shape(w), b) for w in [*spellings(said, "$" + v), *(x for x in held.get(v, ()) if re.search(r"[*?]", x))]
        if OUTSIDE not in w and w != FILLED for b in shapes)}
    # Data for a script (`python3 check.py cases.tsv`) is only read when nothing in the call but such scripts could run it.
    data = {b for b in bases - docs if os.path.splitext(b)[1].lower() in DATA_EXT}
    if data and any(may_run_data(text, toks, named) for p in everything
                    for named in [list(dict.fromkeys(w for _, words, redirs in p for w in words + [t for _, t in redirs]))]
                    for text, toks, _ in p):
        data = set()
    grown = None
    while grown != len(carriers):  # n=$(basename "$f")
        grown = len(carriers)
        carriers |= {name for name, uses in sets if uses & carriers}
    named = set()  # files whose name comes from that of a stored one
    setters = [(m.group(1) or m.group(3), text) for text, _, _ in commands for m in [SETS.match(text)] if m]
    for b in loose & set(built):
        how = built[b]
        for _ in range(3):  # o=$(basename "$f" .tpl); cp "$f" "$o"
            for name, text in setters:
                if name in carriers and text not in how and re.search(r"\$\{?%s\b" % re.escape(name), how):
                    how += " " + text
        for _ in range(4):  # $(git rev-parse --show-toplevel)/site/$f: a command that gets no stored name changes none
            how = re.sub(r"\$\([^()]*\)|`[^`]*`", lambda m: m.group(0) if carriers & set(re.findall(r"\$\{?(\w+)", m.group(0))) else "x", how)
        if carriers & set(re.findall(r"\$\{?(\w+)", how)):
            stored |= {name_shape(n) for name in literal for n in changed_names(name, how)}
            named.add(b)
    # Git runs a hook when the text can have the name of one and the call puts files in a hooks folder.
    def a_hook(shape):
        return any(may_meet(shape, (hook,)) for hook in GIT_HOOKS)
    anywhere = any(re.search(r"core\.hookspath(?![ =\"']*/dev/null)|--git-path\s+hooks", line, re.I)
                   for text, toks, _ in commands for line in (text, " ".join(toks)))  # core.hooks'P'ath
    hooks = anywhere or any(HOOKS_DIR.search(w) for _, toks, _ in commands if toks and toks[0] in COPIES | {"cd", "pushd", "ln", "install", "rsync"}
                         for t in toks[1:] for w in spellings(said, t))
    into = [f for f in targets if HOOKS_DIR.search(re.split(r"[^\\/]*$", f)[0]) and a_hook(name_shape(f))]
    hooks = (hooks or bool(into)) and any(a_hook(s) for s in stored if any(s)) or any(base(f) in (loose | bases) - named - literal for f in into)
    for p in everything:
        risky = [(text, toks) for text, toks, _ in p if toks and toks[0] not in COPIES and
                 (toks[0] not in NEVER_RUN or hooks and toks[0] == "git")]
        if not risky:
            continue
        if closes_group or script or hooks and any(toks[0] == "git" for _, toks in risky):
            return True
        if any(toks[0] in RUNS_ANY_FILE for _, toks in risky) and {b.lower() for b in loose} & {"makefile", "gnumakefile", "justfile"}:
            return True
        words = [w for _, toks, redirs in p for w in toks + [t for _, t in redirs]] + [text for text, _, _ in p]
        if any(names_file(b, words) for b in bases - docs - data):
            return True
        # A document runs only when it is the command, or a shell or make gets it.
        for text, toks in risky:
            if toks[0] in RUNS_ANY_FILE and any(names_file(b, words) for b in docs):
                return True
            marks = ["{}", "{.}", "{/}", "{/.}"] + [m.strip("'\"") for m in re.findall(
                r"\bxargs\b.*?\s(?:-[IJ]\s*|--replace=)(\S+)", text)]
            names = found_names(toks, p)
            fed = [w for _, t, r in p for w in (t if t is not toks else []) + [source for _, source in r]]
            pattern = GLOB.search(toks[0]) and not re.search(r"[$`]|^\W*\w*\s*\.?/", toks[0] + " " + text)  # case x in *.md) ...
            reads = len(p) > 1 or toks[0] in CONTAINERS | RUNS_ANY_FILE or len(toks) < len(words) - len(p)  # a pipe or redirect
            for c in commands_in(toks) + [c for c in shell_calls(toks) if shell_code(c)[0] != "stdin" or reads]:
                if not (pattern and c == toks) and runs_stored(c, [m for m in marks if m], names, words, fed):
                    return True
    return False


# What a Python program may import and still only compute, print and change files. What starts another program or runs a
# text through these has one of the names below.
QUIET_MODULES = {"collections", "csv", "datetime", "difflib", "glob", "hashlib", "html", "io", "itertools", "json", "math", "os",
                 "pathlib", "re", "shutil", "string", "sys", "textwrap", "time"}
PYTHON_STARTS = re.compile(r"(?!__name__$)(_|(system|popen\w*|exec([lv]\w*)?|(posix_)?spawn\w*|startfile|modules|\*)$)")
PYTHON_RUNS_TEXT = re.compile(r"(?!__name__$)(__|(eval|exec(file)?|getattr|vars)$)")
PYTHON_READ_LIMIT = 50000  # characters; an older Python crashes on a text nested deeper than it can be here
# Git runs what stands in one of these, whether the command or the program names it.
GIT_RUNS_FILE = re.compile(r"hooks[\\/]|[\\/'\"][\w.-]*hooks['\"]|\.husky|\.git[\\/'\"]|gitconfig|hookspath", re.I)


def only_writes(program):
    """Can this Python program start no other program and run no text, so that what it quotes is only printed or written?"""
    import ast
    import warnings
    if len(program) > PYTHON_READ_LIMIT:
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            nodes = list(ast.walk(ast.parse(program)))
    except Exception:  # no Python, or newer or deeper than this Python can read
        return False
    for n in nodes:
        if isinstance(n, ast.Import):
            quiet_node = all(a.name.split(".")[0] in QUIET_MODULES for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            quiet_node = (n.module or "").split(".")[0] in QUIET_MODULES and not any(PYTHON_STARTS.match(a.name) for a in n.names)
        else:
            quiet_node = not (isinstance(n, ast.Attribute) and PYTHON_STARTS.match(n.attr) or
                              isinstance(n, ast.Name) and PYTHON_RUNS_TEXT.match(n.id))
        if not quiet_node:
            return False
    return True


def python_program(toks, redirs):
    """Does Python take its program from a heredoc here, as in python3 - notes.md <<'EOF'?"""
    return toks[:1] in (["python"], ["python3"], ["py"]) and \
        re.match(r"(-[bBEIOPqsSuv]+ )*(- .*)?$", " ".join(toks[1:] + [""]), re.S) is not None and \
        {re.sub(r"^0|-$", "", op) for op, _ in redirs if "<" in op} == {"<<"}


def python_notes(docs, everything, cmd):
    """Do the Python programs in this call's heredocs only print and change files, while nothing else in the call
    (`everything`: its pipelines) can run what they print or write?"""
    programs = [(quoted, body) for head, quoted, body in docs if "py" in head.lower() and
                any(python_program(toks, redirs) for p in all_pipes(head) for _, toks, redirs in p)]
    if not programs or not all(quoted and only_writes(body) for quoted, body in programs) or \
            any(not quoted and re.search(r"\$\(|`", body) for _, quoted, body in docs):  # $(sh a.sh) in another heredoc
        return False
    git_runs_file = GIT_RUNS_FILE.search(cmd) or any(
        HOOKS_DIR.search(w) for p in everything for text, toks, _ in p for w in toks + settings_given(text, toks))

    def harmless(text, toks, redirs):
        if any(ASSIGNMENT.match(w) and RUNS_SETTING.search(w.split("=", 1)[0]) and not SAFE_ENV.match(w)
               for w in settings_given(text, toks)):
            return False
        if not toks:  # X=1, not sudo -s
            return all(ASSIGNMENT.match(w) or w in ("do", "then", "else") for w in split_redirects(tokens_of(text))[0])
        if toks[0] == "git" and (git_runs_file or git_code(toks)):
            return False
        return python_program(toks, redirs) or not runs_stray(text, ()) and (  # ./scripts/test is not test
            toks[0] in SHELLS and runs_nothing(toks) or toks[0] in NEVER_RUN | COPIES and not starts_programs(toks))
    return all(harmless(*part) for p in everything for part in p)


def without_recipe_marks(body):
    """A heredoc body with a makefile's @, + and - taken off its recipe lines. A
    line that continues the one before it keeps its first character."""
    out, goes_on = [], False
    for line in body.split("\n"):
        out.append(line if goes_on else re.sub(r"^(\t\s*)(?:[@+]|-(?!-))+(?=[\w./$\"'(])", r"\1", line))
        goes_on = re.search(r"(?<!\\)(\\\\)*\\$", line) is not None
    return "\n".join(out).replace("$(SHELL)", "sh")


OUTBOUND = "outbound transfer: this command sends local data (a file or piped output) to a network endpoint"
# Package registries and package-fact APIs. Facts about a package come from
# WebFetch or the researcher agent, never from a fetch in Bash.
REGISTRY_HOSTS = ("pypi.org", "pythonhosted.org", "pypi.python.org", "npmjs.org", "npmjs.com", "yarnpkg.com",
                  "crates.io", "rubygems.org", "pub.dev", "proxy.golang.org", "sum.golang.org", "pkg.go.dev",
                  "repo1.maven.org", "repo.maven.apache.org", "search.maven.org", "central.sonatype.com",
                  "nuget.org", "packagist.org", "deps.dev", "scorecard.dev", "osv.dev", "libraries.io",
                  "hub.docker.com", "registry-1.docker.io", "anaconda.org", "conda.anaconda.org",
                  "pypi.io", "jsr.io", "hex.pm", "plugins.gradle.org", "maven.google.com",
                  "securityscorecards.dev", "npmmirror.com")
REGISTRY_NAME = re.compile(r"(?<![\w-])(?:%s)\.?(?![\w-])" %"|".join(re.escape(h) for h in REGISTRY_HOSTS), re.I)
# A URL operand: a scheme, or a host followed by a path (`registry.npmjs.org/x`).
URL_HOST = re.compile(r"""^(?:-[-\w]*[=:])?['"]?(?:([a-z][\w+.-]*://)(?:[^/@\s]*@)?([\w.-]+\.[a-z]{2,}\.?)(?::\d+)?(?:[/?#'"]|$)"""
                      r"""|([\w.-]+\.[a-z]{2,}\.?)(?::\d+)?/)""", re.I)


def registry_fetch(toks, cmd=""):
    """The registry host a curl/wget-like fetcher fetches from, or None. The
    fetcher may be wrapped (`find -exec curl`, `uv run curl`); a fetcher whose
    operand is a variable counts when a registry name appears anywhere in the
    text (`u=https://pypi.org/x; curl "$u"`)."""
    if not toks or toks[0] in READ_ONLY_CMDS:
        return None
    names = [re.split(r"[\\/]", t)[-1].lower().replace(".exe", "") for t in toks]
    at = next((k for k, b in enumerate(names) if b in FETCHERS - {"nc", "ncat", "socat"}), None)
    if at is None:
        return None
    for t in toks[at + 1:]:
        m = URL_HOST.match(t)
        host = (m.group(2) or m.group(3) or "").lower().rstrip(".") if m else ""
        if host and any(host == h or host.endswith("." + h) for h in REGISTRY_HOSTS):
            return host
    named = REGISTRY_NAME.search(cmd)
    if named and any("$" in t or t == "-" or t.startswith("@") for t in toks[at + 1:]):
        return named.group(0).lower().rstrip(".") + " (through a variable or input)"
    return None


LOOP_OPEN = re.compile(r"^(?:(?:\{|\(|then|else|elif|do|if|!|time|exec|nohup|nice|command)\s*)*(?:for|while|until|select)(?:\s|$)", re.I)
LOOP_WORDS = re.compile(r"(?<![\w$-])(?:for|while|until|select)\s")
DONE_WORDS = re.compile(r"(?<![\w$-])done(?![\w-])")
DEFINES = re.compile(r"[\w.:-]\s*\(\s*\)|(?<![\w-])function\s")


def _after_reads(toks):
    """A command after a reading loop that can't use the loop's variable: a
    read-only command, or a git command that only reads (no -c, no output file)."""
    if toks[0] in READ_ONLY_CMDS:
        return not runs_program(toks)
    if toks[0] != "git" or any(t in ("-c", "--config-env") or t.startswith(("--output", "--exec", "--ext-diff",
                                                                             "--upload-pack", "--textconv")) for t in toks):
        return False
    sub, rest = git_subcommand(toks)
    if sub in READ_ONLY_GIT:
        return not runs_program(toks)
    if sub == "branch":
        return all(t in ("-a", "-r", "-v", "-vv", "--all", "--remotes", "--list", "--no-color") for t in rest)
    return sub == "remote" and all(t in ("-v", "--verbose") for t in rest)


def for_loops_read(pipes, cmd, exact=True):
    """{(pipe, command): True} for each `for` header whose loop only reads: every
    command up to the end of the pipeline that holds the loop's `done` is a
    read-only command with no substitution, no assignment and no write. A
    command after the loop does not count against it when it too only reads
    and expands nothing (the loop's variable stays set). Otherwise, and when
    the text defines a function or its loops can't be paired with their
    `done`, the whole text must read. A read here is one that starts no program (runs_program) or a find
    with only listed options; when every loop variable has a conventional name (LOOP_NAMES: not PATH, not
    zsh's `path`), a few fixed harmless forms (harmless()) may share the line, and a command after the loop
    may too."""
    flat = [(i, n, c) for i, parsed in enumerate(pipes) for n, c in enumerate(parsed)]
    private = all(name in LOOP_NAMES for _, _, (_, _, toks, _, _) in flat if toks and toks[0] == "for"
                  for name in (toks[1:toks.index("in")] if "in" in toks else toks[1:]) or ["("])

    def quiet(text, nested, toks, assigns, redirs):
        return (not toks or toks[0] in ("for", "done") or reads_only(toks, exact and text, assigns) and
                not runs_program(toks) or private and harmless(text)) and not nested and not assigns and \
            not (toks and toks[0] == "printf" and any(t.startswith("-v") for t in toks[1:])) and \
            not bash_write_targets(toks or [":"], redirs)
    whole = all(quiet(*c) for _, _, c in flat)
    heads = {(i, n): whole for i, n, c in flat if c[2] and c[2][0] == "for"}
    opens = [k for k, (_, _, c) in enumerate(flat) if LOOP_OPEN.match(c[0].strip()) or (c[2] and c[2][0] == "for")]
    closes = [k for k, (_, _, c) in enumerate(flat) if c[2] and c[2][0] == "done"]
    if DEFINES.search(cmd) or len(opens) != len(closes) or \
            len(LOOP_WORDS.findall(cmd)) != len(opens) or len(DONE_WORDS.findall(cmd)) != len(closes):
        return heads
    for k, (i, n, (_, _, toks, _, _)) in enumerate(flat):
        if (i, n) not in heads:
            continue
        level, end = 0, None
        for j in range(k, len(flat)):
            if j in opens:
                level += 1
            elif j in closes:
                level -= 1
                if not level:
                    end = flat[j][0]
                    break
        after = [c for pi, _, c in flat if pi > end] if end is not None else None
        if private and after is not None and all(c[2] and "$" not in c[0] and not c[1] and not c[3] and
                                     not bash_write_targets(c[2], c[4]) and _after_reads(c[2]) for c in after):
            heads[(i, n)] = all(quiet(*c) for pi, _, c in flat if pi <= end)
    return heads


# A sed that only prints or deletes lines, matched on the whole command, so nothing in it is left to interpretation:
# line numbers and /plain text/ with p, d, q or =, then plain file names, then errors dropped or sent along. No
# backslash, bracket, glob, variable or other option: those can hide a write or an -i, and stay refused.
_SED_AT = r"(?:\d+|\$|/[\w #:.,^$*-]+/)"
_SED_DO = r"{0}(?:,{0})?!?[pdq=]".format(_SED_AT)
_SED_DO = r"{0}(?:; ?{0})*".format(_SED_DO)
_SED_SCRIPT = r"""[ \t]+(?:\d+(?:,\d+)?[pdq]|'%s'|"(?=[^"$!]*")%s")""" % (_SED_DO, _SED_DO)
SED_PRINTS = re.compile(r"""(?:(?:/usr)?/bin/)?sed(?:[ \t]+-[nE]+)*(?:%s|(?:[ \t]+-e%s)+)"""
                        r"""(?:[ \t]+(?:(?:~/)?[\w./][\w./-]*|'[\w./][\w ./-]*'|"[\w./][\w ./-]*"))+"""
                        r"""(?:[ \t]+%s2>(?:[ \t]+/dev/null|&[ \t]+1))?""" % (_SED_SCRIPT, _SED_SCRIPT, OP), re.A)
# An awk whose program is one quoted text, with no option but -F and -v; runs_program() judges the program. No value may be
# empty: runs_program() never gets to see an empty word, so it would take the next one for the program.
AWK_FORM = re.compile(r"""(?:(?:/usr)?/bin/)?[gmn]?awk(?:[ \t]+-[Fv][ \t]*(?:'[^']+'|"[^"$`\\!]+"|[\w:,=.;-]+))*"""
                      r"""[ \t]+(?:'[^']+'|"[^"$`\\!]+")"""
                      r"""(?:[ \t]+(?:(?:~/)?[\w./][\w./-]*|'[\w./][\w ./-]*'|"[\w./][\w ./-]*"))+"""
                      r"""(?:[ \t]+%s2>(?:[ \t]+/dev/null|&[ \t]+1))?""" % OP, re.A)
# Python takes these for spaces (or, the marker, drops it), but bash, zsh and sh read them as part of a word.
ODD_SPACE = re.compile(r"[^\S \t\n]|" + OP)
# A # here looks like the start of a comment, but goes on with the word: after `a\ `, `$((1))` or `b=(1)`. After a
# subshell where a command starts, `(cd a && ls)#`, after the `()` of a function and after a case pattern it is a comment;
# zsh reads `echo (a)#` as a word. `;; esac)#` is no pattern: it ends a case in a substitution, and the word goes on.
WORD_HASH = re.compile(r"((?:^|(?<!\\)\n|(?<!\\);|&&|\|\|)[ \t]*(?:(?P<group>\([^()'\"\\`#]*\))|(?:function[ \t]+)?[\w-]+[ \t]*\([ \t]*\)|"
                       r"case[ \t]+[^\s;&|()'\"\\`#]+[ \t]+in(?!\s+esac\b)\s+(?=\S)[^()'\"\\`#;\n]*\))#)|"
                       r"((?<=;;)(?!&?\s*esac\b)\s*(?=\S)[^()'\"\\`#;\n]*\)#)|"
                       r"((?:\)|(?<!\\)(?:\\\\)*\\[ \t])(?:\\\n)*)#")
# What may hold a ( ) or a ; that starts no command, open and closed.
HOLDS = re.compile(r"\$(?:\\\n)*[{(\[]|\((?:\\\n)*\(|[<>=]\(|`")
HOLDS_CLOSED = re.compile(r"\$\{[^{}'\"\\`]*\}|\$\[[^\[\]'\"\\`]*\]|\(\([^()'\"\\`]*\)\)|[$<>=]\([^()'\"\\`]*\)|`[^`'\"\\]*`")


# ${...} outside quotes: a # in it, also one after a space, is text.
_IN_BRACES = r"""[^{}'"\\]|\\.|'[^']*'|"(?:\\.|[^"\\])*\""""
WHOLE_EXPANSION = re.compile(r"(?<!\\)\$\{(?:%s|\{(?:%s|\{(?:%s)*\})*\})*\}" % ((_IN_BRACES,) * 3), re.S)


COMMENT_LINE = re.compile(r"[ \t]*#")


def word_hashes(cmd):
    """The command with each # that goes on with a word marked. One that may be either, because an expansion,
    arithmetic or an array is still open before it or a zsh case pattern goes on after it, counts as part of the word."""
    cmd = WHOLE_EXPANSION.sub(lambda m: m.group() if COMMENT_LINE.match(cmd, cmd.rfind("\n", 0, m.start()) + 1) else
                              re.sub(r"(?<=\s)#", "\u2423#", m.group()), cmd)
    at, doubt, cases = 0, False, False

    def mark(m):
        nonlocal at, doubt, cases
        if m.group(4):
            return m.group(4) + "\u2423#"
        before, at = cmd[at:m.start()], m.start()
        cases = cases or "case" in before
        size = None
        while not doubt and size != len(before):  # the innermost closed ones go first
            size, before = len(before), HOLDS_CLOSED.sub("", before)
        doubt = doubt or HOLDS.search(before) is not None
        end = cmd.find(")", m.end()) if cases and m.group("group") else -1
        if doubt or end >= 0 and "\n" not in cmd[m.end():end]:
            return m.group(0)[:-1] + "\u2423#"
        return m.group(0)
    return WORD_HASH.sub(mark, cmd)


# PowerShell does split words at an odd space, but a lone carriage return ends the line, curly quotes are quotes, and
# an en dash, an em dash or a horizontal bar starts a parameter.
PS_SPACE = re.compile(r"[^\S \t\r\n\x1c-\x1f]")
PS_CHARS = str.maketrans("\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u2013\u2014\u2015", "''''" + '"""' + "---")

# In PowerShell a backquote at the end of a line joins it with the next one, but not in quotes or in a comment.
PS_JOINS = re.compile(r"""'[^']*'|"(?:`.|[^"`])*"|(?<![^\s;|&(){},])#[^\n]*|`.""", re.S)


@functools.lru_cache(maxsize=256)
def as_shell_reads(cmd, powershell):
    """The command with a character this parser and the shell read alike in place of each one they don't."""
    if powershell:
        # A character the second reading of a Bash command around it has marked is itself again.
        cmd = re.sub(r"\r(?!\n)", "\n", cmd.replace(CR, "\r").replace("\u2423", " "))
        cmd = PS_SPACE.sub(" ", cmd).translate(PS_CHARS)
        return re.sub("`[ \t]#", "\u2423", cmd).replace(OP, "\u2423")
    # Bash has no `*>`: that is a word with a glob in it, and then a redirect.
    return word_hashes(ODD_SPACE.sub(lambda m: CR if m.group() == "\r" else "\u2423", re.sub(r"\*(?=>)", "* ", cmd)))


# Quotes, comments and escapes, to find the backquotes that count: `"` leaves them alive.
TICKS = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?<![^\s;|&()])#[^\n]*|`""", re.S)


def without_idle_backquotes(cmd, powershell):
    """The command without the backquotes that may stand for nothing: one that joins no lines in PowerShell, and one at the
    end of the text, which ksh takes for a substitution that ends there. They may count after all, so this is one more
    reading, never the only one."""
    if powershell:
        return PS_JOINS.sub(lambda m: m.group() if m.group()[0] == "`" else re.sub(r"(?<!`)`+(?=\r?\n|$)", "", m.group()), cmd)
    end = len(cmd.rstrip("` \t\r\n"))
    end += (end - len(cmd[:end].rstrip("\\"))) % 2  # \` is a letter
    if "`" not in cmd[end:]:
        return cmd
    live = sum(re.sub(r"\\.", "", m, flags=re.S).count("`") for m in TICKS.findall(split_heredocs(cmd[:end])[0]) if m[0] in '`"')
    bare = cmd[:cmd.index("`", end) + 1 if live % 2 else end]  # X=`which yarn`: that one closes a substitution
    return cmd if bare == cmd.rstrip() else bare


def read_again(cmd, scan, depth, powershell, escapes):
    """Judge another reading of a command too. What both find counts, so this can only add to it."""
    other, found = copy.copy(scan), ("pkgs", "runners", "project_installs")
    other.said, other.judged = as_shell_reads(scan.said, False), set()
    for name in found:
        setattr(other, name, [])
    before, ESCAPES[0] = ESCAPES[0], escapes
    try:
        packages_from_bash(cmd, other, depth, powershell)
    finally:
        ESCAPES[0] = before
    for name in found:
        mine = getattr(scan, name)
        mine += [x for x in getattr(other, name) if x not in mine]


def all_courses(pipes, whole, state, scan, powershell):
    """courses_along() for both readings of each command, the folders of one next to those of the other."""
    rows = [courses_along(p, state, scan.course, scan.start, powershell, scan.said) for p in [pipes] + [with_whole(pipes, whole)] * bool(whole)]
    return [[list(dict.fromkeys(itertools.chain(*found))) for found in zip(*row)] for row in zip(*rows)] if whole else rows[0]


def only_reads(parsed, exact):
    """Does every command of a pipeline only read?"""
    # A find lists names for what follows it. It counts as reading only next to sinks that run nothing and
    # write nothing: no filter (awk system(), sed e/w), no git, no reader that can run a program (rg --pre,
    # view -c), nothing fed through xargs.
    if any(toks and toks[0] in FIND_CMDS for _, _, toks, _, _ in parsed):
        return all(not toks or (reads_only(toks, exact and text, assigns) if toks[0] in FIND_CMDS else
                                toks[0] in FIND_SINKS and not assigns and sorts_only(toks))
                   for text, _, toks, assigns, _ in parsed)
    return all(not toks or (toks[0].lower() in READ_ONLY_CMDS | FILTERS | {"for"} or toks[0] == "git" or
                            validates(toks)) and quiet(toks, assigns)
               for _, _, toks, assigns, _ in parsed)


def packages_from_bash(cmd, scan=None, depth=0, powershell=False):
    scan = scan if scan is not None else Scan()
    # Only the text of the tool call itself: a nested shell's has lost its quotes, and PowerShell splits words its own way.
    as_typed = not depth and not powershell
    if depth > MAX_DEPTH:
        scan.floor("deny", "nested too deeply to check: shells, eval or substitutions more than %d levels deep" % MAX_DEPTH)
        return scan
    typed, cmd, built = cmd, cmd.replace(OP, ""), False
    scan.said = scan.said or ("" if powershell else cmd)
    # The other readings of an outer text reach a nested one again, once for each level around it.
    key = (typed, depth, powershell, ESCAPES[0], scan.said, scan.reading, scan.steady, len(scan.defined), len(scan.sources),
           tuple(scan.dirs), tuple(scan.course), tuple(scan.start))
    if key in scan.read:
        return scan
    scan.read.add(key)
    outer_steady = scan.steady
    if not powershell and "<<" in cmd:  # a heredoc's body is judged first, by all of the command around it
        scan.steady = outer_steady and steady_line(cmd, depth)
    if powershell:
        cmd, bodies = split_here_strings(cmd)
        for body in bodies:
            packages_from_bash(body, scan, depth + 1, powershell)
        cmd = powershell_text(cmd)
        built = ps_built(re.sub(r"'[^']*'|\"[^\"]*\"", "''", cmd))
        if PS_RUNS_TEXT.search(cmd) and PS_FETCHES.search(cmd):
            scan.floor("deny", "remote or decoded execution: this PowerShell command downloads or decodes text and "
                               "runs it (Invoke-Expression or a script block)")
        if re.search(r"\b(iwr|irm|invoke-webrequest|invoke-restmethod)\b", cmd, re.I) and (
                re.search(r"-infile\b", cmd, re.I) or
                re.search(r"-body\b", cmd, re.I) and re.search(r"\b(gc|get-content)\b", cmd, re.I)):
            scan.floor("ask", OUTBOUND)
    else:
        cmd, docs = split_heredocs(cmd)
        moves = re.search(r"\b(cd|chdir|pushd|popd)\b", cmd) or TARGET_SET.search(cmd)
        everything = list(all_pipes(cmd)) if docs else []
        # A body runs where the command that reads it stands: the one with its << on it, after
        # every cd before it in the whole text. The nth body belongs to the nth <<; when the
        # counts disagree (a heredoc inside a substitution), it may be read in any of them.
        spots = []
        if docs:
            st = {}
            parts, whole = readings(cmd, powershell, st)
            spots = [c for p, row in zip(parts, all_courses(parts, whole, st, scan, powershell))
                     for (t, *_), c in zip(p, row) for _ in re.findall(re.escape(OP) + r"<<(?!<)", t)]
        any_spot = list(dict.fromkeys(d for c in spots for d in c)) or scan.course
        notes = None  # not asked yet
        for k, (head, quoted, body) in enumerate(docs):
            if quoted is None:
                scan.floor("ask", "unparsed heredoc: shells disagree on where it ends, so the guard can't tell which "
                                  "lines are commands")
            parts, whole = readings(head)
            cmds = [part[2:4] for part in itertools.chain(*parts, whole.values())]
            if may_run(head, everything):
                here, course = scan.dirs, scan.course
                scan.dirs = list(here) + [None] if moves or any(moved_by(a, here) != here for _, a in cmds) else here
                scan.course = spots[k] if len(spots) == len(docs) else any_spot
                notes = as_typed and python_notes(docs, everything, typed) if notes is None else notes
                if notes:  # nothing runs this text, but it may name a protected file that it changes
                    text = Scan(os.sep)
                    text.dirs, text.start, text.course, text.steady = scan.dirs, scan.start, scan.course, scan.steady
                    packages_from_bash(without_recipe_marks(body), text, depth + 1)
                    for decision, msg in text.floors:
                        if re.match("policy|decision record", msg):
                            scan.floor(decision, msg)
                else:
                    packages_from_bash(without_recipe_marks(body), scan, depth + 1)
                scan.dirs, scan.course = here, course
            elif not quoted:  # data, but its substitutions run
                for m in re.finditer(r"\$\((?!\()", body):
                    packages_from_bash(_balanced(body, m.end())[0], scan, depth + 1)
                for part in body.split("`")[1::2]:
                    packages_from_bash(part, scan, depth + 1)
    scan.sources += [s for s in dict.fromkeys((n.lower(), v.strip("'\"")) for form in SOURCE_SET for n, v in form.findall(cmd))
                     if s[1] and not DEFAULT_SOURCE.match(s[1]) and s not in scan.sources]
    state, fetched = {}, False
    pipes, whole = readings(cmd, powershell, state, simple if powershell else simple_part)
    others = with_whole(pipes, whole)
    every = pipes + (others if whole else [])  # both readings of each command: what either finds counts
    entry_dirs = possible = here = scan.dirs
    entry_course = scan.course
    rows = all_courses(pipes, whole, state, scan, powershell)
    words = [(text, toks) for parsed in every for text, _, toks, _, _ in parsed if toks]
    scan.defined |= defines(cmd, [toks for _, toks in words])
    if any(toks[0] in CD_CMDS for _, toks in words) and (
            "CDPATH" in cmd or FUNCTION.search(cmd) or any(LOOP_FIRST.match(text) for text, _ in words)) or \
            any(toks[0] in ("ln", "mklink", "junction", "mount", "new-item", "ni") for _, toks in words) or \
            any(sets_target(toks, assigns) for parsed in every for _, _, toks, assigns, _ in parsed) or \
            TARGET_SET.search(cmd):
        possible = here = list(possible) + [None]  # a second round, a function, a new link or setting: can't be followed
    outer_reading = scan.reading
    # `$'...'` reaches the parts already decoded as plain quotes, so a find written with one is never read.
    exact = not re.search(r"\$['\"]", cmd)
    loop_reads = for_loops_read(pipes, cmd, exact)
    other_reads = for_loops_read(others, cmd, exact) if whole else {}
    others_read = reading_pipes(others, whole, exact) if whole else []
    git_calls = {git_subcommand(toks)[0] for _, toks in words if toks[0] == "git"}
    if git_calls and any(sets_git_config(toks, assigns, git_calls & {"fetch", "pull", "push", "remote"})
                         for parsed in every for _, _, toks, assigns, _ in parsed):
        scan.floor("ask", "approval-source change: GIT_CONFIG_* variables can point origin, and so every owner "
                          "approval, somewhere else")
    scan.steady = outer_steady and not built and (powershell or not state["open"])
    strays = [any(runs_stray(*part[:2]) for part in parsed) for parsed in pipes]
    calm = [powershell or i not in state["odd"] and all(steady(*part, depth) for part in parsed) for i, parsed in enumerate(pipes)]
    for (i, _), part in whole.items():
        calm[i] = calm[i] and (powershell or steady(*part[:5], depth))
    if not powershell and docs and pipes:  # the nth body is expanded by the pipeline with the nth <<
        opens = [i for i, parsed in enumerate(pipes) for part in parsed for _ in re.findall(re.escape(OP) + r"<<(?!<)", part[0])]
        for k, doc in enumerate(docs):
            calm[opens[k] if len(opens) == len(docs) else 0] &= steady_docs([doc], depth)
    rounds = {} if powershell else loop_rounds(pipes)
    for i, (parsed, after, row) in enumerate(zip(pipes, state["and"], rows)):
        # This pipeline counts too: its own environment and substitutions come before what it runs. So does the rest of
        # a loop it opens, which comes before the loop's next round.
        settled = scan.steady = scan.steady and all(calm[i:rounds.get(i, i) + 1])
        scan.steady = settled and not any(strays[i:rounds.get(i, i) + 1])
        # `cd x && y` runs y in x. Past any other separator the cd may not have happened.
        scan.dirs = here = here if after else possible
        read = [(parsed, [], loop_reads, only_reads(parsed, exact) and (not whole or others_read[i]))]
        if any((i, n) in whole for n in range(len(parsed))):
            read.append((others[i], [], other_reads, others_read[i]))
        for n in range(len(parsed)):
            scan.course, start = row[n], here  # a package runner is judged where the cds lead when each works
            for again, (parts, kinds, reads, read_only_pipe) in enumerate(read):
                text, nested, toks, assigns, redirs = parts[n]
                runs, later = whole[(i, n)][5:] if again and (i, n) in whole else (nested, n > 0)
                kind = _kind_of(toks)
                # Remote or decoded code executed: fetch/decode | interpreter, or an
                # interpreter / eval / source over $(curl ...) or <(curl ...).
                if kind == "code-from-stdin" and any(k in ("fetch", "decode") for k in kinds):
                    scan.floor("deny", "remote or decoded execution: `%s` runs code piped in from a download or a "
                                       "decoder" % " | ".join(t[0].split()[0] for t in parts if t[0])[:120])
                elif kind == "code-from-stdin" and later and fetched:  # { curl ...; } | sh
                    scan.floor("deny", "remote or decoded execution: a shell runs piped code in a command that also "
                                       "downloads or decodes something")
                kinds.append(kind)
                if again and (i, n) not in whole:
                    continue
                if runs and (again or toks and toks[0] in INTERPRETERS or re.match(r"""^["']?(\$\(|`)""", text)) and \
                        any(_has_fetch_or_decode(b, depth + 1) for b in runs):
                    scan.floor("deny", "remote or decoded execution: `%s` runs code from a download or a decoder "
                                       "(command or process substitution)" % (toks or ["$("])[0])
                if toks and uploads(toks, redirs, later):
                    scan.floor("ask", OUTBOUND)
                host = registry_fetch(toks, cmd)
                if host:
                    scan.floor("deny", "package facts through Bash: `%s` fetches from %s. Look a package up with "
                                       "WebFetch or the researcher agent (the approved read-only lookup), or mark the fact "
                                       "unknown; don't fetch it another way after a refusal" % (toks[0], host))
                for body in () if again else nested:  # substitutions run too
                    packages_from_bash(body, scan, depth + 1, powershell)
                if toks or redirs:
                    scan.reading = reads.get((i, n), False)
                    classify(toks or [":"], assigns, scan, depth, redirs, read_only_pipe, exact and text,
                             as_typed and bool(SED_PRINTS.fullmatch(text) or toks and AWK_FORM.fullmatch(text) and not runs_program(toks)))
                if toks and (toks[0] in CD_CMDS or toks[0] == "eval" and re.search(r"\b(cd|pushd|popd)\b", text)):
                    moved = [moves_to(toks, assigns, d, powershell) if toks[0] in CD_CMDS else None for d in start]
                    new = [d for d in dict.fromkeys(moved) if d not in set(possible)]
                    # Every cd may or may not have happened, so the list can double each time. Past the limit: can't be followed.
                    possible = list(possible) + (new if len(possible) + len(new) <= MAX_DIRS else [None][None in possible:])
                    moved = moved if len(parsed) == 1 and CD_FIRST.match(text) else possible
                    both = list(dict.fromkeys(list(here) + list(moved))) if again else moved
                    here = both if not again or len(both) <= MAX_DIRS else list(here) + [None][None in here:]
        fetched = fetched or any(k in ("fetch", "decode") for _, kinds, _, _ in read for k in kinds)
        scan.steady = settled
    scan.dirs, scan.course, scan.reading, scan.steady = entry_dirs, entry_course, outer_reading, outer_steady
    if state["open"] and depth == 0:
        scan.floor("ask", "unparsed command: a quote never closes, so the guard can't tell what this runs")
    first = not ESCAPES[0] and not powershell and "\\" in typed
    again, escaped = as_shell_reads(typed, powershell), first and "$'" in typed
    old = escaped and re.search(r"\\[uU]", typed)
    whole_text = again if powershell else typed
    bare = without_idle_backquotes(whole_text, powershell)
    if bare != whole_text:
        read_again(as_shell_reads(bare, powershell), scan, depth, powershell, ESCAPES[0] or ("all" if escaped else ""))
    if again != typed or escaped:
        read_again(again, scan, depth, powershell, ESCAPES[0] or ("all" if escaped else ""))
        if old:
            read_again(again, scan, depth, powershell, "old")
    if escaped or first and ("\\${" in typed or any(WINPATH.match(w) for w in re.findall(r"\S+", typed))):
        read_again(again, scan, depth, powershell, "exact")
        if old:
            read_again(again, scan, depth, powershell, "exact-old")
    return scan


# Tools that run the command they are given, and how many words come before it.
WRAPPERS = {(t, "run"): 0 for t in ("uv", "poetry", "pipenv", "pdm", "hatch", "rye", "yarn", "conda", "mamba", "micromamba",
                                    "volta", "dotenvx", "doppler", "op")}
WRAPPERS.update({(t, "exec"): 0 for t in ("pnpm", "yarn", "npm", "bundle", "mise", "asdf", "pyenv", "rbenv", "fnm")})
WRAPPERS.update({("nvm", "exec"): 1, ("direnv", "exec"): 1, ("mise", "x"): 0, ("corepack",): 0, ("dotenv",): 0})
WRAPPERS.update({tuple(p): 0 for p, _ in RUNNERS if p[1:] not in (["init"], ["create"], ["tool", "install"])})


def wrapped_commands(toks):
    """The commands a wrapper may run: what follows its own options. A word after
    an option may be that option's value or the command, so both are returned."""
    prefix = next((p for p in WRAPPERS if tuple(toks[:len(p)]) == p), None)
    if not prefix:
        return []
    skip, rest, out, unsure = WRAPPERS[prefix], toks[len(prefix):], [], False
    if toks[0] == "corepack" and rest[:1] in (["use"], ["up"]):  # these run the project's install
        return [[(rest[1:] + ["pnpm"])[0].split("@")[0], "install"]]
    for i, t in enumerate(rest):
        if t == "--":
            return out + [rest[i + 1:]]
        if t.startswith("-"):
            unsure = "=" not in t
        elif skip:
            skip -= 1
        else:
            out.append([re.sub(r"(?<=\w)@[^/\\]*$", "", t)] + rest[i + 1:])  # corepack pnpm@9
            if not unsure:
                return out + ([rest[rest.index("--") + 1:]] if toks[0] == "mise" and "--" in rest else [])
            unsure = False
    return out


def validates(toks):
    """This script's own validate-* commands, which only read the file they are given."""
    return bool(re.match(r"^(python3?|py)$", toks[0]) and len(toks) > 2 and
                re.search(r"(^|/)scripts/dependency_guard\.py$", toks[1].replace("\\", "/")) and toks[2].startswith("validate-") and
                not any("integration-policy" in t or ".craftsman" in t for t in toks[2:]))


FIND_CMDS = ("find", "gfind")
# The options of find and fd that run the command after them.
FIND_RUNS = ("-exec", "-execdir", "-ok", "-okdir", "-x", "-X", "--exec", "--exec-batch")
# The find options that only select or print names to stdout: anything else (-exec, -delete, -fprint, -fls,
# an option this list does not know) makes the find count as more than a read.
FIND_READS = {"-empty", "-readable", "-writable", "-executable", "-nouser", "-nogroup", "-prune", "-depth", "-xdev",
              "-mount", "-follow", "-true", "-false", "-print", "-print0", "-ls", "-not", "-and", "-or", "-a", "-o",
              "!", "(", ")", "-L", "-P", "-H"}
# The ones that take the next word as their value (a name, pattern, count or format, never an option).
FIND_VALUE_OPTS = {"-type", "-xtype", "-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex",
                   "-iregex", "-lname", "-ilname", "-maxdepth", "-mindepth", "-newer", "-size", "-mtime", "-mmin",
                   "-atime", "-amin", "-ctime", "-cmin", "-perm", "-user", "-group", "-uid", "-gid", "-links",
                   "-inum", "-samefile", "-printf"}
# What may follow a find in a pipe: programs that read stdin and print, and run nothing.
FIND_SINKS = {"wc", "head", "tail", "grep", "egrep", "fgrep", "cut", "nl", "sort"}
# Loop variable names that are no shell's special variable: a loop over any other name is judged as on main.
LOOP_NAMES = {"f", "file", "d", "dir", "doc", "entry", "item", "name", "x", "fn", "filename", "i", "j", "p", "policy",
              "line"}


# The commands that may share a line with a loop over the policy, matched on their text as written: a prefix
# word with options (`command time -o "$f"`), a path, a launcher that reads project config (yarn) or anything
# else is not one of them.
INERT_FORM = re.compile(r"(?:(?:do|then|else|\{)\s+)*(?:(?:python3|node|git) --version|python3 -V|git ls-files)")


def harmless(text):
    """A command on the fixed list, written exactly so: a version check of python3, node or git, or git ls-files."""
    return bool(INERT_FORM.fullmatch(text.strip()))


# What the shell may expand in a bare word: a variable, a command, a glob, a brace or an escape.
FIND_EXPANDS = re.compile(r"[$`*?\[\]{}\\'\"~]")
RAW_WORD = re.compile(r"(?:'[^']*'|\"[^\"]*\"|[^\s'\"])+|\S")


def _find_words(text):
    """The find's arguments as the shell would pass them, or None when an expansion could change them: a `$`
    outside single quotes, a backquote, or a glob, brace or backslash outside quotes."""
    words, seen = [], False
    for raw in RAW_WORD.findall(text or ""):
        if re.fullmatch(r"'[^']*'|\"[^\"$`\\]*\"", raw):  # one quoted piece: -o'k' is not -o
            word = raw[1:-1]
        elif raw in ("\\(", "\\)", "\\!"):
            word = raw[1]
        elif FIND_EXPANDS.search(raw):
            return None
        else:
            word = raw
        if seen:
            words.append(word)
        elif os.path.basename(word).lower() in FIND_CMDS:
            seen = True
    return words if seen else None


def sorts_only(toks):
    """A sort with no output file (-o), temporary directory (-T) or compress program, which runs on the data
    sort spills (`find -printf 'rm %p\\n' | sort --compress-program=sh`): the other sinks have none."""
    return toks[0] != "sort" or not any(re.match(r"-[^-]*[oT]|--(o|c|t)", t) for t in toks[1:])


def reads_only(toks, text=None, assigns=()):
    """One simple command that, as written, only reads: a read-only program, this script's own validate-*, or a
    find, as written in `text`, with only the options in FIND_READS / FIND_VALUE_OPTS and nothing added by an
    xargs or an expansion."""
    if not toks:
        return True
    cmd = toks[0].lower()
    if cmd in READ_ONLY_CMDS or validates(toks):
        return True
    if cmd in FIND_CMDS:
        if assigns:
            return False  # an xargs adds words to it
        words = _find_words(text)
        if words is None:
            return False
        value = False
        for word in words:
            if not value and word.startswith("-") and word not in FIND_READS | FIND_VALUE_OPTS:
                return False
            value = not value and word in FIND_VALUE_OPTS
        return not value
    return False


# --------------------------------------------------------------------------
# What may stand next to a read of the policy. An allow-list: a command it does not know counts as able to change what
# the reader runs. The text is judged as the shell reads it, quotes included, because an expansion can become an option.
# --------------------------------------------------------------------------

# Words that change no shell state whatever follows them (their expansions are checked in the text).
STEADY_WORDS = {"true", "false", ":", "pwd", "date", "sleep", "case", "esac", "fi", "done", "}", "which", "uname"}
# Variables a script may set before a read: no shell gives them a meaning, and no reader looks at them.
STEADY_NAMES = LOOP_NAMES | {"mode", "DIR", "ROOT", "REPO", "root", "repo", "out", "result", "count", "content", "a", "b"}
STEADY_SET = re.compile(r"^([-+][euxf]*o?|pipefail|errexit|nounset|xtrace)$")
# git subcommands that only read when these words follow them.
GIT_LOOKS = {("branch", "--show-current"), ("remote", "get-url"), ("config", "--get"), ("worktree", "list"), ("stash", "list")}
# The only ${...} that can neither assign nor run something: ${name}, ${#name}, ${name:-text}, ${name#text}, ${name%text}.
PLAIN_EXPANSION = re.compile(r"\$\{#?\w+(?:(?::?-|##?|%%?)[^{}$`=\[\]]*)?\}")
PLAIN_FORMAT = re.compile(r"^(?:[^%]|%%|%-?\d*[sbq])*$", re.S)
TEST_OPS = {"=", "==", "!=", "=~", "<", ">", "-nt", "-ot", "-ef", "-a", "-o", "!"}
NUMERIC_TEST = {"-eq", "-ne", "-lt", "-le", "-gt", "-ge"}
# A piece of a word: an escape, a '...' string, a "..." string (also one that never closes) or one other character.
PIECE = re.compile(r"""\\.|'[^']*(?:'|$)|"(?:\\.|[^"\\])*(?:"|$)|.""", re.S)
# Readers with an option that starts a program or writes, and filters whose program is an argument.
OPTION_RISK = {"rg", "ag", "bat", "git", "less", "more", "view", "sort", "gsort", "jq", "yq"}
PROGRAM_WORD = {"awk", "gawk", "mawk", "nawk", "sed", "gsed"}


def raw_words(text, nested=()):
    """[(word, splits)] as the shell sees them: quotes gone, and `q` for each character that is only a letter there. So
    a $, ` or { left in a word is one the shell expands, and `splits` marks a word that an unquoted expansion can turn
    into several. The bodies of substitutions, judged on their own, are cut out first."""
    for body in nested:
        if not body.startswith("("):  # $((...)) stays for plain_text()
            text = text.replace("$(" + body + ")", "$()", 1).replace("`" + body + "`", "$()", 1)
    text = re.sub(r"\$(?=\s|$)", "q", text)  # with nothing after it, a $ is only a letter
    words, word, splits = [], None, False
    for piece in PIECE.findall(text) + [" "]:
        if piece.isspace():
            if word is not None:
                words.append((word, splits))
            word, splits = None, False
            continue
        word = word or ""
        if piece[0] == "\\":
            word += "q" if piece[1:] in ("$", "`", "{", "[", " ") else piece[1:]
        elif piece[0] == "'":
            word += re.sub(r"[$`{\[\s]", "q", piece[1:].rstrip("'"))
        elif piece[0] == '"':
            inner = re.sub(r"\\.", "q", piece[1:-1] if len(piece) > 1 and piece[-1] == '"' else piece[1:], flags=re.S)
            word += re.sub(r"(?<!\$)\{|\s", "q", inner)
        else:
            word += piece
            splits = splits or piece in "$`"
    return words


def may_be_option(word, splits):
    """Could the shell turn this word into an option, or into several words? `$?` and `$#` are numbers."""
    return splits and word not in ("$?", "$#") or bool(re.match(r"[$`{]|[-+].*[$`{]", word))


def plain_text(text, words):
    """False when one command's text holds a form its parsed words don't show: an expansion that can assign or
    calculate, `name[...]=`, `name+=`, `{name}<file`, or an option spelled with backslashes that tokens_of() takes for a
    Windows path."""
    live = " ".join(w for w, _ in words)
    if "$((" in live or live.count("${") != len(PLAIN_EXPANSION.findall(live)) or re.search(r"\$[^\s\w]{0,2}[\w@*?]*\[", live):
        return False
    bare = "".join('""' if x[0] in "'\"" else x for x in PIECE.findall(text))
    subscript = re.search(r"""[\w"]\[""", bare)
    if subscript and re.search(r"\]\+?=", bare[subscript.end():]) or re.search(r"(?<![\w-])[A-Za-z_]\w*\+=", bare) or \
            re.search(r"\{[^\s{}]+\}\s*%s?[<>]" % re.escape(OP), bare):
        return False
    return not any(WINPATH.match(w) and re.match(r"[-+]", re.sub(r"""[\\'"]""", "", w)) for w in text.split())


def steady_test(cmd, args, words):
    """test, [ and [[: no operator, option or number may come from an expansion, since -v and the numeric operators
    evaluate their operand."""
    if cmd != "[[" and any(splits and w not in ("$?", "$#") or w.startswith("{") for w, splits in words):
        return False
    args = [a for a in args if a not in ("]", "]]")]
    if {"-v", "-R"} & set(args):
        return False
    for k, a in enumerate(args):
        near = args[max(0, k - 1):k] + args[k + 1:k + 2]
        if a in NUMERIC_TEST and not all(re.match(r"^(\d+|\$[#?])$", side) for side in near) or \
                a == "-t" and not all(side.isdigit() for side in args[k + 1:k + 2]) or \
                a.startswith("$") and len(args) > 1 and not any(side in TEST_OPS | NUMERIC_TEST or re.match(r"^-[a-zA-Z]$", side)
                                                                for side in near):
            return False
    return True


def steady(text, nested, toks, assigns, redirs, depth):
    """One command that can't change what a later command word on the line runs: no variable, function, alias, option
    or file a reader looks at."""
    if not all(steady_line(body, depth + 1) for body in nested) or bash_write_targets(toks or [":"], redirs):
        return False
    words = raw_words(text, nested)
    if not plain_text(text, words):
        return False
    if not toks:
        return all(SAFE_ENV.match(a) or a.partition("=")[0] in STEADY_NAMES for a in assigns)
    cmd, args = toks[0], toks[1:]
    at = next((k for k, (w, _) in enumerate(words) if cmd_name(w.lstrip("({")) == cmd and not re.match(r"\w+=", w)), None)
    if at is None:
        return False
    words = words[at + 1:]
    if cmd == "read":
        return all(a == "IFS=" for a in assigns) and all(a == "-r" or a in LOOP_NAMES for a in args)
    if not quiet(toks, assigns):
        return False
    if cmd in PROGRAM_WORD and (any(re.search(r"[$`]|^\{", w) for w, _ in words) or
                                any(x[0] == "\\" for x in PIECE.findall(text))):
        return False
    if cmd in OPTION_RISK:
        plain = [w for w, _ in words]
        ends = plain.index("--") if "--" in plain else len(words)
        if any(may_be_option(*w) and not (cmd == "git" and k == 1 and plain[0] == "-C" and not w[1])
               for k, w in enumerate(words[:ends])):
            return False
    if cmd in ("bash", "sh", "zsh", "dash", "ksh", "eval", "pwsh", "powershell", "cmd"):
        # Its text is judged as written, so nothing in it may still expand; and a shell gets nothing but that text.
        if any(re.search(r"[$`]|^\{", w) for w, _ in words):
            return False
        if cmd in ("pwsh", "powershell", "cmd"):
            return windows_shell_code(toks)[0] == "code"
        if cmd != "eval" and (len(args) != 2 or not re.match(r"^-[leux]*c[leux]*$", args[0])):
            return False
        return steady_line(" ".join(args) if cmd == "eval" else args[1], depth + 1)
    if cmd == "for":
        return "in" in args and all(name in LOOP_NAMES for name in args[:args.index("in")]) and \
            not any(word.startswith("-") for word in args)  # an option for the reader in the loop
    if cmd in ("cd", "pushd", "popd"):
        return all(a in ("-", "--", "-P", "-L") or not re.match(r"[-+]", a) for a in args)
    if cmd == "set":
        return bool(args) and all(STEADY_SET.match(a) for a in args)
    if cmd in ("break", "continue", "exit"):  # zsh evaluates the number
        return all(re.match(r"^(\d+|\$\?)$", a) for a in args)
    if cmd == "export":
        return all(SAFE_ENV.match(a) for a in args) and not any(splits for _, splits in words)
    if cmd == "printf":  # -v sets a variable; %d and * evaluate their argument as arithmetic in some shells
        return bool(args) and args[0][:1] not in ("-", "$", "`") and not may_be_option(*words[0]) and \
            not any(w.startswith("{") for w, _ in words) and bool(PLAIN_FORMAT.match(args[0]))
    if cmd in ("test", "[", "[["):
        return steady_test(cmd, args, words)
    if cmd in ("uniq", "wait"):  # uniq's second operand is a file it writes; wait -p NAME sets a variable
        return all(re.match(r"-[^p]*$", a) for a in args) and not any(splits for _, splits in words)
    if cmd in ("sort", "gsort"):
        return not any(re.match(r"-[^-]*[oT]|--(o|c|t)", a) for a in args)
    if cmd == "git":  # quiet() has judged its options: -c color.ui= is fine
        sub, rest = git_subcommand(toks)
        return sub in READ_ONLY_GIT | {"merge-base"} or (sub, (rest or [""])[0]) in GIT_LOOKS or _after_reads(toks)
    return cmd in STEADY_WORDS | FILTERS or reads_only(toks, text) or harmless(text)


def steady_line(cmd, depth):
    """Every command of a whole text is steady()."""
    return steady_text(cmd, depth, ESCAPES[0])


@functools.lru_cache(maxsize=4096)
def steady_text(cmd, depth, escapes):
    if depth > MAX_DEPTH or re.search(r"(?<![\w-])case\s", cmd) and not re.search(r"(?<![\w-])esac(?![\w-])", cmd):
        return False  # the ) of a case pattern was taken for the end of a $(...)
    state, (cmd, docs) = {}, split_heredocs(cmd)
    pipes = shell_parts(cmd, False, state)
    return not state["open"] and not state["odd"] and steady_docs(docs, depth) and all(
        steady(text, nested, *simple_part(text, nested), depth) for pipe in pipes for text, nested in pipe)


def steady_docs(docs, depth):
    """The heredoc bodies the shell expands hold no expansion that can assign or calculate, and their substitutions
    are steady_line()."""
    for _, quoted, body in docs:
        if quoted:
            continue
        body = body.replace("\\\n", "")
        if body.count("${") != len(PLAIN_EXPANSION.findall(body)) or re.search(r"\$\(\(|\$[^\s\w]{0,2}[\w@*?]*\[", body) or \
                not all(steady_line(_balanced(body, m.end())[0], depth + 1) for m in re.finditer(r"\$\((?!\()", body)) or \
                not all(steady_line(part, depth + 1) for part in body.split("`")[1::2]):
            return False
    return True


def loop_rounds(pipes):
    """{pipeline that opens an outermost loop: the pipeline that holds its `done`}. A loop with no `done` found (zsh's
    `while x { ... }`) runs to the end of the text."""
    rounds, level, start = {}, 0, 0
    for i, parsed in enumerate(pipes):
        for text, _, toks, _, _ in parsed:
            if LOOP_OPEN.match(text.strip()) or toks and toks[0] in ("for", "select"):
                if not level:
                    start = i
                    rounds[i] = len(pipes)
                level += 1
            elif re.match(r"done(?!\S)", text.strip()) and level:  # a quoted "done" is a command
                level -= 1
                if not level:
                    rounds[start] = i
    return rounds


NAMED_FUNCTION = re.compile(r"(?:^|[;&|{(\n]|\b(?:then|do|else)\b)[^\S\n]*(?:function\s+(?:\w+:)?([\w.-]+)|([\w.-]+)\s*\(\s*\))", re.I)


def defines(cmd, commands):
    """The names this text gives a function or an alias."""
    bare = re.sub(r"\\.|'[^']*'|\"[^\"]*\"", "''", cmd)
    out = {a or b for a, b in NAMED_FUNCTION.findall(bare)} | set(re.findall(r"\b(?:alias|function):[\\/]?([\w.-]+)", bare, re.I))
    for toks in commands:
        if toks[0] == "alias":
            out |= {t.partition("=")[0] for t in toks[1:] if "=" in t}
        elif toks[0] in ("set-alias", "new-alias", "sal", "nal"):
            named = [v for t, v in zip(toks[1:], toks[2:]) if re.match(r"^-n(a(me?)?)?$", t, re.I)]
            out |= set(named or [t for before, t in zip(toks, toks[1:]) if t[0] != "-" and before[0] != "-"][:1])
    return {name.lower() for name in out}


# {a,b}: also with a pair of braces in it that isn't a list, {a,{x},b}
BRACE_LIST = re.compile(r"(?<!\$)\{((?:[^{},]|\{[^{},]*\})*,(?:[^{}]|\{[^{},]*\})*)\}")


def brace_words(word):
    """The word as it is written, and what a shell makes of the {a,b} in it. In zsh and ksh `$X{a,b}` is `${X}a ${X}b`, and X
    may end in a slash."""
    # $(X) stands for ${X}, so that the only braces left are those of a list
    todo = [re.sub(r"\$\{([^{}]*)\}|\$(\w+)(?=\{)", lambda m: "$(%s)" % (m.group(1) or m.group(2) or "").replace(",", ""), word)]
    out = [word]
    while todo:
        w = todo.pop()
        m = len(out) + len(todo) <= 64 and BRACE_LIST.search(w)
        parts = m.group(1).split(",") if m else []
        copies = len(out) + len(todo) + len(parts)
        if m and copies * (len(w) - len(m.group(1))) < 10 ** 6:  # not thousands of copies of a long word
            todo += [w[:m.start()] + part + w[m.end():] for part in reversed(parts)]
        else:
            out.append(w)
    return list(dict.fromkeys(out))


REMOVES = {"rm", "rmdir", "unlink", "shred", "truncate", "mv", "chmod", "chown", "chgrp", "touch", "remove-item", "ri", "rd", "del",
           "erase", "move-item", "mi", "move", "rename-item", "rni", "ren"}


def takes_policy_folder(word, dirs):
    """Does a glob in this word take in the policy's folder where the command runs (`rm -r .cr*`)?"""
    import fnmatch
    for w in brace_words(word):
        parts = re.split(r"[\\/]+", w)
        k = next((k for k, part in enumerate(parts) if re.search(r"[*?\[]", part)), None)
        if k is None or not parts[k].startswith(".") or not fnmatch.fnmatchcase(".craftsman", parts[k].replace("[^", "[!")):
            continue
        lead = "/".join(parts[:k] + [""])
        if "$" not in lead and any(d and d != STRICT and os.path.exists(os.path.join(d, os.path.expanduser(lead), ".craftsman"))
                                   for d in dirs):
            return True
    return False


@functools.lru_cache(maxsize=8192)
def records_in(folder):
    """The folder that docs/decisions in this one is, links resolved."""
    found = os.path.join(folder, "docs", "decisions")
    return os.path.realpath(found) if os.path.lexists(os.path.join(folder, "docs")) else found


@functools.lru_cache(maxsize=1024)
def records_folder(folder):
    """The docs/decisions that is this folder, or a link to it, in one of the folders above it; else None."""
    real = up = real_folder(folder)
    while True:
        found = os.path.join(up, "docs", "decisions")
        if real in (found, records_in(up)):
            return found
        if os.path.dirname(up) == up:
            return None
        up = os.path.dirname(up)


def reaches_records(word, dirs):
    """Does a word that doesn't spell out docs/decisions lead there from one of these folders: to a record, a glob
    or the folder itself?"""
    for d in dirs:
        if not d or d == STRICT or not word:
            continue
        path = os.path.join(d, os.path.expanduser(word))
        if (os.path.isdir(path) or re.search(r"decisions[\\/.]*$", path)) and records_folder(path):
            return True
        folder, name = os.path.split(path)
        if re.search(r"\.md[. ]*$|[*?\[$`{]", name, re.I) and records_folder(folder):
            return True
    return False


def index_only(args):
    """`git restore` with these arguments leaves the working tree alone."""
    flags = args[:args.index("--")] if "--" in args else args
    letters = "".join(a[1:].split("s", 1)[0] for a in flags if re.match(r"^-[A-Za-z0-9]", a))  # -s takes a value
    return ("S" in letters or any(a.startswith("--st") for a in flags)) and \
        "W" not in letters and not any(a.startswith("--w") for a in flags)


def classify(toks, assigns, scan, depth, redirs=(), read_only_pipe=True, text=None, sed_prints=False):
    """One simple command (already tokenized, prefix stripped)."""
    if depth > MAX_DEPTH:
        scan.floor("deny", "nested too deeply to check: wrappers more than %d levels deep" % MAX_DEPTH)
        return
    if re.match(r"git-[a-z]", toks[0]):  # .../git-core/git-update-ref
        toks = ["git", toks[0][4:]] + toks[1:]
    here, scan.dirs = scan.dirs, moved_by(assigns, scan.dirs)
    course, scan.course = scan.course, moved_by(assigns, scan.course, scan.start, scan.said)
    passed_on = [a for a in assigns if not a.startswith("--chdir=")]

    def inside(words, dirs, course):
        """Judge a command that this one runs in `dirs`, with this one's environment."""
        inner, env = strip_prefix(words)
        key = (tuple(inner), tuple(passed_on + env), tuple(dirs), tuple(course))
        if inner and key not in scan.judged:
            scan.judged.add(key)
            outer, scan.dirs, scan.course = (scan.dirs, scan.course), dirs, course
            classify(inner, passed_on + env, scan, depth + 1)
            scan.dirs, scan.course = outer

    # Nested shells: look inside `bash -c "..."`, `eval "..."` and `npm exec -c "..."`,
    # then judge the outer command's own arguments and redirects.
    if toks[0] in SHELLS:
        how, body = shell_code(toks)
        if how == "code":
            packages_from_bash(body, scan, depth + 1)
            toks = [t for t in toks if t != body]
        for op, text in redirs:
            if op == "<<<" and how == "stdin":
                packages_from_bash(text, scan, depth + 1)
    elif toks[0] in ("eval", "iex", "invoke-expression"):
        packages_from_bash(" ".join(toks[1:]), scan, depth + 1)
        toks = toks[:1]
    elif toks[0] in ("cmd", "powershell", "pwsh"):
        how, body = windows_shell_code(toks)
        folders = powershell_call(toks[1:])[2] if toks[0] != "cmd" else []
        if folders:
            scan.dirs = [None]
            scan.course = settle([x for d in scan.course for x in places(d, folders[0], scan.said)], scan.course,
                                 keep=True) if len(folders) == 1 and folders[0] else [STRICT]
        if how == "encoded":
            scan.floor("deny", "remote or decoded execution: `%s -EncodedCommand` hides what it runs" % toks[0])
        elif how in ("code", "glued"):
            packages_from_bash(body, scan, depth + 1, powershell=True)
            plain = re.sub(r"'|(?<!\S)#", "\u00b4", body)  # cmd knows neither: `echo ' & del x & echo '` runs del
            if toks[0] == "cmd" and plain != body:
                packages_from_bash(plain, scan, depth + 1, powershell=True)
            toks = toks[:1] if how == "code" else toks
        for op, said in redirs:
            if op == "<<<" and how == "stdin":
                packages_from_bash(said, scan, depth + 1, powershell=True)
    elif toks[0] in ("find", "fd", "gfind"):  # find ... -exec CMD {} ;
        for i, t in enumerate(toks):
            if t in FIND_EXEC and toks[i + 1:]:
                # -execdir runs in each found file's folder: under the folders find starts from.
                inside(toks[i + 1:], *([None], settle([x for d in scan.course for r in find_starts(toks) for x in places(d, r, scan.said)],
                                                      scan.start, keep=True)) if t in ("-execdir", "-okdir") else (scan.dirs, scan.course))
    for words in wrapped_commands(toks):
        moved = target_dirs(toks[:max(1, len(toks) - len(words))], [], scan.dirs, project=False)
        led = target_dirs(toks[:max(1, len(toks) - len(words))], [], scan.course, project=False, unknown=scan.start, said=scan.said)
        inside(words, moved, led)
        if words and re.search(r"\s", words[0]):  # pnpm exec -c 'npm ci'
            outer, scan.dirs, scan.course = (scan.dirs, scan.course), moved, led
            packages_from_bash(words[0], scan, depth + 1)
            scan.dirs, scan.course = outer
    led = scan.course
    scan.dirs, scan.course = here, course
    sub = check_git(toks, scan, assigns, depth) if toks[0] == "git" else ""
    if toks[0] == "gh":
        check_gh(toks, scan, assigns)
    named = toks
    # A setting given with -c can be a program git starts (core.pager, core.sshCommand).
    before_sub = toks[:len(toks) - len(git_subcommand(toks)[1]) - 1] if sub else []
    settings = [w for t, v in zip(before_sub, toks[1:]) if t in ("-c", "--config-env") for w in [v] + re.split(r"[\s;&|'\"]+", v)]
    if toks[0] == "gh" or sub in ("commit", "tag", "merge", "notes", "stash"):  # prose, not paths
        before, attached = (r"^(-[aqsvenpz]*m|--message)$", r"^(-[aqsvenpz]*m.|--message=)") if sub else \
            (r"^(-[mtbn]|--(message|title|body|subject|notes))$", r"^(-m.|--(message|title|body|subject|notes)=)")
        named = [t for i, t in enumerate(toks) if not (i and re.match(before, toks[i - 1])) and not re.match(attached, t, re.S)]
    if sub in ("branch", "switch", "push"):  # these take no paths, but push can name a program to start
        named = [t for i, t in enumerate(toks) if "::" in t or any(
            re.match(r"^--(rece|e)", x) for x in toks[max(0, i - 1):i + 1])]
    elif sub in ("checkout", "worktree"):
        named = [t for i, t in enumerate(toks) if not (i and toks[i - 1] in ("-b", "-B", "--orphan"))]
    redirs = tuple(redirs) + tuple((">", a[len("--writes="):]) for a in assigns if a.startswith("--writes="))
    named = named + [t for op, t in redirs if op != "<<<" and not op.startswith("<<")]
    in_name = r"(^|[^\w-])integration-policy" if toks[0] in ("git", "gh") else "integration-policy"  # not in a branch's name

    def on_policy(words):
        return any(re.search(in_name, t.lower()) or re.search(r"(^|[^\w.-])\.craftsman(/|$)", canon(t)) for t in words)
    writes = bash_write_targets(toks, redirs, here)
    # The words of a list in braces count where the command removes, moves, puts back or writes what they name, not in
    # `mkdir -p docs/{decisions,plans}` or `tar --exclude={node_modules,.craftsman}`.
    changes = toks[0] in REMOVES or sub in ("rm", "mv", "restore", "checkout", "clean") or toks[0] in scan.defined or \
        sub == "stash" and git_subcommand(toks)[1][:1] not in (["list"], ["show"]) or toks[0] in ("find", "fd", "gfind") and any(
            t == "-delete" or t in FIND_RUNS and any(_base(w) in REMOVES for w in strip_prefix(toks[i + 1:i + 20])[0][:1])
            for i, t in enumerate(toks))
    spelled = named + [t for word in (named if changes else writes) for t in brace_words(word)]
    refs_policy = on_policy(spelled + settings)
    # `git restore --source docs/decisions a.js` takes a.js from a branch.
    refs_decisions = any(re.search(r"(^|[^\w.-])docs/decisions(/|$)", canon(t)) and not (
        sub == "restore" and (t.startswith("--source=") or i and spelled[i - 1] in ("-s", "--source"))) for i, t in enumerate(spelled))
    read_only = (toks[0] in READ_ONLY_CMDS or (toks[0] == "git" and sub in READ_ONLY_GIT and not git_runs_program(sub, toks) and not on_policy(settings)) or
                 validates(toks) or toks[0] in FIND_CMDS and reads_only(toks, text, assigns) or sed_prints or
                 toks[0] == "for" and scan.reading) and not writes and read_only_pipe
    if refs_policy and read_only and (not scan.steady or toks[0] in scan.defined):
        scan.floor("deny", "policy tamper: another part of this command may change what `%s` runs (a variable, function, "
                           "alias, a program outside the system's own folders or anything this guard doesn't know to be "
                           "harmless). Read the policy in a command of "
                           "its own, with a plain reader such as cat or grep" % " ".join(toks)[:120])
    if refs_policy and not read_only:
        scan.floor("deny", "policy tamper: `%s` touches the integration policy and may write or delete it. "
                           "Only the owner changes the policy, through the Edit/Write tools or by hand"
                           % " ".join(toks)[:120])
    for target in writes:
        if is_policy_file(target):
            scan.floor("deny", "policy tamper: %s written through Bash, where the guard can't check the result"
                       % os.path.basename(target))
        elif is_decision_record(target):
            scan.floor("ask", "decision record %s written through Bash (only the owner approves; an agent may "
                              "draft AWAITING_OWNER_DECISION)" % os.path.basename(target))
        elif manifest_kind(target):
            scan.pkgs.append(("bash-write", "%s (written through Bash)" % os.path.basename(target), "", set(), ()))
    staging = toks[0] == "git" and (sub in ("add", "commit", "stage", "reset") or
                                    sub == "restore" and index_only(git_subcommand(toks)[1]))
    if refs_decisions and not read_only and not staging and not any(is_decision_record(t) for t in writes):
        scan.floor("ask", "decision record changed through Bash (`%s`); only the owner approves"
                   % " ".join(toks)[:100])
    elif refs_decisions and read_only and toks[0] in scan.defined:
        scan.floor("ask", "decision record given to `%s`, which this command defines itself (a function or an alias), so "
                          "the guard can't tell what it does; only the owner approves" % toks[0])
    moves = sub in ("rm", "mv", "restore", "checkout")
    if toks[0] in REMOVES or moves or writes:
        if sub:  # git -C docs rm ...
            for v in [v for t, v in zip(before_sub, toks[1:]) if t == "-C"][:MAX_DIRS]:
                led = settle([x for d in led for x in places(d, v, scan.said)], [None])[:MAX_DIRS]
        args = [] if staging else git_subcommand(toks)[1] if moves else toks[1:] if toks[0] in REMOVES else []
        operand = [t for i, t in enumerate(args) if not t.startswith("-") and not (  # the name of a branch is no path
            sub in ("checkout", "restore") and i and args[i - 1] in ("-b", "-B", "--orphan", "-s", "--source"))]
        if not refs_policy and any(takes_policy_folder(t, led) for t in (operand if sub in ("", "rm", "mv") else [])):
            scan.floor("ask", "policy folder: a pattern in `%s` also matches .craftsman, which holds the integration policy. Name "
                              "the files instead" % " ".join(toks)[:100])
        if not refs_decisions and any(reaches_records(w, led) for t in operand + writes for w in brace_words(t)[:200]):
            scan.floor("ask", "decision record changed through Bash (`%s`, in its folder); only the owner approves"
                       % " ".join(toks)[:100])
    runner = next(((p, e) for p, e in RUNNERS if toks[: len(p)] == p), None)
    if runner:
        parse_runner(toks, runner, scan, depth, assigns)
        return
    words = [t for t in toks if not t.startswith("-")]
    marks = [a.partition("=")[2] for a in assigns if a.startswith("--placeholder=")]
    if "--xargs" in assigns and toks[0] != "claude" and toks[0] in MANAGERS and (
            leading_options(toks, 1, ())[1] >= len(toks) or
            any(m in words[n] and len(p) > n and p[:n] == words[:n]
                for m in marks for n in range(1, min(3, len(words))) for p, _ in INSTALLERS + RUNNERS) or
            any(p[:len(words)] == words and len(p) > len(words) for p, _ in INSTALLERS + RUNNERS)):
        scan.floor("deny", "hidden install: xargs gives `%s` its subcommand, so the guard can't tell what it fetches or "
                           "runs" % " ".join(words))
    if toks[:1] == ["yarn"] and all(t.startswith("-") for t in toks[1:]) and \
            not {"--version", "-v", "--help", "-h"} & set(toks[1:]):
        prefix, eco = ["yarn"], "npm"   # bare `yarn` installs the project
    else:
        prefix, eco = next(((p, e) for p, e in INSTALLERS if toks[: len(p)] == p), (None, None))
    if not prefix:
        return
    flag_key = "npm-other" if eco == "npm" and toks[0] != "npm" else eco
    common = NODE_VALUE_FLAGS.get(toks[0], {"--registry"}) if eco == "npm" else VALUE_FLAGS_COMMON
    value_flags = common | VALUE_FLAGS.get(flag_key, set()) | set(DIR_FLAGS.get(toks[0], ()))
    names, skip, registry, local = [], False, [], False
    rest = toks[len(prefix):]
    if toks[0] == "pipx":  # --pip-args holds pip options
        rest = [x for i, t in enumerate(rest) for x in (
            tokens_of(t.partition("=")[2]) if t.startswith("--pip-args=") else tokens_of(t) if i and rest[i - 1] == "--pip-args" else [t])]
    instead, beside = SOURCE_FLAGS.get(eco, ((), ()))
    sources = {"default"} - ({"default"} if "--no-index" in rest else set())
    for i, t in enumerate(rest):
        if skip:
            skip = False
            continue
        if t.startswith("-"):
            base = t.split("=", 1)[0]
            local = local or eco == "pypi" and re.match(r"^(-[re]$|--req|--edit)", t) is not None
            if eco == "npm" and re.match(r"^--@[^:]+:registry$", base):
                base = "--index"  # one scope's registry, next to the default
            elif toks[0] in ("npm", "pnpm", "pip") and len(base) > 4:  # abbreviations
                base = next((f for f in instead + beside if f.startswith(base)), base)
            named = base in instead + beside or base == "--index"
            if named:
                value = t.partition("=")[2] if "=" in t else (rest[i + 1:] or [""])[0]
                if base in instead:
                    sources.discard("default")
                value = re.sub(r"^[\w-]+=(?=\w+:)", "", value)  # uv: name=url
                sources.add("default" if DEFAULT_SOURCE.match(value) else value.rstrip("/"))
                if base != "--path":
                    registry.append("%s %s" % (t.partition("=")[0], value))
            if t in value_flags or named and "=" not in t:
                skip = True
            continue
        if re.match(r"^((https?|git\+\w+|git|ftp)://|(github|gitlab|bitbucket|git\+\w+):)", t) or re.search(r"\.(tgz|tar\.gz|zip)$", t) and "://" in t:
            scan.floor("ask", "direct URL install (%s) bypasses the registry and its integrity "
                              "metadata" % t[:100])
            names.append((t, t))
            continue
        if eco == "pypi" and re.search(r"@\s*(\w+\+)?\w+://", t):  # name @ url
            scan.floor("ask", "direct URL install (%s) bypasses the registry and its integrity metadata" % t[:100])
        elif t.startswith((".", "/", "~")) or (eco == "pypi" and t.endswith((".txt", ".whl"))):
            local = local or not t.endswith(".whl")
            continue  # a local path or file, not a new package
        if eco == "mcp":
            names.append((t, t))  # `claude mcp add <name> ...`: only the server name
            break
        names.append((strip_version(eco, t), t))
    if prefix == ["pipx", "inject"]:
        names = names[1:]  # the first one is the environment
    elif prefix[-1] == "global-activate":
        names = names[:1]  # then its version
    if "--xargs" in assigns:
        names.append(("packages named through xargs", ""))
    for variable, value in scan.sources:
        if variable.startswith(SOURCE_ENV.get(eco, ("-",))):
            registry.append("%s=%s" % (variable, value))
            sources.add(value.rstrip("/"))
    flags = {"from: " + x for x in sources}
    if registry:
        flags.add("registry")
        scan.floor("ask", "untrusted registry or index (%s): a package from a non-default source "
                          "is the dependency-confusion path" % ", ".join(registry)[:120])
    dirs = target_dirs(toks, assigns, scan.dirs)
    trusts = prefix == ["bun", "add"] and any(t.startswith("--trust") for t in rest)  # else bun add runs no scripts
    scripted = (tuple(prefix) in SCRIPTED_PREFIXES or trusts) and not scripts_disabled(tuple(prefix), rest, assigns)
    if scripted and names:
        flags.add("scripts")
    if scripted and (local or not names):  # an approval of the named package says nothing about the rest
        scan.project_installs.append((" ".join(toks[:len(prefix) + 2])[:80], dirs))
    for n, spec in names:
        if n:
            scan.pkgs.append((eco, n, spec, set(flags), dirs))


def parse_runner(toks, runner, scan, depth, assigns):
    """Every package a runner invocation selects: each -p/--package (npm) or
    --from/--spec/--with/-w (uv, pipx) value, also in --flag=value form and
    comma lists, and, when none is given, the first positional token.
    `npm exec -c '...'` is parsed as a command too. `uv run` fetches only its
    --with packages and a script given as a URL, `go run` only module@version."""
    prefix, eco = runner
    rest = toks[len(prefix):]
    pkg_flags = RUNNER_PKG_FLAGS[eco]
    value_flags = GO_RUN_VALUE_FLAGS if eco == "go" else RUNNER_VALUE_FLAGS
    if eco == "npm":
        value_flags = {"--registry", "--cache", "--userconfig"} | NODE_VALUE_FLAGS.get(toks[0], set()) | set(DIR_FLAGS[toks[0]])
    if eco == "go":
        rest = [re.sub(r"^--(?=\w)", "-", t) for t in rest]
    given = first_operands(rest, value_flags | pkg_flags, eco == "go")
    if "--xargs" in assigns:
        marks = [a.partition("=")[2] for a in assigns if a.startswith("--placeholder=")]
        calls = [v for t, v in zip(rest, rest[1:]) if t in ("-c", "--call")] + [t[7:] for t in rest if t.startswith("--call=")]
        calls = calls if eco == "npm" else []
        given = [t for t in given if t not in calls]
        filled = any(t.startswith(m) or eco == "go" and m in t and not t.startswith((".", "/")) for m in marks for t in given)
        # npm exec -c 'eslint {}' fills in an argument; '{}' or 'sh -c {}' a command.
        for m in marks:
            calls = [body.replace(m, "xargs-word") for body in calls]
        starts = [c[0] for body in calls for p in all_pipes(body) for _, toks, _ in p for c in commands_in(toks)]
        into_call = any("xargs-word" in c or c in SHELLS | {"eval"} for c in starts)
        if calls and (not marks or into_call) or not given and not calls or filled:
            scan.runners.append((eco, "", "whatever xargs passes to `%s`" % " ".join(prefix), "pkg", [None]))
        elif given:  # what follows the command can't choose another directory
            assigns = [a for a in assigns if a != "--xargs"]
    dirs = target_dirs(toks, assigns, scan.course, runner=True, unknown=scan.start, said=scan.said)
    if prefix == ["uv", "run"] and any(re.match(r"^https?://", t, re.I) for t in given):
        scan.floor("deny", "remote or decoded execution: `uv run` downloads and runs a script from a URL")
    if eco == "go":
        for t in given:
            if "@" in t and not t.startswith((".", "/")):
                scan.runners.append((eco, strip_version(eco, t), t, "pkg", dirs))
        return
    selected, positional, skip = [], None, False
    for i, t in enumerate(rest):
        if skip:
            skip = False
            continue
        if t == "--":
            if positional is None and i + 1 < len(rest):
                positional = rest[i + 1]
            break
        base, eq, val = t.partition("=")
        if base in ("-c", "--call") and eco == "npm":
            body = val if eq else (rest[i + 1] if i + 1 < len(rest) else "")
            packages_from_bash(body, scan, depth + 1)
            skip = not eq
            continue
        if base in pkg_flags:
            v = val if eq else (rest[i + 1] if i + 1 < len(rest) else "")
            selected += [x for x in v.split(",") if x]
            skip = not eq
            continue
        if t.startswith("-"):
            skip = t in value_flags
            continue
        if positional is None:
            positional = t
            break
    for spec in selected:
        scan.runners.append((eco, strip_version(eco, spec), spec, "pkg", dirs))
    if prefix == ["uv", "run"]:
        return
    if prefix[1:] in (["init"], ["create"]) and positional and not positional.startswith((".", "/", "~")):
        scan.runners.append((eco, "create-" + positional, positional + " (its create-* package)", "pkg", dirs))
        return
    if positional and not selected and not positional.startswith((".", "/", "~")):
        scan.runners.append((eco, strip_version(eco, positional), positional, "bin", dirs))


# Runner options that take no value.
SWITCH = re.compile(r"^(-[qvsnyU]+|--(quiet|verbose|yes|locked|frozen|isolated|exact|active|offline|native-tls|dev|only-dev|script|preview"
                    r"|gui-script|managed-python|refresh|reinstall|upgrade|compile-bytecode|all-[a-z-]+"
                    r"|no-(?!group|extra|(binary|build|sources|build-isolation)-package)[a-z-]+))$")


def first_operands(rest, value_flags, all_known=False):
    """The word a runner takes as its package or command. A word after an option
    this parser doesn't know may be that option's value, so then the next one is
    returned too, and so on."""
    out, i = [], 0
    while i < len(rest):
        t = rest[i]
        if t == "--":
            return out + rest[i + 1:i + 2]
        if t in ("-m", "--module"):
            return out + rest[i + 1:i + 2]
        if t.startswith("-") and t != "-":
            i += 2 if t in value_flags or re.match(r"^--?(index|default-index|extra-index-url|find-links|f|p)$", t) else 1
            continue
        out.append(t)
        before = rest[i - 1] if i else ""
        if all_known or not before.startswith("-") or "=" in before or SWITCH.match(before):
            break
        i += 1
    return out


def bash_write_targets(toks, redirs=(), dirs=()):
    """Files a simple command writes: redirect targets, tee arguments, the file
    operands of sed -i / perl -i / yq -i, output options, and the last operand
    of cp / mv."""
    out = [t for op, t in redirs if ">" in op and t and not re.match(r"^(\d+|-|/dev/(null|stdout|stderr|tty)|nul|\$null)$", t, re.I)]
    cmd, args = toks[0], toks[1:]
    plain = [a for a in args if not a.startswith("-")]
    out += [a.split("=", 1)[1] for a in args if re.match(r"^(--output|--output-file|of)=", a)]
    out += [v for a, v in zip(args, args[1:]) if a in ("-o", "--output") and cmd in ("sort", "git", "curl", "wget")
            or a == "-O" and cmd == "wget"]
    if cmd in ("yq", "jq") and any(re.match(r"^-\w*i|^--in-?place", a) for a in args):
        out += plain
    if cmd == "tee":
        out += plain
    elif cmd in ("sed", "gsed", "perl") and any(a.startswith("-i") or a == "--in-place" or re.match(r"^-\w*i", a) for a in args):
        out += plain[1:]  # the first operand is the script
    elif cmd in ("cp", "mv", "install", "ln", "copy", "move", "copy-item", "move-item", "cpi", "mi"):
        if cmd == "install":
            plain = operands(args, {"-m", "-o", "-g", "-S"})
        into = next((a.split("=", 1)[1] if "=" in a else a[2:] if re.match(r"^-t.", a) else v for a, v in zip(args, args[1:] + [""])
                     if cmd in ("cp", "mv", "install", "ln") and re.match(r"^(-t|-[A-Za-z]*t$|--t[a-z-]*(=|$))", a)), "")
        dest, sources = (into, [p for p in plain if p != into]) if into else ((plain or [""])[-1], plain[:-1])
        if sources:
            out += [] if into else [dest]
            if into or len(sources) > 1 or re.search(r"(^|[\\/])\.{0,2}$", dest) or any(
                    d and os.path.isdir(resolve_dir(d, dest) or "") for d in dirs):
                out += [f for f in (dest + "/" + re.split(r"[\\/]", p)[-1] for p in sources)
                        if manifest_kind(f) or is_policy_file(f) or is_decision_record(f)]
    elif cmd in ("set-content", "sc", "add-content", "ac", "out-file", "tee-object", "new-item", "ni", "clear-content"):
        out += [a for a in re.split(r"[:,]", " ".join(args).replace(" ", ","))
                if manifest_kind(a) or is_policy_file(a) or is_decision_record(a)]
    return out


@functools.lru_cache(maxsize=4096)
def canon(path):
    """A path as Windows and case-insensitive filesystems see it: one separator,
    no `.`, `..` or empty segments, no trailing dots or spaces and no NTFS
    stream (`package.json::$DATA` is package.json), lower case."""
    out = []
    for i, seg in enumerate(re.split(r"[\\/]+", path.strip())):
        if not (i == 0 and re.match(r"^[A-Za-z]:$", seg)):
            seg = seg.split(":", 1)[0] if ":" in seg and "=" not in seg else seg
            if seg not in (".", ".."):
                seg = seg.rstrip(". ")
        if seg == "..":
            if out and out[-1] not in ("", ".."):
                out.pop()
                continue
        elif seg == "." or (seg == "" and i):
            continue
        out.append(seg)
    return "/".join(out).lower()


def _base(path):
    return canon(path).rsplit("/", 1)[-1]


def is_policy_file(path):
    return _base(path).lower() == "integration-policy.yaml"


def is_decision_record(path):
    p = canon(path)
    return p.endswith(".md") and ("/docs/decisions/" in p or p.startswith("docs/decisions/"))


# --------------------------------------------------------------------------
# Manifests: the dependencies a file declares
# --------------------------------------------------------------------------

def manifest_kind(path):
    base = _base(path).lower()
    if base in ("package.json", "composer.json"):
        return "json"
    if base == ".mcp.json":
        return "mcp"
    if base in ("pubspec.yaml", "pubspec.yml"):
        return "pubspec"
    if base in ("pyproject.toml", "cargo.toml"):
        return "toml"
    if re.match(r"^requirements.*\.(txt|in)$", base):
        return "requirements"
    if base == "go.mod":
        return "gomod"
    if base in ("build.gradle", "build.gradle.kts") or base.endswith(".versions.toml"):
        return "gradle"
    if base == "pom.xml":
        return "pom"
    if base.endswith((".csproj", ".fsproj")):
        return "csproj"
    if base == "gemfile":
        return "gemfile"
    if re.match(r"^(docker-)?compose(\.[\w-]+)?\.ya?ml$", base):
        return "compose"
    return None


JSON_DEP_KEYS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies",
                 "require", "require-dev")
JSON_PIN_KEYS = ("overrides", "resolutions", "pnpm")  # rewrite what a dependency resolves to


def _json_deps(text, eco="npm"):
    try:
        d = json.loads(text)
    except Exception:
        d = None
    if isinstance(d, dict):
        out = {}
        for k in JSON_DEP_KEYS:
            if isinstance(d.get(k), dict):
                for n, v in d[k].items():
                    if n != "php" and not n.startswith("ext-"):
                        out[(eco, n)] = v if isinstance(v, str) else json.dumps(v, sort_keys=True)
        for k in JSON_PIN_KEYS:
            if k in d:
                out[("override", k)] = json.dumps(d[k], sort_keys=True)
        return out
    # A fragment (an Edit's new_string with no file to apply it to): only lines
    # inside a dependency block the fragment itself opens.
    out, inside = {}, False
    for line in text.splitlines():
        s = line.strip()
        if re.match(r'^"(%s)"\s*:\s*\{' % "|".join(JSON_DEP_KEYS), s):
            inside = True
            continue
        if inside and s.startswith("}"):
            inside = False
            continue
        m = re.match(r'^"([^"]+)"\s*:\s*"([^"]*)"', s)
        if inside and m:
            out[(eco, m.group(1))] = m.group(2)
    return out


def _mcp_servers(text):
    try:
        d = json.loads(text)
        return {("mcp", n): json.dumps(v, sort_keys=True) for n, v in (d.get("mcpServers") or {}).items()}
    except Exception:
        return {}


PUB_SECTIONS = {"dependencies", "dev_dependencies", "dependency_overrides"}
PUB_SDK = {"flutter", "flutter_test", "flutter_localizations", "flutter_driver", "flutter_web_plugins"}


def _pubspec_deps(text):
    out, section, child_indent, last = {}, None, None, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*:\s*(.*)$", line)
        if indent == 0:
            section = m.group(1) if m else None
            child_indent = None
            continue
        if section not in PUB_SECTIONS:
            continue
        if child_indent is None and m:
            child_indent = indent
        if m and indent == child_indent:
            last = m.group(1) if m.group(1) not in PUB_SDK else None
            if last:
                out[("pub", last)] = m.group(2).strip()
        elif last and indent > (child_indent or 0):
            if m and m.group(1) == "sdk":
                out.pop(("pub", last), None)  # integration_test: sdk: flutter ships with the SDK
                last = None
            else:
                out[("pub", last)] = (out.get(("pub", last), "") + " " + line.strip()).strip()
    return out


_TOML_DEP = (r"(?:(?:target\..+\.)?(?:dev-|build-)?dependencies"
             r"|workspace\.(?:dev-)?dependencies"
             r"|tool\.poetry\.(?:dev-)?dependencies"
             r"|tool\.poetry\.group\.[^.]+\.dependencies)")
TOML_DEP_TABLE = re.compile("^" + _TOML_DEP + "$")
TOML_DEP_SUBTABLE = re.compile("^" + _TOML_DEP + r"\.([^.]+)$")  # [dependencies.serde]
PEP508 = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.-]*)\s*(?:\[[^\]]*\])?\s*(?:[<>=!~;@(].*)?$")


def _reqs(fragment, eco):
    out = {}
    for q in re.findall(r'"([^"]+)"|\'([^\']+)\'', fragment):
        m = PEP508.match(q[0] or q[1])
        if m:
            out[(eco, m.group(1))] = (q[0] or q[1]).strip()
    return out


def _toml_deps(text, eco="pypi"):
    out, table, in_array, sub = {}, "", False, None
    for line in text.splitlines():
        s = line.split(" #", 1)[0].strip()
        if not s or s.startswith("#"):
            continue
        if in_array:
            out.update(_reqs(s, eco))
            if "]" in s:
                in_array = False
            continue
        h = re.match(r"^\[\[?\s*([^\]]+?)\s*\]\]?$", s)
        if h:
            table = h.group(1).replace('"', "")
            m = TOML_DEP_SUBTABLE.match(table)
            sub = m.group(1) if m and not TOML_DEP_TABLE.match(table) else None
            if sub:
                out[(eco, sub)] = ""
            continue
        kv = re.match(r'^"?([A-Za-z0-9_.-]+)"?\s*=\s*(.*)$', s)
        if not kv:
            continue
        key, val = kv.group(1), kv.group(2)
        if sub:
            out[(eco, sub)] = (out[(eco, sub)] + " %s=%s" % (key, val)).strip()
            continue
        array_of_reqs = ((table == "project" and key == "dependencies")
                         or table in ("project.optional-dependencies", "dependency-groups")
                         or (table == "tool.uv" and key == "dev-dependencies"))
        if array_of_reqs and val.startswith("["):
            out.update(_reqs(val, eco))
            in_array = "]" not in val
        elif TOML_DEP_TABLE.match(table) and key.split(".", 1)[0] != "python":
            name = key.split(".", 1)[0]  # serde.workspace = true -> serde
            out[(eco, name)] = (out.get((eco, name), "") + " " + (key[len(name):] + "=" + val if "." in key else val)).strip()
        elif table == "tool.uv.sources" or table.startswith("tool.uv.sources."):
            out[("source", key)] = val  # a uv source rewrites where a dependency comes from
    return out


GRADLE_CONF = (r"(?:implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly"
               r"|androidTestImplementation|debugImplementation|releaseImplementation|kapt|ksp"
               r"|annotationProcessor|classpath|coreLibraryDesugaring|platform)")


def _gradle_deps(text):
    out = {}
    for g, rest in re.findall(GRADLE_CONF + r"""\s*\(?\s*["']([\w.-]+:[\w.-]+)((?::[^"']*)?)["']""", text):
        out[("maven", g)] = rest.lstrip(":")
    for line in text.splitlines():
        m = re.match(r"""^\s*[\w.-]+\s*=\s*\{([^}]*)\}""", line)
        if m:
            body = m.group(1)
            mod = re.search(r"""\bmodule\s*=\s*["']([\w.-]+:[\w.-]+)["']""", body)
            grp = re.search(r"""\bgroup\s*=\s*["']([\w.-]+)["']""", body)
            nam = re.search(r"""\bname\s*=\s*["']([\w.-]+)["']""", body)
            key = mod.group(1) if mod else (grp.group(1) + ":" + nam.group(1) if grp and nam else None)
            if key:
                out[("maven", key)] = re.sub(r"\s+", " ", body.strip())
        m = re.match(r"""^\s*[\w.-]+\s*=\s*["']([\w.-]+:[\w.-]+):([^"']+)["']\s*$""", line)
        if m:
            out[("maven", m.group(1))] = m.group(2)
    return out


def protected(path):
    return bool(is_policy_file(path) or is_decision_record(path) or manifest_kind(path))


def eco_of(kind, path):
    base = _base(path).lower()
    return {"json": "composer" if base == "composer.json" else "npm", "mcp": "mcp", "pubspec": "pub",
            "toml": "cargo" if base == "cargo.toml" else "pypi", "requirements": "pypi", "gomod": "go",
            "gradle": "maven", "pom": "maven", "csproj": "nuget", "gemfile": "gem", "compose": "image"}.get(kind, kind)


def dep_specs(kind, text, path=""):
    """{(ecosystem, name): spec} for every dependency the manifest text declares;
    the spec carries the version and the source (registry, git, url, path)."""
    eco = eco_of(kind, path or {"toml": "pyproject.toml", "json": "package.json"}.get(kind, ""))
    if kind == "json":
        return _json_deps(text, eco)
    if kind == "mcp":
        return _mcp_servers(text)
    if kind == "pubspec":
        return _pubspec_deps(text)
    if kind == "toml":
        return _toml_deps(text, eco)
    if kind == "gradle":
        return _gradle_deps(text)
    out = {}
    if kind == "pom":
        for block in re.findall(r"<dependency>(.*?)</dependency>", text, re.S):
            g = re.search(r"<groupId>\s*([^<]+?)\s*</groupId>", block)
            a = re.search(r"<artifactId>\s*([^<]+?)\s*</artifactId>", block)
            if a:
                out[("maven", (g.group(1) + ":" if g else "") + a.group(1))] = re.sub(r"\s+", " ", block.strip())
        return out
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "//")):
            continue
        if kind == "requirements":
            if not s.startswith("-") and not re.match(r"^(\.|/|https?:|git\+)", s):
                out[("pypi", strip_version("pypi", s))] = s.split(" #", 1)[0].strip()
        elif kind == "gomod":
            m = re.match(r"^(?:require\s+)?([\w.-]+\.[\w.-]+/\S+)\s+(v\S+)", s)
            if m:
                out[("go", m.group(1))] = m.group(2)
            m = re.match(r"^replace\s+(\S+).*=>\s*(.+)$", s)
            if m:
                out[("source", m.group(1))] = m.group(2).strip()
        elif kind == "csproj":
            m = re.search(r'<PackageReference\s+Include="([^"]+)"(.*)', s)
            if m:
                out[("nuget", m.group(1))] = m.group(2).strip()
        elif kind == "gemfile":
            m = re.match(r"""^gem\s+["']([^"']+)["'](.*)$""", s)
            if m:
                out[("gem", m.group(1))] = m.group(2).strip()
        elif kind == "compose":
            m = re.match(r"""^image\s*:\s*["']?([^"'\s]+)""", s)
            if m:
                image = m.group(1).split("@", 1)[0]
                head, _, last = image.rpartition("/")
                out[("image", (head + "/" if head else "") + last.split(":", 1)[0])] = m.group(1)
    return out


def deps_in(kind, text, path=""):
    """Every dependency the manifest text declares, as a set of (ecosystem, name)."""
    return {k for k in dep_specs(kind, text, path) if k[0] not in ("override", "source")}


def source_of(spec):
    """registry | git | url | path for a manifest spec."""
    s = str(spec).strip().lower()
    if re.search(r"(^|[\s{,\"'])(git\s*=|git\+|git:|github:|gitlab:|bitbucket:)|\.git(#|@|$)|\bgit:\s", s):
        return "git"
    if re.search(r"(^|[\s{,\"'@])(https?|ftp)://|\burl\s*=|\burl:\s", s):
        return "url"
    if re.search(r"(^|[\s{,\"'])(file:|link:|portal:|path\s*=|path:\s|\.{1,2}/|/)", s):
        return "path"
    return "registry"


# Characters a reader doesn't see: in front of or inside a key they hide it from the guard.
INVISIBLE = re.compile("[\x01-\x08\x0e-\x1b\x7f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f"
                       "\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e0fff]")


def no_mark(text):
    """`text` without the byte order mark some Windows tools write first: it hides the first line's key."""
    return text.lstrip("\ufeff")


def before_and_after(tool, ti, path):
    """(text before, text after, exact) of the file. Falls back to the edit's own old/new strings when
    the file can't be read or the edit doesn't apply; `exact` is False in the second case."""
    try:
        with open(path, encoding="utf-8") as f:
            old = f.read()
    except OSError:
        old = None
    if tool == "Write":
        return no_mark(old or ""), no_mark(ti.get("content") or ""), True
    edits = ti.get("edits") if tool == "MultiEdit" else [ti]
    edits = [e for e in (edits or []) if isinstance(e, dict)]
    if old is not None:
        new, applied = old, True
        for e in edits:
            o, n = e.get("old_string") or "", e.get("new_string") or ""
            if o and o in new:
                new = new.replace(o, n) if e.get("replace_all") else new.replace(o, n, 1)
            else:
                applied = False
                break
        if applied:
            return no_mark(old), no_mark(new), True
    return ("\n".join(no_mark(e.get("old_string") or "") for e in edits),
            "\n".join(no_mark(e.get("new_string") or "") for e in edits), not old)


# --------------------------------------------------------------------------
# Approvals and policy
# --------------------------------------------------------------------------

def _read_status(path):
    """(text, status): status is missing, ok or unreadable (a permission error,
    a directory, bytes that are not UTF-8, a NUL byte)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except (FileNotFoundError, NotADirectoryError):
        return "", "missing"
    except OSError:
        return "", "unreadable"
    try:
        text = no_mark(data.decode("utf-8"))
    except UnicodeDecodeError:
        return "", "unreadable"
    return ("", "unreadable") if "\x00" in text else (text, "ok")


def norm(name):
    return re.sub(r"[-_.]+", "-", str(name).strip().strip("'\"").lower())


def name_key(eco, name):
    """What makes two spellings one package in `eco`: PyPI ignores the choice of
    "-", "_" and ".", Cargo that of "-" and "_"; elsewhere they are other packages."""
    eco = str(eco or "").strip().lower()
    if eco in ("", "pypi"):
        return norm(name)
    name = str(name).strip().strip("'\"").lower()
    return name.replace("_", "-") if eco == "cargo" else name


ROOTS = {}


def find_root(start):
    """git toplevel of the nearest existing directory, else the nearest ancestor
    holding .craftsman/ or docs/decisions/, else that directory."""
    d, passed = os.path.abspath(start), []
    while d not in ROOTS and not os.path.isdir(d) and os.path.dirname(d) != d:
        passed.append(d)
        d = os.path.dirname(d)
    if d not in ROOTS:
        ROOTS[d] = root_of(d)
    ROOTS.update(dict.fromkeys(passed, ROOTS[d]))
    return ROOTS[d]


def root_of(d):
    """find_root of an existing directory."""
    try:
        out = git(d, "rev-parse", "--show-toplevel")
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.rstrip("\r\n")  # a space at the end is part of the folder's name
    except Exception:
        pass
    p = d
    while True:
        if os.path.isdir(os.path.join(p, ".craftsman")) or os.path.isdir(os.path.join(p, "docs", "decisions")):
            return p
        if os.path.dirname(p) == p:
            return d
        p = os.path.dirname(p)


def front_matter_text(text):
    """A record's front matter as a person sees it. An approval counts only as written: a character nobody
    sees never makes one."""
    seen = front_matter(INVISIBLE.sub("", text))
    return front_matter(text) if str(seen.get("state", "")).upper() in APPROVED_STATES else seen


def front_matter(text):
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    data, key = {}, None
    for line in parts[1].splitlines():
        line = line.split(" #", 1)[0].rstrip()
        m = re.match(r"^([A-Za-z_]+)\s*:\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if val.startswith("[") and val.endswith("]"):
                data[key] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
            elif val:
                data[key] = val.strip("'\"")
            else:
                data[key] = []
        elif key and re.match(r"^\s*-\s+", line) and isinstance(data.get(key), list):
            data[key].append(re.sub(r"^\s*-\s+", "", line).strip().strip("'\""))
    return data


# Variables that point git at another repository, object store or ref namespace.
GIT_REDIRECTS = {"GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_REPLACE_REF_BASE", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE"}


def _git_env():
    """In a partial clone git fetches an object it lacks, and the repository's own
    config names the program that does it. A guard must not start that program."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in GIT_REDIRECTS}
    env["GIT_NO_LAZY_FETCH"] = "1"  # git before 2.45 ignores it
    return env


def git(root, *args, **kw):
    """Text answers are decoded as file names are, so a path Git prints is one Python finds on the disk."""
    import subprocess
    names = {"encoding": sys.getfilesystemencoding(), "errors": sys.getfilesystemencodeerrors()}
    return subprocess.run(["git", "--no-replace-objects", "-C", root] + list(args), capture_output=True,
                          timeout=3, env=_git_env(), **(names if kw.get("text", True) else {}))


class _Batch:
    """One `git cat-file --batch` per repository for the life of this process. A call
    reads a ref's commit, several trees and a blob or two; asking one process for
    all of them replaces a git process for each. It ends with this process, when
    its input closes. The same options and environment as git() apply."""
    procs = {}

    @staticmethod
    def once(root, name):
        """The same answer from a git process of its own. Windows takes this way:
        select() can't wait on a pipe there."""
        import subprocess
        out = subprocess.run(["git", "--no-replace-objects", "-C", root, "cat-file", "--batch"],
                             input=name.encode("utf-8") + b"\n", capture_output=True, timeout=3, env=_git_env())
        head, _, rest = out.stdout.partition(b"\n")
        parts = head.decode("utf-8", "replace").split(" ")
        if len(parts) != 3 or not parts[2].isdigit() or len(rest) < int(parts[2]):
            return None
        return parts[0], parts[1], rest[:int(parts[2])]

    @classmethod
    def ask(cls, root, name):
        """(oid, kind, bytes) of the object `name` names, or None when there is none.
        Raises subprocess.TimeoutExpired after 3 s, like git(), and OSError when the
        process is gone."""
        import select, subprocess, time
        if not name or any(c in name for c in "\n\r\0"):
            return None  # a second line would answer the wrong request
        if os.name == "nt":
            return cls.once(root, name)
        p = cls.procs.get(root)
        if p is None or p.poll() is not None:
            p = cls.procs[root] = subprocess.Popen(
                ["git", "--no-replace-objects", "-C", root, "cat-file", "--batch"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, env=_git_env())
        buf, end, fd = bytearray(), time.monotonic() + 3, p.stdout.fileno()

        def fill(until):  # read until `until(buf)` holds
            while not until(buf):
                left = end - time.monotonic()
                if left <= 0 or not select.select([fd], [], [], left)[0]:
                    p.kill()
                    cls.procs.pop(root, None)
                    raise subprocess.TimeoutExpired("git cat-file --batch", 3)
                chunk = os.read(fd, 65536)
                if not chunk:
                    cls.procs.pop(root, None)
                    raise OSError("git cat-file --batch ended")
                buf.extend(chunk)

        try:
            p.stdin.write(name.encode("utf-8") + b"\n")
        except OSError:
            cls.procs.pop(root, None)
            raise
        fill(lambda b: b"\n" in b)
        head, _, rest = bytes(buf).partition(b"\n")
        parts = head.decode("utf-8", "replace").split(" ")
        if len(parts) != 3 or not parts[2].isdigit():  # "<name> missing" or "ambiguous"
            return None
        size = int(parts[2])
        buf[:] = rest
        fill(lambda b: len(b) >= size + 1)
        return parts[0], parts[1], bytes(buf[:size])


def git_object(root, kind, oid, cache={}):
    """The raw object, or None unless its bytes hash to `oid`. Git doesn't check
    that on a read, so an alternate or an edited object file could otherwise
    serve other content under the base commit's id."""
    import hashlib
    if (root, oid) not in cache:
        got = _Batch.ask(root, oid)
        data = got[2] if got and got[1] == kind else None
        ok = data is not None and hashlib.new(
            "sha256" if len(oid) == 64 else "sha1", ("%s %d\0" % (kind, len(data))).encode() + data).hexdigest() == oid
        cache[root, oid] = data if ok else None
    return cache[root, oid]


def tree_at(root, sha, rel):
    """{name: (is a directory, oid)} of directory `rel` at commit `sha`, {} when
    the commit has no such directory. Raises ValueError on an object that is
    missing or not what its id says."""
    commit = git_object(root, "commit", sha)
    if commit is None:
        raise ValueError("commit")
    oid, size = commit[5:5 + len(sha)].decode("ascii"), len(sha) // 2
    for part in [""] + [x for x in rel.split("/") if x]:
        if part:
            is_dir, oid = entries.get(part, (False, None))
            if not is_dir:
                return {}
        raw, entries = git_object(root, "tree", oid), {}
        if raw is None:
            raise ValueError("tree")
        while raw:
            head, raw = raw.split(b"\0", 1)
            mode, name = head.split(b" ", 1)
            entries[name.decode("utf-8", "replace")] = (mode == b"40000", raw[:size].hex())
            raw = raw[size:]
    return entries


def _names_object(root, ref):
    """Whether `ref` names an object, even one that isn't in this clone. rev-parse
    doesn't open the object, so nothing is fetched. It also accepts any full id, so
    a bare id counts only in a partial clone, where its commit may just be missing."""
    try:
        if OBJECT_ID.match(ref.lower()):
            return git(root, "config", "--get-regexp",
                       r"^(extensions\.partialclone|remote\..*\.(promisor|partialclonefilter))$").returncode == 0
        return git(root, "rev-parse", "--verify", "--quiet", ref).returncode == 0
    except Exception:
        return False


def _rev(root, ref):
    try:
        got = _Batch.ask(root, ref + "^{commit}")
        if not got or got[1] != "commit" or not OBJECT_ID.match(got[0]):
            return None
        # Git reads an id of the other format's length as a branch name, which anyone can create.
        return None if OBJECT_ID.match(ref.lower()) and len(ref) != len(got[0]) else got[0]
    except Exception:
        return None


def base_commit(root, user_texts):
    """(sha, ref, note). The base is resolved once, to a commit, and that one
    commit supplies both the policy floor and the approvals. Only trusted
    config picks the ref: `base_ref:` in the user-level policy file, else the
    first of origin/HEAD, origin/main, origin/master that exists locally. When that
    ref's commit isn't in this clone, sha is None and ref still names it: an older
    base must not stand in for it.
    $CRAFTSMAN_APPROVAL_REF is honoured only when it names that same commit."""
    configured = next((v for t in user_texts for v in [policy_scalar(t, "base_ref")] if v), None)
    sha = ref = None
    for r in ([configured] if configured else list(BASE_REFS)):
        sha = _rev(root, r)
        if sha or _names_object(root, r):
            ref = r
            break
    note = None
    env = os.environ.get("CRAFTSMAN_APPROVAL_REF", "").strip()
    if env and (not sha or _rev(root, env) != sha):
        note = ("$CRAFTSMAN_APPROVAL_REF (%s) is not the trusted base commit, so it is ignored; only "
                "`base_ref:` in the user-level policy file can choose the base" % env[:60])
    return sha, ref, note


def show_at_status(root, sha, rel):
    """(text, status) of a file at a commit: missing, ok or unreadable."""
    try:
        folder, _, name = rel.rpartition("/")
        is_dir, oid = tree_at(root, sha, folder).get(name, (False, None))
        if oid is None:
            return "", "missing"
        text = None if is_dir else git_object(root, "blob", oid)
        if text is None or b"\0" in text:
            return "", "unreadable"
        return no_mark(text.decode("utf-8")).replace("\r\n", "\n"), "ok"
    except Exception:
        return "", "unreadable"


def show_at(root, sha, rel):
    return show_at_status(root, sha, rel)[0] if sha else ""


def not_expired(value, today):
    import datetime
    if value in (None, "", []):
        return True
    try:
        return datetime.date.fromisoformat(str(value)) >= today
    except ValueError:
        return False  # an unreadable date fails closed


def read_records(root, sha):
    """[(path, front matter)] for docs/decisions/*.md as they are at commit `sha`,
    in file-name order. Raises when one can't be read."""
    out = []
    for n in sorted(n for n in tree_at(root, sha, "docs/decisions") if n.endswith(".md")):
        text, status = show_at_status(root, sha, "docs/decisions/" + n)
        if status != "ok":
            raise ValueError(n)
        out.append((os.path.normpath(os.path.join(root, "docs", "decisions", n)), front_matter_text(text)))
    return out


def records_at(root, sha):
    """read_records, or none at all when one can't be read, since that one may be
    a revocation."""
    try:
        return read_records(root, sha)
    except Exception:
        return []


def files_in(root, *pattern):
    """The files of a project that match a pattern; brackets in the project's own path are only letters."""
    import glob
    return sorted(glob.glob(os.path.join(glob.escape(root), *pattern)))


def records_local(root):
    """(the working tree's records like read_records, the names of those that can't be read)"""
    out, unread = [], []
    for p in files_in(root, "docs", "decisions", "*.md"):
        text, status = _read_status(p)
        if status == "ok":
            out.append((os.path.normpath(p), front_matter_text(text)))
        else:
            unread.append(os.path.basename(p))
    return out, unread


def _as_list(v):
    return [v] if isinstance(v, str) else list(v or [])


def approvals_from(records, today):
    """name -> front matter of the latest record that approves it. A later
    REJECTED, EXPIRED or DEFERRED record, or an expired approval, revokes;
    a draft (AWAITING_…) changes nothing."""
    approved = {}
    for path, fm in records:
        state = str(fm.get("state", "")).upper()
        ok = state in APPROVED_STATES and not_expired(fm.get("expires"), today)
        for p in _as_list(fm.get("packages")):
            if ok:
                approved[name_key(fm.get("ecosystem"), p)] = dict(fm, _path=path, _state=state)
            elif state in REVOKING_STATES or state in APPROVED_STATES:
                for known in [k for k in approved if norm(k) == norm(p)]:
                    del approved[known]
    return approved


ECOSYSTEMS = {"npm", "pypi", "cargo", "go", "gem", "pub", "composer", "nuget", "maven", "mcp", "image", "brew"}


def ecosystems(fm):
    """What a record's `ecosystem` names. A spelling the guard doesn't know (python, node) could be any: "*"."""
    named = {norm(e) for e in _as_list(fm.get("ecosystem"))}
    return named if named and named <= ECOSYSTEMS else {"*"}


def revoked_by(records, today, base=()):
    """(ecosystem or "*", name) of each package a record rejects, defers or lets expire.
    A record that is on the base branch as it is doesn't count here: approvals_from
    reads those in their order. Any other one in the working tree wins over the base
    branch, whatever its file name: tightening is always allowed."""
    out, merged = set(), [(os.path.basename(path), fm) for path, fm in base]
    for path, fm in records:
        state = str(fm.get("state", "")).upper()
        revokes = state in REVOKING_STATES or (state in APPROVED_STATES and not not_expired(fm.get("expires"), today))
        if revokes and (os.path.basename(path), fm) not in merged:
            out |= {(eco, norm(p)) for p in _as_list(fm.get("packages")) for eco in ecosystems(fm)}
    return out


def user_policy_paths():
    """The user-level policy file under $HOME and under Python's home (they
    differ on Windows, where expanduser reads USERPROFILE but the bash
    fallback reads $HOME). Both are read, so the strictest still wins."""
    homes = [os.environ.get("HOME", ""), os.path.expanduser("~")]
    out = []
    for h in homes:
        if h:
            p = os.path.join(h, ".claude", "craftsman-memory", "integration-policy.yaml")
            if os.path.normcase(os.path.abspath(p)) not in [os.path.normcase(os.path.abspath(x)) for x in out]:
                out.append(p)
    return out


def mode_in(text):
    for line in text.splitlines():
        m = re.match(r"""^mode\s*:\s*['"]?([^'"#\s]*)""", line)
        if m:
            return m.group(1).lower()
    return None


def policy_scalar(text, key):
    for line in text.splitlines():
        m = re.match(r"""^%s\s*:\s*['"]?([^'"#]*?)['"]?\s*(?:#.*)?$""" % re.escape(key), line)
        if m:
            return m.group(1).strip()
    return None


def policy_malformed(text):
    """Why a policy file can't be trusted to mean what it seems to, or None."""
    for number, line in enumerate(text.splitlines(), 1):
        hidden = INVISIBLE.search(re.split("[#:]", line, 1)[0])
        if hidden:
            return "line %d has an invisible character, U+%04X, so it doesn't say what it seems to" % (number, ord(hidden.group()))
    modes = [l for l in text.splitlines() if re.match(r"^mode\s*:", l)]
    if len(modes) > 1:
        return "it sets mode more than once"
    if modes and mode_in(text) == "":
        return "its mode line has no value"
    if re.search(r"^\s+mode\s*:", text, re.M) and not modes:
        return "mode is indented, so it is not the top-level key"
    return None


def policy_list(text, key):
    """A simple top-level YAML list (`key:` then `  - item` lines, or `key: [a, b]`)."""
    out, inside = [], False
    for line in text.splitlines():
        m = re.match(r"^%s\s*:\s*(.*)$" % re.escape(key), line)
        if m:
            v = m.group(1).split(" #", 1)[0].strip()
            if v.startswith("["):
                return [x.strip().strip("'\"") for x in v.strip("[]").split(",") if x.strip()]
            inside = True
            continue
        if inside:
            if re.match(r"^\s+-\s+", line):
                out.append(re.sub(r"^\s+-\s+", "", line).split(" #", 1)[0].strip().strip("'\""))
            elif line.strip() and not line.startswith((" ", "\t", "#")):
                inside = False
    return out


def how_to_fetch(ref):
    return ("If this is a partial clone, the guard does not download what is missing; the owner can, if they trust "
            "this clone, with `git grep -c \"\" %s -- :/.craftsman :/docs/decisions`. Otherwise try again, since git may "
            "have been too slow to answer" % ref)


class Policy:
    """Everything the guard reads from policy, resolved once per call.
    mode: the strictest of $CRAFTSMAN_DEPENDENCY_GUARD, the user file(s), the
    project file in the working tree and the project file at the base commit
    (warn when none is set). errors: (decision, message) floors — an unknown
    mode denies, and so does a base commit whose policy can't be read, since it
    may say deny; another unreadable or malformed file asks (mandatory
    boundaries still deny). trusted: texts an agent can't change (user file(s) and the
    base commit's project file), the only source of exceptions and settings
    that relax anything."""

    def __init__(self, root):
        rel = ".craftsman/integration-policy.yaml"
        self.errors, self.texts, self.trusted, self.user, sources = [], [], [], [], []
        env = os.environ.get("CRAFTSMAN_DEPENDENCY_GUARD", "").strip().lower()
        if env:
            sources.append(("CRAFTSMAN_DEPENDENCY_GUARD", env))
        user = [(u,) + _read_status(u) for u in user_policy_paths()]
        self.sha, self.ref, note = base_commit(root, [t for _, t, s in user if s == "ok"])
        if note:
            self.errors.append(("ask", note))
        candidates = [(u, t, s, True) for u, t, s in user]
        candidates.append((os.path.join(root, rel),) + _read_status(os.path.join(root, rel)) + (False,))
        self.base_project_mode, at_base = None, "%s:%s" % (self.ref, rel)
        if self.ref:
            t, s = show_at_status(root, self.sha, rel) if self.sha else ("", "unreadable")
            candidates.append((at_base, t, s, True))
            self.base_project_mode = mode_in(t) if s == "ok" else None
        for src, text, status, trusted in candidates:
            if status == "unreadable":
                if src == at_base:
                    sources.append((src, "deny"))
                    self.errors.append(("deny", "the base branch's policy can't be read (%s), so its mode counts as "
                                                "deny. %s" % (src, how_to_fetch(self.ref))))
                    continue
                self.errors.append(("ask", "policy file %s is unreadable, so its mode can't be known; the guard "
                                           "asks for everything it judges until the owner fixes it" % src))
                continue
            if status != "ok":
                continue
            bad = policy_malformed(text)
            if bad:
                self.errors.append(("ask", "policy file %s is malformed (%s)" % (src, bad)))
            self.texts.append(text)
            if trusted:
                self.trusted.append(text)
            if any(src == u for u, _, _ in user):
                self.user.append(text)
            m = mode_in(text)
            m = mode_in(INVISIBLE.sub("", text)) if m is None else m
            if m is not None:
                sources.append((src, m))
        unknown = [(src, v) for src, v in sources if v not in MODES]
        if unknown:
            self.errors.append(("deny", "unknown dependency-guard mode %r in %s (expected off, warn, ask or deny)"
                                % (unknown[0][1], unknown[0][0])))
            self.mode = "deny"
        else:
            self.mode = max((v for _, v in sources), key=RANK.get) if sources else "warn"

    def trusted_list(self, key):
        return [x for t in self.trusted for x in policy_list(t, key)]

    def trusted_flag(self, key, texts=None):
        return any(str(policy_scalar(t, key) or "").lower() in ("approved", "true", "allow", "allowed")
                   for t in (self.trusted if texts is None else texts))


# --------------------------------------------------------------------------
# Version binding
# --------------------------------------------------------------------------

def _vt(v):
    v = v.strip().lstrip("v=")
    if not re.match(r"^\d+(\.\d+)*$", v):
        return None
    return tuple(int(x) for x in v.split("."))


def _cmp(a, b):
    n = max(len(a), len(b))
    a, b = a + (0,) * (n - len(a)), b + (0,) * (n - len(b))
    return (a > b) - (a < b)


def satisfies(version, constraint):
    """True/False when `version` (an exact version) meets `constraint`
    (comma/space separated: ==, =, >=, <=, >, <, !=, ^, ~, or a bare version);
    None when either can't be read, which callers treat as not satisfied."""
    v = _vt(version)
    if v is None:
        return None
    parts = [p for p in re.split(r"[,\s]+", constraint.strip()) if p]
    if not parts:
        return None
    for p in parts:
        m = re.match(r"^(==|>=|<=|!=|>|<|=|\^|~=|~)?(.+)$", p)
        op, c = m.group(1) or "==", _vt(m.group(2))
        if c is None:
            return None
        r = _cmp(v, c)
        if op in ("==", "="):
            ok = r == 0
        elif op == ">=":
            ok = r >= 0
        elif op == "<=":
            ok = r <= 0
        elif op == ">":
            ok = r > 0
        elif op == "<":
            ok = r < 0
        elif op == "!=":
            ok = r != 0
        elif op == "^":
            upper = (c[0] + 1,) if c[0] > 0 else (0, (c + (0,))[1] + 1)
            ok = r >= 0 and _cmp(v, upper) < 0
        else:  # ~ / ~=
            upper = (c[0], (c + (0,))[1] + 1) if len(c) > 1 else (c[0] + 1,)
            ok = r >= 0 and _cmp(v, upper) < 0
        if not ok:
            return False
    return True


def exact_version(eco, spec):
    """The exact version a spec pins, or None (a range or no version pins nothing)."""
    v = spec_version(eco, spec)
    v = re.sub(r"^==?", "", v.strip())
    return v if _vt(v) is not None else None


# --------------------------------------------------------------------------
# Decision-record and structured-output validation (also a CLI, see bottom)
# --------------------------------------------------------------------------

DECISION_STATES = APPROVED_STATES | REVOKING_STATES | {"APPROVED_DISCOVERY", "AWAITING_OWNER_DECISION",
                                                       "BLOCKED", "DRAFT"}


def validate_decision(fm, strict=False):
    """Problems with a decision record's front matter ([] when fine). strict: the
    fields an approval needs to bind to a version and an owner."""
    import datetime
    errs = []
    if not fm:
        return ["no YAML front matter"]
    state = str(fm.get("state", "")).upper()
    if not fm.get("id"):
        errs.append("missing id")
    if state not in DECISION_STATES:
        errs.append("unknown state %r" % fm.get("state"))
    if state in APPROVED_STATES:
        if not fm.get("scope"):
            errs.append("approved without a scope")
        if strict:
            if not fm.get("versions"):
                errs.append("approved without versions (approval must bind to a version)")
            if str(fm.get("approved_by", "")).strip().lower() in ("", "agent", "claude", "assistant", "ai"):
                errs.append("approved_by is not a person")
            if not fm.get("approved_on"):
                errs.append("missing approved_on")
        if fm.get("expires") and not_expired(fm.get("expires"), datetime.date(1970, 1, 1)) is False:
            errs.append("unreadable expires date")
    return errs


L1_FIELDS = ("Need", "Codebase", "Stdlib / platform", "Adopted deps", "Approved decisions",
             "Configured tools / MCP", "Introduces", "Result")
INTRODUCES = ("new-capability", "dependency", "service", "infrastructure", "duplicate-subsystem")


def validate_l1(text):
    """Problems with an L1 reuse-check block ([] when fine). A field given twice
    is an error: a second Result: or Introduces: line must not override the first."""
    errs = []
    m = re.search(r"REUSE CHECK L1 (\d{4}-\d{2}-\d{2})", text)
    if not m:
        return ["no 'REUSE CHECK L1 <YYYY-MM-DD>' header"]
    if len(re.findall(r"REUSE CHECK L1 \d{4}-\d{2}-\d{2}", text)) > 1:
        errs.append("more than one L1 block")
    body = text[m.end():]
    fields = {}
    for line in body.splitlines():
        k = re.match(r"^\s*([A-Za-z /]+?)\s*:\s*(.*)$", line)
        if k and k.group(1) in L1_FIELDS:
            if k.group(1) in fields:
                errs.append("duplicate field %s" % k.group(1))
                continue
            fields[k.group(1)] = k.group(2).strip()
    for f in L1_FIELDS:
        if not fields.get(f):
            errs.append("missing %s" % f)
    intro = fields.get("Introduces", "")
    pairs = re.findall(r"([a-z-]+)=([yn])\b", intro)
    vals = {}
    for k, v in pairs:
        if k in vals:
            errs.append("Introduces gives %s twice" % k)
        vals[k] = v
    for k in INTRODUCES:
        if k not in vals:
            errs.append("Introduces lacks %s=<y/n>" % k)
    result = fields.get("Result", "")
    if not re.match(r"^(REUSE\b|MINIMAL-NEW-CODE\b|ESCALATE\b)", result):
        errs.append("Result is not REUSE | MINIMAL-NEW-CODE | ESCALATE")
    if "y" in vals.values() and not result.startswith("ESCALATE"):
        errs.append("Introduces has a y but Result is not ESCALATE")
    return errs


REPORT_SECTIONS = ("Need", "Internal reuse", "Candidates", "Comparison matrix", "Recommendation",
                   "Minimal integration architecture", "Optional adjacent capabilities",
                   "Risks, unknowns, blocked", "Smallest pilot", "Decision options", "State")
INTERNAL_OPTION = re.compile(r"^\W*(reuse\b|build\b|defer\b|do nothing|none\b|existing\b|in-house\b)", re.I)
DATED_URL = re.compile(r"https?://\S+.*?\b\d{4}-\d{2}-\d{2}\b|\b\d{4}-\d{2}-\d{2}\b.*?https?://\S+")
UNKNOWN_MARK = re.compile(r"\b(unknown|BLOCKED)\b")


def report_candidates(text):
    """[(label, text)] for each candidate in section 3: table rows (not the
    header or separator), bullets or ### headings with their body."""
    m = re.search(r"^##\s*3\.\s*Candidates.*?$(.*?)(?=^##\s*4\.)", text, re.M | re.S | re.I)
    if not m:
        return []
    out, rows = [], [l for l in m.group(1).splitlines() if l.strip().startswith("|")]
    for l in rows[2:] if len(rows) >= 2 else []:
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        out.append(((cells[1] if len(cells) > 1 else cells[0]) or l.strip(), l))
    if not rows:
        cur = None
        for l in m.group(1).splitlines():
            if re.match(r"^(\s*[-*]\s+|###\s+)", l):
                cur = [re.sub(r"^(\s*[-*]\s+|###\s+)", "", l).strip(), l]
                out.append(cur)
            elif cur is not None:
                cur[1] += "\n" + l
        out = [tuple(c) for c in out]
    return out


# Never recommended and never offered as an option, whatever the policy says
# (a policy's prohibited_licenses adds to these). "NONE" (no licence) is on the
# skill's default list too, but the word is too common to check here.
PROHIBITED_LICENSES = {
    "SSPL-1.0": r"SSPL|Server[\s-]+Side[\s-]+Public[\s-]+Licen[cs]e",
    "BUSL-1.1": r"BUSL|BSL[\s_-]*v?1\.1|Business[\s-]+Source[\s-]+Licen[cs]e",
    "Commons-Clause": r"Commons[\s-]*Clause",
}
# The name stands alone (LicenseRef-SSPL and Elastic-SSPL count: only a letter or digit right
# before it stops a match), and is not negated ("non-SSPL", "not BUSL", "SSPL-free").
_LIC_BEFORE = r"(?<![A-Za-z0-9])(?<!non-)(?<!non )(?<!not )(?<!no )"
_LIC_AFTER = r"(?:[\s_-]*(?:only|or[\s_-]*later))?(?![A-Za-z_])(?![\s_-]*(?:free|compatible)\b)"


def prohibited_patterns(extra=()):
    out = {k: "(?:%s)" % v + r"(?:[\s_-]*v?\d[\d.]*)?" for k, v in PROHIBITED_LICENSES.items()}
    keys = {k.upper() for k in out}
    for lic in extra:
        if lic and lic.upper() != "NONE" and lic.upper() not in keys:
            keys.add(lic.upper())
            # A policy's AGPL-3.0 also as AGPLv3, AGPL 3, AGPL-3.0-or-later, but never as AGPL-2.0
            # or bare "AGPL": a listed version is required (Elastic-2.0 is not "Elastic Agent").
            name = re.match(r"^(.*?[A-Za-z])[\s_-]*v?(\d+(?:\.\d+)*)(?:[\s_-]*(?:only|or[\s_-]*later))?$", lic, re.I)
            if name:
                ver = re.sub(r"(\.0)+$", "", name.group(2))
                out[lic] = (re.escape(name.group(1)).replace(r"\-", r"[\s_-]*") +
                            r"[\s_-]*v?%s(?:\.0)*(?![\d.]*\d)" % re.escape(ver))
            else:
                out[lic] = re.escape(lic).replace(r"\-", r"[\s_-]*")
    return {k: re.compile(_LIC_BEFORE + "(?:%s)" % v + _LIC_AFTER, re.I) for k, v in out.items()}


EXCLUDED_HEAD = re.compile(r"^(?:[-*+>#]+\s*)*[*_]*Excluded[*_]*(?:\s*$|\s*[:—–-][*_]*\s*(.*)$)", re.I)
NOTHING_EXCLUDED = re.compile(r"^[*_]*(?:none|nothing|n/?a)[*_.]*(?:\s*$|\s*[—–;,:-]\s*(.*)$)", re.I)
# Option lines in sections 3 and 4: table rows, headings, list items, quoted lines, and lettered
# or bold-lettered labels ("D. ElastiDocs", "**D.**", "D)", "Option D"). Section 10 is all options.
OPTION_LINE = re.compile(r"^(\||#|>|[-*+]\s|\d+[.)]\s|\**[A-Za-z][.)]\**\s|Option\b)", re.I)
ENTRY_SPLIT = re.compile(r";\s*|,\s+(?=[A-Za-z][\w.+-]*(?:\s+[\w.+-]+)?\s*(?:[—–(]|\s-\s|$))")


def option_label(line):
    """Where an option names its candidate: a table row's first two cells, else the text up
    to its reason ("- [ ] A. Adopt X (not Y, which is excluded)" -> "- [ ] A. Adopt X")."""
    s = line.strip()
    if s.startswith("|"):
        return " ".join(s.strip("|").split("|")[:2])
    return re.split(r"\s+[—–]\s+|\s+-\s+|\s*[(:,]", s, 1)[0]


def report_option_lines(text):
    """(lines that offer an option, names on the Excluded line). In sections 3 and 4 the
    option lines (OPTION_LINE) and their indented continuations; in section 10 every line.
    Never a table's header and separator, an *Excluded* line or the list right under a bare
    "Excluded:". "Excluded: none" excludes nothing: what follows it on the line, and the list
    under it, are options like any other."""
    out, names = [], []
    for n, nxt in ((3, 4), (4, 5), (10, 11)):
        m = re.search(r"^##\s*%d\.[^\n]*$(.*?)(?=^##\s*%d\.|\Z)" % (n, nxt), text, re.M | re.S)
        if not m:
            continue
        excluded, prev = False, False
        for l in m.group(1).splitlines():
            s = l.strip()
            head = EXCLUDED_HEAD.match(s)
            if head:
                rest = (head.group(1) or "").strip()
                none = NOTHING_EXCLUDED.match(rest)
                excluded, prev = not rest, False
                if none:
                    if (none.group(1) or "").strip():
                        out.append(none.group(1))
                    continue
                names += [e for e in ENTRY_SPLIT.split(rest) if e.strip()]
                continue
            if excluded and (not s or re.match(r"^([-*+]|\d+[.)])\s", s) or (l[:1].isspace() and prev)):
                if s:
                    names.append(re.sub(r"^([-*+]|\d+[.)])\s*", "", s))
                prev = bool(s)
                continue
            excluded = False
            cont = bool(s) and l[:1].isspace() and prev
            if not s or re.match(r"^\|[\s:|-]*$", s) or re.match(r"^\|\s*(#|Option)\s*\|", s, re.I) or \
                    not (n == 10 or OPTION_LINE.match(s) or cont):
                prev = False
                continue
            prev = True
            out.append(l)
    # A name is what an entry starts with, up to its reason: "ElastiDocs — SSPL-1.0" -> ElastiDocs.
    names = [re.split(r"\s+[—–-]\s+|\s*[(:,]|\s+-\s+", re.sub(r"^[A-Z][.)]\s+", "", e.strip()), 1)[0].strip(" *_`")
             for e in names]
    return out, [x for x in names if len(x) >= 3]


def validate_report(text, prohibited=()):
    """Problems with an L2 report ([] when fine). Every external candidate
    needs its own dated source, or says unknown / BLOCKED; a marker elsewhere
    in the report does not stand in for it. A candidate under a prohibited
    licence goes on the Excluded line, never in an option row."""
    errs = []
    lines, excluded = report_option_lines(text)
    for lic, pat in prohibited_patterns(prohibited).items():
        for line in lines:
            if pat.search(line):
                errs.append("an option is under a prohibited licence (%s): move it to the 'Excluded:' line with that "
                            "reason, out of the tables and the decision options: %s" % (lic, line.strip()[:80]))
    for name in excluded:
        word = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(name), re.I)
        for line in lines:
            if word.search(option_label(line)):
                errs.append("%s is on the Excluded line but still offered: %s" % (name[:40], line.strip()[:80]))
    for i, s in enumerate(REPORT_SECTIONS, 1):
        if not re.search(r"^##\s*%d\.\s*%s" % (i, re.escape(s)), text, re.M | re.I):
            errs.append("missing section %d. %s" % (i, s))
    if not re.search(r"^STATE:\s*(AWAITING_OWNER_DECISION|BLOCKED)\s*$", text, re.M):
        errs.append("no 'STATE: AWAITING_OWNER_DECISION' (or BLOCKED) line")
    cands = report_candidates(text)
    if not cands:
        errs.append("section 3 lists no candidates")
    for label, body in cands:
        if INTERNAL_OPTION.match(label):
            continue
        if not DATED_URL.search(body) and not UNKNOWN_MARK.search(body):
            errs.append("candidate %r has no dated source and is not marked unknown/BLOCKED" % label[:40])
    urls = re.findall(r"https?://\S+", text)
    if urls and not re.search(r"\b(VERIFIED|VENDOR-CLAIM|ASSUMED)\b", text):
        errs.append("facts are not tagged VERIFIED / VENDOR-CLAIM / ASSUMED")
    if re.search(r"^STATE:\s*APPROVED", text, re.M):
        errs.append("a report never approves itself")
    return errs


# --------------------------------------------------------------------------
# Approval binding: what a record must carry, and match, to cover a package
# --------------------------------------------------------------------------

DIGEST = re.compile(r"^(sha(256|384|512)[-:][A-Za-z0-9+/=_-]{8,}|h1:[A-Za-z0-9+/=]{8,})$")
LIFECYCLE_LEVELS = {"APPROVED_IMPLEMENTATION", "APPROVED_ADOPTION"}


def integrity_for(fm, name, version):
    """The digest the record approves for name@version, or None. Entries are
    `name@version <digest>` (or name==version); a bare digest counts only for a
    single-package record whose versions pin that one version."""
    pkgs, eco = _as_list(fm.get("packages")), fm.get("ecosystem")
    for e in _as_list(fm.get("integrity")):
        parts = str(e).split()
        if len(parts) == 2:
            who, dig = parts
            if "==" in who:
                n, v = who.split("==", 1)
            else:
                at = who.rfind("@")
                n, v = (who[:at], who[at + 1:]) if at > 0 else (who, "")
            if name_key(eco, n) == name_key(eco, name) and v == version:
                return dig
        elif len(parts) == 1 and len(pkgs) == 1 and name_key(eco, pkgs[0]) == name_key(eco, name) and \
                re.sub(r"^==?", "", str(fm.get("versions", "")).strip()) == version:
            return parts[0]
    return None


UNREAD = "a lockfile that can't be read"


def lock_entries(root, eco, name, version, where):
    """The integrity (or None) of name@version in each npm lockfile that governs
    `where`: its own and, for workspaces, those above it up to the root."""
    out, parts = [], [] if where == "." else where.split("/")
    for n in range(len(parts), -1, -1) if eco == "npm" else ():
        for lock in ("npm-shrinkwrap.json", "package-lock.json"):
            found, status = _read_status(os.path.join(root, *(parts[:n] + [lock])))
            locked = None if status == "unreadable" else _lock_packages(found)
            if locked is None:
                out.append(UNREAD)
            meta = (locked or {}).get("node_modules/" + name)
            if meta and str(meta.get("version")) == version:
                out.append(meta.get("integrity"))
    return out


def in_paths(fm, where):
    import fnmatch
    for g in _as_list(fm.get("paths")):
        g = g.strip().replace("\\", "/")
        if g in ("**", "*", ".", "./", "/") or fnmatch.fnmatch(where, g):
            return True
        stem = g.rstrip("*").rstrip("/")
        if stem and (where == stem or where.startswith(stem + "/")):
            return True
    return False


def binding_problems(fm, eco, name, spec, flags, root, dirs, owners):
    """[] when the base-commit record fully binds this package: approved state,
    scope, paths, ecosystem, an exact pinned version inside versions, a digest
    for that version (equal to the lockfile's when it has one), a passed
    preflight, and a person (a listed owner, when the policy names owners)."""
    errs = validate_decision({k: v for k, v in fm.items() if not k.startswith("_")}, strict=True)
    if not fm.get("ecosystem"):
        errs.append("no ecosystem")
    elif norm(fm["ecosystem"]) != norm(eco):
        errs.append("approved for ecosystem %s, not %s" % (fm["ecosystem"], eco))
    places = sorted({_rel(d, root) or "" for d in dirs} or {""})
    if places[0] == "":
        errs.append("the directory it installs into is outside this repository or can't be told from the command")
    if not fm.get("paths"):
        errs.append("no paths (the approval's scope in the tree)")
    for where in places:
        if where and fm.get("paths") and not in_paths(fm, where):
            errs.append("%s is outside the approved paths %s" % (where, ", ".join(_as_list(fm["paths"]))))
    extras = re.match(r"^\s*[\w.-]+\s*\[([^\]]*)\]", spec or "") if norm(eco) == "pypi" else None
    if extras:  # an extra pulls in packages of its own: the record must name name[extra] itself
        wanted = {norm(x) for x in extras.group(1).split(",") if x.strip()}
        listed = [re.match(r"^\s*([\w.-]+)\s*\[([^\]]*)\]", str(p)) for p in _as_list(fm.get("packages"))]
        if not any(m and norm(m.group(1)) == norm(name) and wanted <= {norm(x) for x in m.group(2).split(",")}
                   for m in listed):
            errs.append("the extra [%s] is not approved: list %s[%s] in packages" % (
                extras.group(1).strip(), name, extras.group(1).strip()))
    src = source_of(spec)
    if src != "registry" and str(fm.get("source", "")).strip() != spec.strip():
        errs.append("source %s (%s) is not the approved source" % (src, spec[:80]))
    approved_from = str(fm.get("source") or "").strip()
    approved_from = "default" if not approved_from or DEFAULT_SOURCE.match(approved_from) else approved_from.rstrip("/")
    for found in sorted(f[6:] for f in flags if f.startswith("from: ")) if src == "registry" else ():
        if found != approved_from:
            errs.append("it may come from %s, not from the approved source (%s)" % (
                "the default registry" if found == "default" else found[:80],
                "the default registry" if approved_from == "default" else approved_from[:80]))
    if "mutable" in flags or (spec and is_mutable_spec(eco, spec)):
        errs.append("mutable ref %r; approvals bind to a pinned version" % spec)
    v = exact_version(eco, spec) if spec else None
    if v is None:
        errs.append("pin an exact version (approved versions %s)" % fm.get("versions"))
    elif fm.get("versions") and satisfies(v, str(fm["versions"])) is not True:
        errs.append("%s is outside the approved versions %s" % (v, fm["versions"]))
    if v is not None:
        dig = integrity_for(fm, name, v)
        if not dig:
            errs.append("no integrity digest approved for %s@%s" % (name, v))
        elif not DIGEST.match(dig):
            errs.append("integrity %r is not a digest" % dig[:40])
        for lock_dig in [x for where in places if where for x in lock_entries(root, eco, name, v, where)]:
            if lock_dig == UNREAD:
                errs.append("package-lock.json can't be read as JSON in UTF-8, so its integrity can't be compared")
            elif not lock_dig:
                errs.append("package-lock.json has no integrity for %s@%s" % (name, v))
            elif dig and lock_dig != dig:
                errs.append("package-lock.json integrity for %s@%s differs from the approved digest" % (name, v))
    if not str(fm.get("preflight", "")).lower().startswith("passed"):
        errs.append("no passed preflight on the record (preflight: passed <date>)")
    if owners and str(fm.get("approved_by", "")).strip().lower() not in [o.lower() for o in owners]:
        errs.append("approved_by %s is not a listed owner" % fm.get("approved_by"))
    return errs


# --------------------------------------------------------------------------
# Pre-execution supply-chain check (CLI: preflight)
# --------------------------------------------------------------------------

def _lock_packages(text):
    try:
        d = json.loads(text) if text else {}
    except Exception:
        return None
    pk = d.get("packages") if isinstance(d, dict) else None
    if isinstance(pk, dict):
        return {k: v for k, v in pk.items() if k and isinstance(v, dict)}
    return {}


def preflight(root, ref=None):
    """Findings for an approved install, before running it: new transitive
    packages, install scripts, non-registry or unpinned sources, missing
    integrity, mutable refs and approval mismatches. Read-only, no network.
    An approval counts only once this passes (the owner records
    `preflight: passed <date>` and the digests on the decision record)."""
    import datetime
    pol = Policy(root)
    sha = _rev(root, ref) if ref else pol.sha
    findings = []
    today = datetime.date.today()
    approved = approvals_from(records_at(root, sha), today) if sha else {}
    lock = os.path.join(root, "package-lock.json")
    pj = os.path.join(root, "package.json")
    (pj_text, pj_status), (lock_text, lock_status) = _read_status(pj), _read_status(lock)
    for f, status in ((pj, pj_status), (lock, lock_status)):
        if status == "unreadable":
            findings.append(("deny", "%s can't be read; save it as UTF-8 text" % os.path.basename(f)))
    try:
        pjd = json.loads(pj_text) if pj_status == "ok" else {}
    except Exception:
        pjd = {}
        findings.append(("deny", "package.json does not parse"))
    has_deps = any(isinstance(pjd.get(k), dict) and pjd[k] for k in JSON_DEP_KEYS[:4]) if isinstance(pjd, dict) else False
    if has_deps and not os.path.exists(lock):
        findings.append(("deny", "package.json declares dependencies but there is no package-lock.json, so no "
                                 "integrity can be checked"))
    if os.path.exists(lock):
        new = _lock_packages(lock_text)
        old_text, old_status = show_at_status(root, sha, "package-lock.json") if sha else ("", "missing")
        old = _lock_packages(old_text)
        if old_status == "unreadable" or old is None:
            findings.append(("review", "package-lock.json at the base commit can't be read, so every package counts as new"))
        if new is None:
            findings.append(("deny", "package-lock.json does not parse"))
            new = {}
        old = old or {}
        for path, meta in sorted(new.items()):
            name = path.split("node_modules/")[-1]
            res = str(meta.get("resolved", ""))
            ver = str(meta.get("version", "?"))
            if path not in old:
                findings.append(("review", "new package %s@%s (%s)" % (name, ver,
                                 "direct" if path.count("node_modules/") == 1 else "transitive")))
            elif old[path].get("version") != meta.get("version"):
                findings.append(("review", "version change %s %s -> %s" % (name, old[path].get("version"), ver)))
            if meta.get("hasInstallScript"):
                findings.append(("deny", "%s has an install script (lifecycle scripts must stay off unless approved)" % name))
            if res and not res.startswith("https://registry.npmjs.org/"):
                findings.append(("deny", "%s resolves outside the default registry: %s" % (name, res[:100])))
            if not meta.get("integrity") and not meta.get("link"):
                findings.append(("deny", "%s has no integrity hash" % name))
            fm = approved.get(name_key("npm", name))
            if fm:
                dig = integrity_for(fm, name, ver)
                if not dig:
                    findings.append(("deny", "%s@%s: the approval records no integrity digest for this version" % (name, ver)))
                elif meta.get("integrity") and dig != meta["integrity"]:
                    findings.append(("deny", "%s integrity differs from the approved digest" % name))
                if fm.get("versions") and satisfies(ver, str(fm["versions"])) is not True:
                    findings.append(("deny", "%s@%s is outside the approved versions %s" % (name, ver, fm["versions"])))
    if isinstance(pjd, dict):
        for k in JSON_DEP_KEYS:
            for n, v in (pjd.get(k) or {}).items() if isinstance(pjd.get(k), dict) else []:
                if is_mutable_spec("npm", "%s@%s" % (n, v)) or str(v).strip() in ("*", "latest", ""):
                    findings.append(("deny", "package.json %s: mutable ref %r" % (n, v)))
        for s in ("preinstall", "install", "postinstall", "prepare", "prepack"):
            if s in (pjd.get("scripts") or {}):
                findings.append(("review", "package.json runs a %s script: %s" % (s, str(pjd["scripts"][s])[:80])))
    for req in files_in(root, "requirements*.txt"):
        text, status = _read_status(req)
        if status != "ok":
            findings.append(("deny", "%s can't be read; save it as UTF-8 text" % os.path.basename(req)))
        for line in text.splitlines():
            s = line.split("#", 1)[0].strip()
            if not s or s.startswith("-"):
                continue
            if "==" not in s and not s.startswith(("git+", "http")):
                findings.append(("deny", "%s: %s is not pinned" % (os.path.basename(req), s)))
            elif s.startswith(("git+", "http")) and not HEX40.search(s.rsplit("@", 1)[-1]):
                findings.append(("deny", "%s: %s is a mutable ref" % (os.path.basename(req), s)))
            elif "--hash=" not in line:
                findings.append(("deny", "%s: %s has no --hash (integrity)" % (os.path.basename(req), s.split()[0])))
    for comp in files_in(root, "*compose*.y*ml"):
        text, status = _read_status(comp)
        if status != "ok":
            findings.append(("deny", "%s can't be read; save it as UTF-8 text" % os.path.basename(comp)))
        for line in text.splitlines():
            m = re.match(r"""^\s*image\s*:\s*["']?([^"'\s]+)""", line)
            if m and "@sha256:" not in m.group(1):
                findings.append(("deny", "%s: image %s is not pinned to a digest" % (os.path.basename(comp), m.group(1))))
    if not sha:
        findings.append(("deny", "no base commit to compare against or to read approvals from"))
    return findings


# --------------------------------------------------------------------------
# Sandbox configuration (CLI: sandbox-status; /craftsman:doctor uses it)
# --------------------------------------------------------------------------

def sandbox_status(root):
    """What Claude Code's settings files say about the sandbox. Read-only. This
    reads configuration, not the running session: flags such as --settings or
    managed policy can differ, so OK means 'configured', never 'verified'."""
    files = [os.path.join(os.path.expanduser("~"), ".claude", "settings.json"),
             os.path.join(root, ".claude", "settings.json"), os.path.join(root, ".claude", "settings.local.json")]
    for managed in ("/Library/Application Support/ClaudeCode/managed-settings.json",
                    "/etc/claude-code/managed-settings.json", r"C:\ProgramData\ClaudeCode\managed-settings.json"):
        files.append(managed)
    merged, read = {}, []
    for f in files:
        text, status = _read_status(f)
        if status != "ok":
            continue
        try:
            sb = (json.loads(text) or {}).get("sandbox")
        except Exception:
            read.append((f, "does not parse"))
            continue
        read.append((f, "read"))
        if isinstance(sb, dict):
            for k, v in sb.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k] = dict(merged[k], **v)
                else:
                    merged[k] = v
    net = merged.get("network") if isinstance(merged.get("network"), dict) else {}
    domains = net.get("allowedDomains") or []
    problems = []
    if merged.get("enabled") is not True:
        problems.append("sandbox.enabled is not true")
    if merged.get("allowUnsandboxedCommands") is not False:
        problems.append("allowUnsandboxedCommands is not false (commands can retry outside the sandbox)")
    if any(d in ("*", "*.*") for d in domains):
        problems.append("network.allowedDomains allows every host")
    return {"configured": not problems, "problems": problems, "allowed_domains": domains,
            "files": read, "note": "configuration only; the hook cannot see the running session's sandbox"}


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------

LIFECYCLE_SCRIPTS = ("preinstall", "install", "postinstall", "prepare", "prepublish", "prepack", "postpack")
# Real, legitimate packages one edit apart: never a lookalike of each other.
NEAR_NAME_PAIRS = {frozenset(p) for p in [
    ("react", "preact"), ("eslint", "tslint"), ("jsdom", "jsdoc"), ("json-schema", "jsonschema"),
    ("scipy", "scapy"), ("gunicorn", "unicorn"), ("uvicorn", "unicorn"), ("colors", "color"),
    ("boto3", "boto"),
]}


def lookalike(a, b):
    """True when two different names are one edit (or one transposition) apart."""
    if a == b or min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False
    if frozenset((a, b)) in NEAR_NAME_PAIRS:
        return False
    if len(a) != len(b) and min(len(a), len(b)) < 6:
        return False  # short names grow suffixes legitimately (http / httpx)
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


def declared(root, unread):
    """(ecosystem, normalized name) for every dependency the project declares. `unread` gets the manifests
    that can't be read."""
    names = set()

    def read(f):
        found, status = _read_status(f)
        unread.extend([os.path.basename(f)] if status == "unreadable" else [])
        return found
    for f, kind in (("package.json", "json"), ("pyproject.toml", "toml"), ("pubspec.yaml", "pubspec"),
                    ("Cargo.toml", "toml"), ("go.mod", "gomod"), ("composer.json", "json"), ("Gemfile", "gemfile")):
        names |= {(e, norm(n)) for e, n in deps_in(kind, read(os.path.join(root, f)), f)}
    for req in files_in(root, "requirements*.txt"):
        names |= {(e, norm(n)) for e, n in deps_in("requirements", read(req), req)}
    return names


def manifest_spec(eco, name, raw):
    """An install-style spec for a manifest entry, so one binding check covers
    both: name@version (npm, composer, go, cargo, gem), PEP 508 for pypi."""
    raw = str(raw).strip()
    if eco in ("npm", "composer"):
        return "%s@%s" % (name, raw)
    if eco == "pypi":
        return raw if norm(raw).startswith(norm(name)) else name + raw
    if eco == "cargo":  # a bare version is a caret range in Cargo; only "=x.y.z" pins
        m = re.search(r"""(?:^|version\s*=\s*)["']?(=?)\s*([\w.^~<>*-]+)""", raw.strip("\"'"))
        return "%s@%s" % (name, m.group(2) if m and m.group(1) else "^" + (m.group(2) if m else ""))
    if eco == "go":
        return "%s@%s" % (name, raw)
    if eco == "gem":
        m = re.search(r"""["']([^"']+)["']""", raw)
        return "%s@%s" % (name, m.group(1).strip() if m else "")
    if eco == "pub":
        return "%s:%s" % (name, raw)
    return raw


def no_longer(before, after):
    """The names that one set of (ecosystem or "*", name) held and the other doesn't, or holds for less."""
    return {n for e, n in before if not after & {(e, n), ("*", n)}}


def scan_edit(tool, ti, path, scan, pol, today):
    """Fill `scan` for an Edit/Write/MultiEdit. Returns False when the file is
    none of ours (not a manifest, policy file or decision record)."""
    if is_policy_file(path):
        old, new, _ = before_and_after(tool, ti, path)
        new_mode = mode_in(new)
        new_eff = "warn" if new_mode is None else new_mode
        old_mode = mode_in(old)
        held = [old_mode or "warn", pol.base_project_mode or "warn"]
        floor = max((m if m in MODES else "deny" for m in held), key=RANK.get)
        if new_eff not in MODES or RANK[new_eff] < RANK.get(floor, 3):
            what = "removes the mode (default warn)" if new_mode is None else "sets mode %r" % new_mode
            scan.floor("deny", "policy downgrade: this edit %s, below this file's current mode %r" % (what, floor))
        else:
            scan.floor("ask", "policy change: %s (only the owner changes the integration policy)" % os.path.basename(path))
        return True
    if is_decision_record(path):
        old, new, exact = before_and_after(tool, ti, path)
        name = os.path.basename(path)
        if not exact:
            scan.floor("ask", "decision record changed: the text this edit replaces isn't in %s as given, so the guard can't tell "
                              "what the record says afterwards. Only the owner approves" % name)
        base = records_at(find_root(scan.dirs[0]), pol.sha) if pol.sha else []
        readings = [tuple(front_matter(t) for t in (old, new)), tuple(front_matter(INVISIBLE.sub("", t)) for t in (old, new))]
        for ofm, nfm in readings[:1] if readings[0] == readings[1] else readings:  # as written, and as a person sees it
            new_state = str(nfm.get("state", "")).upper()
            if new_state in APPROVED_STATES and new_state != str(ofm.get("state", "")).upper():
                scan.floor("deny", "self-approval: this edit writes an approved state (%s) into %s. Only the owner "
                                   "approves, by hand; draft it as AWAITING_OWNER_DECISION" % (nfm.get("state"), name))
            elif new_state in APPROVED_STATES and ofm != nfm:  # an approved record's other fields: the owner's call
                scan.floor("ask", "approved decision record changed: this edit changes the front matter of %s, which is "
                                  "already %s. Only the owner changes an approval" % (name, nfm.get("state")))
            else:
                lost = no_longer(*(revoked_by([(path, fm)], today) for fm in (ofm, nfm)))
                # Back to what the base branch says: there an approval may come after it, and count again.
                lost |= no_longer(*(revoked_by([(path, fm)], today, base) for fm in (ofm, nfm))) & \
                    {norm(p) for p in approvals_from(base, today)}
                if lost:
                    scan.floor("ask", "rejection taken back: after this edit %s no longer rejects, defers or expires %s. "
                                      "Only the owner decides that" % (name, ", ".join(sorted(lost))))
        return True
    kind = manifest_kind(path)
    if not kind:
        return False
    old, new, _ = before_and_after(tool, ti, path)
    olds = {(e, name_key(e, n)): (n, v) for (e, n), v in dep_specs(kind, old, path).items()}
    for (e, n), v in sorted(dep_specs(kind, new, path).items()):
        prev = olds.get((e, name_key(e, n)))
        if e in ("override", "source"):
            if prev is None or re.sub(r"\s+", "", prev[1]) != re.sub(r"\s+", "", v):
                scan.pkgs.append(("override", "%s %s in %s (rewrites what a dependency resolves to)"
                                  % (e == "override" and "dependency override" or "dependency source", n,
                                     os.path.basename(path)), v, set(), ()))
            continue
        spec = manifest_spec(e, n, v) if e not in ("mcp", "image", "maven", "nuget") else str(v)
        flags = set()
        if e == "image" and "@sha256:" not in str(v):
            flags.add("mutable")
        if e == "npm" and str(v).strip() in ("*", "latest", ""):
            flags.add("mutable")
        if prev is None:
            scan.pkgs.append((e, n, spec, flags, scan.dirs))
            continue
        if re.sub(r"\s+", "", prev[1]) == re.sub(r"\s+", "", v):
            continue
        if source_of(prev[1]) != source_of(v) or source_of(v) != "registry":
            scan.pkgs.append((e, n, spec, flags | {"changed", "source: %s -> %s" % (prev[1][:60], str(v)[:60])}, scan.dirs))
        else:
            scan.pkgs.append((e, n, spec, flags | {"bump", "version: %s -> %s" % (prev[1][:40], str(v)[:40])}, scan.dirs))
    if kind == "json":
        try:
            os_ = (json.loads(old).get("scripts") or {}) if old.strip().startswith("{") else {}
            ns_ = json.loads(new).get("scripts") or {}
        except Exception:
            os_, ns_ = {}, {}
        changed = [s for s in LIFECYCLE_SCRIPTS if s in ns_ and ns_.get(s) != os_.get(s)]
        if changed:
            scan.floor("ask", "lifecycle script: this edit adds or changes %s in package.json, which runs on "
                              "install; it needs the owner's approval" % ", ".join(changed))
    return True


def judge(scan, root, pol, today):
    """(uncovered, covered) package labels; adds floors for lookalikes,
    private-package confusion and unapproved lifecycle scripts. Every invocation
    is judged: the same package can come with other flags, version or target."""
    import fnmatch
    base = records_at(root, pol.sha) if pol.sha else []
    on_base, rejected = approvals_from(base, today), revoked_by(base, today)
    if pol.sha and not on_base:
        try:
            read_records(root, pol.sha)
        except Exception:
            scan.floor("ask", "a decision record at the base commit can't be read, so no approval counts. %s"
                              % how_to_fetch(pol.ref))
    local, unread = records_local(root)
    if unread and on_base:  # it may be a revocation
        scan.floor("ask", "the decision record %s can't be read, so no approval counts. Save it as UTF-8 text" % unread[0])
    revoked = revoked_by(local, today, base)
    withdrawn = {n for _, n in revoked}
    allow = {norm(x) for x in pol.trusted_list("lookalike_allow")}
    unseen = []
    known = declared(root, unseen) | {(str(fm.get("ecosystem", "*")).lower(), norm(k)) for k, fm in on_base.items()}
    private = [p for t in pol.texts for p in policy_list(t, "private_packages")]
    owners = pol.trusted_list("owners")
    uncovered, covered, seen = [], [], set()
    for eco, name, spec, flags, dirs in scan.pkgs:
        key = norm(name)
        if (eco, name, spec, frozenset(flags), tuple(dirs)) in seen:
            continue
        seen.add((eco, name, spec, frozenset(flags), tuple(dirs)))
        if eco in ("bash-write", "override"):
            uncovered.append(name)
            continue
        if key not in allow and "bump" not in flags and "changed" not in flags:
            twin = next((k for e, k in sorted(known) if e in (eco, "*") and lookalike(key, k)), None)
            if twin:
                scan.floor("ask", "lookalike package: %s is one edit away from %s (possible typosquat)" % (name, twin))
        if any(fnmatch.fnmatch(name.lower(), p.lower()) for p in private) and "registry" not in flags:
            scan.floor("ask", "dependency confusion: %s matches private_packages but no private registry is named" % name)
        approval = on_base.get(name_key(eco, name))
        fm = approval if key not in withdrawn and not unread else None
        problems = binding_problems(fm, eco, name, spec, flags, root, dirs, owners) if fm else None
        if "scripts" in flags:
            lifecycle_ok = (fm and not problems and fm["_state"] in LIFECYCLE_LEVELS
                            and str(fm.get("lifecycle_scripts", "")).lower() in ("approved", "allow", "allowed", "true"))
            if not lifecycle_ok:
                why = ("no fully bound approval with lifecycle_scripts: approved at implementation or adoption level"
                       + (" (%s)" % "; ".join(problems) if problems else ""))
                scan.floor("deny", "lifecycle scripts: installing %s would run install-time scripts; add "
                                   "--ignore-scripts (npm/pnpm/yarn) or --only-binary=:all: (pip) / --no-build (uv) "
                                   "— %s" % (name, why))
        note = next((f for f in flags if f.startswith(("source:", "version:"))), "")
        if not fm:
            this = {(norm(eco), key), ("*", key)}
            if "bump" in flags and not approval and not this & (revoked | rejected):
                continue  # a version change of a dependency no record governs: as before (D5)
            why = (" (revoked by a local record)" if key in withdrawn else " (no approval counts)" if approval
                   else " (rejected or expired at the base commit)" if this & rejected else "")
            if unseen and "bump" not in flags and "changed" not in flags:
                why += " (not compared with the names in %s, which can't be read; save it as UTF-8 text)" % unseen[0]
            uncovered.append(name + why + (" [%s]" % note if note else ""))
            continue
        label = "%s (%s)" % (fm.get("id") or os.path.basename(fm["_path"]), fm["_state"])
        if problems:
            uncovered.append("%s (record %s: %s)%s" % (name, label, "; ".join(problems), " [%s]" % note if note else ""))
            continue
        covered.append("%s → %s" % (name, label))
    return list(dict.fromkeys(uncovered)), list(dict.fromkeys(covered))


def _rel(path, root):
    """path relative to root with / separators ("." for the root itself); None
    when it is unknown or lies outside (another drive included)."""
    if path is None or "\\" in path and os.sep == "/":
        return None
    try:
        r = os.path.relpath(os.path.realpath(path), os.path.realpath(root)).replace("\\", "/")
    except ValueError:
        return None
    return None if r == ".." or r.startswith("../") else r


def respond(decision, reason):
    with _OUT_LOCK:
        if _DONE[0]:
            return
        _DONE[0] = True
        if decision == "warn":
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": reason}}
        else:
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                          "permissionDecisionReason": reason}}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


_OUT_LOCK = threading.Lock()
_DONE = [False]
_STATE = {"mandatory": True}  # until the call has been read and looks ordinary
MANIFEST_HINT = (r"(package|composer|\.mcp)\.json|pubspec\.ya?ml|pyproject\.toml|cargo\.toml|requirements[^/\s]*\.(txt|in)|"
                 r"go\.mod|\.gradle|versions\.toml|pom\.xml|\.[cf]sproj|gemfile|compose[^/\s]*\.ya?ml")
MANDATORY_HINT = re.compile(r"npx|powershell|pwsh|bunx|pnpx|dlx|uvx|pipx|uv\s+(tool|run|sync)|install|\badd\b|\bci\b|"
                            r"\b(npm|pnpm|yarn|bun)\b|\bpip[\d.]*\b|\b(iex|iwr|irm|invoke-\w+)\b|encodedcommand|scriptblock|"
                            r"\b(go|composer|bundle|poetry|pdm|cargo|gem)\s+(get|require|update|sync|run)\b|"
                            r"rebuild|curl|wget|base64|eval|\bsource\b|<\(|update-ref|symbolic-ref|set-head|refs/remotes|"
                            r"\bgit\b.*\b(replace|branch|remote|config|fast-import|filter-branch|send-pack|include)\b|git_config_|"
                            r"\bfetch\b.*\s--st|:\+?remotes/|\bpush\b.*:origin|corepack|"
                            r"\bxargs\b|\b(uv|bundle|composer|poetry)\b|\b(trust|inject|activate)\b|\bgo\b.*\s(run|get)\b|"
                            r"\bgh\b.*\srepo\s+(fork|rename|create|new)\b|\b(pub|composer|bundle)\b|"
                            r"integration-policy|\.craftsman|docs[/\\]+decisions|\|\s*\S*(ba|z|da|k)?sh\b|"
                            r"(>|\b(tee|sed|perl|cp|mv|yq|jq|\w+-(content|file|item|object))\b).*(" + MANIFEST_HINT + ")", re.I)


def looks_protected(tool, ti, cwd):
    """The quick answer for a call the guard could not finish checking."""
    if tool in ("Bash", "PowerShell"):
        cmd = ti.get("command")
        return not isinstance(cmd, str) or bool(
            MANDATORY_HINT.search(cmd) or MANDATORY_HINT.search(re.sub(r"[\"'`\\^]", "", cmd)))
    path = ti.get("file_path")
    return not isinstance(path, str) or not path or protected(path) or \
        protected(os.path.realpath(os.path.join(cwd, path)))


def watchdog(seconds):
    """A guard that hangs has checked nothing: after `seconds`, answer deny for
    anything that looks like a mandatory-class call (or was never read) and ask
    otherwise. The hook script has its own deadline for a Python that never gets
    this far or never lets this thread run."""
    def fire():
        respond("deny" if _STATE["mandatory"] else "ask",
                "craftsman dependency guard timed out after %ss, so this call could not be checked; it fails "
                "closed. Report this to the owner." % seconds)
        os._exit(0)
    t = threading.Timer(seconds, fire)
    t.daemon = True
    t.start()
    return t


def main():
    try:
        d = json.loads(sys.stdin.buffer.read().decode("utf-8"))  # sys.stdin has the system's encoding on Windows
    except Exception:
        respond("deny", "craftsman dependency guard: the hook input is not valid JSON, so this call can't be "
                        "checked; it fails closed. Report this to the owner.")
        return
    if not isinstance(d, dict):
        respond("deny", "craftsman dependency guard: the hook input is not a JSON object; failing closed.")
        return
    tool = d.get("tool_name")
    if not isinstance(tool, str) or not tool:
        respond("deny", "craftsman dependency guard: the hook input names no tool; failing closed.")
        return
    ti = d.get("tool_input")
    cwd = d.get("cwd") or os.getcwd()
    if tool not in ("Bash", "PowerShell", "Edit", "Write", "MultiEdit"):
        return
    if not isinstance(ti, dict) or not isinstance(cwd, str):
        respond("deny", "craftsman dependency guard: malformed tool arguments for %s; failing closed." % tool)
        return
    _STATE["mandatory"] = looks_protected(tool, ti, cwd)
    delay = os.environ.get("CRAFTSMAN_GUARD_SELFTEST_SLEEP")
    if delay:  # test hook for the watchdog; it can only make the answer stricter
        time.sleep(min(float(delay), 30))
    scan, shell = Scan(cwd), tool in ("Bash", "PowerShell")
    if shell:
        cmd = ti.get("command")
        if not isinstance(cmd, str):
            respond("deny", "craftsman dependency guard: %s command is not a string; failing closed." % tool)
            return
        packages_from_bash(cmd, scan, powershell=tool == "PowerShell")
        what, start = "command", cwd
    else:
        path = ti.get("file_path")
        if not isinstance(path, str) or not path:
            respond("deny", "craftsman dependency guard: %s without a file_path string; failing closed." % tool)
            return
        if not os.path.isabs(path) and not re.match(r"^[A-Za-z]:[\\/]", path):
            path = os.path.join(cwd, path)
        if not protected(path):
            # A link or a Windows short name (INTEGR~1.YAM) to a protected file is that file.
            path = os.path.realpath(path)
            linked = records_folder(os.path.dirname(path)) if path.lower().endswith(".md") else None
            path = os.path.join(linked, os.path.basename(path)) if linked else path  # docs/decisions is itself a link
            if not protected(path):
                return  # an ordinary source edit: none of the guard's business
        what, start = "edit", re.split(r"[\\/](?=[^\\/]*$)", path)[0] if re.search(r"[\\/]", path) else cwd
    if shell and not (scan.pkgs or scan.floors or scan.runners or scan.project_installs):
        return
    root = find_root(start)
    pol = Policy(root)
    mode = pol.mode
    if not shell:
        scan.dirs = [start]
    import datetime
    today = datetime.date.today()
    if not shell:
        if not scan_edit(tool, ti, path, scan, pol, today):
            return
        what = "manifest edit" if manifest_kind(path) else "edit"
    for eco, name, spec, how, dirs in scan.runners:
        local = bool(dirs) and eco == "npm" and spec == name
        for d in dirs if local else ():
            mods = os.path.join(find_root(d), "node_modules") if d else ""
            if how == "bin":
                b = os.path.join(mods, ".bin", name)
                found = any(os.path.isfile(b + ext) for ext in ("", ".cmd", ".ps1", ".exe"))
            else:
                found = os.path.isfile(os.path.join(mods, name, "package.json"))
            local = local and bool(d) and found
        if not local:
            scan.floor("deny", "implicit package runner: %s would fetch and execute %s outside the project's "
                               "installed dependencies (only a binary already in node_modules/.bin counts as local). "
                               "Approved execution happens only in a disposable sandbox, never through npx/uvx/dlx "
                               "or @latest" % ({"npm": "npx/dlx", "go": "go run"}.get(eco, "uvx/pipx/uv"), spec))
    # The base branch's exception is for this repository; only the user-level one goes further.
    unapproved = [c for c, dirs in scan.project_installs if not pol.trusted_flag(
        "project_install_scripts", None if all(_rel(d, root) for d in dirs) else pol.user)]
    if unapproved:
        scan.floor("deny", "lifecycle scripts: `%s` installs the project and runs its dependencies' install-time "
                           "scripts. Turn them off (npm/pnpm/yarn/bun --ignore-scripts; pip --only-binary=:all: "
                           "without local or editable targets; uv --no-build, and --no-install-project for uv sync; "
                           "composer --no-scripts --no-plugins; bundle, poetry and pipx have no such flag), "
                           "or the owner sets project_install_scripts: approved in the user-level or base-branch "
                           "policy" % unapproved[0])
    uncovered, covered = judge(scan, root, pol, today) if scan.pkgs else ([], [])
    if mode in ("ask", "deny") and any(p[0] == "bash-write" for p in scan.pkgs):
        scan.floor("deny", "manifest written through Bash: the guard can't verify what the command writes, so in "
                           "%s mode it fails closed; use the Edit/Write tools" % mode)
    for sev, msg in pol.errors:
        scan.floor(sev, msg)
    if mode == "deny":  # deny is the strictest answer for every boundary too
        scan.floors = [("deny", m) for _, m in scan.floors]
    decision = None
    if uncovered and mode != "off":
        decision = mode
    for f, _ in scan.floors:
        if decision is None or RANK.get(f, 0) > RANK.get(decision, 0):
            decision = f
    if decision is None:
        return
    parts = ["craftsman integration-first:"]
    if scan.floors:
        parts.append("MANDATORY boundary (applies in every mode, warn and off included): " +
                     " | ".join(m for _, m in scan.floors) + ".")
    if uncovered:
        parts.append("This %s adds or changes %s, which no fully bound approval at the base commit covers. "
                     "Adding a dependency, service or MCP tool is the owner's decision." % (what, ", ".join(uncovered[:8])))
        if not pol.ref:
            parts.append("No base branch (origin/HEAD, origin/main or origin/master) exists locally, so no "
                         "approval counts.")
    if decision == "warn":
        parts.append("Unless the owner approved it in this conversation, stop: run the integration-first skill "
                     "(L1, then the L2 gate) and wait at AWAITING_OWNER_DECISION.")
    else:
        parts.append("Policy mode: %s. Do not work around this check (no bash -c, scripts or other tools): "
                     "report it to the owner. An approval is a decision record at the base commit with an approved "
                     "state, scope, paths, ecosystem, versions, integrity, preflight: passed and approved_by." % mode)
    if covered:
        parts.append("Already approved: %s." % ", ".join(covered[:8]))
    respond(decision, " ".join(parts))


def cli(argv):
    """dependency_guard.py validate-l1|validate-report|validate-decision FILE
       dependency_guard.py preflight [DIR] [--base REF]
       dependency_guard.py sandbox-status [DIR]
    Prints JSON; exit 0 when clean, 1 when there are problems, 2 on usage error."""
    cmd = argv[0]
    if cmd == "preflight":
        args = argv[1:]
        ref = None
        if "--base" in args:
            i = args.index("--base")
            ref = args[i + 1] if i + 1 < len(args) else None
            args = args[:i] + args[i + 2:]
        root = find_root(args[0] if args else os.getcwd())
        findings = preflight(root, ref)
        print(json.dumps({"root": root, "findings": [{"level": l, "finding": f} for l, f in findings]}, indent=1))
        return 1 if any(l == "deny" for l, _ in findings) else 0
    if cmd == "sandbox-status":
        st = sandbox_status(find_root(argv[1] if len(argv) > 1 else os.getcwd()))
        print(json.dumps(st, indent=1))
        return 0 if st["configured"] else 1
    files = [a for a in argv[1:] if a == "-" or not a.startswith("--")]
    if not files:
        print(cli.__doc__)
        return 2
    # Flags may come before or after the file (`validate-decision --strict FILE`, as the skill writes it).
    try:
        text, status = (no_mark(sys.stdin.buffer.read().decode("utf-8")), "ok") if files[0] == "-" else _read_status(files[0])
        if status != "ok":
            print(json.dumps({"ok": False, "problems": ["%s %s" % (files[0], "does not exist" if status == "missing" else
                                                                   "can't be read; save it as UTF-8 text")]}))
            return 1
    except UnicodeDecodeError:
        print(json.dumps({"ok": False, "problems": ["the input is not UTF-8"]}))
        return 1
    if cmd == "validate-l1":
        errs = validate_l1(text)
    elif cmd == "validate-report":
        texts = [(p,) + _read_status(p) for p in user_policy_paths() +
                 [os.path.join(find_root(os.getcwd()), ".craftsman", "integration-policy.yaml")]]
        errs = ["%s can't be read, so the licences it prohibits are unknown; save it as UTF-8 text" % p
                for p, _, status in texts if status == "unreadable"]
        errs += validate_report(text, [lic for _, t, _ in texts for lic in policy_list(t, "prohibited_licenses")])
    elif cmd == "validate-decision":
        errs = validate_decision(front_matter_text(text), strict="--strict" in argv)
    else:
        print(cli.__doc__)
        return 2
    print(json.dumps({"ok": not errs, "problems": errs}))
    return 0 if not errs else 1


def entry(argv):
    """The hook (no arguments) or a CLI command. The hook imports this module and
    calls entry([]) so the compiled bytecode is reused between calls."""
    if argv:
        sys.exit(cli(argv))
    _wd = os.environ.get("CRAFTSMAN_GUARD_WATCHDOG_S", "")
    watchdog(min(float(_wd), 10.0) if re.match(r"^\d+(\.\d+)?$", _wd) and float(_wd) > 0 else 10.0)
    try:
        main()
    except Exception as exc:  # a guard that crashed has checked nothing: fail closed
        respond("deny" if _STATE["mandatory"] else "ask",
                "craftsman dependency guard failed (%s), so this call could not be checked; it fails "
                "closed. Report this to the owner." % type(exc).__name__)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    entry(sys.argv[1:])
