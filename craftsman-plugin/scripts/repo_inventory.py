#!/usr/bin/env python3
"""What a repository adds to your coding agent: hooks, MCP servers and permissions.

    repo_inventory.py scan [DIR] [--json]   list them, or what changed since you accepted them
    repo_inventory.py accept [DIR]          accept the current list (the only write)

Reads .claude/settings.json, .claude/settings.local.json, .mcp.json,
.codex/config.toml and .codex/hooks.json under DIR (default: the current
directory) and lists each hook, MCP server, permission rule and mode,
command-running setting and enabled plugin with its file and line. It marks:

  downloads-and-runs  a command that fetches code and runs it (curl ... | sh)
  unpinned            a package or image without an exact version (npx, uvx,
                      pipx run, pip install, docker run; @latest, :latest, a branch)
  skips-approval      a permission that skips approval (bypassPermissions,
                      dontAsk, "Bash(*)", "*", sandbox disabled, Codex
                      approval_policy "never", --dangerously-skip-permissions)
  too-long            a command over 4096 characters (or a server with over 256
                      arguments): only its start was checked

The accepted list lives outside the repository, in $CRAFTSMAN_INVENTORY_DIR
(default ~/.claude/craftsman-memory/repo-inventory), as <sha256 of the
repository's real path>.json. It is never read or written inside the scanned
repository, and CRAFTSMAN_INVENTORY_DIR and the home directory variables are
ignored when the repository's own settings set them, so a pulled change can't
accept itself.

Apart from `accept` it writes nothing. It runs nothing it finds, starts no
program, blocks nothing and uses no network. It is a second look, not a
security boundary (see LIMITATION). Not a score.

Exit status: 0 nothing new; 1 differences (with no accepted list, everything is
new); 2 a file could not be read, which is never treated as clean; 3 could not
run (usage, or the accepted list's location is refused). Stdlib only; TOML needs
Python 3.11+ (tomllib), so older Pythons report .codex/config.toml as unreadable.
"""

import bisect
import hashlib
import json
import os
import re
import shlex
import stat
import sys
import tempfile
from datetime import datetime, timezone
from json.decoder import scanstring

try:
    import tomllib
except ImportError:
    tomllib = None

FILES = (".claude/settings.json", ".claude/settings.local.json", ".mcp.json",
         ".codex/config.toml", ".codex/hooks.json")
LIMITATION = ("This is a second look, not a security boundary. It can miss hidden commands: commands built "
              "at run time, scripts a hook or server calls, settings from other scopes (user, managed, "
              "command-line flags), what an enabled plugin or marketplace itself brings, and settings this "
              "check does not know yet.")
MARKS = {"downloads-and-runs": "fetches code and runs it",
         "unpinned": "package or image without an exact version",
         "skips-approval": "runs without asking",
         "too-long": "a command over 4096 characters: only its start was checked"}
LOCATION_VARS = ("CRAFTSMAN_INVENTORY_DIR", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
SKIP_MODES = ("bypassPermissions", "dontAsk")
SKIP_FLAGS = ("--dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox")

FETCH = r"(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b"
INTERP = r"(?:(?:ba|z|da|k|fi)?sh|python[\d.]*|node|perl|ruby|php|pwsh|powershell)"
DOWNLOAD_RUN = [
    re.compile(rf"\b{FETCH}[^|;&]*\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:\S*/)?(?:{INTERP}|iex|invoke-expression|source)\b"
               r"(?!\s+-[cme]\b)", re.I),
    re.compile(rf"(?:\b{INTERP}|\bsource|\beval|\biex|(?:^|[\s;&|(])\.)\s+(?:-\S+\s+)*[\"']?(?:<\(|\$\(|`|\()\s*{FETCH}", re.I),
]
FETCHERS = {"curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod"}
INTERP_WORD = re.compile(rf"{INTERP}|iex|invoke-expression|source|\.", re.I)
WRAPPERS = {"sudo", "doas", "env", "nohup", "exec", "command", "nice", "time", "busybox", "stdbuf", "timeout", "xargs"}
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}"}
FETCH_OUT_OPTS = {"-o", "-O", "--output", "--output-document"}
# The saved-then-run rule of 9136414, kept on the raw text so a form the token scan can't follow (eval "...",
# ssh host '...', node -e "require(...)") is still caught. 9136414 re-scanned the text once per download, which
# was quadratic; _saved_then_run applies the same rule in a few passes over the text (see its docstring for
# where it deliberately differs).
FETCH_WORD = re.compile(rf"\b{FETCH}", re.I)
OUT_OPTION = re.compile(r"(?<=\s)(?:-o|-O|--output|--output-document|-OutFile)[\s=]+(\S+)", re.I)
SEPARATOR = re.compile(r"(?=(&&|;|\|\||\n))")  # a lookahead, so ||| and &&& yield every separator in them
RUN_WORD = re.compile(rf"(?:{INTERP}|source|\.)", re.I)
MAX_ARGS = 256  # server arguments read one by one for marks; more are cut and marked too-long
# Claude Code settings that run a command, and Codex's notify.
COMMAND_SETTINGS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "otelHeadersHelper")
EXACT = re.compile(r"v?\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?")
SHA = re.compile(r"[0-9a-f]{40}")
UV_VALUE_OPTS = {"--python", "-p", "--index", "--index-url", "--extra-index-url", "--default-index", "-c",
                 "--constraints", "--overrides", "--with-requirements", "--env-file", "--directory",
                 "--project", "--cache-dir", "--with-editable"}
