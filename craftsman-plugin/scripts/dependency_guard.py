#!/usr/bin/env python3
"""Dependency guard for the craftsman hooks (integration-first skill). Stdlib only.

    dependency_guard.py            hook JSON on stdin (PreToolUse: Bash, Edit, Write,
                                   MultiEdit); prints hook JSON on stdout, or nothing
    dependency_guard.py validate-l1|validate-report|validate-decision FILE|-
    dependency_guard.py preflight [DIR] [--base REF]

Two kinds of finding:

1. Notifications, judged by the policy mode. A package install, a dependency an
   edit adds to a manifest, a manifest written through Bash, or a remote script
   piped into a shell, when no approved decision covers it:

    off   nothing
    warn  a note in the context; the call runs (default)
    ask   Claude Code asks the user to confirm the call
    deny  the call is refused

   An approval counts only when the decision record approves the package on the
   base branch: the first of origin/HEAD, origin/main, origin/master that exists
   locally ($CRAFTSMAN_APPROVAL_REF overrides). That holds in every mode, so a
   record an agent writes or commits on its own branch never approves anything.
   A record with `versions:` covers only an install pinned to an exact version
   inside them; in ask/deny a record must also carry scope, versions,
   approved_by and approved_on. A mutable spec (@latest, a branch, a git ref that
   is not a full SHA) is never covered.

2. Mandatory boundaries, which apply whatever the mode (warn and off included)
   and can only make the answer stricter:
    deny  an implicit package runner (npx/bunx/dlx/uvx/pipx run/uv tool) of
          anything but a locally installed binary; an install that would run
          lifecycle/build scripts (no --ignore-scripts / --only-binary=:all: /
          --no-build) without the record's `lifecycle_scripts: approved`; a policy
          edit that lowers the mode or sets an unknown one; an unknown mode in any
          source; rewriting remote-tracking refs (update-ref, set-head, fetch into
          refs/remotes); unreadable hook input; a crash of this script
    ask   any other policy-file change; writing an approved state into a
          decision record (self-approval); changing origin's URL; a lookalike of a
          declared or approved package; a package matching the policy's
          private_packages without a named registry, or any non-default
          registry/index; adding or changing a package.json lifecycle script

The mode is the strictest one set by $CRAFTSMAN_DEPENDENCY_GUARD, the user file
~/.claude/craftsman-memory/integration-policy.yaml, the project file
<project>/.craftsman/integration-policy.yaml and that project file as it is on
the base branch (off < warn < ask < deny), or warn when none is set.

Limits (this is defense in depth, not a sandbox): it reads command text and
manifest contents. It looks inside `bash -c` and `eval` strings, but not inside
scripts, aliases, functions, variables expanded at run time, encoded payloads
other than a base64-to-shell pipe, `npm pkg set`, vendored copies, unrecognised
installers or hand-rolled subsystems. An agent that can push to the base branch
gets past the approval check; so does one that rewrites the local
remote-tracking refs through a route this does not recognise. Protect the base
branch and review docs/decisions/ changes.
"""

import datetime
import fnmatch
import glob
import json
import os
import re
import shlex
import subprocess
import sys

APPROVED_STATES = {"APPROVED_SPIKE", "APPROVED_IMPLEMENTATION", "APPROVED_ADOPTION"}
REVOKING_STATES = {"REJECTED", "EXPIRED", "DEFERRED"}  # drafts (AWAITING_…) revoke nothing
MODES = {"off", "warn", "ask", "deny"}
RANK = {"off": 0, "warn": 1, "ask": 2, "deny": 3}
BASE_REFS = ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master")

# Package runners: (prefix, ecosystem). The first positional token, or the value
# of --package/-p/--from, is the package.
RUNNERS = [
    (["npx"], "npm"), (["bunx"], "npm"), (["pnpx"], "npm"), (["pnpm", "dlx"], "npm"),
    (["yarn", "dlx"], "npm"), (["npm", "exec"], "npm"), (["uvx"], "pypi"), (["pipx", "run"], "pypi"),
    (["uv", "tool", "run"], "pypi"), (["uv", "tool", "install"], "pypi"),
]
RUNNER_PKG_FLAGS = {"-p", "--package", "--from", "--spec"}
RUNNER_VALUE_FLAGS = {"--python", "-c", "--call", "--with", "--index-url", "--registry", "--cache"}

# --------------------------------------------------------------------------
# Bash: package installs
# --------------------------------------------------------------------------

# (command prefix as tokens, ecosystem). Matched after leading env assignments,
# `sudo`, `env`, `command` and shell keywords; the remaining non-flag tokens
# are packages.
INSTALLERS = [
    (["npm", "install"], "npm"), (["npm", "i"], "npm"), (["npm", "add"], "npm"),
    (["pnpm", "add"], "npm"), (["pnpm", "install"], "npm"), (["pnpm", "i"], "npm"),
    (["yarn", "add"], "npm"), (["bun", "add"], "npm"), (["bun", "install"], "npm"),
    (["pip", "install"], "pypi"), (["pip3", "install"], "pypi"),
    (["python", "-m", "pip", "install"], "pypi"), (["python3", "-m", "pip", "install"], "pypi"),
    (["uv", "add"], "pypi"), (["uv", "pip", "install"], "pypi"), (["poetry", "add"], "pypi"),
    (["pipx", "install"], "pypi"),
    (["flutter", "pub", "add"], "pub"), (["dart", "pub", "add"], "pub"),
    (["cargo", "add"], "cargo"), (["cargo", "install"], "cargo"),
    (["go", "get"], "go"), (["go", "install"], "go"),
    (["gem", "install"], "gem"), (["bundle", "add"], "gem"),
    (["brew", "install"], "brew"),
    (["composer", "require"], "composer"),
    (["dotnet", "add", "package"], "nuget"),
    (["claude", "mcp", "add"], "mcp"),
]

