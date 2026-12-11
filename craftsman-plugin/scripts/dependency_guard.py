#!/usr/bin/env python3
"""Dependency guard for the craftsman hooks (integration-first skill). Stdlib only.

    dependency_guard.py            hook JSON on stdin (PreToolUse: Bash, Edit, Write,
                                   MultiEdit); prints hook JSON on stdout, or nothing

Finds a package install in a Bash command, or a dependency that an edit adds to
a manifest, and checks each package against the project's decision records
(docs/decisions/*.md front matter: `state`, a `packages:` list, `expires:`).
A package is covered by the latest record that names it when that record's
state is APPROVED_SPIKE, APPROVED_IMPLEMENTATION or APPROVED_ADOPTION and it
has not expired. Anything not covered gets the policy's response:

    off   nothing
    warn  a note in the context; the call runs (default)
    ask   Claude Code asks the user to confirm the call
    deny  the call is refused

In ask and deny modes an approval only counts when the record also approves
the package on the base branch: the first of origin/HEAD, origin/main,
origin/master that exists locally ($CRAFTSMAN_APPROVAL_REF overrides). An agent
can write and commit a file on its own branch, so neither is proof that the
owner decided. No base ref (no remote, or not a git repository) fails closed.
This holds only as far as the base branch does: an agent that can push to it,
or that rewrites the local remote-tracking ref, gets past it. Protect the
branch, and review docs/decisions/ changes.

The mode is the strictest one set by $CRAFTSMAN_DEPENDENCY_GUARD,
~/.claude/craftsman-memory/integration-policy.yaml and
<project>/.craftsman/integration-policy.yaml (off < warn < ask < deny), or warn
when none is set: a project file can't relax a stricter user-level mode. An
unknown mode value is an error and acts as deny. Edits to either policy file
are reported like an uncovered package.

Package runners (npx, bunx, pnpm dlx, yarn dlx, uvx, pipx run, uv tool) count
as installs unless the package is already a project dependency or in
node_modules/.bin. A manifest written through Bash (a redirect, tee, sed -i,
perl -i, cp or mv onto it) can't be parsed, so it is reported as such.

Limits: this reads command text and manifest contents. It does not see a
dependency added by a script, `bash -c "..."`, `npm pkg set`, a vendored copy,
an install through an unrecognised tool, or a hand-rolled subsystem. Every failure is
silent: a hook must never break the session.
"""

import datetime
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


def packages_from_bash(cmd):
    found = []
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
                found.append(("run-" + runner[1], strip_version(runner[1], name)))
            continue
        for target in bash_write_targets(toks):
            if manifest_kind(target) or is_policy_file(target):
                found.append(("bash-write", "%s (written through Bash)" % os.path.basename(target)))
        for prefix, eco in INSTALLERS:
            if toks[: len(prefix)] != prefix:
                continue
            flag_key = "npm-other" if eco == "npm" and toks[0] != "npm" else eco
            value_flags = VALUE_FLAGS_COMMON | VALUE_FLAGS.get(flag_key, set())
            names, skip = [], False
            for t in toks[len(prefix):]:
                if skip:
                    skip = False
                    continue
                if re.match(r"^(\d*(>>?|<)|&>)$", t):  # bare redirect: the next token is its target
                    skip = True
                    continue
                if re.match(r"^\d*[<>]|^&", t):  # redirect with its target attached: 2>&1, >log
                    continue
                if t.startswith("-"):
                    if t in value_flags:
                        skip = True
                    continue
                if t.startswith((".", "/", "~")) or (eco == "pypi" and t.endswith((".txt", ".whl"))):
                    continue  # a local path or file, not a new package
                if eco == "mcp":
                    names.append(t)  # `claude mcp add <name> ...`: only the server name
                    break
                names.append(strip_version(eco, t))
            found += [(eco, n) for n in names if n]
            break
    return found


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
    try:
        with open(path, encoding="utf-8") as f:
            return front_matter_text(f.read())
    except OSError:
        return {}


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


def is_git(root):
    try:
        return subprocess.run(["git", "-C", root, "rev-parse", "--git-dir"],
                              capture_output=True, timeout=3).returncode == 0
    except Exception:
        return False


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


def approvals_at(root, ref, today):
    """approvals() over the docs/decisions/ tree as it is on `ref`."""
    approved = {}
    try:
        names = git(root, "ls-tree", "--name-only", ref, "docs/decisions/").stdout.split()
    except Exception:
        return approved
    for rel in sorted(n for n in names if n.endswith(".md")):
        try:
            text = git(root, "show", "%s:%s" % (ref, rel)).stdout
        except Exception:
            continue
        _apply(approved, front_matter_text(text), os.path.normpath(os.path.join(root, rel)), today)
    return approved


def not_expired(value, today):
    if value in (None, "", []):
        return True
    try:
        return datetime.date.fromisoformat(str(value)) >= today
    except ValueError:
        return False  # an unreadable date fails closed


def approvals(root, today):
    """name -> (label, path) for each package whose latest record approves it.
    Records are read in file-name order (zero-padded ids keep that chronological);
    a later REJECTED, EXPIRED or DEFERRED record, or an expired approval, revokes."""
    approved = {}
    for path in sorted(glob.glob(os.path.join(root, "docs", "decisions", "*.md"))):
        _apply(approved, front_matter(path), os.path.normpath(path), today)
    return approved