PIP_VALUE_OPTS = {"-r", "--requirement", "-c", "--constraint", "-i", "--index-url", "--extra-index-url",
                  "-t", "--target", "--prefix", "--root", "-f", "--find-links", "--python-version",
                  "--platform", "--implementation", "--abi", "--src", "--upgrade-strategy", "--log",
                  "--cache-dir", "--report", "--progress-bar"}
DOCKER_VALUE_OPTS = {"-e", "--env", "-v", "--volume", "-p", "--publish", "--name", "-w", "--workdir",
                     "--entrypoint", "--mount", "-u", "--user", "--platform", "--env-file", "-l", "--label",
                     "--network", "--net", "-h", "--hostname", "--add-host", "--cap-add", "--cap-drop",
                     "--device", "-m", "--memory", "--cpus", "--pull", "--restart", "--security-opt", "--tmpfs",
                     "--ulimit", "--log-driver", "--log-opt", "--runtime", "--ipc", "--pid", "--dns", "--gpus",
                     "--label-file", "--link", "--expose", "--shm-size", "--group-add", "-a", "--attach",
                     "--cidfile", "--userns", "--uts", "--volumes-from", "--stop-signal"}


# --- reading -----------------------------------------------------------------

MAX_BYTES = 2 * 1024 * 1024  # a settings file this big is not a settings file


MAX_LIST_BYTES = 64 * MAX_BYTES  # the accepted list is indented text about as big as the repo files it came from, and then some


MAX_COMMAND = 4096  # only this much of a command is scanned for marks (its "too-long" mark says so), keeping the scan fast


def _safely(problems, walk):
    """Run one file's walk; whatever it raises (a very deep value, say) makes the file unreadable, never a traceback."""
    try:
        walk()
    except Exception as e:
        problems.append(f"could not be walked ({type(e).__name__})")


def _dump(value):
    """Stable text for any parsed value, including TOML dates that json can't encode."""
    return json.dumps(value, sort_keys=True, default=str)


def _read(path, limit=None):
    """(text, None), (None, None) when absent, or (None, reason) when unreadable."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None, None
    except OSError as e:
        return None, f"cannot open ({e.strerror or e})"
    if not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    limit = MAX_BYTES if limit is None else limit
    if st.st_size > limit:
        return None, f"too large ({st.st_size} bytes; the limit is {limit})"
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return None, f"cannot read ({e.strerror or e})"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "not UTF-8 text"


def _json_lines(text):
    """Line of each object member (its key) and array element, by JSON path."""
    newlines = [m.start() for m in re.finditer("\n", text)]
    ws = re.compile(r"[ \t\n\r]*")
    number = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][-+]?\d+)?")
    lines = {}

    def at(i):
        return bisect.bisect(newlines, i) + 1

    def value(i, path):
        i = ws.match(text, i).end()
        c = text[i]
        if c in "{[":
            close, n = "}" if c == "{" else "]", 0
            i = ws.match(text, i + 1).end()
            while text[i] != close:
                if c == "{":
                    key, j = scanstring(text, i + 1)
                    lines[path + (key,)] = at(i)
                    i = value(ws.match(text, j).end() + 1, path + (key,))
                else:
                    lines[path + (n,)] = at(i)
                    i, n = value(i, path + (n,)), n + 1
                i = ws.match(text, i).end()
                if text[i] == ",":
                    i = ws.match(text, i + 1).end()
            return i + 1
        if c == '"':
            return scanstring(text, i + 1)[1]
        for literal in ("true", "false", "null"):
            if text.startswith(literal, i):
                return i + len(literal)
        return number.match(text, i).end()

    try:
        value(0, ())
    except Exception:
        return {}
    return lines


TOML_KEY = re.compile(r"""\s*("(?:[^"\\]|\\.)*"|'[^']*'|[A-Za-z0-9_-]+)\s*""")


def _toml_path(s):
    parts, i = [], 0
    while True:
        m = TOML_KEY.match(s, i)
        if not m:
            return None
        part = m.group(1)
        parts.append(part[1:-1] if part[0] in "\"'" else part)
        i = m.end()
        if i == len(s):
            return tuple(parts)
        if s[i] != ".":
            return None
        i += 1


def _toml_lines(text):
    """Best-effort line of each table header and key, by dotted path."""
    lines, table, multiline = {}, (), False
    for n, raw in enumerate(text.split("\n"), 1):
        s = raw.strip()
        if multiline:
            multiline = (s.count('"""') + s.count("'''")) % 2 == 0
            continue
        if s.startswith("["):
            m = re.match(r"\[\[?([^\]]*)\]\]?", s)
            path = _toml_path(m.group(1)) if m else None
            if path:
                table = path
                lines.setdefault(path, n)
            continue
        key, eq, rest = s.partition("=")
        path = _toml_path(key) if eq else None
        if path:
            lines.setdefault(table + path, n)
            multiline = (rest.count('"""') + rest.count("'''")) % 2 == 1
    return lines


def _line(lines, path):
    while path:
        if path in lines:
            return lines[path]
        path = path[:-1]
    return None


# --- marks -------------------------------------------------------------------