# Flags whose next token is a value, not a package. Per ecosystem: `-s` is
# --silent for npm but --scope for `claude mcp add`.
VALUE_FLAGS_COMMON = {
    "--registry", "--prefix", "--target", "--version", "--scope", "--source", "--group",
    "--filter", "--features", "--git", "--path", "--branch", "--tag", "--rev",
    "--workspace", "--transport", "--env", "--header", "--index-url", "--extra-index-url",
    "--requirement", "--constraint", "--editable",
}
VALUE_FLAGS = {
    "npm": {"-w", "-C"},   # npm itself: -w <workspace>
    "npm-other": {"-F", "-C"},  # pnpm/yarn/bun: -w/-W means the workspace root, no value
    "pypi": {"-r", "-c", "-e", "-i", "-t", "-G"},
    "cargo": {"-F"},
    "mcp": {"-s", "-e", "-H", "-t"},
    "gem": {"-v"},
}
PREFIX_WORDS = {"sudo", "env", "command", "then", "do", "else", "elif", "!", "{", "(", "time", "exec"}


def split_segments(cmd):
    """Split a shell command into simple commands on ; && || | & and newlines."""
    cmd = re.sub(r"\\\r?\n", " ", cmd)  # line continuations
    return [s for s in re.split(r"&&|\|\||[;|\n]|(?<![<>0-9])&(?![>&])", cmd) if s.strip()]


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


SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# Installers whose named packages can run install-time code, and the flags that
# turn that off. bun runs no dependency lifecycle scripts unless trusted, so it
# is not listed.
SCRIPT_OFF = {
    "npm": ("--ignore-scripts",),
    "pypi": ("--only-binary=:all:", "--only-binary :all:", "--no-build"),
}
SCRIPTED_PREFIXES = {
    ("npm", "install"), ("npm", "i"), ("npm", "add"), ("pnpm", "add"), ("pnpm", "install"),
    ("pnpm", "i"), ("yarn", "add"), ("pip", "install"), ("pip3", "install"),
    ("python", "-m", "pip", "install"), ("python3", "-m", "pip", "install"), ("uv", "add"),
    ("uv", "pip", "install"), ("poetry", "add"), ("pipx", "install"),
}
REGISTRY_FLAGS = {"--registry", "--index-url", "--extra-index-url", "-i", "--index", "--default-index",
                  "--find-links", "-f", "--trusted-host"}
MUTABLE_TAGS = {"latest", "next", "canary", "beta", "alpha", "nightly", "dev", "*", "x", ""}
HEX40 = re.compile(r"^[0-9a-f]{40}$")


class Scan:
    """What a tool call would do. `pkgs` are judged by the policy mode;
    `floors` are mandatory boundaries that apply whatever the mode."""

    def __init__(self):
        self.pkgs = []     # (eco, name, spec, flags)
        self.floors = []   # (decision "ask"|"deny", message)
        self.runners = []  # (eco, name, spec)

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
    if eco == "npm":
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
        if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        return t, toks[i + 1:]
    return "", []


def check_git(toks, scan):
    """Rewriting the refs or the remote that approvals are read from."""
    sub, args = git_subcommand(toks)
    if sub in ("update-ref", "symbolic-ref") and any("refs/remotes/" in a for a in args):
        scan.floor("deny", "approval-ref tampering: `git %s` rewrites a remote-tracking ref, which is "
                           "where owner approvals are read from" % sub)
    elif sub == "fetch" and any(re.search(r":\+?refs/remotes/", a) or a.startswith("+refs/remotes/") or ":refs/remotes/" in a for a in args):
        scan.floor("deny", "approval-ref tampering: `git fetch` with a refspec that writes refs/remotes/")
    elif sub == "remote" and args[:1] == ["set-head"]:
        scan.floor("deny", "approval-ref tampering: `git remote set-head` moves origin/HEAD, the base "
                           "branch approvals are read from")
    elif sub == "remote" and args[:1] and args[0] in ("set-url", "add", "remove", "rm", "rename") and "origin" in args:
        scan.floor("ask", "approval-source change: `git remote %s origin` changes where the base branch "
                          "(and so every owner approval) comes from" % args[0])
    elif sub == "config" and any(a.lower().startswith("remote.origin.") for a in args):
        scan.floor("ask", "approval-source change: `git config remote.origin.*` changes where the base "
                          "branch (and so every owner approval) comes from")


