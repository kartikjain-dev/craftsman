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

In ask and deny modes an approval only counts once its record is committed:
an agent can write a file, so an uncommitted record is not proof that the
owner decided.

The mode comes from $CRAFTSMAN_DEPENDENCY_GUARD, else the `mode:` line of
<project>/.craftsman/integration-policy.yaml, else
~/.claude/craftsman-memory/integration-policy.yaml, else warn.

Limits: this reads command text and manifest contents. It does not see a
dependency added by a script, `bash -c "..."`, a vendored copy, an install
through an unrecognised tool, or a hand-rolled subsystem. Every failure is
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
            text = f.read()
    except OSError:
        return {}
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


def committed(root, path):
    """True when the record is tracked and unchanged since HEAD (an ignored or
    untracked file, or a working-tree edit, is not)."""
    try:
        rel = os.path.relpath(path, root)
        tracked = subprocess.run(["git", "-C", root, "ls-files", "--error-unmatch", "--", rel],
                                 capture_output=True, timeout=3).returncode == 0
        clean = subprocess.run(["git", "-C", root, "diff", "--quiet", "HEAD", "--", rel],
                               capture_output=True, timeout=3).returncode == 0
        return tracked and clean
    except Exception:
        return False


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
        fm = front_matter(path)
        pkgs = fm.get("packages") or []
        if isinstance(pkgs, str):
            pkgs = [pkgs]
        state = str(fm.get("state", "")).upper()
        ok = state in APPROVED_STATES and not_expired(fm.get("expires"), today)
        for p in pkgs:
            if ok:
                approved[norm(p)] = ("%s (%s)" % (fm.get("id") or os.path.basename(path), state),
                                     os.path.normpath(path))
            elif state in REVOKING_STATES or state in APPROVED_STATES:
                approved.pop(norm(p), None)  # a later rejection, deferral or expiry revokes
    return approved


def policy_mode(root):
    env = os.environ.get("CRAFTSMAN_DEPENDENCY_GUARD", "").strip().lower()
    if env in MODES:
        return env
    for path in (os.path.join(root, ".craftsman", "integration-policy.yaml"),
                 os.path.join(os.path.expanduser("~"), ".claude", "craftsman-memory", "integration-policy.yaml")):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    m = re.match(r"^mode\s*:\s*['\"]?(\w+)", line)
                    if m and m.group(1).lower() in MODES:
                        return m.group(1).lower()
        except OSError:
            continue
    return "warn"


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
        found, what, start = packages_from_bash(ti.get("command") or ""), "install", cwd
    elif tool in ("Edit", "Write", "MultiEdit"):
        path = ti.get("file_path") or ""
        kind = manifest_kind(path)
        if not kind:
            return
        if not os.path.isabs(path):
            path = os.path.join(cwd, path)
        old, new = before_and_after(tool, ti, path)
        old_names = {norm(n) for _, n in deps_in(kind, old)}
        found = sorted((e, n) for e, n in deps_in(kind, new) if norm(n) not in old_names)
        what, start = "manifest edit", os.path.dirname(path)
    else:
        return
    if not found:
        return

    root = find_root(start)
    mode = policy_mode(root)
    if mode == "off":
        return
    approved = approvals(root, datetime.date.today())
    strict = mode in ("ask", "deny") and is_git(root)
    uncovered, covered, seen = [], [], set()
    for _, name in found:
        key = norm(name)
        if key in seen:
            continue
        seen.add(key)
        hit = approved.get(key)
        if hit and strict and not committed(root, hit[1]):
            uncovered.append("%s (record %s is not committed)" % (name, hit[0]))
        elif hit:
            covered.append("%s → %s" % (name, hit[0]))
        else:
            uncovered.append(name)
    if not uncovered:
        return

    reason = ("craftsman integration-first: this %s adds %s, which no approved decision in "
              "docs/decisions/ covers. Adding a dependency, service or MCP tool is the owner's decision. "
              % (what, ", ".join(uncovered[:8])))
    if mode == "warn":
        reason += ("Unless the owner approved it in this conversation, stop: run the integration-first "
                   "skill (L1, then the L2 gate) and wait at AWAITING_OWNER_DECISION.")
    else:
        reason += ("This project's policy (mode: %s) needs a committed decision record whose packages: "
                   "list names it, with an approved state. Do not work around this check: report it, and if "
                   "the owner has approved, show them the record to add and commit." % mode)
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