def _argvs(command):
    """Each simple command in a shell string, and in the strings it passes to -c."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split, lex.commenters = True, ""
        tokens = list(lex)
    except ValueError:
        tokens = command.split()
    argv = []
    for t in tokens + [";"]:
        if t and set(t) <= set(";&|()<>"):
            if argv:
                yield argv
                for i, a in enumerate(argv[:-1]):
                    if a == "-c":
                        yield from _argvs(argv[i + 1])
            argv = []
        else:
            argv.append(t)


def _runner(argv):
    """(program, its arguments) once assignments, shell keywords and wrappers (sudo, env, busybox ...) are skipped."""
    i = 0
    while i < len(argv):
        name = os.path.basename(argv[i]).lower().rsplit(".exe", 1)[0]
        if name in KEYWORDS or re.match(r"^[A-Za-z_]\w*=", argv[i]):
            i += 1
        elif name in WRAPPERS:
            i += 1
            while i < len(argv) and argv[i].startswith("-"):
                i += 2 if argv[i] in ("-u", "-g", "-n", "-k", "-s", "-I") else 1
            if name == "timeout" and i < len(argv):
                i += 1  # its duration
        else:
            return name, argv[i + 1:]
    return "", []


def _code_arg(args):
    """The string an interpreter runs as code (-c, -lc, -ec ...), or None."""
    for j, a in enumerate(args):
        if re.fullmatch(r"-[A-Za-z]*c", a) and j + 1 < len(args):
            return args[j + 1]  # also after an option's value (bash -o pipefail -c "...")
    return None


def _tokens(text):
    """Shell tokens, line by line; a line shlex can't read (a stray quote, an apostrophe in a comment)
    falls back to splitting on spaces, so one bad line never turns the check off for the others."""
    out = []
    for line in text.replace("\\\r\n", " ").replace("\\\n", " ").replace("\r", "").split("\n"):
        try:
            lex = shlex.shlex(line, posix=True, punctuation_chars=True)
            lex.whitespace_split, lex.commenters = True, ""
            out += list(lex)
        except ValueError:
            out += re.findall(r"[;&|()<>]+|[^\s;&|()<>]+", line)
        out.append(";")
    return out


def _base(path):
    return re.split(r"[\\/]", path)[-1].lower()


def _trie(names):
    """A regex matching any of the names, longest first, with shared prefixes factored out, so finding them
    costs about the length of the longest name at each place instead of one try per name."""
    root = {}
    for name in names:
        node = root
        for c in name:
            node = node.setdefault(c, {})
        node[""] = {}

    def emit(node):
        out = ""
        while len(node) == 1 and "" not in node:  # a chain with no branch and no end: no group needed
            (c, node), = node.items()
            out += re.escape(c)
        alts = [re.escape(c) + emit(child) for c, child in sorted(node.items()) if c]
        if not alts:
            return out
        return out + "(?:" + "|".join(alts + ([""] if "" in node else [])) + ")"
    return emit(root)


# The only characters outside ASCII that re.I matches to an ASCII letter (checked against the regex engine of
# Python 3.9, 3.11 and 3.15, and again by the tests on the Python running them).
ASCII_TWINS = {"\u0130": "i", "\u0131": "i", "\u017f": "s", "\u212a": "k"}


def _fold(text):
    """A same-length copy of the text in which two characters re.I would match always end up equal: ASCII is
    lowercased, the ASCII twins become their letter, and every other non-ASCII character becomes one placeholder
    (NUL, which a JSON command can hold as \\u0000, folds to the same). That merges some characters re.I keeps
    apart, never the other way round."""
    return "".join(c.lower() if c < "\x80" else ASCII_TWINS.get(c, "\x00") for c in text)


def _saved_then_run(text):
    """The 9136414 rule: a file saved by a fetcher's -o/-O/--output whose name is later in the first word after a
    separator (; && ||), or, after an optional sudo and an interpreter, in one of its options or its first
    operand. Words are runs of non-space, as 9136414 read them, so this sees inside quotes (eval "...",
    ssh host '...', node -e "require('./f')"). Each name counts only from its own download on. Names and text
    are compared through _fold, so whatever re.I matched still matches.
    As in 9136414, the download is the first -o after a fetcher (on its line, with no other -o between), and a
    name counts from the end of its value. Deliberately broader: -OutFile, doas, a newline as a separator, "-o f;"
    seeing its own ;, and any non-ASCII character in a name matching any other (only a name with non-ASCII
    characters in it can be marked where 9136414 would not). Deliberately narrower: a name of /dev/null, -, .,
    .. or nothing is not a download.
    Each step is a pass over the text, so a long command can't make it re-scan."""
    found = list(FETCH_WORD.finditer(text))
    if not found:
        return False
    fetch_starts, fetch_ends = [f.start() for f in found], [f.end() for f in found]
    newlines = [i for i, c in enumerate(text) if c == "\n"]
    since, taken = {}, -1  # name -> where its first download's value ends; where the last download taken ends
    for m in OUT_OPTION.finditer(text):
        k = bisect.bisect_right(fetch_ends, m.start() - 1) - 1  # the last fetcher before this -o
        if k < 0 or fetch_starts[k] < taken or \
                bisect.bisect_left(newlines, fetch_ends[k]) != bisect.bisect_left(newlines, m.start() - 1):
            continue  # no fetcher of its own since the last download (9136414's lazy .*? took one -o each)
        taken = m.end()
        raw = m.group(1)
        ends = m.start(1) + len(raw.rstrip(";&|)"))  # "-o f;": its own ; still comes after the name
        for value in (raw.strip("\"'"), raw.rstrip(";&|)").strip("\"'").rstrip(";&|)")):
            name = _fold(re.split(r"[\\/]", value)[-1])
            if value not in ("/dev/null", "-") and name not in ("", "-", ".", ".."):
                since[name] = min(since.get(name, ends), ends)
    if not since:
        return False
    folded = _fold(text)  # same length, so its offsets are the text's

    def downloaded(at):
        """A saved name of any length starting here was downloaded before here (every length is tried, not only
        the one the pattern reported)."""
        return any(since.get(folded[at:at + k], at + 1) <= at for k in lengths)
    lengths = sorted({len(k) for k in since})  # few: their sum is under the 4096-character cap
    occurs = re.compile("(?=(?:%s))" % _trie(since))
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    starts = [w[0] for w in words]
    last = [-1] * len(words)  # where the last saved name, already downloaded there, starts in each word
    w, first = 0, min(since.values())
    for m in occurs.finditer(folded, first):
        at = m.start()
        if not downloaded(at):
            continue  # a name before its own download
        while w < len(words) and words[w][1] <= at:
            w += 1
        if w < len(words) and words[w][0] <= at:
            last[w] = at
    hit_on = [False] * (len(words) + 1)  # a hit in word i, or in the run of options that starts there
    for i in range(len(words) - 1, -1, -1):
        option = words[i][1] - words[i][0] > 1 and text.startswith("-", words[i][0])
        hit_on[i] = last[i] >= 0 or option and hit_on[i + 1]
    for sep in SEPARATOR.finditer(text, first):
        end = sep.start() + len(sep.group(1))
        i = bisect.bisect_right(starts, end) - 1
        if i < 0 or words[i][1] <= end:
            i += 1  # the separator ends a word, or there is space after it
        if i >= len(words):
            break
        begin = max(end, words[i][0])
        if last[i] >= begin:
            return True
        word = text[begin:words[i][1]]
        if len(word) == 4 and _fold(word) in ("sudo", "doas") and i + 1 < len(words):  # as 9136414's re.I sudo
            i, begin = i + 1, words[i + 1][0]
            word = text[begin:words[i][1]]
        if RUN_WORD.fullmatch(word) and hit_on[i + 1]:
            return True
    return False