def packages_from_bash(cmd, scan=None, depth=0):
    scan = scan if scan is not None else Scan()
    # A remote script piped into an interpreter is an install script by another name.
    if re.search(r"\b(curl|wget|fetch)\b[^|;&]*\|\s*(sudo\s+)?(env\s+\S+\s+)?(ba|z|da|k)?sh\b", cmd) or \
       re.search(r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(python3?|node|perl|ruby)\b", cmd):
        scan.pkgs.append(("exec", "remote script piped into a shell", "", {"script"}))
    if re.search(r"\bbase64\s+(-d|--decode|-D)\b[^;&]*\|\s*(ba|z|da)?sh\b", cmd):
        scan.pkgs.append(("exec", "decoded (base64) script piped into a shell", "", {"script"}))
    # Sending local data out: a file or stdin as a request body or upload.
    if re.search(r"\b(curl|wget)\b[^|;&]*(\s-d\s*@|\s--data(-binary|-raw|-urlencode|-ascii)?[ =]@"
                 r"|\s-T\s|\s--upload-file\b|\s-F\s*['\"]?[^\s=]+=@|\s--form\s*['\"]?[^\s=]+=@|\s--post-file[ =])", cmd) or \
       re.search(r"\|\s*(curl|wget|nc|ncat|socat)\b", cmd) or re.search(r"\b(nc|ncat)\b[^|;&]*<\s*\S", cmd):
        scan.floor("ask", "outbound transfer: this command sends local data (a file or piped output) to a "
                          "network endpoint")
    for seg in split_segments(cmd):
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        while toks and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]) or toks[0] in PREFIX_WORDS):
            word = toks.pop(0)
            if word in ("sudo", "env"):  # their own short flags: sudo -E, env -i
                while toks and re.match(r"^-[A-Za-z]{1,2}$", toks[0]):
                    toks.pop(0)
        if not toks:
            continue
        toks[0] = os.path.basename(toks[0])
        # Nested shells: look inside `bash -c "..."` and `eval "..."`.
        if depth < 3 and toks[0] in SHELLS and "-c" in toks[1:]:
            i = toks.index("-c")
            if i + 1 < len(toks):
                packages_from_bash(toks[i + 1], scan, depth + 1)
            continue
        if depth < 3 and toks[0] == "eval":
            packages_from_bash(" ".join(toks[1:]), scan, depth + 1)
            continue
        if toks[0] == "git":
            check_git(toks, scan)
        runner = next(((p, e) for p, e in RUNNERS if toks[: len(p)] == p), None)
        if runner:
            name, skip, rest = None, False, toks[len(runner[0]):]
            for i, t in enumerate(rest):
                if skip:
                    skip = False
                    continue
                if t in RUNNER_PKG_FLAGS and i + 1 < len(rest):
                    name = rest[i + 1]
                    break
                if t.startswith("-"):
                    skip = t in RUNNER_VALUE_FLAGS
                    continue
                name = t
                break
            if name and not name.startswith((".", "/", "~")):
                scan.runners.append((runner[1], strip_version(runner[1], name), name))
            continue
        for target in bash_write_targets(toks):
            if is_policy_file(target):
                scan.floor("ask", "policy change: %s written through Bash (only the owner changes the "
                                  "integration policy)" % os.path.basename(target))
            elif is_decision_record(target):
                scan.floor("ask", "decision record %s written through Bash (only the owner approves; "
                                  "an agent may draft AWAITING_OWNER_DECISION)" % os.path.basename(target))
            elif manifest_kind(target):
                scan.pkgs.append(("bash-write", "%s (written through Bash)" % os.path.basename(target), "", set()))
        for prefix, eco in INSTALLERS:
            if toks[: len(prefix)] != prefix:
                continue
            flag_key = "npm-other" if eco == "npm" and toks[0] != "npm" else eco
            value_flags = VALUE_FLAGS_COMMON | VALUE_FLAGS.get(flag_key, set())
            names, skip, registry = [], False, []
            rest = toks[len(prefix):]
            for i, t in enumerate(rest):
                if skip:
                    skip = False
                    continue
                if re.match(r"^(\d*(>>?|<)|&>)$", t):  # bare redirect: the next token is its target
                    skip = True
                    continue
                if re.match(r"^\d*[<>]|^&", t):  # redirect with its target attached: 2>&1, >log
                    continue
                if t.startswith("-"):
                    base = t.split("=", 1)[0]
                    if base in REGISTRY_FLAGS and eco in ("npm", "pypi"):
                        registry.append(t if "=" in t else "%s %s" % (t, rest[i + 1] if i + 1 < len(rest) else ""))
                    if t in value_flags or (base in REGISTRY_FLAGS and "=" not in t and eco in ("npm", "pypi")):
                        skip = True
                    continue
                if re.match(r"^((https?|git\+\w+|git|ftp)://|(github|gitlab|bitbucket|git\+\w+):)", t) or re.search(r"\.(tgz|tar\.gz|zip)$", t) and "://" in t:
                    scan.floor("ask", "direct URL install (%s) bypasses the registry and its integrity "
                                      "metadata" % t[:100])
                    names.append((t, t))
                    continue
                if t.startswith((".", "/", "~")) or (eco == "pypi" and t.endswith((".txt", ".whl"))):
                    continue  # a local path or file, not a new package
                if eco == "mcp":
                    names.append((t, t))  # `claude mcp add <name> ...`: only the server name
                    break
                names.append((strip_version(eco, t), t))
            flags = set()
            if registry:
                flags.add("registry")
                scan.floor("ask", "untrusted registry or index (%s): a package from a non-default source "
                                  "is the dependency-confusion path" % ", ".join(registry)[:120])
            joined = " ".join(rest)
            if names and tuple(prefix) in SCRIPTED_PREFIXES:
                off = SCRIPT_OFF.get(eco, ())
                if not any(o in joined for o in off):
                    flags.add("scripts")
            for n, spec in names:
                if n:
                    scan.pkgs.append((eco, n, spec, set(flags)))
            break
    return scan


def bash_write_targets(toks):
    """Files a simple command writes: redirect targets, tee arguments, the file
    operands of sed -i / perl -i, and the last operand of cp / mv."""
    out = []
    for i, t in enumerate(toks):
        m = re.match(r"^\d*(>>?|>\|)(.*)$", t)
        if m:
            if m.group(2) and not m.group(2).startswith("&"):
                out.append(m.group(2))
            elif not m.group(2) and i + 1 < len(toks):
                out.append(toks[i + 1])
    cmd, args = toks[0], [a for a in toks[1:] if not re.match(r"^\d*[<>]", a)]
    plain = [a for a in args if not a.startswith("-")]
    if cmd == "tee":
        out += plain
    elif cmd in ("sed", "gsed", "perl") and any(a.startswith("-i") or a == "--in-place" or re.match(r"^-\w*i", a) for a in args):
        out += plain[1:]  # the first operand is the script
    elif cmd in ("cp", "mv", "install", "ln") and len(plain) >= 2:
        out.append(plain[-1])
    return out


def is_policy_file(path):
    return os.path.basename(path) == "integration-policy.yaml"


def is_decision_record(path):
    p = path.replace("\\", "/")
    return p.endswith(".md") and ("/docs/decisions/" in p or p.startswith("docs/decisions/"))


# --------------------------------------------------------------------------
# Manifests: the dependencies a file declares
# --------------------------------------------------------------------------

def manifest_kind(path):
    base = os.path.basename(path).lower()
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