def _apply(approved, fm, path, today):
    pkgs = fm.get("packages") or []
    if isinstance(pkgs, str):
        pkgs = [pkgs]
    state = str(fm.get("state", "")).upper()
    ok = state in APPROVED_STATES and not_expired(fm.get("expires"), today)
    for p in pkgs:
        if ok:
            approved[norm(p)] = ("%s (%s)" % (fm.get("id") or os.path.basename(path), state), path)
        elif state in REVOKING_STATES or state in APPROVED_STATES:
            approved.pop(norm(p), None)  # a later rejection, deferral or expiry revokes


def user_policy_path():
    return os.path.join(os.path.expanduser("~"), ".claude", "craftsman-memory", "integration-policy.yaml")


def policy_mode(root):
    """(mode, error). The strictest mode any source sets, so a project file
    can't relax the user's; warn when none is set. An unknown value is an error
    and the mode is deny."""
    sources = []
    env = os.environ.get("CRAFTSMAN_DEPENDENCY_GUARD", "").strip().lower()
    if env:
        sources.append(("CRAFTSMAN_DEPENDENCY_GUARD", env))
    for path in (user_policy_path(), os.path.join(root, ".craftsman", "integration-policy.yaml")):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    m = re.match(r"""^mode\s*:\s*['"]?([^'"#\s]*)""", line)
                    if m:
                        sources.append((path, m.group(1).lower()))
                        break
        except OSError:
            continue
    bad = [(src, v) for src, v in sources if v not in MODES]
    if bad:
        return "deny", "unknown dependency-guard mode %r in %s (expected off, warn, ask or deny)" % (bad[0][1], bad[0][0])
    if not sources:
        return "warn", None
    return max((v for _, v in sources), key=RANK.get), None


# --------------------------------------------------------------------------

def main():
    try:
        d = json.load(sys.stdin)
    except Exception:
        return
    tool = d.get("tool_name") or ""
    ti = d.get("tool_input") or {}
    cwd = d.get("cwd") or os.getcwd()

    if tool == "Bash":
        found, what, start = packages_from_bash(ti.get("command") or ""), "command", cwd
    elif tool in ("Edit", "Write", "MultiEdit"):
        path = ti.get("file_path") or ""
        if not os.path.isabs(path):
            path = os.path.join(cwd, path)
        if is_policy_file(path):
            found, what, start = [("policy", "integration-policy.yaml (policy change)")], "edit", os.path.dirname(path)
        else:
            kind = manifest_kind(path)
            if not kind:
                return
            old, new = before_and_after(tool, ti, path)
            old_names = {norm(n) for _, n in deps_in(kind, old)}
            found = sorted((e, n) for e, n in deps_in(kind, new) if norm(n) not in old_names)
            what, start = "manifest edit", os.path.dirname(path)
    else:
        return
    if not found:
        return

    root = find_root(start)
    mode, error = policy_mode(root)
    if mode == "off":
        return
    if any(e.startswith("run-") for e, _ in found):
        local = {norm(n) for _, n in deps_in("json", _read(os.path.join(root, "package.json")))}
        found = [(e, n) for e, n in found if not (e == "run-npm" and (
            norm(n) in local or os.path.exists(os.path.join(root, "node_modules", ".bin", n))))]
        if not found:
            return
    today = datetime.date.today()
    approved = approvals(root, today)
    strict = mode in ("ask", "deny")
    ref = base_ref(root) if strict and is_git(root) else None
    on_base = approvals_at(root, ref, today) if ref else {}
    uncovered, covered, seen = [], [], set()
    for eco, name in found:
        key = norm(name)
        if key in seen:
            continue
        seen.add(key)
        hit = approved.get(key) if eco not in ("policy", "bash-write") else None
        if hit and strict and key not in on_base:
            uncovered.append("%s (record %s is not approved on %s)" % (name, hit[0], ref or "a base branch"))
        elif hit:
            covered.append("%s → %s" % (name, hit[0]))
        else:
            uncovered.append(name)
    if not uncovered:
        return

    reason = ("craftsman integration-first: this %s adds %s, which no approved decision in "
              "docs/decisions/ covers. Adding a dependency, service or MCP tool, or changing the "
              "integration policy, is the owner's decision. " % (what, ", ".join(uncovered[:8])))
    if error:
        reason = "craftsman integration-first: %s. " % error + reason
    if strict and not ref:
        reason += ("No base branch (origin/HEAD, origin/main or origin/master) exists locally to check "
                   "approvals against, so none count. ")
    if mode == "warn":
        reason += ("Unless the owner approved it in this conversation, stop: run the integration-first "
                   "skill (L1, then the L2 gate) and wait at AWAITING_OWNER_DECISION.")
    else:
        reason += ("The policy (mode: %s) needs a decision record whose packages: list names it, with an "
                   "approved state, on the base branch. Do not work around this check: report it, and if the "
                   "owner has approved, show them the record to merge into the base branch." % mode)
    if covered:
        reason += " Already approved: %s." % ", ".join(covered[:8])
    if mode == "warn":
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": reason}}
    else:
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                      "permissionDecision": mode,
                                      "permissionDecisionReason": reason}}
    print(json.dumps(out))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