def _script(prog, args):
    """(runs code from the command line, the script file it runs or "", reads its program from stdin)."""
    shell = bool(re.fullmatch(r"(?:ba|z|da|k|fi)?sh", prog))
    takes_value = {"-o", "-O", "--rcfile", "--init-file"} if shell else {"-W", "-X"} if prog.startswith(
        "python") else {"-r", "--require", "-I"} if prog in ("node", "ruby", "perl") else set()
    stdin, i = False, 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        if _code_option(prog, a):
            if prog in ("pwsh", "powershell") and args[i + 1:i + 2] == ["-"]:
                return False, "", True  # pwsh -Command -: the commands come from stdin
            return True, "", False
        if a in ("-", "--"):
            stdin = stdin or a == "-"
            i += 1
            break
        if shell and re.fullmatch(r"-[A-Za-z]*s[A-Za-z]*", a):
            stdin = True  # sh -s: the program comes from stdin, the rest are its arguments
        i += 2 if a in takes_value else 1
    if stdin:
        return False, "", True
    script = args[i] if i < len(args) else ""
    return False, script, script in ("", "-")


def _code_option(prog, opt):
    """The option makes the interpreter run code given on the command line, not a script file."""
    if re.fullmatch(r"(?:ba|z|da|k|fi)?sh", prog):
        return bool(re.fullmatch(r"-[A-Za-z]*c", opt))
    if prog.startswith("python"):
        return not opt.startswith(("-W", "-X")) and bool(re.fullmatch(r"-[A-Za-z]*c", opt) or
                                                         re.match(r"-[A-Za-z]*m", opt))
    if prog == "node":
        return opt in ("-e", "-p", "-pe", "--eval", "--print") or opt.startswith(("--eval=", "--print="))
    if prog in ("perl", "ruby"):
        return bool(re.fullmatch(r"-[A-Za-z]*[eE]", opt))
    if prog == "php":
        return opt == "-r"
    if prog in ("pwsh", "powershell"):
        return opt.lower() in ("-c", "-command", "-e", "-ec", "-encodedcommand")
    return False


def _fetch_runs(text, fetched=None, depth=0):
    """A download piped into an interpreter, or saved to a file that a later command runs. Read from the
    shell's own tokens, so a quoted & ; or | doesn't end a command, in one pass over them; code given
    to -c is read the same way, sharing what was downloaded."""
    fetched = set() if fetched is None else fetched
    argv, outs, redirect, piped_fetch = [], [], None, False
    for t in _tokens(text):
        if t and set(t) <= set(";&|()<>"):
            if "|" not in t and ("<" in t or ">" in t):
                redirect = ">" if ">" in t else "<"
                continue
            prog, args = _runner(argv)
            interp = bool(INTERP_WORD.fullmatch(prog))
            code = _code_arg(args) if interp else None
            if code is not None and depth < 4 and _fetch_runs(code, fetched, depth + 1):
                return True
            runs_code, script, stdin = _script(prog, args) if interp else (False, "", False)
            raw = _base(next((a for a in argv if not re.match(r"^[A-Za-z_]\w*=", a) and a.lower() not in KEYWORDS),
                             ""))
            if fetched and (prog in fetched or raw in fetched or _base(script) in fetched):
                return True
            if piped_fetch and interp and not runs_code and stdin:
                return True  # the interpreter reads its program from the pipe
            if prog in FETCHERS:
                piped_fetch = True
                for j, arg in enumerate(args):
                    opt, eq, val = arg.partition("=")
                    if opt in FETCH_OUT_OPTS or opt.lower() == "-outfile" or \
                            not eq and re.fullmatch(r"-[A-Za-z]*[oO]", arg):
                        v = val if eq else (args[j + 1] if j + 1 < len(args) else "")
                        if v and not v.startswith("-") and v != "/dev/null":
                            fetched.add(_base(v.split("?")[0]))
                fetched |= {_base(o) for o in outs if o not in ("/dev/null", "-") and
                            not o.isdigit()}
            if not ("|" in t and t != "||"):
                piped_fetch = False  # a new statement: a pipe into an interpreter has to follow the fetch
            fetched.discard("")
            argv, outs, redirect = [], [], None
        elif redirect:
            if redirect == ">":
                outs.append(t)
            redirect = None
        else:
            argv.append(t)
    return False