def _json_deps(text):
    try:
        d = json.loads(text)
    except Exception:
        d = None
    if isinstance(d, dict):
        out = set()
        for k in JSON_DEP_KEYS:
            if isinstance(d.get(k), dict):
                out |= {("npm", n) for n in d[k] if n != "php" and not n.startswith("ext-")}
        return out
    # A fragment (an Edit's new_string with no file to apply it to): only lines
    # inside a dependency block the fragment itself opens.
    out, inside = set(), False
    for line in text.splitlines():
        s = line.strip()
        if re.match(r'^"(%s)"\s*:\s*\{' % "|".join(JSON_DEP_KEYS), s):
            inside = True
            continue
        if inside and s.startswith("}"):
            inside = False
            continue
        m = re.match(r'^"([^"]+)"\s*:\s*"', s)
        if inside and m:
            out.add(("npm", m.group(1)))
    return out


def _mcp_servers(text):
    try:
        d = json.loads(text)
        return {("mcp", n) for n in (d.get("mcpServers") or {})}
    except Exception:
        return set()


PUB_SECTIONS = {"dependencies", "dev_dependencies", "dependency_overrides"}
PUB_SDK = {"flutter", "flutter_test", "flutter_localizations", "flutter_driver", "flutter_web_plugins"}


def _pubspec_deps(text):
    out, section, child_indent, last = set(), None, None, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*:", line)
        if indent == 0:
            section = m.group(1) if m else None
            child_indent = None
            continue
        if section not in PUB_SECTIONS or not m:
            continue
        if child_indent is None:
            child_indent = indent
        if indent == child_indent:
            last = m.group(1) if m.group(1) not in PUB_SDK else None
            if last:
                out.add(("pub", last))
        elif indent > child_indent and m.group(1) == "sdk" and last:
            out.discard(("pub", last))  # integration_test: sdk: flutter ships with the SDK
            last = None
    return out


_TOML_DEP = (r"(?:(?:target\..+\.)?(?:dev-|build-)?dependencies"
             r"|workspace\.(?:dev-)?dependencies"
             r"|tool\.poetry\.(?:dev-)?dependencies"
             r"|tool\.poetry\.group\.[^.]+\.dependencies)")
TOML_DEP_TABLE = re.compile("^" + _TOML_DEP + "$")
TOML_DEP_SUBTABLE = re.compile("^" + _TOML_DEP + r"\.([^.]+)$")  # [dependencies.serde]
PEP508 = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.-]*)\s*(?:\[[^\]]*\])?\s*(?:[<>=!~;@(].*)?$")


def _reqs(fragment):
    out = set()
    for q in re.findall(r'"([^"]+)"|\'([^\']+)\'', fragment):
        m = PEP508.match(q[0] or q[1])
        if m:
            out.add(("pypi", m.group(1)))
    return out


def _toml_deps(text):
    out, table, in_array = set(), "", False
    for line in text.splitlines():
        s = line.split(" #", 1)[0].strip()
        if not s or s.startswith("#"):
            continue
        if in_array:
            out |= _reqs(s)
            if "]" in s:
                in_array = False
            continue
        h = re.match(r"^\[\[?\s*([^\]]+?)\s*\]\]?$", s)
        if h:
            table = h.group(1).replace('"', "")
            sub = TOML_DEP_SUBTABLE.match(table)
            if sub and not TOML_DEP_TABLE.match(table):
                out.add(("toml", sub.group(1)))
            continue
        kv = re.match(r'^"?([A-Za-z0-9_.-]+)"?\s*=\s*(.*)$', s)
        if not kv:
            continue
        key, val = kv.group(1), kv.group(2)
        array_of_reqs = ((table == "project" and key == "dependencies")
                         or table in ("project.optional-dependencies", "dependency-groups")
                         or (table == "tool.uv" and key == "dev-dependencies"))
        if array_of_reqs and val.startswith("["):
            out |= _reqs(val)
            in_array = "]" not in val
        elif TOML_DEP_TABLE.match(table) and key.split(".", 1)[0] != "python":
            out.add(("toml", key.split(".", 1)[0]))  # serde.workspace = true -> serde
    return out


GRADLE_CONF = (r"(?:implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly"
               r"|androidTestImplementation|debugImplementation|releaseImplementation|kapt|ksp"
               r"|annotationProcessor|classpath|coreLibraryDesugaring|platform)")


def _gradle_deps(text):
    out = set()
    for g in re.findall(GRADLE_CONF + r"""\s*\(?\s*["']([\w.-]+:[\w.-]+)(?::[^"']*)?["']""", text):
        out.add(("maven", g))
    for g in re.findall(r"""(?m)^\s*[\w.-]+\s*=\s*\{[^}]*\bmodule\s*=\s*["']([\w.-]+:[\w.-]+)["']""", text):
        out.add(("maven", g))
    for grp, art in re.findall(r"""(?m)^\s*[\w.-]+\s*=\s*\{[^}]*\bgroup\s*=\s*["']([\w.-]+)["'][^}]*\bname\s*=\s*["']([\w.-]+)["']""", text):
        out.add(("maven", grp + ":" + art))
    for g in re.findall(r"""(?m)^\s*[\w.-]+\s*=\s*["']([\w.-]+:[\w.-]+):[^"']+["']\s*$""", text):
        out.add(("maven", g))
    return out


def deps_in(kind, text):
    """Every dependency the manifest text declares, as a set of (ecosystem, name)."""
    if kind == "json":
        return _json_deps(text)
    if kind == "mcp":
        return _mcp_servers(text)
    if kind == "pubspec":
        return _pubspec_deps(text)
    if kind == "toml":
        return _toml_deps(text)
    if kind == "gradle":
        return _gradle_deps(text)
    out = set()
    if kind == "pom":
        for block in re.findall(r"<dependency>(.*?)</dependency>", text, re.S):
            g = re.search(r"<groupId>\s*([^<]+?)\s*</groupId>", block)
            a = re.search(r"<artifactId>\s*([^<]+?)\s*</artifactId>", block)
            if a:
                out.add(("maven", (g.group(1) + ":" if g else "") + a.group(1)))
        return out
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "//")):
            continue
        if kind == "requirements":
            if not s.startswith("-") and not re.match(r"^(\.|/|https?:|git\+)", s):
                out.add(("pypi", strip_version("pypi", s)))
        elif kind == "gomod":
            m = re.match(r"^(?:require\s+)?([\w.-]+\.[\w.-]+/\S+)\s+v\d", s)
            if m:
                out.add(("go", m.group(1)))
        elif kind == "csproj":
            m = re.search(r'<PackageReference\s+Include="([^"]+)"', s)
            if m:
                out.add(("nuget", m.group(1)))
        elif kind == "gemfile":
            m = re.match(r"""^gem\s+["']([^"']+)["']""", s)
            if m:
                out.add(("gem", m.group(1)))
        elif kind == "compose":
            m = re.match(r"""^image\s*:\s*["']?([^"'\s]+)""", s)
            if m:
                image = m.group(1).split("@", 1)[0]
                head, _, last = image.rpartition("/")
                out.add(("image", (head + "/" if head else "") + last.split(":", 1)[0]))
    return out


def before_and_after(tool, ti, path):
    """The manifest text before and after the call. Falls back to the edit's own
    old/new strings when the file can't be read or the edit doesn't apply."""
    try:
        with open(path, encoding="utf-8") as f:
            old = f.read()
    except OSError:
        old = None
    if tool == "Write":
        return old or "", ti.get("content") or ""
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
            return old, new
    return ("\n".join(e.get("old_string") or "" for e in edits),
            "\n".join(e.get("new_string") or "" for e in edits))


# --------------------------------------------------------------------------
# Approvals and policy
# --------------------------------------------------------------------------

def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def norm(name):
    return re.sub(r"[-_.]+", "-", str(name).strip().strip("'\"").lower())


def find_root(start):
    """git toplevel of the nearest existing directory, else the nearest ancestor
    holding .craftsman/ or docs/decisions/, else that directory."""
    d = os.path.abspath(start)
    while not os.path.isdir(d) and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    try:
        out = subprocess.run(["git", "-C", d, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=3)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    p = d
    while True:
        if os.path.isdir(os.path.join(p, ".craftsman")) or os.path.isdir(os.path.join(p, "docs", "decisions")):
            return p
        if os.path.dirname(p) == p:
            return d
        p = os.path.dirname(p)


def front_matter(path):
    return front_matter_text(_read(path))


def front_matter_text(text):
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


def git(root, *args):
    return subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True, timeout=3)


def base_ref(root):
    """The ref approvals must exist on, or None. No network: local refs only."""
    env = os.environ.get("CRAFTSMAN_APPROVAL_REF", "").strip()
    for ref in ([env] if env else []) + list(BASE_REFS):
        try:
            if git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}").returncode == 0:
                return ref
        except Exception:
            return None
    return None


def show_at(root, ref, rel):
    try:
        out = git(root, "show", "%s:%s" % (ref, rel))
        return out.stdout if out.returncode == 0 else ""
    except Exception:
        return ""


def not_expired(value, today):
    if value in (None, "", []):
        return True
    try:
        return datetime.date.fromisoformat(str(value)) >= today
    except ValueError:
        return False  # an unreadable date fails closed


def records_at(root, ref):
    """[(path, front matter)] for docs/decisions/*.md as they are on `ref`, in file-name order."""
    try:
        names = git(root, "ls-tree", "--name-only", ref, "docs/decisions/").stdout.split()
    except Exception:
        return []
    return [(os.path.normpath(os.path.join(root, rel)), front_matter_text(show_at(root, ref, rel)))
            for rel in sorted(n for n in names if n.endswith(".md"))]


def records_local(root):
    return [(os.path.normpath(p), front_matter(p))
            for p in sorted(glob.glob(os.path.join(root, "docs", "decisions", "*.md")))]


def approvals_from(records, today):
    """name -> front matter of the latest record that approves it. A later
    REJECTED, EXPIRED or DEFERRED record, or an expired approval, revokes;
    a draft (AWAITING_…) changes nothing."""
    approved = {}
    for path, fm in records:
        pkgs = fm.get("packages") or []
        if isinstance(pkgs, str):
            pkgs = [pkgs]
        state = str(fm.get("state", "")).upper()
        ok = state in APPROVED_STATES and not_expired(fm.get("expires"), today)
        for p in pkgs:
            if ok:
                approved[norm(p)] = dict(fm, _path=path, _state=state)
            elif state in REVOKING_STATES or state in APPROVED_STATES:
                approved.pop(norm(p), None)
    return approved


def revoked_locally(records, today):
    """Names a local (working-tree) record rejects, defers or expires: tightening
    is always allowed, so it wins over the base branch."""
    out = set()
    for _, fm in records:
        state = str(fm.get("state", "")).upper()
        pkgs = fm.get("packages") or []
        if isinstance(pkgs, str):
            pkgs = [pkgs]
        if state in REVOKING_STATES or (state in APPROVED_STATES and not not_expired(fm.get("expires"), today)):
            out |= {norm(p) for p in pkgs}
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