def _npm_pinned(spec):
    if spec.startswith((".", "/", "file:")):
        return True
    if "#" in spec:
        return bool(SHA.fullmatch(spec.rsplit("#", 1)[1]))
    body = spec[1:] if spec.startswith("@") else spec
    if "/" in body and not spec.startswith("@") or ":" in body:
        return False
    return "@" in body and bool(EXACT.fullmatch(body.rsplit("@", 1)[1]))


def _py_pinned(spec):
    if spec.startswith((".", "/")) or spec.endswith((".whl", ".tar.gz", ".zip")) and "://" not in spec:
        return True
    if "://" in spec:
        return bool(SHA.fullmatch(spec.rsplit("@", 1)[-1].split("#")[0]))
    m = re.search(r"===?\s*([^,;\s]+)\s*$", spec)
    if m:
        return "*" not in m.group(1) and not re.search(r"[<>~!]=?|,", spec[:m.start()])
    return "@" in spec and bool(EXACT.fullmatch(spec.rsplit("@", 1)[1]))


def _image_pinned(image):
    if "@sha256:" in image:
        return True
    tag = image.rsplit("/", 1)[-1].partition(":")[2]
    return bool(EXACT.fullmatch(tag))


def _options(args, value_opts, spec_opts=()):
    """(specs given through spec_opts, first positional, the arguments after it)."""
    specs, i = [], 0
    while i < len(args):
        a = args[i]
        opt, eq, val = a.partition("=")
        if a == "--":
            return specs, (args[i + 1] if i + 1 < len(args) else None), args[i + 2:]
        if opt in spec_opts or opt in value_opts:
            v = val if eq else (args[i + 1] if i + 1 < len(args) else "")
            if opt in spec_opts:
                specs += [s for s in v.split(",") if s]
            i += 1 if eq else 2
        elif a.startswith("-"):
            i += 1
        else:
            return specs, a, args[i + 1:]
    return specs, None, []


def _unpinned(argv):
    """Package or image specs in one command that have no exact version."""
    names = [os.path.basename(a).lower().rsplit(".exe", 1)[0].rsplit(".cmd", 1)[0] for a in argv]
    for i, b in enumerate(names):
        nxt = names[i + 1:i + 3] + ["", ""]
        if b in ("npx", "bunx") or b in ("npm", "pnpm", "yarn", "bun") and nxt[0] in ("exec", "x", "dlx"):
            start = i + 1 if b in ("npx", "bunx") else i + 2
            specs, first, _ = _options(argv[start:], {"-c", "--call"}, {"-p", "--package"})
            specs = specs or ([first] if first else [])
            return [s for s in specs if not _npm_pinned(s)]
        if b == "uvx" or b == "uv" and nxt[:2] == ["tool", "run"]:
            specs, first, _ = _options(argv[i + 1 if b == "uvx" else i + 3:], UV_VALUE_OPTS, {"--from", "--with"})
            has_from = any(a == "--from" or a.startswith("--from=") for a in argv[i:])
            specs += [first] if first and not has_from else []
            return [s for s in specs if not _py_pinned(s)]
        if b == "pipx" and nxt[0] == "run":
            specs, first, _ = _options(argv[i + 2:], {"--python", "--pip-args", "--index-url"}, {"--spec"})
            specs = specs or ([first] if first else [])
            return [s for s in specs if not _py_pinned(s)]
        if (b in ("pip", "pip3") or b == "-m" and nxt[0] == "pip" or b == "uv" and nxt[0] == "pip") and \
                "install" in names[i + 1:i + 3]:
            rest = argv[i + 1 + names[i + 1:i + 3].index("install") + 1:]
            found, j = [], 0
            while j < len(rest):
                a = rest[j]
                if a in ("-e", "--editable") and j + 1 < len(rest):
                    found.append(rest[j + 1])
                    j += 2
                elif a in PIP_VALUE_OPTS:
                    j += 2
                elif a.startswith("-"):
                    j += 1
                else:
                    found.append(a)
                    j += 1
            return [s for s in found if not _py_pinned(s)]
        if b in ("docker", "podman") and (nxt[0] == "run" or nxt[:2] == ["container", "run"]):
            _, image, _ = _options(argv[i + (2 if nxt[0] == "run" else 3):], DOCKER_VALUE_OPTS)
            return [image] if image and not _image_pinned(image) else []
    return []


def _command_marks(text, argv=None):
    marks = set()
    if len(text) > MAX_COMMAND:
        marks.add("too-long")
        text = text[:MAX_COMMAND]
    if any(p.search(text) for p in DOWNLOAD_RUN) or _fetch_runs(text) or _saved_then_run(text):
        marks.add("downloads-and-runs")
    if argv and (len(argv) > MAX_ARGS or any(len(a) > MAX_COMMAND for a in argv)):
        marks.add("too-long")
        argv = [a[:MAX_COMMAND] for a in argv[:MAX_ARGS]]
    if argv:
        argvs = [argv] + [a for s in argv if " " in s for a in _argvs(s)]
    else:
        argvs = list(_argvs(text))
    if any(_unpinned(a) for a in argvs):
        marks.add("unpinned")
    if any(flag in text for flag in SKIP_FLAGS):
        marks.add("skips-approval")
    return marks


def _wide(rule):
    r = rule.replace(" ", "")
    if r in ("*", "Bash", "PowerShell"):
        return True
    m = re.fullmatch(r"[\w*-]+\(([*:]*)\)", r)
    return bool(m and "*" in m.group(1))


# --- parsing -----------------------------------------------------------------

def _item(kind, rel, line, key, detail, marks=()):
    return {"kind": kind, "file": rel, "line": line, "key": key, "detail": detail, "marks": sorted(marks)}


def _hooks(rel, hooks, lines, path, out, problems):
    if not isinstance(hooks, dict):
        problems.append("hooks is not an object")
        return
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            problems.append(f"hooks.{event} is not a list")
            continue
        seen = {}
        for gi, group in enumerate(groups):
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                problems.append(f"hooks.{event}[{gi}] has an unexpected shape")
                continue
            matcher = group.get("matcher") or "*"
            matcher = matcher if isinstance(matcher, str) else _dump(matcher)
            for hi, hook in enumerate(group["hooks"]):
                if not isinstance(hook, dict):
                    problems.append(f"hooks.{event}[{gi}].hooks[{hi}] is not an object")
                    continue
                n = seen[matcher] = seen.get(matcher, 0) + 1
                cmd = hook.get("command")
                detail = cmd if isinstance(cmd, str) else _dump(hook)
                line = _line(lines, path + (event, gi, "hooks", hi, "command"))
                out.append(_item("hook", rel, line, f"{event} {matcher} #{n}", detail, _command_marks(detail)))


def _servers(rel, servers, lines, path, out, problems):
    if not isinstance(servers, dict):
        problems.append(f"{'.'.join(path)} is not an object")
        return
    for name, spec in servers.items():
        if not isinstance(spec, dict):
            problems.append(f"{'.'.join(path)}.{name} is not an object")
            continue
        cmd, args = spec.get("command"), spec.get("args", [])
        argv = []
        if isinstance(cmd, str):
            args = args if isinstance(args, list) else [args]
            argv = [cmd] + [a if isinstance(a, str) else _dump(a) for a in args]
            detail = shlex.join(argv)
        else:
            detail = " ".join(str(spec[k]) for k in ("type", "url") if spec.get(k)) or _dump(spec)
        extra = {k: v for k, v in spec.items() if k not in ("command", "args", "type", "url", "env")}
        if extra and not isinstance(cmd, str):  # headers, headersHelper, oauth ...: a change there is a change
            detail += f" (also {','.join(sorted(extra))} #{hashlib.sha256(_dump(extra).encode()).hexdigest()[:12]})"
        env = spec.get("env")
        if isinstance(env, dict) and env:
            digest = hashlib.sha256(json.dumps(env, sort_keys=True, default=str).encode()).hexdigest()[:12]
            detail += f" (env {','.join(sorted(env))} #{digest})"
        marks = _command_marks(detail, argv)
        out.append(_item("mcp-server", rel, _line(lines, path + (name,)), name, detail, marks))


def _env(rel, env, lines, path, notes, problems):
    if not isinstance(env, dict):
        problems.append(f"{'.'.join(path)} is not an object")
        return
    for name in env:
        if name in LOCATION_VARS or name == "PATH" or name.startswith(("PYTHON", "ANTHROPIC_")):
            notes.append((rel, _line(lines, path + (name,)), name))


def _claude(rel, data, lines, out, notes, problems):
    if "hooks" in data:
        _hooks(rel, data["hooks"], lines, ("hooks",), out, problems)
    if "mcpServers" in data:
        _servers(rel, data["mcpServers"], lines, ("mcpServers",), out, problems)
    if "env" in data:
        _env(rel, data["env"], lines, ("env",), notes, problems)
    perms = data.get("permissions")
    if perms is not None and not isinstance(perms, dict):
        problems.append("permissions is not an object")
    elif perms:
        for kind in ("allow", "ask", "deny"):
            rules = perms.get(kind)
            if rules is not None and not isinstance(rules, list):
                problems.append(f"permissions.{kind} is not a list")
                continue
            for i, rule in enumerate(rules or []):
                if not isinstance(rule, str):
                    problems.append(f"permissions.{kind}[{i}] is not a string")
                    continue
                marks = ["skips-approval"] if kind == "allow" and _wide(rule) else []
                out.append(_item("permission", rel, _line(lines, ("permissions", kind, i)), f"{kind}: {rule}", rule, marks))
        if "defaultMode" in perms:
            mode = perms["defaultMode"]
            marks = ["skips-approval"] if mode in SKIP_MODES else []
            out.append(_item("permission", rel, _line(lines, ("permissions", "defaultMode")), "defaultMode", str(mode), marks))
    sandbox = data.get("sandbox")
    if sandbox is not None and not isinstance(sandbox, dict):
        problems.append("sandbox is not an object")
    elif sandbox and "enabled" in sandbox:
        marks = ["skips-approval"] if sandbox["enabled"] is False else []
        out.append(_item("permission", rel, _line(lines, ("sandbox", "enabled")), "sandbox.enabled",
                         _dump(sandbox["enabled"]), marks))
    for key in COMMAND_SETTINGS + ("statusLine",):
        if key in data:
            value = data[key]
            if key == "statusLine" and isinstance(value, dict) and isinstance(value.get("command"), str):
                value = value["command"]
            detail = value if isinstance(value, str) else _dump(value)
            out.append(_item("command", rel, _line(lines, (key,)), key, detail, _command_marks(detail)))
    for key in ("enabledPlugins", "extraKnownMarketplaces"):
        value = data.get(key)
        if isinstance(value, dict):
            for name, spec in value.items():
                out.append(_item("plugin", rel, _line(lines, (key, name)), f"{key}: {name}", _dump(spec)))
        elif value is not None:
            out.append(_item("plugin", rel, _line(lines, (key,)), key, _dump(value)))
    if "enableAllProjectMcpServers" in data:
        value = data["enableAllProjectMcpServers"]
        out.append(_item("permission", rel, _line(lines, ("enableAllProjectMcpServers",)), "enableAllProjectMcpServers",
                         _dump(value), ["skips-approval"] if value is True else []))