def policy_mode(root, ref=None):
    """(mode, error, texts). The strictest mode any source sets — the env var, the
    user file, the project file in the working tree and the project file on the
    base branch — so neither a project file nor a working-tree edit can relax it;
    warn when none is set. An unknown value is an error and the mode is deny."""
    sources, texts = [], []
    env = os.environ.get("CRAFTSMAN_DEPENDENCY_GUARD", "").strip().lower()
    if env:
        sources.append(("CRAFTSMAN_DEPENDENCY_GUARD", env))
    rel = os.path.join(".craftsman", "integration-policy.yaml")
    candidates = [(u, _read(u)) for u in user_policy_paths()] + [(os.path.join(root, rel), _read(os.path.join(root, rel)))]
    if ref:
        candidates.append(("%s:%s" % (ref, rel), show_at(root, ref, ".craftsman/integration-policy.yaml")))
    for src, text in candidates:
        if not text:
            continue
        texts.append(text)
        m = mode_in(text)
        if m is not None:
            sources.append((src, m))
    bad = [(src, v) for src, v in sources if v not in MODES]
    if bad:
        return "deny", "unknown dependency-guard mode %r in %s (expected off, warn, ask or deny)" % (bad[0][1], bad[0][0]), texts
    if not sources:
        return "warn", None, texts
    return max((v for _, v in sources), key=RANK.get), None, texts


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
    """Problems with an L1 reuse-check block ([] when fine)."""
    errs = []
    m = re.search(r"REUSE CHECK L1 (\d{4}-\d{2}-\d{2})", text)
    if not m:
        return ["no 'REUSE CHECK L1 <YYYY-MM-DD>' header"]
    body = text[m.end():]
    fields = {}
    for line in body.splitlines():
        k = re.match(r"^\s*([A-Za-z /]+?)\s*:\s*(.*)$", line)
        if k and k.group(1) in L1_FIELDS and k.group(1) not in fields:
            fields[k.group(1)] = k.group(2).strip()
    for f in L1_FIELDS:
        if not fields.get(f):
            errs.append("missing %s" % f)
    intro = fields.get("Introduces", "")
    vals = dict(re.findall(r"([a-z-]+)=([yn])\b", intro))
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


def validate_report(text):
    """Problems with an L2 report ([] when fine)."""
    errs = []
    for i, s in enumerate(REPORT_SECTIONS, 1):
        if not re.search(r"^##\s*%d\.\s*%s" % (i, re.escape(s)), text, re.M | re.I):
            errs.append("missing section %d. %s" % (i, s))
    if not re.search(r"^STATE:\s*(AWAITING_OWNER_DECISION|BLOCKED)\s*$", text, re.M):
        errs.append("no 'STATE: AWAITING_OWNER_DECISION' (or BLOCKED) line")
    urls = re.findall(r"https?://\S+", text)
    dated = re.findall(r"https?://\S+[^\n]*?\b\d{4}-\d{2}-\d{2}\b", text)
    offline = re.search(r"\b(BLOCKED|unverified|unknown|offline)\b", text, re.I)
    if not urls and not offline:
        errs.append("no external source and no BLOCKED/unverified marker")
    if urls and not dated:
        errs.append("external sources carry no access date")
    if urls and not re.search(r"\b(VERIFIED|VENDOR-CLAIM|ASSUMED)\b", text):
        errs.append("facts are not tagged VERIFIED / VENDOR-CLAIM / ASSUMED")
    if re.search(r"^STATE:\s*APPROVED", text, re.M):
        errs.append("a report never approves itself")
    return errs


# --------------------------------------------------------------------------
# Pre-execution supply-chain check (CLI: preflight)
# --------------------------------------------------------------------------

def _lock_packages(text):
    try:
        d = json.loads(text) if text else {}
    except Exception:
        return None
    pk = d.get("packages")
    if isinstance(pk, dict):
        return {k: v for k, v in pk.items() if k and isinstance(v, dict)}
    return {}


def preflight(root, ref=None):
    """Findings for an approved install, before running it: new transitive
    packages, install scripts, non-registry or unpinned sources, missing
    integrity, mutable refs and approval mismatches. Read-only, no network."""
    ref = ref or base_ref(root)
    findings = []
    today = datetime.date.today()
    approved = approvals_from(records_at(root, ref), today) if ref else {}
    lock = os.path.join(root, "package-lock.json")
    if os.path.exists(lock):
        new = _lock_packages(_read(lock))
        old = _lock_packages(show_at(root, ref, "package-lock.json")) if ref else {}
        if new is None:
            findings.append(("deny", "package-lock.json does not parse"))
            new = {}
        old = old or {}
        for path, meta in sorted(new.items()):
            name = path.split("node_modules/")[-1]
            res = str(meta.get("resolved", ""))
            if path not in old:
                findings.append(("review", "new package %s@%s (%s)" % (name, meta.get("version", "?"),
                                 "direct" if path.count("node_modules/") == 1 else "transitive")))
            elif old[path].get("version") != meta.get("version"):
                findings.append(("review", "version change %s %s -> %s" % (name, old[path].get("version"), meta.get("version"))))
            if meta.get("hasInstallScript"):
                findings.append(("deny", "%s has an install script (lifecycle scripts must stay off unless approved)" % name))
            if res and not res.startswith("https://registry.npmjs.org/"):
                findings.append(("deny", "%s resolves outside the default registry: %s" % (name, res[:100])))
            if res and not meta.get("integrity") and not meta.get("link"):
                findings.append(("deny", "%s has no integrity hash" % name))
            fm = approved.get(norm(name))
            if fm and fm.get("integrity") and meta.get("integrity") and fm["integrity"] != meta["integrity"]:
                findings.append(("deny", "%s integrity differs from the approved digest" % name))
            if fm and fm.get("versions") and satisfies(str(meta.get("version", "")), str(fm["versions"])) is not True:
                findings.append(("deny", "%s@%s is outside the approved versions %s" % (name, meta.get("version"), fm["versions"])))
    pj = os.path.join(root, "package.json")
    if os.path.exists(pj):
        try:
            d = json.loads(_read(pj))
        except Exception:
            d = {}
        for k in JSON_DEP_KEYS:
            for n, v in (d.get(k) or {}).items() if isinstance(d.get(k), dict) else []:
                if is_mutable_spec("npm", "%s@%s" % (n, v)) or str(v).strip() in ("*", "latest", ""):
                    findings.append(("deny", "package.json %s: mutable ref %r" % (n, v)))
        for s in ("preinstall", "install", "postinstall", "prepare", "prepack"):
            if s in (d.get("scripts") or {}):
                findings.append(("review", "package.json runs a %s script: %s" % (s, str(d["scripts"][s])[:80])))
    for req in glob.glob(os.path.join(root, "requirements*.txt")):
        for line in _read(req).splitlines():
            s = line.split("#", 1)[0].strip()
            if not s or s.startswith("-"):
                continue
            if "==" not in s and not s.startswith(("git+", "http")):
                findings.append(("deny", "%s: %s is not pinned" % (os.path.basename(req), s)))
            elif s.startswith(("git+", "http")) and not HEX40.search(s.rsplit("@", 1)[-1]):
                findings.append(("deny", "%s: %s is a mutable ref" % (os.path.basename(req), s)))
    for comp in glob.glob(os.path.join(root, "*compose*.y*ml")):
        for line in _read(comp).splitlines():
            m = re.match(r"""^\s*image\s*:\s*["']?([^"'\s]+)""", line)
            if m and "@sha256:" not in m.group(1):
                findings.append(("deny", "%s: image %s is not pinned to a digest" % (os.path.basename(comp), m.group(1))))
    if not ref:
        findings.append(("deny", "no base branch to compare against or to read approvals from"))
    return findings


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------

LIFECYCLE_SCRIPTS = ("preinstall", "install", "postinstall", "prepare", "prepublish", "prepack", "postpack")


def lookalike(a, b):
    """True when two different names are one edit (or one transposition) apart."""
    if a == b or min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) != len(b) and min(len(a), len(b)) < 6:
        return False  # short names grow suffixes legitimately (http / httpx)
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


def declared(root):
    names = set()
    for f, kind in (("package.json", "json"), ("pyproject.toml", "toml"), ("pubspec.yaml", "pubspec"),
                    ("Cargo.toml", "toml"), ("go.mod", "gomod")):
        names |= {norm(n) for _, n in deps_in(kind, _read(os.path.join(root, f)))}
    for req in glob.glob(os.path.join(root, "requirements*.txt")):
        names |= {norm(n) for _, n in deps_in("requirements", _read(req))}
    return names


def scan_edit(tool, ti, path, scan, mode_now):
    """Fill `scan` for an Edit/Write/MultiEdit. Returns False when the file is
    none of ours (not a manifest, policy file or decision record)."""
    if is_policy_file(path):
        old, new = before_and_after(tool, ti, path)
        new_mode = mode_in(new)
        if new_mode is not None and (new_mode not in MODES or RANK[new_mode] < RANK.get(mode_now, 1)):
            scan.floor("deny", "policy downgrade: this edit sets mode %r, below the effective mode %r" % (new_mode, mode_now))
        else:
            scan.floor("ask", "policy change: %s (only the owner changes the integration policy)" % os.path.basename(path))
        return True
    if is_decision_record(path):
        old, new = before_and_after(tool, ti, path)
        ofm, nfm = front_matter_text(old), front_matter_text(new)
        if str(nfm.get("state", "")).upper() in APPROVED_STATES and ofm != nfm:
            scan.floor("ask", "self-approval: this edit writes an approved state (%s) into %s. Only the owner "
                              "approves; draft it as AWAITING_OWNER_DECISION" % (nfm.get("state"), os.path.basename(path)))
        return True
    kind = manifest_kind(path)
    if not kind:
        return False
    old, new = before_and_after(tool, ti, path)
    old_names = {norm(n) for _, n in deps_in(kind, old)}
    for e, n in sorted(deps_in(kind, new)):
        if norm(n) not in old_names:
            spec, flags = "", set()
            if kind == "json":
                try:
                    d = json.loads(new)
                    v = next((d[k][n] for k in JSON_DEP_KEYS if isinstance(d.get(k), dict) and n in d[k]), "")
                    spec = "%s@%s" % (n, v)
                    if str(v).strip() in ("*", "latest", "") or is_mutable_spec("npm", spec):
                        flags.add("mutable")
                except Exception:
                    pass
            if kind == "compose":
                m = re.search(r"image\s*:\s*[\"']?(\S*%s\S*)" % re.escape(n.split("/")[-1]), new)
                if m and "@sha256:" not in m.group(1):
                    flags.add("mutable")
            scan.pkgs.append((e, n, spec, flags))
    if kind == "json":
        try:
            os_, ns_ = (json.loads(old).get("scripts") or {}) if old.strip().startswith("{") else {}, json.loads(new).get("scripts") or {}
        except Exception:
            os_, ns_ = {}, {}
        changed = [s for s in LIFECYCLE_SCRIPTS if s in ns_ and ns_.get(s) != os_.get(s)]
        if changed:
            scan.floor("ask", "lifecycle script: this edit adds or changes %s in package.json, which runs on "
                              "install; it needs the owner's approval" % ", ".join(changed))
    return True


def judge(scan, root, mode, ref, today, policy_texts):
    """(uncovered, covered) package labels; adds floors for lookalikes,
    private-package confusion and unapproved lifecycle scripts."""
    on_base = approvals_from(records_at(root, ref), today) if ref else {}
    revoked = revoked_locally(records_local(root), today)
    strict = mode in ("ask", "deny")
    known = declared(root) | set(on_base)
    private = [p for t in policy_texts for p in policy_list(t, "private_packages")]
    uncovered, covered, seen = [], [], set()
    for eco, name, spec, flags in scan.pkgs:
        key = norm(name)
        if (key, eco) in seen:
            continue
        seen.add((key, eco))
        if eco in ("exec", "bash-write"):
            uncovered.append(name)
            continue
        twin = next((k for k in sorted(known) if lookalike(key, k)), None)
        if twin:
            scan.floor("ask", "lookalike package: %s is one edit away from %s (possible typosquat)" % (name, twin))
        if any(fnmatch.fnmatch(name.lower(), p.lower()) for p in private) and "registry" not in flags:
            scan.floor("ask", "dependency confusion: %s matches private_packages but no private registry is named" % name)
        fm = on_base.get(key) if key not in revoked else None
        if "scripts" in flags and not (fm and str(fm.get("lifecycle_scripts", "")).lower() in ("approved", "allow", "allowed", "true")):
            scan.floor("deny", "lifecycle scripts: installing %s would run install-time scripts; add --ignore-scripts "
                               "(npm/pnpm/yarn) or --only-binary=:all: / --no-build (pip/uv), or get the owner's "
                               "explicit lifecycle_scripts approval" % name)
        if not fm:
            why = " (revoked by a local record)" if key in revoked else ""
            uncovered.append(name + why)
            continue
        problems = validate_decision({k: v for k, v in fm.items() if not k.startswith("_")}, strict=strict)
        label = "%s (%s)" % (fm.get("id") or os.path.basename(fm["_path"]), fm["_state"])
        if problems:
            uncovered.append("%s (record %s: %s)" % (name, label, "; ".join(problems)))
            continue
        if "mutable" in flags or (spec and is_mutable_spec(eco, spec)):
            uncovered.append("%s (mutable ref %r; approvals bind to a pinned version)" % (name, spec))
            continue
        if fm.get("versions"):
            v = exact_version(eco, spec) if spec else None
            if v is None and spec and spec_version(eco, spec).strip() == str(fm["versions"]).strip():
                v = "same-constraint"
            if v is None:
                uncovered.append("%s (record %s approves versions %s; pin an exact version)" % (name, label, fm["versions"]))
                continue
            if v != "same-constraint" and satisfies(v, str(fm["versions"])) is not True:
                uncovered.append("%s@%s (outside the approved versions %s of %s)" % (name, v, fm["versions"], label))
                continue
        covered.append("%s → %s" % (name, label))
    return uncovered, covered