def _codex(rel, data, lines, out, notes, problems):
    profiles = data.get("profiles", {})
    tables = [((), data)] + [(("profiles", p), t) for p, t in profiles.items() if isinstance(t, dict)] \
        if isinstance(profiles, dict) else [((), data)]
    for path, table in tables:
        for key, bad in (("approval_policy", "never"), ("sandbox_mode", "danger-full-access")):
            if key in table:
                value = str(table[key])
                out.append(_item("permission", rel, _line(lines, path + (key,)), ".".join(path + (key,)), value,
                                 ["skips-approval"] if value == bad else []))
    if "mcp_servers" in data:
        _servers(rel, data["mcp_servers"], lines, ("mcp_servers",), out, problems)
    if "notify" in data:
        value = data["notify"]
        argv = [v if isinstance(v, str) else _dump(v) for v in value] if isinstance(value, list) else []
        detail = shlex.join(argv) if argv else _dump(value)
        out.append(_item("command", rel, _line(lines, ("notify",)), "notify", detail, _command_marks(detail, argv)))
    policy = data.get("shell_environment_policy")
    if isinstance(policy, dict) and "set" in policy:
        _env(rel, policy["set"], lines, ("shell_environment_policy", "set"), notes, problems)


def inventory(root):
    """Every item the repository's agent files bring, with what could not be read."""
    items, notes, files, unreadable = [], [], {}, {}
    for rel in FILES:
        text, reason = _read(os.path.join(root, *rel.split("/")))
        if text is None and reason is None:
            files[rel] = "not present"
            continue
        problems = []
        if reason is None and rel.endswith(".toml"):
            if tomllib is None:
                reason = "needs Python 3.11 or newer (tomllib) to read TOML"
            else:
                try:
                    data = tomllib.loads(text)
                except Exception as e:  # TOMLDecodeError, or RecursionError on deep nesting
                    reason = f"does not parse ({e if isinstance(e, ValueError) else type(e).__name__})"
                else:
                    _safely(problems, lambda: _codex(rel, data, _toml_lines(text), items, notes, problems))
        elif reason is None:
            try:
                data = json.loads(text)
            except Exception as e:  # ValueError, or RecursionError on deep nesting
                reason = f"does not parse ({e if isinstance(e, ValueError) else type(e).__name__})"
            else:
                if not isinstance(data, dict):
                    reason = "is not a JSON object"
                elif rel == ".codex/hooks.json":
                    if "hooks" in data:
                        _safely(problems, lambda: _hooks(rel, data["hooks"], _json_lines(text), ("hooks",), items, problems))
                    elif data:
                        problems.append("has no hooks object")
                else:
                    _safely(problems, lambda: _claude(rel, data, _json_lines(text), items, notes, problems))
        if reason:
            problems.insert(0, reason)
        files[rel] = "unreadable" if problems else "read"
        if problems:
            unreadable[rel] = problems
    return {"items": items, "notes": notes, "files": files, "unreadable": unreadable}


# --- the accepted list --------------------------------------------------------

def _inside(path, root):
    path, root = os.path.normcase(path), os.path.normcase(root)
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def _store(root, repo_vars):
    """(path of the accepted list, None) or (None, why it can't be used)."""
    base = os.environ.get("CRAFTSMAN_INVENTORY_DIR", "")
    if "CRAFTSMAN_INVENTORY_DIR" in repo_vars:
        base = ""
    if not base:
        if repo_vars & set(LOCATION_VARS[1:]):
            try:
                import pwd
                home = pwd.getpwuid(os.getuid()).pw_dir
            except (ImportError, KeyError):
                return None, ("the repository sets the home directory for the agent; run this from your own "
                              "terminal with CRAFTSMAN_INVENTORY_DIR set")
        else:
            home = os.path.expanduser("~")
        base = os.path.join(home, ".claude", "craftsman-memory", "repo-inventory")
    path = os.path.join(os.path.realpath(base), hashlib.sha256(os.fsencode(root)).hexdigest() + ".json")
    if _inside(os.path.realpath(base), root) or _inside(os.path.realpath(path), root):
        return None, "the accepted list's location is inside the repository, where a pulled change could write it"
    return path, None


def _load(path):
    text, reason = _read(path, limit=MAX_LIST_BYTES)
    if text is None:
        return None, reason
    try:
        data = json.loads(text)
        for it in data["items"]:
            if not all(isinstance(it[k], str) for k in ("kind", "file", "key", "detail")):
                raise TypeError
        return data, None
    except (ValueError, KeyError, TypeError, RecursionError):
        return None, "does not parse"