def respond(decision, reason):
    if decision == "warn":
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": reason}}
    else:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                      "permissionDecisionReason": reason}}
    print(json.dumps(out))


def main():
    raw = sys.stdin.read()
    try:
        d = json.loads(raw)
    except Exception:
        respond("deny", "craftsman dependency guard: the hook input is not valid JSON, so this call can't be "
                        "checked; it fails closed. Report this to the owner.")
        return
    if not isinstance(d, dict):
        return
    tool = d.get("tool_name") or ""
    ti = d.get("tool_input")
    cwd = d.get("cwd") or os.getcwd()
    if tool not in ("Bash", "Edit", "Write", "MultiEdit"):
        return
    if not isinstance(ti, dict) or not isinstance(cwd, str):
        respond("deny", "craftsman dependency guard: malformed tool arguments for %s; failing closed." % tool)
        return
    scan = Scan()
    if tool == "Bash":
        cmd = ti.get("command")
        if not isinstance(cmd, str):
            respond("deny", "craftsman dependency guard: Bash command is not a string; failing closed.")
            return
        packages_from_bash(cmd, scan)
        what, start = "command", cwd
    else:
        path = ti.get("file_path")
        if not isinstance(path, str) or not path:
            respond("deny", "craftsman dependency guard: %s without a file_path string; failing closed." % tool)
            return
        if not os.path.isabs(path):
            path = os.path.join(cwd, path)
        if not (is_policy_file(path) or is_decision_record(path) or manifest_kind(path)):
            return  # an ordinary source edit: none of the guard's business
        what, start = "edit", os.path.dirname(path)
    if tool == "Bash" and not (scan.pkgs or scan.floors or scan.runners):
        return
    root = find_root(start)
    ref = base_ref(root)
    mode, error, texts = policy_mode(root, ref)
    if tool != "Bash":
        if not scan_edit(tool, ti, path, scan, mode):
            return
        what = "manifest edit" if manifest_kind(path) else "edit"
    today = datetime.date.today()
    if scan.runners:
        local = {norm(n) for _, n in deps_in("json", _read(os.path.join(root, "package.json")))}
        for eco, name, spec in scan.runners:
            is_local = (eco == "npm" and spec == name and (
                norm(name) in local or os.path.exists(os.path.join(root, "node_modules", ".bin", name))))
            if not is_local:
                scan.floor("deny", "implicit package runner: %s would fetch and execute %s outside the project's "
                                   "pinned dependencies. Approved execution happens only in a disposable sandbox, "
                                   "never through npx/uvx/dlx or @latest" % (eco == "npm" and "npx/dlx" or "uvx/pipx", spec))
    uncovered, covered = judge(scan, root, mode, ref, today, texts) if scan.pkgs else ([], [])
    if error:
        scan.floor("deny", error)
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
        parts.append("This %s adds %s, which no approved decision on the base branch covers. Adding a "
                     "dependency, service or MCP tool is the owner's decision." % (what, ", ".join(uncovered[:8])))
        if not ref:
            parts.append("No base branch (origin/HEAD, origin/main or origin/master) exists locally, so no "
                         "approval counts.")
    if decision == "warn":
        parts.append("Unless the owner approved it in this conversation, stop: run the integration-first skill "
                     "(L1, then the L2 gate) and wait at AWAITING_OWNER_DECISION.")
    else:
        parts.append("Policy mode: %s. Do not work around this check (no bash -c, scripts or other tools): "
                     "report it to the owner. An approval is a decision record with an approved state, "
                     "scope, versions and approved_by on the base branch." % mode)
    if covered:
        parts.append("Already approved: %s." % ", ".join(covered[:8]))
    respond(decision, " ".join(parts))


def cli(argv):
    """dependency_guard.py validate-l1|validate-report|validate-decision FILE
       dependency_guard.py preflight [DIR] [--base REF]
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
    if len(argv) < 2:
        print(cli.__doc__)
        return 2
    text = sys.stdin.read() if argv[1] == "-" else _read(argv[1])
    if cmd == "validate-l1":
        errs = validate_l1(text)
    elif cmd == "validate-report":
        errs = validate_report(text)
    elif cmd == "validate-decision":
        errs = validate_decision(front_matter_text(text), strict="--strict" in argv)
    else:
        print(cli.__doc__)
        return 2
    print(json.dumps({"ok": not errs, "problems": errs}))
    return 0 if not errs else 1


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli(sys.argv[1:]))
    try:
        main()
    except Exception as exc:  # a guard that crashed has checked nothing: fail closed
        respond("deny", "craftsman dependency guard failed (%s), so this call could not be checked; it fails "
                        "closed. Report this to the owner." % type(exc).__name__)