def _accept(root, items, path):
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    if _inside(os.path.realpath(directory), root):
        raise OSError("the accepted list's directory resolves inside the repository")
    payload = {"format": 1, "repository": root, "accepted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "items": [{k: it[k] for k in ("kind", "file", "line", "key", "detail")} for it in items]}
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _diff(old, new):
    def ident(it):
        return it["kind"], it["file"], it["key"]
    before, after = {ident(i): i for i in old}, {ident(i): i for i in new}
    return ([after[k] for k in after if k not in before],
            [before[k] for k in before if k not in after],
            [{"before": before[k], "after": after[k]} for k in after
             if k in before and before[k]["detail"] != after[k]["detail"]])


# --- output ------------------------------------------------------------------

def _safe(text):
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in str(text))


def _fmt(sign, it, was=None):
    where = f"{it['file']}:{it.get('line') or '?'}"
    detail = "" if it["detail"] in it["key"] else f": {it['detail']}"
    if was is not None:
        detail = f": {was['detail']} -> {it['detail']}"
    marks = "".join(f"  [{m}]" for m in it.get("marks", []))
    return _safe(f"  {sign} {it['kind']:<10} {where}  {it['key']}{detail}") + marks


def main(argv):
    # A Windows console can't encode every character a repository may hold: show those escaped, don't crash.
    # Windows' own handler is surrogateescape, which raises too; elsewhere that one is left, as it prints a path's raw bytes.
    if (os.name == "nt" or getattr(sys.stdout, "errors", None) == "strict") and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    if not args or args[0] not in ("scan", "accept") or len(args) > 2:
        sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
        return 3
    root = os.path.realpath(args[1] if len(args) > 1 else ".")
    if not os.path.isdir(root):
        sys.stderr.write(f"Not a directory: {root}\n")
        return 3
    inv = inventory(root)
    items = inv["items"]
    store, refused = _store(root, {name for _, _, name in inv["notes"]})
    out = [f"Repository inventory: {root}",
           "Files: " + ", ".join(f"{rel} ({state})" for rel, state in inv["files"].items())]
    for rel, problems in inv["unreadable"].items():
        out.append(_safe(f"UNREADABLE {rel}: {'; '.join(problems)}. Not checked, so not clean."))
    for rel, line, name in inv["notes"]:
        why = ("this check ignores it when locating the accepted list" if name in LOCATION_VARS else
               "that can change what runs, or where the agent's requests go; run this check from your own terminal")
        out.append(_safe(f"NOTE {rel}:{line or '?'} sets {name} for the agent's commands; {why}."))

    if args[0] == "accept":
        if inv["unreadable"]:
            out += ["Not accepted: fix or remove the unreadable files first.", LIMITATION]
            print("\n".join(out))
            return 2
        if refused:
            out += [f"Not accepted: {refused}.", LIMITATION]
            print("\n".join(out))
            return 3
        try:
            _accept(root, items, store)
        except OSError as e:
            out += [f"Not accepted: {e}.", LIMITATION]
            print("\n".join(out))
            return 3
        out += [f"Accepted {len(items)} item(s). Saved outside the repository: {store}", LIMITATION]
        print("\n".join(out))
        return 0

    accepted, problem = (None, None) if refused else _load(store)
    added, removed, changed = _diff(accepted["items"], items) if accepted else (items, [], [])
    if refused:
        out.append(f"Cannot compare: {refused}. Showing everything:")
    elif problem:
        out.append(f"UNREADABLE accepted list {store}: {problem}. Showing everything:")
    elif accepted is None:
        out.append(f"No accepted list for this repository yet, so everything is new ({len(items)} item(s)).")
    elif not (added or removed or changed):
        out.append(f"No differences from the list accepted at {accepted.get('accepted_at', '?')} "
                   f"({len(items)} item(s)).")
    else:
        out.append(f"Compared with the list accepted at {accepted.get('accepted_at', '?')}: {len(added)} added, "
                   f"{len(removed)} removed, {len(changed)} changed.")
    out += [_fmt("+", it) for it in added] + [_fmt("-", it) for it in removed] + \
           [_fmt("~", c["after"], c["before"]) for c in changed]
    shown = {m for it in added + [c["after"] for c in changed] for m in it["marks"]}
    if shown:
        out.append("Marks: " + "; ".join(f"{m} = {MARKS[m]}" for m in MARKS if m in shown) + ".")
    if added or removed or changed:
        out.append("Review them; to accept the current list, run: repo_inventory.py accept "
                   + shlex.quote(root))
    out.append(LIMITATION)
    status = 2 if inv["unreadable"] or problem else 3 if refused else 1 if added or removed or changed else 0
    out.append("Result: " + ["OK", "DIFFERENCES", "UNREADABLE", "ERROR"][status] + f" (exit {status})")
    if as_json:
        print(json.dumps({"repository": root, "files": inv["files"], "unreadable": inv["unreadable"],
                          "notes": [{"file": r, "line": l, "name": n} for r, l, n in inv["notes"]],
                          "accepted": None if accepted is None else {"at": accepted.get("accepted_at"), "path": store},
                          "accepted_problem": refused or problem, "items": items, "added": added,
                          "removed": removed, "changed": changed, "limitation": LIMITATION,
                          "status": ["ok", "differences", "unreadable", "error"][status]}, indent=1))
    else:
        print("\n".join(out))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
