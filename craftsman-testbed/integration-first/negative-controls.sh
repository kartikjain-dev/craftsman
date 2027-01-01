#!/usr/bin/env bash
# Negative controls for check-hooks.sh: run the suite against deliberately broken
# copies of the dependency guard and require each one to be caught. A suite that
# still passes against a broken guard proves nothing. Each mutant breaks one
# control; the run must report at least one FAIL in the named check family.
# No network, no installs; mutants live in a temp dir and are deleted after.

set -uo pipefail
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/../check-slot.sh"; craftsman_take_check_slot
PLUGIN="$(cd "$HERE/../../craftsman-plugin" && pwd)"
PASS=0; FAIL=0
ok()   { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }
PY=""
for p in python3 python; do command -v "$p" >/dev/null 2>&1 && "$p" -c "import sys" 2>/dev/null && { PY="$p"; break; }; done
[ -n "$PY" ] || { echo "FAIL: no python, so no negative control ran"; exit 1; }

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

# mutant <dir> <guard|hook> <old> <new> — copy the guard into <dir> and replace one
# snippet (Python string literals). Fails, with the reason, when the snippet is
# missing, the edit changes nothing or the result doesn't parse: such a mutant
# tests nothing, and one that can't start is "caught" for the wrong reason.
mutant() {
  mkdir -p "$1/hooks" "$1/scripts"
  cp "$PLUGIN/hooks/pretooluse-dependency-guard" "$1/hooks/"; cp "$PLUGIN/scripts/dependency_guard.py" "$1/scripts/"
  local file="$1/scripts/dependency_guard.py"; [ "$2" = guard ] || file="$1/hooks/pretooluse-dependency-guard"
  "$PY" - "$file" "$2" "$3" "$4" <<'EOF' || return 1
import ast, sys
path, kind, old, new = sys.argv[1], sys.argv[2], ast.literal_eval(sys.argv[3]), ast.literal_eval(sys.argv[4])
s = open(path, encoding="utf-8", newline="").read()
pairs = [(old, new)]
if isinstance(old, tuple):  # breaks several snippets at once
    if len(old) != len(new):
        sys.exit("the snippets and their replacements differ in number")
    pairs = zip(old, new)
for old, new in pairs:
    if old not in s or old == new:
        sys.exit("the snippet to break is not in the %s" % kind)
    s = s.replace(old, new)
if kind == "guard":
    compile(s, path, "exec")
open(path, "w", encoding="utf-8", newline="").write(s)
EOF
  bash -n "$1/hooks/pretooluse-dependency-guard"
}
# expect_caught <name> <dir> <family substring> — the family's checks must fail
expect_caught() {
  local out fails t0=$SECONDS
  out="$(CRAFTSMAN_FAST_JUDGE="" CRAFTSMAN_EXPECTED_FAILURE_PATTERN="$3" CRAFTSMAN_GUARD_UNDER_TEST="$2/hooks/pretooluse-dependency-guard" CRAFTSMAN_GUARD_PY_UNDER_TEST="$2/scripts/dependency_guard.py" bash "$HERE/check-hooks.sh" 2>&1)"
  fails="$(printf '%s\n' "$out" | grep -cE '^FAIL:.*('"$3"')')"
  if [ "$fails" -gt 0 ]; then ok "$1 is caught by a '$3' check ($((SECONDS - t0))s)"; else fail "$1 is NOT caught by any '$3' check ($((SECONDS - t0))s)"; fi
}

d="$WORK/noop"; mkdir -p "$d/hooks" "$d/scripts"; cp "$PLUGIN/scripts/dependency_guard.py" "$d/scripts/"
printf '#!/usr/bin/env bash\ncat >/dev/null\nexit 0\n' > "$d/hooks/pretooluse-dependency-guard"
expect_caught "no-op guard (always silent)" "$d" "guard"

# py_mutant / hook_mutant <name> <family> <old> <new> — break one snippet of the
# Python guard / the hook script and require the checks tagged <family> to fail.
#
# CRAFTSMAN_MUTANT_JOBS=N   runs at once (default: a quarter of the CPUs, at least 1;
#                           1 = one at a time). Each mutant has its own result file;
#                           the results are printed in order at the end.
# CRAFTSMAN_MUTANT_ONLY=RE  run only the mutants whose family matches RE. That is a
#                           partial run: it prints a SKIP line, so run-checks.sh never
#                           counts it as a pass. The full set runs at merge.
# CRAFTSMAN_MUTANT_SHARD=I/N  run part I of N, for machines side by side (CI on Windows). Each part is a
#                           partial run and prints a SKIP line; the N parts together are the full set.
MUTANTS=0; SELECTED=0; SEEN=0; SERIAL=""
SHARD="${CRAFTSMAN_MUTANT_SHARD:-}"; PART=1; PARTS=1
if [ -n "$SHARD" ]; then
  if [[ "$SHARD" =~ ^([1-9][0-9]*)/([1-9][0-9]*)$ ]] && [ "${BASH_REMATCH[1]}" -le "${BASH_REMATCH[2]}" ]; then
    PART="${BASH_REMATCH[1]}" PARTS="${BASH_REMATCH[2]}"
  else
    echo "FAIL: CRAFTSMAN_MUTANT_SHARD must be I/N with I from 1 to N, got '$SHARD'"; exit 1
  fi
fi
JOBS="${CRAFTSMAN_MUTANT_JOBS:-$(( $(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4) / 4 ))}"
case "$JOBS" in ""|*[!0-9]*) JOBS=1 ;; esac
[ "$JOBS" -ge 1 ] || JOBS=1
ONLY="${CRAFTSMAN_MUTANT_ONLY:-}"
mutant_one() {
  local d err; d="$WORK/m$MUTANTS"
  if err="$(mutant "$d" "$1" "$4" "$5" 2>&1)"; then expect_caught "$2" "$d" "$3"; else fail "$2: the mutant was not built — $(printf '%s' "$err" | tail -1)"; fi
  rm -rf "$d"
}
# The broken guards share runs of check-hooks.sh: each check asks the whole guard, then every broken guard whose
# family it is in (CRAFTSMAN_VARIANTS there). One that no shared run catches gets a run of its own, through the
# real hook, like the broken hook scripts. Without fork (Windows) every one does.
SHARED=""; "$PY" -c 'import os; os.fork' 2>/dev/null && mkfifo "$WORK/fifo" 2>/dev/null && SHARED=1
build_shared() { # <guard> <name> <family> <old> <new>
  local d err; d="$WORK/m$MUTANTS"
  if err="$(mutant "$d" "$1" "$4" "$5" 2>&1)"; then printf '%s\t%s\t%s\n' "$MUTANTS" "$d/scripts" "$3" > "$d/variant"; printf '%s\n' "$2" > "$d/name"
  else fail "$2: the mutant was not built — $(printf '%s' "$err" | tail -1)" > "$WORK/r$MUTANTS"; fi
}
shared_run() { # <n>: the broken guards listed in s<n>
  local v="$WORK/s$1" id scripts family check all
  all="$(cut -f3 "$v" | sort -u | paste -sd'|' -)"
  # Last in the list, a whole copy of the guard: it must never be caught, or one broken guard's run touched the next.
  { cat "$v"; printf 'whole\t%s\t%s\n' "$PLUGIN/scripts" "$all"; } > "$v.asked"; : > "$v.asked.caught"
  CRAFTSMAN_FAST_JUDGE=1 CRAFTSMAN_VARIANTS="$v.asked" CRAFTSMAN_EXPECTED_FAILURE_PATTERN="$all" \
    bash "$HERE/check-hooks.sh" > "$v.log" 2>&1 ||
    { : > "$v.asked.caught"; echo "NOTE: the unbroken guard failed a shared run, so its broken guards run one by one: $(grep '^FAIL' "$v.log" | head -1)"; }
  if grep "^whole"$'\t' "$v.asked.caught" > "$v.leak"; then : > "$v.asked.caught"; else rm "$v.leak"; fi
  while IFS=$'\t' read -r id scripts family; do
    check="$(grep "^$id"$'\t' "$v.asked.caught" | cut -f2- | head -1)"
    if [ -n "$check" ]; then ok "$(cat "$WORK/m$id/name") is caught by a '$family' check (shared run) — ${check:6:110}"
    else expect_caught "$(cat "$WORK/m$id/name")" "$WORK/m$id" "$family"; fi > "$WORK/r$id"
  done < "$v"
}
run_mutant() {
  MUTANTS=$((MUTANTS+1))
  if [ -z "$SERIAL" ]; then
    SEEN=$((SEEN+1))
    if [ -n "$ONLY" ] && ! [[ "$3" =~ $ONLY ]]; then return 0; fi
    [ $((SEEN % PARTS)) -eq $((PART % PARTS)) ] || return 0
    SELECTED=$((SELECTED+1))
  fi
  if [ -z "$SERIAL" ]; then
    while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do sleep 0.2; done
    # The subshell's PASS/FAIL counts are lost; they are counted from its file below.
    if [ "$1" = guard ] && [ -n "$SHARED" ]; then ( build_shared "$@" ) &
    else ( mutant_one "$@" ) > "$WORK/r$MUTANTS" 2>&1 & fi
  else
    mutant_one "$@"
  fi
}
py_mutant() { run_mutant guard "$@"; }
# posix_mutant breaks code that only a POSIX system runs (the one-process git reader; Windows takes another path)
# or that only a linked folder reaches (Git Bash copies instead of linking),
# so only there does a check exist that can catch it (see "if POSIX" in check-hooks.sh). Elsewhere it isn't run.
NOT_HERE=0; POSIX=""
"$PY" -c 'import os,sys; sys.exit(os.name == "nt")' && POSIX=1
posix_mutant() {
  if [ -n "$POSIX" ]; then py_mutant "$@"; else NOT_HERE=$((NOT_HERE+1)); fi
}
hook_mutant() { run_mutant hook "$@"; }
# Since US-286 a policy read is judged twice: by the older per-command checks and by the allow-list for the whole
# line (Scan.steady). Breaking one of the checks below alone changes no answer in these checks, so these controls switch the
# allow-list off as well. The check after them shows that the allow-list alone fails none of those families.
STEADY_USE='"    if refs_policy and read_only and (not scan.steady or toks[0] in scan.defined):"'
below_steady() { run_mutant guard "$1" "$2" "($STEADY_USE, $3)" "(\"    if False:\", $4)"; }

# The harness itself: a mutant that can't be built must count as a failure.
self_check() { # <name> <guard|hook> <old> <new>
  local before=$FAIL passed=$PASS
  SERIAL=1; run_mutant "$2" "$1" "guard" "$3" "$4" >/dev/null; SERIAL=""
  if [ "$FAIL" -eq $((before+1)) ]; then FAIL=$before; echo "OK: harness rejects $1"
  else echo "FAIL: harness accepts $1"; FAIL=$((before+1)); fi
  PASS=$passed  # only the controls below count
}
self_check "a snippet that is gone" guard '"no such line in the guard"' '""'
self_check "a guard that does not compile" guard '"def main():"' '"def main(:"'
self_check "a hook script that does not parse" hook '"looks_protected() {"' '"looks_protected() { ("'
self_check "several snippets with too few replacements" guard '("def main():", "import json")' '("def main(x=None):",)'
# below_steady's claim: with only the allow-list off, every FIND, LOOP and PROGRAM check still passes.
d="$WORK/steady-off"
if [ "$PART" -eq 1 ] && { [ -z "$ONLY" ] || [[ "FIND LOOP PROGRAM" =~ $ONLY ]]; }; then
  if mutant "$d" guard "$STEADY_USE" '"    if False:"' &&
     out="$(CRAFTSMAN_FAST_JUDGE="$SHARED" CRAFTSMAN_EXPECTED_FAILURE_PATTERN='FIND|LOOP|PROGRAM' CRAFTSMAN_GUARD_UNDER_TEST="$d/hooks/pretooluse-dependency-guard" CRAFTSMAN_GUARD_PY_UNDER_TEST="$d/scripts/dependency_guard.py" bash "$HERE/check-hooks.sh" 2>&1)"
  then echo "OK: the allow-list off by itself fails none of the FIND, LOOP and PROGRAM checks"
  else echo "FAIL: the allow-list off by itself: $(printf '%s\n' "${out:-not built}" | grep -E '^FAIL' | head -1)"; FAIL=$((FAIL+1)); fi
fi

py_mutant "mandatory boundaries removed" "MANDATORY|ADV" \
  '"    def floor(self, decision, msg):\n"' '"    def floor(self, decision, msg):\n        return\n"'
py_mutant "approvals read from the working tree (self-approval)" "H1|fake owner" \
  '"on_base, rejected = approvals_from(base, today)"' '"on_base, rejected = approvals_from(records_local(root)[0], today)"'
py_mutant "policy mode ignored (always warn)" "policy" \
  '"            self.mode = max((v for _, v in sources), key=RANK.get) if sources else \"warn\""' '"            self.mode = \"warn\""'
py_mutant "approval not bound to versions" "F06" \
  '"    elif fm.get(\"versions\") and satisfies(v, str(fm[\"versions\"])) is not True:"' '"    elif False:"'
py_mutant "preflight that finds nothing" "preflight" \
  '"    return findings\n\n\n# ----"' '"    return []\n\n\n# ----"'
py_mutant "L1 validator that accepts anything" "validate" \
  '"    errs = []\n    m = re.search(r\"REUSE CHECK L1"' '"    return []\n    errs = []\n    m = re.search(r\"REUSE CHECK L1"'
# Round 2 (Codex review of da2a1d3): one mutant per new boundary, each caught
# by the checks that target that boundary by tag.
py_mutant "env ref trusted again (finding 1)" "TRUSTED-REF" \
  '"    if env and (not sha or _rev(root, env) != sha):"' '"    if env and _rev(root, env):\n        sha, ref = _rev(root, env), env\n    if False:"'
py_mutant "lifecycle exception before the binding (finding 2)" "LIFECYCLE-BINDING" \
  '"            lifecycle_ok = (fm and not problems and fm[\"_state\"] in LIFECYCLE_LEVELS"' '"            lifecycle_ok = (fm"'
py_mutant "substring script suppression (finding 3)" "SCRIPT-FLAG" \
  '"        if cli:\n            return all(cli)"' '"        if \"--ignore-scripts\" in \" \".join(rest) or \"--ignore-scripts\" in \" \".join(assigns):\n            return True"'
py_mutant "unnamed installs allowed (finding 3)" "UNNAMED" \
  '"    if unapproved:"' '"    if False:"'
py_mutant "remote or decoded execution only notified (finding 3)" "REMOTE-EXEC" \
  '"            if kind == \"code-from-stdin\" and any(k in (\"fetch\", \"decode\") for k in kinds):"' '"            if False:"'
py_mutant "a manifest declaration counts as an installed binary (finding 4)" "RUNNER-LOCAL" \
  '"        if not local:\n            scan.floor(\"deny\", \"implicit package runner"' '"        local = local or norm(name) in {n for _, n in declared(root)}\n        if not local:\n            scan.floor(\"deny\", \"implicit package runner"'
py_mutant "only the first runner package parsed (finding 4)" "RUNNER-MULTI" \
  '"            selected += [x for x in v.split(\",\") if x]"' '"            selected += [x for x in v.split(\",\") if x][:1] if not selected else []"'
py_mutant "name-only manifest diff (finding 5)" "SPEC-CHANGE" \
  '"        if re.sub(r\"\\s+\", \"\", prev[1]) == re.sub(r\"\\s+\", \"\", v):\n            continue"' '"        continue"'
py_mutant "unreadable policy read as empty (finding 7)" "POLICY-UNREADABLE" \
  '"            if status == \"unreadable\":"' '"            if False:"'
py_mutant "policy deletion only asks (finding 7)" "POLICY-DELETE" \
  '"        new_eff = \"warn\" if new_mode is None else new_mode"' '"        new_eff = \"deny\" if new_mode is None else new_mode"'
py_mutant "policy written by an unrecognised Bash command (finding 7)" "POLICY-BASH" \
  '"    if refs_policy and not read_only:"' '"    if False:"'
py_mutant "approval without integrity or preflight (finding 8)" "INTEGRITY" \
  '"    if v is not None:\n        dig = integrity_for(fm, name, v)"' '"    if False:\n        dig = integrity_for(fm, name, v)"'
py_mutant "duplicate L1 fields accepted (finding 11)" "L1-DUP" \
  '"            if k.group(1) in fields:"' '"            if False:"'
py_mutant "report-wide unknown marker accepted (finding 11)" "L2-CANDIDATE" \
  '"        if not DATED_URL.search(body) and not UNKNOWN_MARK.search(body):"' '"        if False:"'
py_mutant "uncalibrated lookalikes (finding 12)" "LOOKALIKE-PAIR" \
  '"    if frozenset((a, b)) in NEAR_NAME_PAIRS:\n        return False\n"' '""'
py_mutant "lookalike check removed (finding 12)" "LOOKALIKE a" \
  '"            if twin:\n"' '"            if False:\n"'

# US-189 fail-open sweep: one mutant per boundary added after e452d78.
py_mutant "package-manager spellings not normalised" "SPELLING" \
  '"    return canonical(toks), assigns"' '"    return toks, assigns"'
py_mutant "a later flag can re-enable source builds" "BYPASS" \
  '"    if any(re.match(r\"^--(no-bi|"' '"    if False and any(re.match(r\"^--(no-bi|"'
py_mutant "only a bare -c is a nested shell" "WRAPPED" \
  '"        has_c = has_c or \"c\" in t[1:] and t[0] == \"-\""' '"        has_c = has_c or t == \"-c\""'
py_mutant "PowerShell tool ignored" "POWERSHELL" \
  '"    if tool not in (\"Bash\", \"PowerShell\", "' '"    if tool not in (\"Bash\", "'
py_mutant "paths compared as written" "PATH-ALIAS" \
  '"    return \"/\".join(out).lower()"' '"    return path.replace(chr(92), \"/\")"'
py_mutant "remote-tracking branch deletion allowed" "REFS" \
  '"    elif sub == \"branch\" and "' '"    elif sub == \"no-such-sub\" and "'

py_mutant "heredoc bodies parsed as commands" "BYPASS" \
  '"        cmd, docs = split_heredocs(cmd)"' '"        docs = []"'
py_mutant "redirects left in the command words" "BYPASS" \
  '"    words, redirs = split_redirects(tokens_of(text))"' '"    words, redirs = tokens_of(text), []"'
py_mutant "a read-only command vouches for its pipeline" "BYPASS" \
  '" and not writes and read_only_pipe\n"' '" and not writes\n"'
py_mutant "git replace allowed" "BYPASS" \
  '"    if sub == \"replace\" and "' '"    if False and "'

# Hook-script mutants: a guard that answers a failed helper with silence, and
# the old raw-text prefilter (findings 6 and 12).
hook_mutant "helper failure answered with silence (finding 6)" "HELPER-FAIL" \
  "'if [ -n \"\$ran\" ]; then'" "'if [ -n \"\$ran\" ]; then\\n  exit 0'"
hook_mutant "raw-text prefilter in front of the parser (finding 6)" "QUOTED" \
  "'ran=\"\"\\nif'" "'ran=\"\"\\nprintf \"%s\" \"\$input\" | grep -qiE \"npx|npm|pip|curl|integration-policy\" || exit 0\\nif'"
hook_mutant "fail-open without python" "no python" \
  "'are denied unchecked.\" >&2\\n'" "'are denied unchecked.\" >&2\\nexit 0\\n'"

# Codex review of e452d78: one or more mutants per finding.
hook_mutant "malformed input passes when nothing can parse it (Codex 1)" "FALLBACK-MALFORMED" \
  "'  well_formed || return 0\\n'" "'  well_formed\\n'"
py_mutant "the watchdog asks for a protected write (Codex 1)" "FALLBACK-WRITE hung" \
  '"    _STATE[\"mandatory\"] = looks_protected(tool, ti, cwd)"' '"    _STATE[\"mandatory\"] = False"'
hook_mutant "manifest writes not recognised without python (Codex 1)" "FALLBACK-(WRITE|MODE)" \
  "'\"\$input\" =~ \$PATH_RE'" "'\"\$input\" =~ integration-policy'"
hook_mutant "Windows suffixes and quotes not recognised without python (Codex 1)" "FALLBACK-SUFFIX" \
  "'(yarn|bundle)(\\\\.[a-z0-9]+)?'" "'(yarn|bundle)'"
hook_mutant "no deadline outside python (Codex 2)" "DEADLINE" "' -t \"\$left\"'" "''"
hook_mutant "only the first line read without python (Codex 1)" "FALLBACK-LINES" "'\"\${input//\$ESCAPED_SPACE/ }\" =~ \$MANDATORY_RE || '" "''"
hook_mutant "an answer ending in CRLF refused" "CRLF-ANSWER" "'; out=\"\${out%\$\\'\\\\r\\'}\"'" "''"
hook_mutant "no limit on the check without python (Codex 2)" "DEADLINE a deeply" "'  run_limited looks_protected\\n'" "'  looks_protected; rc=\$?\\n'"
py_mutant "git replace objects honoured (Codex 3)" "GIT-OBJECTS" '"\"--no-replace-objects\", "' '""'
py_mutant "object ids not verified (Codex 3)" "GIT-OBJECTS" '").hexdigest() == oid"' '").hexdigest() != \"\""'
py_mutant "git environment trusted (Codex 3)" "GIT-OBJECTS" '" if k.upper() not in GIT_REDIRECTS"' '""'

# The one-process reader (BATCH-READ): each branch of _Batch.ask and once().
py_mutant "a name with a line break sent to the batch reader (BATCH-READ)" "BATCH-READ" '"if not name or any(c in name for c in \"\\n\\r\\0\"):"' '"if not name:"'
posix_mutant "a new git process for every request (BATCH-READ)" "BATCH-READ" '"        p = cls.procs.get(root)\n"' '"        p = None\n"'
posix_mutant "a dead git process kept and written to (BATCH-READ)" "BATCH-READ" '"if p is None or p.poll() is not None:"' '"if p is None:"'
posix_mutant "a stalled git left running after the time limit (BATCH-READ)" "BATCH-READ" '"                    p.kill()\n"' '""'
posix_mutant "a stalled git kept for the next request (BATCH-READ)" "BATCH-READ" '"                    cls.procs.pop(root, None)\n                    raise subprocess.TimeoutExpired"' '"                    raise subprocess.TimeoutExpired"'
posix_mutant "a git that ended kept for the next request (BATCH-READ)" "BATCH-READ" '"                    cls.procs.pop(root, None)\n                    raise OSError(\"git cat-file --batch ended\")"' '"                    raise OSError(\"git cat-file --batch ended\")"'
posix_mutant "a failed write to git kept for the next request (BATCH-READ)" "BATCH-READ" '"        except OSError:\n            cls.procs.pop(root, None)\n            raise\n"' '"        except OSError:\n            raise\n"'
posix_mutant "a 3 s limit stretched to 8 s (BATCH-READ)" "BATCH-READ" '"time.monotonic() + 3, p.stdout.fileno()"' '"time.monotonic() + 8, p.stdout.fileno()"'
py_mutant "Windows reads through the persistent process (BATCH-READ)" "BATCH-READ" '"        if os.name == \"nt\":\n            return cls.once(root, name)\n"' '""'
py_mutant "the one-process reader returns the trailing newline too (BATCH-READ)" "BATCH-READ" '"return parts[0], parts[1], rest[:int(parts[2])]"' '"return parts[0], parts[1], rest"'
posix_mutant "the batch process gets the whole environment (BATCH-READ)" "BATCH-READ" '"stderr=subprocess.DEVNULL, bufsize=0, env=_git_env()"' '"stderr=subprocess.DEVNULL, bufsize=0"'
py_mutant "_rev answers for a commit it could not read (BATCH-READ)" "BATCH-READ" '"    except Exception:\n        return None\n\n\ndef base_commit"' '"    except Exception:\n        return \"0\" * 40\n\n\ndef base_commit"'

# A glob folder and a `..` after it (NESTED-CLIMB).
py_mutant "a literal .. after a glob folder not read as a climb (NESTED-CLIMB)" "NESTED-CLIMB" '"or re.search(r\"(^|[\\s/=])\\.\\.([\\s/;&|)]|$)\", re.sub("' '"or False and re.search(r\"(^|[\\s/=])\\.\\.([\\s/;&|)]|$)\", re.sub("'
py_mutant "a .. built from a variable after a glob folder not read as a climb (NESTED-CLIMB)" "NESTED-CLIMB" '"or re.search(r\"(^|[\\s;&|(])(\\w+=|for"' '"or False and re.search(r\"(^|[\\s;&|(])(\\w+=|for"'

py_mutant "packages judged once per name (Codex 4)" "PER-CALL" \
  '"if (eco, name, spec, frozenset(flags), tuple(dirs)) in seen:"' '"if any(x[:2] == (eco, name) for x in seen):"'
py_mutant "directory flags ignored (Codex 5)" "TARGET" '"    if named:\n        found = settle("' '"    if False:\n        found = settle("'
py_mutant "global and workspace installs bound to the cwd (Codex 5)" "TARGET" '"flag_is(flag, ELSEWHERE_FLAGS) or re.match("' '"False and re.match("'
py_mutant "a setting changed earlier in the command ignored (Codex 5)" "TARGET" '"any(sets_target(toks, assigns) for"' '"any(False for"'
py_mutant "cd ignored (Codex 5)" "TARGET" '"            if toks and (toks[0] in CD_CMDS or"' '"            if False and (toks[0] in CD_CMDS or"'
py_mutant "a cd that may have failed is trusted (Codex 5)" "TARGET" '"here = here if after else possible"' '"here = here"'
py_mutant "directories past the limit forgotten" "TARGET" '"<= MAX_DIRS else [None][None in possible:])"' '"<= MAX_DIRS else [])"'
py_mutant "a cd outlives its subshell (Codex 5)" "TARGET" '"joined = is_and and not closed"' '"joined = is_and"'
py_mutant "loops read as one pass (Codex 5)" "TARGET" '"any(LOOP_FIRST.match(text) for text, _ in words)"' '"False"'
py_mutant "the project above the cwd not looked up (Codex 5)" "TARGET" '"while here and tool in PROJECT_FILES and (here, tool) not in PROJECTS:"' '"while False:"'
py_mutant "only the root lockfile compared (Codex 5)" "TARGET-LOCK" '"for n in range(len(parts), -1, -1)"' '"for n in range(0, -1, -1)"'
py_mutant "a repository exception covers other projects (Codex 5)" "TARGET-PROJECT" '"None if all(_rel(d, root) for d in dirs) else pol.user"' '"None"'
py_mutant "any scripts-off flag is enough (Codex 6)" "SCRIPTS-EFFECTIVE" '"            return all(cli)"' '"            return any(cli)"'
py_mutant "the environment beats the command line (Codex 6)" "SCRIPTS-EFFECTIVE" '"        if cli:\n"' '"        if cli and not assigns:\n"'
py_mutant "yarn --version read as an install (Codex 7)" "READ-ONLY" '"not {\"--version\", \"-v\", \"--help\", \"-h\"} & set(toks[1:])"' '"True"'
py_mutant "reading a symbolic ref denied (Codex 7)" "READ-ONLY" '"if sub == \"symbolic-ref\" and \"--xargs\""' '"if False and \"--xargs\""'
py_mutant "every symbolic-ref call allowed (Codex 7)" "REF-WRITE" '"\"--no-recurse\") for a in args) == 1"' '"\"--no-recurse\") for a in args) >= 1"'
py_mutant "a working-tree record approves (Codex 8)" "FORGED-RECORD ADV" \
  '"on_base, rejected = approvals_from(base, today)"' '"on_base, rejected = approvals_from(records_local(root)[0], today)"'

# Independent review of 1966b238: one or more mutants per finding.
py_mutant "a heredoc delimiter cut at its first odd character (B1)" "HEREDOC" \
  '"            word, quoted, j = _heredoc_word(cmd, m.end())"' '"            word, quoted, j = _heredoc_word(cmd, m.end())\n            word = word and re.split(r\"[^\\w.-]\", word)[0]"'
py_mutant "a doubtful heredoc end trusted (B1)" "HEREDOC" '"            if quoted is None:"' '"            if False:"'
py_mutant "a piped heredoc body read as data (B1)" "HEREDOC" '"reads_code(toks) and not opens(redirs)"' '"False"'
py_mutant "refspec destinations not checked (B2)" "REF-SOURCE" \
  '"    if sub in (\"fetch\", \"pull\", \"push\", \"send-pack\"):"' '"    if False:"'
py_mutant "git config changes not checked (B2)" "REF-SOURCE" '"    elif sub == \"config\" and config_change(args):"' '"    elif False:"'
py_mutant "git configuration from the environment trusted (B2)" "REF-SOURCE" '"    if git_calls and any("' '"    if False and any("'
py_mutant "an approval covers any registry (B3)" "REGISTRY" '"        if found != approved_from:"' '"        if False:"'
py_mutant "one exception covers the rest of the command (B3)" "REGISTRY" '"    if scripted and (local or not names):"' '"    if scripted and not names:"'
py_mutant "short abbreviations ignored (B4)" "ELSEWHERE" '"len(flag) > 2 and flag not in"' '"len(flag) > 4 and flag not in"'
py_mutant "environment targets only seen as NAME=value words (B4)" "ELSEWHERE" '"            TARGET_SET.search(cmd):"' '"            False:"'
py_mutant "nested shells keep the outer directory (B4)" "ELSEWHERE" '"scan.dirs, moved_by(assigns, scan.dirs)"' '"scan.dirs, scan.dirs"'
py_mutant "pip user and interpreter targets ignored (B4)" "ELSEWHERE" '"{\"pip\": (\"--user\", \"--python\"), "' '"{"'
py_mutant "pnpm --config.* ignored (B5)" "SCRIPTS-BACK" '"    if tool == \"pnpm\":  # --config"' '"    if False:  # --config"'
py_mutant "a cleared environment still counts (B5)" "SCRIPTS-BACK" '"        if cleared:\n"' '"        if False:\n"'
py_mutant "wrapped commands not judged (M1)" "WRAPPER" '"    for words in wrapped_commands(toks):"' '"    for words in []:"'

# Independent review of 5dcdbd7, again at least one per finding.
py_mutant "packages named through xargs ignored (2nd, 1)" "XARGS" '"names.append((\"packages named through xargs\", \"\"))"' '"pass"'
py_mutant "a runner fed by xargs ignored (2nd, 1)" "XARGS" '"        if calls and (not marks or into_call) or not given and not calls or filled:"' '"        if False:"'
py_mutant "a subcommand fed by xargs ignored (2nd, 1)" "XARGS" '"if \"--xargs\" in assigns and toks[0] != \"claude\" and"' '"if False and"'
py_mutant "go run module@version allowed (2nd, 2)" "REMOTE-RUN" '"if \"@\" in t and not t.startswith((\".\", \"/\")):"' '"if False:"'
py_mutant "uv run with a URL allowed (2nd, 2)" "REMOTE-RUN" '"if prefix == [\"uv\", \"run\"] and any("' '"if False and any("'
py_mutant "an option hides the second subcommand word (2nd, 3)" "SUB-FLAG" '"more, j = leading_options(rest, 0,"' '"more, j = [], 0 and ("'
py_mutant "gh repo remotes not checked (2nd, 4)" "GH-REMOTE" '"if toks[0] == \"gh\":\n        check_gh"' '"if False:\n        check_gh"'
py_mutant "a heredoc script run later not judged (2nd, 5)" "HEREDOC-RUN" '"if may_run(head, everything):"' '"if False:"'
py_mutant "every heredoc judged as commands (2nd, 5)" "HEREDOC-RUN" '"if may_run(head, everything):"' '"if True:"'
py_mutant "bun add --trust runs no scripts (2nd, 6)" "TRUST" '"trusts = prefix == [\"bun\", \"add\"] and"' '"trusts = False and"'
py_mutant "one name rule for every ecosystem (2nd, 7)" "NAMES" '"if eco in (\"\", \"pypi\"):"' '"if True:"'
py_mutant "a copy into a directory not seen (2nd, 8)" "COPY" '"out += [f for f in (dest + \"/\" +"' '"out += [] and [f for f in (dest + \"/\" +"'
py_mutant "option values read as packages (2nd, 9)" "PROSE" '"\"--omit\", \"--include\", "' '""'
py_mutant "a loop that runs a substitution counts as reading (2nd, 9)" "READ" '" and not nested and not assigns and"' '" and not assigns and"'
# Exact-head review of d566bcc (US-272).
py_mutant "git grep -O counts as a read (US-272 review)" "POLICY-READ-LOOP" '"if re.match(r\"^-[A-Za-z]*O\", t):"' '"if False:"'
py_mutant "git grep --op= counts as a read (US-272 re-review)" "POLICY-READ-LOOP" '"if len(opt) >= 2 and \"open-files-in-pager\".startswith(opt):"' '"if False:"'
py_mutant "an excluded name may still be offered (US-272 review)" "L2-LICENCE" '"    for name in excluded:"' '"    for name in []:"'
py_mutant "Excluded: none hides the option after it (US-272 review)" "L2-LICENCE" '"if (none.group(1) or \"\").strip():"' '"if False:"'
py_mutant "a bulleted Excluded line is an option (US-272 review)" "L2-LICENCE" '"^(?:[-*+>#]+\\s*)*[*_]*Excluded"' '"^[*_]*Excluded"'
py_mutant "section 10 prose is not an option (US-272 re-review)" "L2-LICENCE" '"not (n == 10 or OPTION_LINE.match(s) or cont)"' '"not (OPTION_LINE.match(s) or cont)"'
py_mutant "a mention of an excluded name is an offer (US-272 re-review)" "L2-LICENCE" '"if word.search(option_label(line)):"' '"if word.search(line):"'
py_mutant "non-SSPL names a prohibited licence (US-272 re-review)" "L2-LICENCE" '"(?<!non-)(?<!non )"' '""'
py_mutant "a policy licence without its version (US-272 re-review)" "L2-LICENCE" '"r\"[\\s_-]*v?%s(?:\\.0)*(?![\\d.]*\\d)\" % re.escape(ver)"' '"r\"(?:[\\s_-]*v?%s)?\" % re.escape(ver)"'

# Third review, of 1b781f5.
py_mutant "a program reading <(...) not judged (3rd, H1)" "HEREDOC-RUN" '"\"/dev/fd/63\" in toks + [t for _, t in redirs]"' '"False"'
py_mutant "file names compared as raw text (3rd, M2)" "HEREDOC-RUN" '"        words = [w for _, toks, redirs in p for w in toks + [t for _, t in redirs]] + [text for text, _, _ in p]"' '"        words = [text for text, _, _ in p]"'
py_mutant "copies not followed (3rd, M3)" "HEREDOC-RUN" '"    while True:  # copies"' '"    while False:  # copies"'
py_mutant "a document read by any command judged (3rd, M3)" "HEREDOC-RUN" '"for b in bases - docs - data):\n            return True"' '"for b in bases - data):\n            return True"'
py_mutant "an option's dash taken for a recipe mark (3rd, M1)" "HEREDOC-RUN" '"out.append(line if goes_on else re.sub("' '"out.append(re.sub("'
py_mutant "npm given directory options it lacks (3rd, H2)" "SUB-FLAG" '"{t: (\"--prefix\", \"-C\") for t in NODE_TOOLS}"' '"{t: (\"--prefix\", \"-C\", \"--dir\", \"--cwd\") for t in NODE_TOOLS}"'
py_mutant "go --flag not read as -flag (3rd, H3)" "REMOTE-RUN" '"        rest = [re.sub(r\"^--(?=\\w)\", \"-\", t) for t in rest]"' '"        pass"'
py_mutant "uv run options searched twice only (3rd, H3)" "REMOTE-RUN" '" or SWITCH.match(before):"' '" or SWITCH.match(before) or len(out) > 1:"'
py_mutant "an xargs placeholder as subcommand ignored (3rd, H3)" "XARGS" '"    marks = [a.partition(\"=\")[2] for a in assigns if"' '"    marks = [a for a in [] if"'
py_mutant "npm exec -c fed by xargs ignored (3rd, H3)" "XARGS" '"if calls and (not marks or into_call) or not given and not calls or filled:"' '"if not given and not calls or filled:"'
py_mutant "a branch name read as a path (3rd, M3)" "PROSE" '"    if sub in (\"branch\", \"switch\", \"push\"):  # these take no paths, but"' '"    if False:  # these take no paths, but"'

# Fourth review, of 610a02c.
py_mutant "a document run by its own name ignored (4th, H1)" "HEREDOC-RUN" '"        if may_be_stored(c[0], marks, names, command=True):"' '"        if False:"'
py_mutant "a document run behind a wrapper ignored (4th, H1)" "HEREDOC-RUN" '"for c in commands_in(toks) + [c for c in shell_calls(toks)"' '"for c in [toks] + [c for c in shell_calls(toks)"'
py_mutant "a placeholder as the runner's package ignored (4th, H2)" "XARGS" '"if calls and (not marks or into_call) or not given and not calls or filled:"' '"if calls and (not marks or into_call) or not given and not calls:"'
py_mutant "programs git push starts ignored (4th, M1)" "PROSE" '"if \"::\" in t or any("' '"if False and any("'
py_mutant "one option list for every Node tool (4th, M3)" "SUB-FLAG" '"    common = NODE_VALUE_FLAGS.get(toks[0], {\"--registry\"}) if eco == \"npm\" else VALUE_FLAGS_COMMON"' '"    common = VALUE_FLAGS_COMMON"'

# Fifth review, of 29a270f.
py_mutant "only a plain shell counts as reading code (5th, H1)" "HEREDOC-RUN" '"if any(reads_code(toks) and not opens(redirs)"' '"if any(toks and toks[0] in SHELLS and reads_code(toks) and not opens(redirs)"'
py_mutant "stored text given to a shell in a container ignored (5th, H1)" "HEREDOC-RUN" '"            return True  # docker exec app sh -c"' '"            pass  # docker exec app sh -c"'
py_mutant "a file that find or xargs fills in ignored (5th, H1)" "HEREDOC-RUN" '"            marks = [\"{}\", \"{.}\", "' '"            marks = [] and [\"{}\", \"{.}\", "'
py_mutant "a version check counts as reading code (5th, H1)" "HEREDOC-RUN" '"([\"--version\"], [\"--help\"], [\"-V\"], [\"-VV\"], [\"-h\"]) or"' '"([],) or"'
py_mutant "git settings that name a program ignored (5th, M1)" "PROSE" '"on_policy(spelled + settings)"' '"on_policy(spelled)"'
# "a pager setting on a reading git call ignored (5th, M1)" is no longer a mutant: since the
# quiet-reader check, any git -c value other than core.pager=cat or a plain lowercase colour or
# quotepath value counts as starting a program, and such a value can't name the policy, so
# dropping `and not on_policy(settings)` changes no decision. The clause stays as a second line.
py_mutant "every placeholder in npm exec -c denied (5th, M2)" "XARGS" '"into_call = any("' '"into_call = True or any("'

# Sixth review, of b5b23d1.
py_mutant "a test run counts as reading code (6th, H1)" "HEREDOC-RUN" '" or c == \"node\" and \"--test\" in flags)"' '")"'
py_mutant "any word that names a shell counts (6th, H1)" "HEREDOC-RUN" '"in SHELLS and not option_value and"' '"in SHELLS and"'
py_mutant "a syntax check counts as running the file (6th, M1)" "HEREDOC-RUN" '"if c[0] not in SHELLS or runs_nothing(c):"' '"if c[0] not in SHELLS:"'
py_mutant "the names find looks for ignored (6th, M1)" "HEREDOC-RUN" '"not names or not limited or any(may_meet("' '"True or any(may_meet("'
py_mutant "a folder named before a semicolon ignored (6th, L)" "PROSE" '"for w in [v] + re.split("' '"for w in [v] + 0 * re.split("'

# Seventh review, of 554178f.
py_mutant "a download excused by the shell own -n (7th, H1)" "REMOTE-RUN" '"return \"code-from-stdin\" if shell_code(toks)[0] == \"stdin\" else None"' '"return \"code-from-stdin\" if shell_code(toks)[0] == \"stdin\" and not runs_nothing(toks) else None"'
py_mutant "arguments of the script taken for those of its program (7th, H2)" "HEREDOC-RUN" '"lambda w: w.startswith(\"-\") and w not in (\"-\", \"--\"), toks[1:]"' '"lambda w: True, toks[1:]"'
py_mutant "a variable that this call sets not followed (7th, M1)" "HEREDOC-RUN" '"    found = values(said, m.group(1) or m.group(3))"' '"    found = (OUTSIDE,)"'
py_mutant "the other branches of a find ignored (7th, M1)" "HEREDOC-RUN" '"{\"!\", \"-not\", \"-o\", \"-or\", \",\", \"-prune\"}"' '"{\"!\"}"'
py_mutant "what a nested shell reads ignored (7th, M1)" "HEREDOC-RUN" '"unsure and reads_code(toks) or any("' '"any("'
py_mutant "every variable taken for a stored file (7th, M2)" "HEREDOC-RUN" '"            if command and w == OUTSIDE:"' '"            if False:"'
py_mutant "a shell named by a variable ignored (7th)" "HEREDOC-RUN" '"if c[0] in SHELLS or re.match(r\"^\\$\\{?(shell|bash)\\b\", c[0])]"' '"if c[0] in SHELLS]"'
py_mutant "shell code given to su, trap or npm exec ignored (7th)" "HEREDOC-RUN" '"    out += [[\"sh\", \"-c\", body] for body in code]"' '"    pass"'

# Eighth review, of 203a962.
py_mutant "a tool list of an assistant taken for a shell (8th, H1)" "HEREDOC-RUN" '"if toks[0] in ASSISTANTS and not {\"mcp\", \"sandbox\"} & set(toks):"' '"if False:"'
py_mutant "a variable in the stored file name not filled in (8th, H2)" "HEREDOC-RUN" '"in known) else known"' '"in known) else [f]"'
py_mutant "a default given to a variable ignored (8th, M1)" "HEREDOC-RUN" '"r\"\\$\\{%s:?=|\\b(?:read|"' '"r\"\\$\\{%s:::|\\b(?:read|"'
py_mutant "a copy of the variable that holds the text ignored (8th, M2)" "HEREDOC-RUN" '"        names |= {name for name, uses in sets if uses & names}"' '"        pass"'
py_mutant "the names a find looks for applied to every word (8th, M2)" "HEREDOC-RUN" '"not names or not limited or any(may_meet("' '"not names or any(may_meet("'
py_mutant "braces not read as a list of names (8th)" "HEREDOC-RUN" '"    while len(words) < 100:"' '"    while False:"'

# Ninth review, of 1d631fc.
py_mutant "a command held in a variable not written out (9th, H1)" "HEREDOC-RUN" '"    everything = filled_pipes(everything, said)"' '"    pass"'
py_mutant "the output of a command hides the fixed name after it (9th, H1)" "HEREDOC-RUN" '"        out.append(re.sub(r\"\\$\\([^()]*\\)\", FILLED, v))"' '"        out.append(v)"'
py_mutant "a variable name in capitals taken for a word (9th, M1)" "HEREDOC-RUN" '"    name = used.pop() if len(used) == 1 else name"' '"    name = name"'
py_mutant "a list read by a while loop not followed (9th, M1)" "HEREDOC-RUN" '"        names = listed_names(p[0][1]) if loop and not read_again else []"' '"        names = []"'
py_mutant "a git listing of a folder taken for file names (9th, L)" "HEREDOC-RUN" '"and all(\"*\" in n and"' '"and all(True or"'
py_mutant "a shell found by command -v not read as the shell (9th, M2)" "HEREDOC-RUN" '"        if found:  # $(command -v sh) file"' '"        if False:"'
py_mutant "a program that can start another taken for one that shows text (9th, L)" "HEREDOC-RUN" '"toks and toks[0] not in SHOWS for p"' '"toks and toks[0] not in NEVER_RUN for p"'
py_mutant "an assignment read as a command (9th)" "HEREDOC-RUN" '"        if only_sets and not"' '"        if False and not"'

# Tenth review, of a60dbda.
py_mutant "what a group or loop writes to a file ignored (10th, H1)" "HEREDOC-RUN" '"        if any(not toks or toks[0] in groups for _, toks, _ in p):"' '"        if False:"'
py_mutant "files that git leaves out taken for those it lists (10th, M2)" "HEREDOC-RUN" '"if not w.startswith((\"-\", \":!\", \":^\", \":(exclude)\"))"' '"if not w.startswith(\"-\")"'
py_mutant "the name of a container taken for what its shell reads (10th, M3)" "HEREDOC-RUN" '"for w in (t if t is not toks else [])"' '"for w in (t if True else [])"'
py_mutant "a shell among several values of a variable ignored (10th, L)" "HEREDOC-RUN" '"                shells = [w for w in one if"' '"                shells = [w for w in [] if"'
py_mutant "a loop fed from a file taken to read the pipe (10th)" "HEREDOC-RUN" '"if loop and not read_again else []"' '"if loop else []"'
py_mutant "a copy made through a glob or a variable not followed (10th)" "HEREDOC-RUN" '"unsure or any(may_meet(x, b) for x in shapes for b in shaped)"' '"unsure"'
py_mutant "what a function writes to a file ignored (10th)" "HEREDOC-RUN" '"    groups |= {p[0][1][0] for"' '"    _ = {p[0][1][0] for"'
py_mutant "a copy made in bash -c not followed (10th)" "HEREDOC-RUN" '"if toks and toks[0] in SHELLS and shell_code(toks)[0] == \"code\""' '"if False"'
py_mutant "a name in an earlier command not held against a later group (11th)" "HEREDOC-RUN" '"moves.append((list(before), set(shown), unsure, targets, True))"' '"pass"'
py_mutant "a possible copy not judged when it is run (11th)" "HEREDOC-RUN" '"    loose = {base(f) for f in loose} - bases - {\"\"}"' '"    loose = set()"'
py_mutant "a document named earlier taken for what a later group prints (12th, H1)" "HEREDOC-RUN" '"            if not group and any(names_file(b, words) for b in new):"' '"            if any(names_file(b, words) for b in new):"'
py_mutant "a git hook that may hold the text ignored (12th, M1)" "HEREDOC-RUN" '" or hooks and any(toks[0] == \"git\" for _, toks in risky):"' '":"'
py_mutant "exec > file ignored (12th, M2)" "HEREDOC-RUN" '"if re.match(r\"^\\W*exec\\b\", p[0][0]):"' '"if False:"'
py_mutant "a possible copy run by its own interpreter ignored (12th, M3)" "HEREDOC-RUN" '" - {\"\"} | CODE_EXT}"' '" - {\"\"}}"'
py_mutant "a name made from a stored file name not followed (12th)" "HEREDOC-RUN" '"    for b in loose & set(built):"' '"    for b in set():"'
py_mutant "text read into a variable and written out not followed (12th)" "HEREDOC-RUN" '"        if inside and targets:"' '"        if False:"'
py_mutant "a hooks folder set with core.hooksPath ignored (12th)" "HEREDOC-RUN" '"anywhere = any(re.search(r\"core"' '"anywhere = False and any(re.search(r\"core"'
py_mutant "any file in a hooks folder taken for a git hook (13th, H1)" "HEREDOC-RUN" '"return any(may_meet(shape, (hook,)) for hook in GIT_HOOKS)"' '"return True"'
py_mutant "a name in a folder only known at run time not followed (13th, H2)" "HEREDOC-RUN" '"for w in spellings(said, base(built.get(b, b))) for shape"' '"for w in () for shape"'
py_mutant "a loop that copies line by line not followed (13th, M2)" "HEREDOC-RUN" '"for _, t in redirs] + looped)"' '"for _, t in redirs])"'
py_mutant 'text passed from one variable to another not followed (13th, M3)' 'HEREDOC-RUN' '"            if new:\n"' '"            if False:\n"'
py_mutant "a name changed in an unknown way taken for harmless (14th)" "HEREDOC-RUN" '"        return {\"*\"}"' '"        return {name}"'
py_mutant "a replaced part of a name not followed (14th)" "HEREDOC-RUN" '"    for old, new in swaps:"' '"    for old, new in []:"'
py_mutant "a loop over a listing not followed (14th)" "HEREDOC-RUN" '"elif toks[:1] == [\"for\"] and re.search("' '"elif False and re.search("'
py_mutant "a name built without quotes cut off (14th)" "HEREDOC-RUN" '"bash_write_targets(joined(toks) or"' '"bash_write_targets(toks or"'
py_mutant "a hook copied by the name of its folder ignored (15th, H1)" "HEREDOC-RUN" '"    hooks = anywhere or any(HOOKS_DIR.search(w)"' '"    hooks = anywhere or False and any(HOOKS_DIR.search(w)"'
py_mutant "a command that only supplies the folder held against the name (15th, H2)" "HEREDOC-RUN" '" else \"x\", how)"' '" else m.group(0), how)"'
py_mutant "a name computed in a hooks folder taken for any hook (16th, H1)" "HEREDOC-RUN" '" - named - literal for f in into)"' '" for f in into)"'
py_mutant "a hook put there from inside the hooks folder ignored (16th, H2)" "HEREDOC-RUN" '"COPIES | {\"cd\", \"pushd\", "' '"COPIES | {"'
py_mutant "a runner judged by every folder it might be in (17th, H3 and H4)" "TARGET-RUNNER" '"dirs = target_dirs(toks, assigns, scan.course, runner=True"' '"dirs = target_dirs(toks, assigns, scan.dirs, runner=True"'
py_mutant "a cd outlives its subshell for a runner (17th)" "TARGET-RUNNER" '"closed, group = True, group[:-1]"' '"closed = True"'
py_mutant "a runner after a cd taken to be in the project (17th)" "TARGET-RUNNER" '"            row.append(start if course == [None] else course)"' '"            row.append(start)"'
py_mutant "a name only a variable holds taken for a hook (17th, H1)" "HEREDOC-RUN" '"any(a_hook(s) for s in stored if any(s))"' '"any(map(a_hook, stored))"'
py_mutant "a hooks folder written with a trailing dot ignored (17th, H2)" "HEREDOC-RUN" '")[. ]*(?:[\\\\/]+\\.?)*$\", re.I)"' '")[. ]*[\\\\/]*$\", re.I)"'

# Follow-up to the final review of 80515ae (MEDIUM 1-3).
py_mutant "a cd in one part of a longer pipeline ignored (M1)" "TARGET-RUNNER" '"if moves and (len(parsed) == 1 or len(g) > len(group)):"' '"if moves and len(parsed) == 1:"'
py_mutant "a case pattern read as a command (M1)" "TARGET-RUNNER" '"        if c == \")\" and in_pattern():"' '"        if c == \")\" and False:"'
py_mutant "find -execdir judged where the text starts (M1)" "TARGET-RUNNER" '" if t in (\"-execdir\", \"-okdir\") else (scan.dirs, scan.course))"' '" if False else (scan.dirs, scan.course))"'
py_mutant "a runner folder option the text doesn't settle taken for anywhere (M3)" "TARGET-RUNNER" '"runner=True, unknown=scan.start, said"' '"runner=True, said"'

# Review of f212893.
py_mutant "every heredoc on a line read where the first << stands (f212893, H2)" "TARGET-RUNNER" '"                scan.course = spots[k] if len(spots) == len(docs) else any_spot"' '"                scan.course = spots[0] if spots else any_spot"'
py_mutant "a heredoc body judged without the cds on earlier lines (f212893, H1)" "TARGET-RUNNER" '"for _ in re.findall(re.escape(OP) + r\"<<(?!<)\", t)]"' '"for _ in re.findall(re.escape(OP) + r\"<<(?!<)\", t)][:0]"'
py_mutant "a folder variable the call sets taken for one the environment sets (f212893)" "TARGET-RUNNER" '"    if not said or not named or"' '"    if True or not named or"'
py_mutant "a folder the call sets in a way the guard can't follow taken for the start (f212893)" "TARGET-RUNNER" '"        out.append(STRICT if FILLED in w else"' '"        out.append(None if FILLED in w else"'
py_mutant "a quoted core.hooksPath ignored (f212893, M)" "HEREDOC-RUN" '"for text, toks, _ in commands for line in (text, \" \".join(toks)))"' '"for text, toks, _ in commands for line in (text,))"'
py_mutant "a case pattern after ;; read as a command (f212893, L)" "TARGET-RUNNER" '"            flush_pipe()\n            pattern = True"' '"            flush_pipe()\n            pattern = False"'

# Review of 44614fd.
py_mutant "an unfollowable place forgotten by a later eval cd (44614fd, M)" "TARGET-RUNNER" '"                    else [STRICT] if d == STRICT else [None])))"' '"                    else [None])))"'
py_mutant "an unfollowable place forgotten by popd (44614fd, M)" "TARGET-RUNNER" '"[STRICT] if base == STRICT else [None]"' '"[None]"'

# Review of 8109119.
py_mutant "a folder form the guard doesn't fill in taken for this project (8109119, M)" "TARGET-RUNNER" '"        return [STRICT]  # ${d%/*} of a d the text sets"' '"        return [None]  # ${d%/*} of a d the text sets"'
py_mutant "an absolute folder with an unknown tail taken for this project (8109119, M)" "TARGET-RUNNER" '"        return [STRICT if said and not found and re.match("' '"        return [None if said and not found and re.match("'

# Review of 183b96d.
py_mutant "an unfollowable place forgotten by a later folder option (183b96d, M)" "TARGET-RUNNER" '"unknown, keep=bool(said))"' '"unknown)"'
py_mutant "an unfollowable place forgotten under find -execdir (183b96d, M)" "TARGET-RUNNER" '"scan.start, keep=True)"' '"scan.start)"'
py_mutant "a relative glob loop taken for a place outside the project (183b96d, M)" "TARGET-RUNNER" '"                   or glob_folder(base, w, said) or (STRICT"' '"                   or (STRICT"'
py_mutant "a cd after an unfollowable one taken for this project (183b96d, M)" "TARGET-RUNNER" '"    if base == STRICT:\n        return [STRICT]\n    named"' '"    if False:\n        return [STRICT]\n    named"'
py_mutant "an absolute cd after an unfollowable one left unknown (183b96d, M)" "TARGET-RUNNER" '"moves_to(toks, assigns, start[0] if full else d, powershell, said)"' '"moves_to(toks, assigns, d, powershell, said)"'
py_mutant "a dot glob that may match .. taken to stay in its folder (33193af, M)" "TARGET-RUNNER" '"re.search(r\"(^|/)[.\\[]\", word[word.rfind(\"/\", 0, m.start()) + 1:])"' '"False"'
py_mutant "a { } part of a pipeline not taken for a group (US-189 follow-up)" "TARGET-RUNNER" '"            if piped:  # echo | { cd /"' '"            if False:  # echo | { cd /"'
py_mutant "a cd in a piped { } group dropped after it, as bash does but zsh does not (US-189 follow-up)" "TARGET-RUNNER" '"                    if g[n - 1] not in state.get(\"braced\", ()):"' '"                    if True:"'
py_mutant "a hooks folder in another letter case not taken for one (US-189 follow-up)" "HEREDOC-RUN" '", re.I)  # macOS and Windows"' '")  # macOS and Windows"'
py_mutant "a hooks folder with a trailing dot or space not taken for one (US-189 follow-up)" "HEREDOC-RUN" '"_)?)[. ]*(?:"' '"_)?)(?:"'
py_mutant "husky's own _ folder not taken for a hooks folder (US-189 follow-up)" "HEREDOC-RUN" '"\\.husky(?:[\\\\/]+_)?)"' '"\\.husky)"'
py_mutant "a ( group opened after a pipe taken to end the pipeline at its newline (US-189 follow-up)" "REMOTE-RUN" '"            group += (opened,)\n            i += 1\n            continue\n        if c == \")\":"' '"            group, piped = group + (opened,), False\n            i += 1\n            continue\n        if c == \")\":"'
# Port of PR 55 (read loops, finds) and PR 58 (readers that start a program) onto the US-272 loop check.
py_mutant "a command outside the harmless list counts as inert (LOOP)" "LOOP" '"or private and harmless(text))"' '"or private)"'
py_mutant "any program's version check counts as harmless (LOOP)" "LOOP" '"(?:python3|node|git) --version"' '"[a-z.]+ --version"'
py_mutant "a harmless form under a prefix word counts as harmless (LOOP)" "LOOP" '"return bool(INERT_FORM.fullmatch(text.strip()))"' '"return bool(INERT_FORM.search(text.strip()))"'
below_steady "sort with a compress program counts as a sink (FIND)" "FIND" '"-[^-]*[oT]|--(o|c|t)"' '"-[^-]*[oT]|--(o|t)"'
below_steady "any loop variable name counts as conventional (LOOP)" "LOOP" '"private = all(name in LOOP_NAMES for _, _, (_, _, toks"' '"private = all(True for _, _, (_, _, toks"'
# The second reading decodes $'...' and finds these commands too, so this control and the next one about $'...' switch it off as well.
below_steady "a find written with ANSI-C quotes is read as decoded (FIND)" "FIND" '"exact = not re.search(", "    if again != typed or escaped:", "    if escaped or first and ("' '"exact = True or re.search(", "    if again != typed:", "    if first and ("'
py_mutant "any find option counts as reading (FIND)" "FIND" '"if not value and word.startswith(\"-\") and word not in FIND_READS | FIND_VALUE_OPTS:"' '"if False:"'
py_mutant "a find word the shell expands counts as written (FIND)" "FIND" '"elif FIND_EXPANDS.search(raw):"' '"elif False:"'
below_steady "a find next to a filter or a program-running reader counts as reading (FIND)" "FIND" '"toks[0] in FIND_SINKS and not assigns"' '"toks[0] in FIND_SINKS | FILTERS | READ_ONLY_CMDS and not assigns"'
below_steady "a find fed words by xargs counts as reading (FIND)" "FIND" '"return False  # an xargs adds words to it"' '"pass  # an xargs adds words to it"'
py_mutant "time -o's file is not counted as written (PROGRAM)" "PROGRAM" '"assigns.append(\"--writes=\" +"' '"assigns.append(\"--ignored=\" +"'
py_mutant "time --format's value read as the command (PROGRAM)" "PROGRAM" '"            if word == \"time\" and re.match(r\"^--f\", flag):"' '"            if False:"'
py_mutant "git --attr-source's value read as the subcommand (PROGRAM)" "PROGRAM" '"                                  \"--attr-source\") else 1"' '"                                  \"--x\") else 1"'
below_steady "a filter that starts a program keeps a pipe read-only (PROGRAM)" "PROGRAM" '"validates(toks)) and quiet(toks, assigns)"' '"validates(toks))"'
py_mutant "awk system() counts as a plain filter (PROGRAM)" "PROGRAM" '"\\bsystem\\b|\\bgetline\\b|"' '"\\bgetline\\b|"'
py_mutant "an awk print redirect counts as a plain filter (PROGRAM)" "PROGRAM" '"    return bool(m) and \">\" in prog[m.end():]"' '"    return False"'
py_mutant "any sed script counts as print-only (PROGRAM)" "PROGRAM" '"all(SED_SAFE.match(part.strip())"' '"all(True or SED_SAFE.match(part.strip())"'
py_mutant "any environment on a reader counts as quiet (PROGRAM)" "PROGRAM" '"return all(SAFE_ENV.match(a) for a in assigns) and"' '"return"'
py_mutant "any sed option counts as quiet (PROGRAM)" "PROGRAM" '"                if not SED_OPTS.match(a):"' '"                if False:"'
py_mutant "any awk option counts as quiet (PROGRAM)" "PROGRAM" '"                return True  # -f, -e, --source"' '"                pass  # -f, -e, --source"'
py_mutant "a program-starting reader in a loop counts as reading (PROGRAM)" "PROGRAM" '"                not runs_program(toks) or private and harmless(text))"' '"                True or private and harmless(text))"'
py_mutant "any less option counts as quiet (PROGRAM)" "PROGRAM" '"\"less\": re.compile(r\"^-[RSNFXrnimeEJKsw]+$\"),"' '"\"less\": re.compile(r\".\"),"'
py_mutant "ag --pager counts as quiet (PROGRAM)" "PROGRAM" '"return any(re.match(r\"^--pag\", a) for a in args)"' '"return False"'
py_mutant "git's --ext-diff and --output count as quiet (PROGRAM)" "PROGRAM" '"            any(re.match(r\"^(--ext(-|=|$)|--ou(t(p(ut?)?)?)?(=|$))\", a) for a in args)"' '"            False"'
py_mutant "git -c with any value counts as quiet (PROGRAM)" "PROGRAM" '"                if not re.match(r\"^(core"' '"                if False and not re.match(r\"^(core"'
py_mutant "git's pager and exec-path options count as quiet (PROGRAM)" "PROGRAM" '"            if re.match(r\"^(--config-env|-p$|--paginate$|--exec-path)\", args[i]):"' '"            if False:"'
below_steady "a command after a loop over any variable name counts as reading (LOOP)" "LOOP" '"if private and after is not None"' '"if after is not None"'
py_mutant "a program-starting reader after a loop counts as reading (PROGRAM)" "PROGRAM" '"        return not runs_program(toks)"' '"        return True"'
py_mutant "validate-decision reads a flag before the file as the file (US-272)" "APPROVED-FIXTURE" '"else _read_status(files[0])"' '"else _read_status(argv[1])"'
py_mutant "a record's integrity entry for name==version is not matched (US-272)" "APPROVED-FIXTURE" '"n, v = who.split(\"==\", 1)"' '"n, v = who, \"\""'
py_mutant "an extra of an approved pip package counts as approved (US-272)" "APPROVED-FIXTURE" '"    if extras:  # an extra"' '"    if False:  # an extra"'
py_mutant "an approval whose paths are ** covers no install directory (US-189)" "APPROVED-FIXTURE" '"        if g in (\"**\", \"*\", \".\", \"./\", \"/\") or fnmatch.fnmatch(where, g):"' '"        if fnmatch.fnmatch(where, g) and g != \"**\":"'
py_mutant "an approval's paths cover every install directory (US-189 F12 fixture)" "F12-STUB an install outside the approved paths" '"        if g in (\"**\", \"*\", \".\", \"./\", \"/\") or fnmatch.fnmatch(where, g):"' '"        if True:"'
py_mutant "a record's integrity entry for name==version is not matched (US-189 F12 fixture)" "F12-STUB the approved pin passes" '"n, v = who.split(\"==\", 1)"' '"n, v = who, \"\""'
# A policy read and what else its line does: one control for each part of the allow-list (US-286).
py_mutant "a policy read ignores what else is on the line (US-286)" "POLICY-STATE" "$STEADY_USE" '"    if False:"'
py_mutant "a command's own text decides only that command (US-286)" "POLICY-STATE (alias|path assign|hash -p)" '"settled = scan.steady = scan.steady and all(calm[i:rounds.get(i, i) + 1])"' '"settled = scan.steady"'
py_mutant "a definition or arithmetic after a word is not noticed (US-286)" "POLICY-STATE review 2: (function|arith chain)" '"i not in state[\"odd\"] and all(steady"' '"all(steady"'
py_mutant "a character spelled by its number is not noticed (US-286)" "POLICY-STATE review: (rg ansi|yq inplace ansi)" '("                    odd.add(len(pipelines))\n                cur.append(\"\u0027%s\u0027\"", "    if again != typed or escaped:", "    if escaped or first and (")' '("                    pass\n                cur.append(\"\u0027%s\u0027\"", "    if again != typed:", "    if first and (")'
py_mutant "a heredoc body's expansions are not checked (US-286)" "POLICY-STATE (heredoc expansion|review: heredoc subst)" '"        if quoted:\n            continue\n        body = body.replace"' '"        if True:\n            continue\n        body = body.replace"'
py_mutant "a nested body starts clean (US-286)" "POLICY-STATE (eval body|substitution inherits|bash -c after)" '"    scan.steady = outer_steady and not built and (powershell"' '"    scan.steady = not built and (powershell"'
py_mutant "a loop is judged in order only (US-286)" "POLICY-STATE (loop sets later|review: while. loop)" '"    rounds = {} if powershell else loop_rounds(pipes)"' '"    rounds = {}"'
py_mutant "everything after a loop counts as part of it (US-286)" "POLICY-STATE review: loop after read" '"    rounds = {} if powershell else loop_rounds(pipes)"' '"    rounds = {i: len(pipes) for i in range(len(pipes))}"'
py_mutant "any assignment may stand before a policy read (US-286)" "POLICY-STATE (lessopen assign|path assign)" '"SAFE_ENV.match(a) or a.partition(\"=\")[0] in STEADY_NAMES for a in assigns"' '"True for a in assigns"'
py_mutant "COLUMNS and LINES may hold arithmetic (US-286)" "POLICY-STATE review: zsh (COLUMNS|LINES)" '"^(COLUMNS|LINES)=\\d*$"' '"^(COLUMNS|LINES)="'
py_mutant "any loop variable may stand before a policy read (US-286)" "POLICY-STATE for (PATH|path)" '"all(name in LOOP_NAMES for name in args[:args.index(\"in\")]) and"' '"True and"'
py_mutant "read may set any variable (US-286)" "POLICY-STATE read" '"all(a == \"-r\" or a in LOOP_NAMES for a in args)"' '"True"'
py_mutant "export may set any variable (US-286)" "POLICY-STATE (lessopen export|builtin export)" '"all(SAFE_ENV.match(a) for a in args) and not any(splits"' '"not any(splits"'
py_mutant "an unknown command counts as harmless (US-286)" "POLICY-STATE (alias|vared|trap|emulate)" '"or reads_only(toks, text) or harmless(text)\n\n\ndef steady_line"' '"or True\n\n\ndef steady_line"'
py_mutant "a child shell may run anything (US-286)" "POLICY-STATE (stdin shell|review: bash (rcfile|script -c))" '"        if cmd != \"eval\" and (len(args) != 2 or"' '"        if cmd != \"eval\":\n            return True\n        if False and (len(args) != 2 or"'
py_mutant "eval counts as harmless (US-286)" "POLICY-STATE eval sets" '"        return steady_line(\" \".join(args) if cmd == \"eval\" else args[1], depth + 1)"' '"        return True"'
py_mutant "a body may still expand when it is judged (US-286)" "POLICY-STATE review: (eval inject|sh -c inject)" '"        if any(re.search(r\"[$`]|^\\{\", w) for w, _ in words):\n            return False\n        if cmd in (\"pwsh\""' '"        if cmd in (\"pwsh\""'
py_mutant "a reader's option may come from an expansion (US-286)" "POLICY-STATE (option in|option from|review: (rg|git|sort) split)" '"    return splits and word not in (\"$?\", \"$#\") or bool("' '"    return False and bool("'
py_mutant "a filter's program may come from an expansion (US-286)" "POLICY-STATE (awk program|sed program)" '"    if cmd in PROGRAM_WORD and (any("' '"    if False and (any("'
py_mutant "backslashes may spell an option (US-286)" "POLICY-STATE review: (rg backslashes|git backslash|yq inplace backslash)" '("    return not any(WINPATH.match(w) and re.match", "    if escaped or first and (")' '("    return True or not any(WINPATH.match(w) and re.match", "    if escaped or False and (")'
py_mutant "a redirect may name a variable (US-286)" "POLICY-STATE review: bash .PATH" '"re.search(r\"\\{[^\\s{}]+\\}\\s*%s?[<>]\" % re.escape(OP), bare)"' '"False"'
py_mutant "printf -v and %d count as printing (US-286)" "POLICY-STATE (printf|review: printf)" '"        return bool(args) and args[0][:1] not in"' '"        return True or bool(args) and args[0][:1] not in"'
py_mutant "a numeric test counts as a plain test (US-286)" "POLICY-STATE (numeric test|test -v|review: zsh -t)" '"        return steady_test(cmd, args, words)"' '"        return True"'
py_mutant "break takes any argument (US-286)" "POLICY-STATE review: zsh break" '"        return all(re.match(r\"^(\\d+|\\$\\?)$\", a) for a in args)"' '"        return True"'
py_mutant "a prefix option's value is taken for the command (US-286)" "POLICY-STATE (prefix|review: sudo abbrev)" '"                name = next((f for f in sorted(takes_value) if f.startswith(flag)), name)"' '"                pass"'
py_mutant "env -a and -P take no value (US-286)" "POLICY-STATE prefix env" '", \"-a\", \"--argv0\", \"-P\"}"' '"}"'
py_mutant "uniq and wait take any argument (US-286)" "POLICY-STATE (uniq writes|wait -p)" '"        return all(re.match(r\"-[^p]*$\", a) for a in args)"' '"        return True"'
py_mutant "the start of a sed is enough to read the policy" "POLICY-STATE sed read: glob at the end" '"SED_PRINTS.fullmatch(text)"' '"SED_PRINTS.match(text)"'
py_mutant "a sed in a nested shell reads as typed" "POLICY-STATE sed read: nested shell, plain" '"as_typed = not depth and "' '"as_typed = "'
py_mutant "a sed in PowerShell reads as typed" "POLICY-STATE PowerShell tool: plain sed" '"as_typed = not depth and not powershell"' '"as_typed = not depth"'
py_mutant "any word is a file name for a sed" "POLICY-STATE sed read: (glob|one-letter glob)" '"[\\w./][\\w./-]*|"' '"\\S+|"'
py_mutant "an odd space is a space to the shell too" "POLICY-STATE (odd space: no-break space before a comment|sed read: no-break space before a comment)" '"    if again != typed or escaped:"' '"    if escaped:"'
py_mutant "a carriage return is a space to the shell" "POLICY-STATE odd space: carriage return before a comment" '"[^\\S \\t\\n]|"' '"[^\\S \\t\\n\\r]|"'
py_mutant "the marker character is only dropped" "POLICY-STATE (odd space|sed read): marker character" '"[^\\S \\t\\n]|\" + OP"' '"[^\\S \\t\\n]\""'
py_mutant "the hook input is read in a Windows character set" "POLICY-STATE HOOK input is read as UTF-8" '"read().decode(\"utf-8\")"' '"read().decode(\"latin-1\")"'
py_mutant "Git's answers are read in a Windows character set" "POLICY-STATE HOOK input is read as UTF-8 in a folder" '"sys.getfilesystemencoding()"' '"\"latin-1\""'
py_mutant "a byte order mark hides a file's first line" "POLICY-BOM a policy file with a byte order mark is not malformed" '"no_mark(data.decode(\"utf-8\"))"' '"data.decode(\"utf-8\")"'
py_mutant "a byte order mark hides a record's first line on the base branch" "POLICY-BOM an approval with a byte order mark on the base" '"no_mark(text.decode(\"utf-8\"))"' '"text.decode(\"utf-8\")"'
py_mutant "a byte order mark hides what an edit writes" "POLICY-BOM (an approved state|a new package)" '"no_mark(ti.get(\"content\") or \"\")"' '"(ti.get(\"content\") or \"\")"'
py_mutant "a byte order mark hides what an edit changes" "POLICY-BOM (an edit that approves|a package an edit adds)" '"no_mark(old), no_mark(new)"' '"old, new"'
py_mutant "a byte order mark hides the validators' piped input" "POLICY-BOM a piped record" '"no_mark(sys.stdin.buffer.read().decode(\"utf-8\"))"' '"sys.stdin.buffer.read().decode(\"utf-8\")"'
py_mutant "a curly quote is a letter in PowerShell" "POLICY-STATE PowerShell tool: (low )?curly (double )?quote ends a string" '".translate(PS_CHARS)"' '""'
py_mutant "another dash starts no parameter in PowerShell" "POLICY-STATE HOOK a parameter after another dash" '"\"---\")"' '"\"\\u2013\\u2014\\u2015\")"'
py_mutant "another dash starts no switch of PowerShell itself" "POLICY-STATE HOOK a PowerShell switch after another dash" '"[-/\\u2013-\\u2015][-\\u2013-\\u2015]?([A-Za-z]*)"' '"[-/]-?([A-Za-z]*)"'
py_mutant "PowerShell itself takes only one dash" "POLICY-STATE HOOK a PowerShell switch after two dashes" '"\\u2015][-\\u2013-\\u2015]?([A-Za-z]*)"' '"\\u2015]([A-Za-z]*)"'
py_mutant "a short name of a PowerShell switch isn't known" "POLICY-STATE HOOK (code after a short|an encoded command after other PowerShell switches is seen: -(of|if|ea) )" '"name in PS_SHORT or"' '""'
py_mutant "a PowerShell switch counts as another one's value" "POLICY-STATE HOOK an encoded command after other PowerShell switches is seen: (-i|-in|--i|-ep)( |$)" '"        if not switch:"' '"        if True:"'
py_mutant "a command in quotes that starts with a dash is a PowerShell switch" "POLICY-STATE HOOK a command in quotes that starts with a dash" '"[\\s;|&]\", after"' '"[\\s;|&]\", \"\""'
py_mutant "the folder PowerShell starts in is ignored" "POLICY-STATE HOOK a (runner|binary) in (another|the) folder PowerShell starts in" '"        if folders:"' '"        if False:"'
py_mutant "an older rejection outlives a merged approval" "RENEWED an approval after a rejection counts for" '"if revokes and (os.path.basename(path), fm) not in merged:"' '"if revokes:"'
py_mutant "a changed rejection counts as the one on the base branch" "REJECT-LOCAL an earlier record changed" '"(os.path.basename(path), fm) not in merged"' '"os.path.basename(path) not in [n for n, _ in merged]"'
py_mutant "a local rejection is ignored" "(RENEWED (a copy|an approval in another)|REJECT-LOCAL a new rejection)" '"key not in withdrawn and not unread else"' '"not unread else"'
py_mutant "an edit takes back a rejection without a question" "REJECT-LOCAL (turning|taking|emptying)" '"                if lost:"' '"                if False:"'
py_mutant "any change to a rejection asks" "REJECT-LOCAL (a rejection may|the text below)" '"                if lost:"' '"                if revoked_by([(path, ofm)], today):"'
py_mutant "a rejection in another ecosystem holds a version change" "REJECT-LOCAL a version change isn't reported" '"for eco in ecosystems(fm)}"' '"for eco in {\"*\"}}"'
py_mutant "a rejection without an ecosystem holds no version change" "REJECT-LOCAL a version change is reported" '"{(norm(eco), key), (\"*\", key)}"' '"{(norm(eco), key)}"'
py_mutant "a version change of a rejected package passes" "POLICY-BOM a version change of a package (a local record|the base branch) rejects" '"not approval and not this & (revoked | rejected)"' '"not approval"'
py_mutant "a version change passes beside a record that can't be read" "POLICY-BOM no approval counts beside a record that can't be read: a version change" '"\"bump\" in flags and not approval"' '"\"bump\" in flags and not fm"'
py_mutant "an approval counts beside a record that can't be read" "POLICY-BOM no approval counts beside" '"key not in withdrawn and not unread else"' '"key not in withdrawn else"'
py_mutant "a local record that can't be read is ignored" "POLICY-BOM a local record that is not UTF-8" '"            unread.append(os.path.basename(p))"' '"            pass"'
py_mutant "preflight takes a file it can't read for an empty one" "POLICY-STATE HOOK preflight reports a (requirements.txt|compose.yml)" '"        if status != \"ok\":\n            findings"' '"        if False:\n            findings"'
py_mutant "brackets in the project's path are a pattern" "POLICY-STATE HOOK preflight reads a project with brackets" '"glob.escape(root)"' '"root"'
posix_mutant "a space at the end of the project's path is dropped" "POLICY-STATE HOOK the policy of a folder whose name ends in a space" '"out.stdout.rstrip(\"\\r\\n\")"' '"out.stdout.strip()"'
py_mutant "a carriage return doesn't end a line in PowerShell" "POLICY-STATE PowerShell tool: carriage return ends a comment" '"re.sub(r\"\\r(?!\\n)\", \"\\n\", cmd.replace(CR, \"\\r\")"' '"(cmd.replace(CR, \"\\r\")"'
py_mutant "a backslash turns the line breaks of a nested shell into spaces" "POLICY-STATE line break: (nested shell|eval) with a backslash" '"else w.group(), text)"' '"else w.group(), \" \".join(text.split()))"'
py_mutant "a # after an escaped space or a ) starts a comment" "POLICY-STATE word before a hash: (escaped space|arithmetic|array)" '"return m.group(4) + \"\\u2423#\""' '"return m.group(0)"'
py_mutant "a comment glued to a subshell is a word" "POLICY-STATE word before a hash: a real comment glued to a group" '"        return m.group(0)\n    return WORD_HASH.sub"' '"        return m.group(0)[:-1] + \"\\u2423#\"\n    return WORD_HASH.sub"'
py_mutant "an odd space is a letter in PowerShell" "POLICY-STATE (PowerShell tool: odd space in git|odd space: git in a nested PowerShell)" '"PS_SPACE.sub(\" \", cmd)"' '"cmd"'
py_mutant "a # after an escaped space starts a comment in PowerShell" "POLICY-STATE (PowerShell tool: escaped space before a hash|word before a hash: escaped space in a nested PowerShell)" '"re.sub(\"`[ \\t]#\", \"\\u2423\", cmd)"' '"cmd"'
py_mutant "a line break written as an escape is two letters" "POLICY-STATE line break: written as (an escape|an octal escape|a control character|a Unicode escape, for a newer Bash|Bash's)" '"first and \"$'\''\" in typed"' '"False"'
py_mutant "a nested shell's text is as harmless as in the first reading" "POLICY-STATE line break: another program for a name after one" '"steady_text(cmd, depth, ESCAPES[0])"' '"steady_text(cmd, depth, \"\")"'
py_mutant "a Unicode escape is read as only a newer Bash reads it" "POLICY-STATE line break: written as a Unicode escape, for an older Bash" '"old = escaped and re.search(r\"\\\\[uU]\", typed)"' '"old = False"'
py_mutant "the second reading takes a variable's value from the first" "POLICY-STATE HOOK a folder name with a no-break space" '"as_shell_reads(scan.said, False)"' '"scan.said"'
py_mutant "an install that only the second reading finds is dropped" "POLICY-STATE HOOK (an install|a package) after a no-break space" '"        mine += [x for x in getattr(other, name) if x not in mine]"' '"        pass"'
py_mutant "an assignment from a substitution is read as a command (US-286)" "POLICY-STATE (mode=|out=|HOOK a value)" '"    if whole and text.strip() =="' '"    if False and text.strip() =="'
py_mutant "((...)) at the start of a command is not noticed (US-286)" "POLICY-STATE review 2: arith (chain|comma|while)" '".match(cmd, i + 1):  # ((...))"' '".match(\"\"):  # ((...))"'
py_mutant "a case arm ends the substitution around it (US-286)" "POLICY-STATE review 2: case in a substitution" '"    if depth > MAX_DEPTH or re.search(r\"(?<![\\w-])case"' '"    if depth > MAX_DEPTH or False and re.search(r\"(?<![\\w-])case"'
py_mutant "a zsh glob qualifier hides the rest of the line (US-286)" "POLICY-STATE review 2: glob qual hash" '" and not qualifier:"' '":"'
py_mutant "any comment that touches a parenthesis is read as code (US-286)" "REMOTE-RUN" '"cmd[i:i + 2] == \"#q\" and re.match(r\"[^\\s;&|(){}!=]"' '"re.match(r\"[^\\s;&|(){}!]"'
py_mutant "a case pattern's expansions are not noticed (US-286)" "POLICY-STATE review 2: case pattern" '"            if re.search(r\"[$`]\", \"\".join(cur)[head"' '"            if False and re.search(r\"[$`]\", \"\".join(cur)[head"'
py_mutant "arithmetic in double quotes is not noticed (US-286)" "POLICY-STATE review 2: arith dq" '"    if \"$((\" in live or live.count"' '"    if live.count"'
py_mutant "a group word anywhere hides a definition (US-286)" "POLICY-STATE review 2: function two names" '"                if set(\"\".join(cur).split()) - GROUP_WORDS:"' '"                if \"\".join(cur).split()[-1] not in GROUP_WORDS:"'
py_mutant "a quoted done ends the loop (US-286)" "POLICY-STATE review 2: loop quoted done" '"            elif re.match(r\"done(?!\\S)\", text.strip()) and level:"' '"            elif toks and toks[0] == \"done\" and level:"'
py_mutant "git log -C takes any value (US-286)" "POLICY-STATE review 2: git log -C var" '"(cmd == \"git\" and k == 1 and plain[0] == \"-C\" and not w[1])"' '"(cmd == \"git\" and k and plain[k - 1] == \"-C\" and not w[1])"'
py_mutant "every heredoc body belongs to the first command (US-286)" "POLICY-STATE review 2: heredoc after the read" '"calm[opens[k] if len(opens) == len(docs) else 0]"' '"calm[0]"'
# What the text of a command, a record or a policy leaves open: read as the shell, or a person, reads it.
py_mutant "two backslashes always separate a Windows path" "POLICY-STATE word before a hash: a space after two backslashes" '" or any(WINPATH.match(w) for w in re.findall(r\"\\S+\", typed))):"' '"):"'
py_mutant "an escaped dollar in double quotes stays escaped" "POLICY-STATE line break: written as an escape in a string behind" '"if \"\\\\\" in text and exact:"' '"if False:"'
py_mutant "an escape in braces has two digits and a closing brace" "POLICY-STATE line break: written as an escape with(out| more)" '"ANSI_C_EXACT if ESCAPES[0].startswith(\"exact\") else ANSI_C"' '"ANSI_C"'
py_mutant "a carriage return for PowerShell is part of a word in Bash's reading" "POLICY-STATE line break: a PowerShell carriage return" '"cmd.replace(CR, \"\\r\")"' '"cmd"'
py_mutant "a # after a group in an expansion starts a comment" "POLICY-STATE word before a hash: a group in (arithmetic|an expansion|the head)" '"if doubt or end >= 0 and"' '"if end >= 0 and"'
py_mutant "a # after a group in a zsh case pattern starts a comment" "POLICY-STATE word before a hash: a group in a zsh case" '"if doubt or end >= 0 and \"\\n\" not in cmd[m.end():end]:"' '"if doubt:"'
py_mutant "a # after a later case pattern is part of a word" "POLICY-STATE word before a hash: a real comment after a later case" '"r\"((?<=;;)(?!&?\\s*esac\\b)\\s*(?=\\S)[^()'\''\\\"\\\\`#;\\n]*\\)#)|\""' '"r\"((?!))|\""'
py_mutant "a # after the end of a case in a substitution starts a comment" "POLICY-STATE word before a hash: the end of a case in a substitution" '"(?!&?\\s*esac\\b)"' '""'
py_mutant "a # after a case whose arm goes on starts a comment" "POLICY-STATE word before a hash: the end of a case whose arm" '"(?!&?\\s*esac\\b)"' '"(?!\\s*esac\\b)"'
py_mutant "a # after a case without arms starts a comment" "POLICY-STATE word before a hash: the end of a case without" '"in(?!\\s+esac\\b)\\s+"' '"in\\s+"'
py_mutant "arguments from a variable are plain words in PowerShell" "POLICY-STATE PowerShell tool: arguments from a variable" '"(opens or PS_AT.search(part, first.end()))"' '"opens"'
py_mutant "any at sign is a value PowerShell works out" "POLICY-STATE PowerShell tool: an at sign inside a word" '"(r\"(?<![\\w.+-])@\")"' '"(r\"@\")"'
py_mutant "every program on a PowerShell line is looked at to its end" "SPEED a long list" '"first = PS_RISKY.search(part)"' '"first = next((p for p in PS_RISKY.finditer(part) if PS_AT.search(part, p.end())), None)"'
py_mutant "a version manager's program is any program" "POLICY-STATE program by path: a(nother)? version manager" '"|(?:\\.asdf|\\.pyenv|\\.local/share/mise)/shims|\\.volta/bin"' '""'
py_mutant "a # after a function's name is part of a word" "POLICY-STATE word before a hash: a real comment after a function" '"|(?:function[ \\t]+)?[\\w-]+[ \\t]*\\([ \\t]*\\)|\""' '"|\""'
py_mutant "a carriage return in a heredoc's closing word is dropped" "POLICY-STATE odd space: heredoc whose end has a carriage" '"name = word.rstrip(\"\\r\")"' '"name = word.rstrip(\"\\r\" + CR)"'
py_mutant "cmd takes a single quote and a hash as Bash does" "POLICY-STATE cmd: a (single quote|hash)" '"re.sub(r\"'\''|(?<!\\S)#\", \"\\u00b4\", body)"' '"body"'
py_mutant "text glued to cmd's switch is not judged" "WINDOWS-SHELL an install in its text is seen: cmd" '"if glued:  # /c\"dir\""' '"if False:  # /c\"dir\""'
py_mutant "a here-string for PowerShell is not judged" "WINDOWS-SHELL an install in its text is seen: (pwsh|powershell)" '"            if op == \"<<<\" and how == \"stdin\":\n                packages_from_bash(said, scan, depth + 1, powershell=True)"' '"            if False:\n                pass"'
py_mutant "a value PowerShell works out is a plain word" "POLICY-STATE PowerShell tool: a value in brackets" '"outer_steady and not built and (powershell"' '"outer_steady and (powershell"'
py_mutant "a program by its path is the one of that name" "POLICY-STATE program by path: (in this|in the temporary|a prefix)" '"    return bool(told)\n"' '"    return False\n"'
py_mutant "two functions of the guard share a name" "ONE-NAME no name" '"def brace_words(word):"' '"def braces(word):"'
py_mutant "a path in a substitution counts for the command around it" "POLICY-STATE review: two assigns" '"        text = text.replace(body, \"\", 1)"' '"        pass"'
py_mutant "sudo -e runs the word after it" "POLICY-STATE prefix: sudo edits" '"assigns.append(\"--edits\")"' '"pass"'
py_mutant "a glob for the value of an option is one word" "POLICY-STATE prefix: file names for a value of env" '"if re.search(r\"[*?\\[]\", flag + value):"' '"if False:"'
py_mutant "a glob for timeout's time is one word" "POLICY-STATE prefix: file names for the time" '"re.search(r\"[*?\\[]\", toks.pop(0))"' '"(toks.pop(0) and False)"'
py_mutant "an empty separator hides an awk program" "POLICY-STATE awk read: an empty separator before" '"(?:[ \\t]+-[Fv][ \\t]*(?:'"'"'[^'"'"']+'"'"'|"' '"(?:[ \\t]+-[Fv][ \\t]*(?:'"'"'[^'"'"']*'"'"'|"'
py_mutant "a list in braces that never closes is read again and again" "SPEED a long list" '"{((?:[^{},]|"' '"{((?:[^{}]|"'
posix_mutant 'every folder above a path is resolved again' 'SPEED a chain of cds and installs' '" if os.path.lexists(os.path.join(folder, \"docs\")) else found\n"' '"\n"'
posix_mutant 'every folder above a path is looked at again for records' 'SPEED a chain of cds and installs' '"@functools.lru_cache(maxsize=8192)\ndef records_in"' '"def records_in"'
py_mutant "spaces before a case pattern are read again from every one of them" "SPEED a long list" '"in(?!\\s+esac\\b)\\s+(?=\\S)"' '"in(?!\\s+esac\\b)\\s+"'
py_mutant "spaces after ;; are read again from every one of them" "SPEED a long list" '"(?!&?\\s*esac\\b)\\s*(?=\\S)"' '"(?!&?\\s*esac\\b)\\s*"'
py_mutant "blank lines are read again from every one of them" "SPEED a long list" '"else)\\b)[^\\S\\n]*(?:function"' '"else)\\b)\\s*(?:function"'
py_mutant "an awk that only reads is refused" "POLICY-STATE awk read: (lines|a field|with a separator)" '" or toks and AWK_FORM.fullmatch(text) and not runs_program(toks))"' '")"'
py_mutant "a reader that this command defines is a reader" "POLICY-STATE PowerShell tool: a reader made an alias first" '" or toks[0] in scan.defined):"' '"):"'
py_mutant "pgrep's pattern is a file" "POLICY-STATE pgrep: a pattern" '", \"pgrep\"}"' '"}"'
py_mutant "a list in braces belongs to the name of the variable before it" "POLICY-STATE braces: a list (after a variable|of records)" '"|\\$(\\w+)(?=\\{)"' '"|(?!)(x)"'
py_mutant "a list in braces is one word" "POLICY-STATE braces: a list" '"m = len(out) + len(todo) <= 64 and"' '"m = False and"'
py_mutant "a list in braces is only read in a word without spaces" "POLICY-STATE braces: a list (after a word with|after a command|with a space in)" '"m = len(out) + len(todo) <= 64 and"' '"m = \" \" not in w and"'
py_mutant "a list in braces counts for any command" "POLICY-STATE braces: a list (for a command that|in text)" '"(named if changes else writes)"' '"named"'
py_mutant "a list in braces that is written doesn't count" "POLICY-STATE braces: a list that is written" '"(named if changes else writes)"' '"(named if changes else [])"'
py_mutant "a list in braces doesn't count for git" "POLICY-STATE braces: a list (that git|of records that git)" '"sub in (\"rm\", \"mv\", \"restore\", \"checkout\", \"clean\")"' '"False"'
py_mutant "a list in braces doesn't count for find" "POLICY-STATE braces: a list that find" '"toks[0] in (\"find\", \"fd\", \"gfind\") and any("' '"False and any("'
py_mutant "a list in braces counts for any find" "POLICY-STATE braces: a list for a command that reads: find with grep" '"any(_base(w) in REMOVES for w in strip_prefix(toks[i + 1:i + 20])[0][:1])"' '"True"'
py_mutant "a remover's name anywhere in a find makes it a removal" "POLICY-STATE braces: a list for a command that reads: find with the name" '"t in FIND_RUNS and any("' '"any("'
py_mutant "a list in braces counts for a git stash that reads" "POLICY-STATE braces: a list for a command that reads: git stash" '"sub == \"stash\" and git_subcommand(toks)[1][:1] not in ([\"list\"], [\"show\"])"' '"sub == \"stash\""'
py_mutant "the name of a new branch or a source is a path" "POLICY-STATE record: a (new branch|source) with the name" '"args[i - 1] in (\"-b\", \"-B\", \"--orphan\", \"-s\", \"--source\")"' '"False"'
py_mutant "the source given to git restore is what it puts back" "POLICY-STATE record: a source with the name" '"(t.startswith(\"--source=\") or i and spelled[i - 1] in (\"-s\", \"--source\"))"' '"False"'
py_mutant "a list in braces doesn't count for a reader that this command defines" "POLICY-STATE braces: a list for a reader" '" or toks[0] in scan.defined or"' '" or"'
py_mutant "every word of a list in braces is resolved" "SPEED many lists" '"if (os.path.isdir(path) or re.search(r\"decisions[\\\\/.]*$\", path)) and"' '"if"'
py_mutant "git -C is followed from every folder before it" "SPEED many lists" '"if t == \"-C\"][:MAX_DIRS]:"' '"if t == \"-C\"]:"'
py_mutant "a list in braces makes thousands of copies of a long word" "SPEED many lists" '"if m and copies * (len(w) - len(m.group(1))) < 10 ** 6:"' '"if m:"'
py_mutant "a list in braces has no variable in braces in it" "POLICY-STATE braces: a list with a variable" '"\\$\\{([^{}]*)\\}|"' '"(?!)(x)|"'
py_mutant "a list in braces has no pair of braces in it" "POLICY-STATE braces: a list with a pair" '"*,(?:[^{}]|\\{[^{},]*\\})*"' '"*,[^{}]*"'
py_mutant "a record's reader that this command defines is a reader" "POLICY-STATE (record: a reader made|PowerShell tool: a record)" '"elif refs_decisions and read_only and toks[0] in scan.defined:"' '"elif False:"'
py_mutant "an escaped quote hides a function" "POLICY-STATE record: a reader made a function after a quote" '"bare = re.sub(r\"\\\\.|'\''"' '"bare = re.sub(r\"'\''"'
py_mutant "git restore never writes a record" "POLICY-STATE record: put back in the working tree" '"sub == \"restore\" and index_only(git_subcommand(toks)[1])"' '"sub == \"restore\""'
py_mutant "the value of git restore -s is read as letters" "POLICY-STATE record: put back from a branch" '"a[1:].split(\"s\", 1)[0]"' '"a[1:]"'
py_mutant "a record counts only where docs/decisions is spelled out" "(POLICY-STATE record: (removed|written) from the folder above|RECORD-SEEN removing)" '"if not refs_decisions and any(reaches_records("' '"if False and any(reaches_records("'
py_mutant "a record that git reads into another file is changed" "POLICY-STATE record: read by git" '"[1] if moves else toks[1:]"' '"[1] if sub else toks[1:]"'
py_mutant "git -C is not followed to a record" "POLICY-STATE record: removed by git from the folder above" '"if t == \"-C\"][:MAX_DIRS]"' '"if False]"'
py_mutant "a glob that takes in the policy's folder passes" "GLOB-FOLDER a pattern that takes" '"if not refs_policy and any(takes_policy_folder("' '"if False and any(takes_policy_folder("'
py_mutant "any glob for hidden files takes in the policy's folder" "GLOB-FOLDER a pattern that doesn't" '"or not fnmatch.fnmatchcase("' '"or False and fnmatch.fnmatchcase("'
py_mutant "a table for a script is judged as commands" "POLICY-STATE data for a script: names a record" '"data = {b for b in bases - docs if os.path.splitext(b)[1].lower() in DATA_EXT}"' '"data = set()"'
py_mutant "a table is data whatever reads it" "POLICY-STATE data for a script: (a shell|it is the script|another program)" '"        data = set()\n"' '"        pass\n"'
py_mutant "an ecosystem the guard doesn't know matches nothing" "REJECT-LOCAL a version change is reported for a rejection with an ecosystem" '"if named and named <= ECOSYSTEMS else"' '"if named else"'
py_mutant "a rejection moved to another ecosystem still holds" "RECORD-SEEN moving a rejection" '"if not after & {(e, n), (\"*\", n)}}"' '"if n not in {m for _, m in after}}"'
py_mutant "a rejection for every ecosystem holds for less" "RECORD-SEEN a rejection may cover" '"{(e, n), (\"*\", n)}"' '"{(e, n)}"'
py_mutant "an edit back to the base branch's record is not asked about" "RECORD-SEEN putting back the rejection" '"lost |= no_longer("' '"lost |= set() and no_longer("'
py_mutant "an edit whose old text isn't there is taken as given" "RECORD-SEEN an edit whose old text" '"        if not exact:"' '"        if False:"'
py_mutant "an approved state behind an invisible character passes" "RECORD-SEEN an approved state with an invisible" '"readings[:1] if readings[0] == readings[1] else readings:"' '"readings[:1]:"'
py_mutant "an invisible character hides a rejection" "RECORD-SEEN a rejection with an invisible" '"seen = front_matter(INVISIBLE.sub(\"\", text))"' '"seen = front_matter(text)"'
py_mutant "an approval counts without its invisible characters" "RECORD-SEEN an approval with an invisible" '"return front_matter(text) if str("' '"return seen if str("'
py_mutant "an invisible character in a policy key goes unnoticed" "RECORD-SEEN a policy key with an invisible" '"        if hidden:"' '"        if False:"'
posix_mutant "a record in the folder docs/decisions links to is any file" "RECORD-SEEN an approval written into the folder" '"os.path.join(linked, os.path.basename(path)) if linked else path"' '"path"'
py_mutant "preflight takes an unreadable file for an empty one" "UNREAD-FILE preflight (names a lockfile it can't read$|says|names a package)" '"        if status == \"unreadable\":\n            findings"' '"        if False:\n            findings"'
py_mutant "preflight takes an unreadable base lockfile for an empty one" "UNREAD-FILE preflight names a lockfile it can't read at the base" '"if old_status == \"unreadable\" or old is None:"' '"if False:"'
py_mutant "an install doesn't say which manifest is unread" "UNREAD-FILE an install says" '"if unseen and \"bump\""' '"if False and \"bump\""'
py_mutant "an unreadable lockfile holds no integrity to compare" "UNREAD-FILE an approval doesn't count" '"                out.append(UNREAD)"' '"                pass"'
py_mutant "validate-decision doesn't name what it can't read" "UNREAD-FILE validate-decision" '"        if status != \"ok\":\n            print"' '"        if False:\n            print"'
py_mutant "validate-report ignores a policy it can't read" "UNREAD-FILE validate-report" '"for p, _, status in texts if status == \"unreadable\"]"' '"for p, _, status in []]"'
py_mutant 'every cd looks its folder up again' 'SPEED 20 kB of short groups' '("@functools.lru_cache(maxsize=8192)\ndef resolve_dir", "    \"\"\"os.path.realpath, which looks at a folder once, however many paths go through it.\"\"\"\n")' '("def resolve_dir", "    \"\"\"os.path.realpath, which looks at a folder once, however many paths go through it.\"\"\"\n    REAL.clear()\n")'
posix_mutant 'each folder is looked up from the root' 'SPEED a chain of cds and installs' '"    \"\"\"os.path.realpath, which looks at a folder once, however many paths go through it.\"\"\"\n"' '"    \"\"\"os.path.realpath, which looks at a folder once, however many paths go through it.\"\"\"\n    REAL.clear()\n"'
py_mutant "a # after a space in an expansion starts a comment" "POLICY-STATE word before a hash: a space (in an expansion|after)" '"re.sub(r\"(?<=\\s)#\", \"\\u2423#\", m.group()), cmd)"' '"m.group(), cmd)"'
py_mutant "a # in a comment of two lines is a word" "POLICY-STATE word before a hash: an expansion in a comment of two lines" '"lambda m: m.group() if COMMENT_LINE.match("' '"lambda m: m.group() if False and COMMENT_LINE.match("'
py_mutant "an escaped expansion in double quotes stays escaped" "POLICY-STATE word before a hash: an expansion in a nested" '"(\"\\\\${\" in typed or any("' '"(any("'
# A substitution or an expansion with a space in it, and three smaller gaps next to it
py_mutant 'only the reading that splits at spaces is judged' 'SPACED-WORD install' '"if any((i, n) in whole for n in range(len(parsed))):"' '"if False:"'
py_mutant 'a $(...) is no part of a word' 'SPACED-WORD install: V=\$\(cat file' '"            hold(cmd[i:j], [body])\n"' '""'
py_mutant 'a `...` is no part of a word' 'SPACED-WORD install: NPM_TOKEN=`' '"            hold(cmd[i:j + 1], [cmd[i + 1:j]])\n"' '""'
py_mutant 'a <(...) is no part of a word' 'SPACED-WORD remote or decoded execution: V=\$\(date \+%s\) bash <\(' '"            hold(\"/dev/fd/63\", [body])\n"' '""'
py_mutant 'a ${...} is no part of a word' 'SPACED-WORD install: npm --prefix \$\{DIR' '"in (\"{\", \"(\", \"[\"):"' '"in (\"(\", \"[\"):"'
py_mutant 'a $((...)) is no part of a word' 'SPACED-WORD install: npm --prefix \$\(\(1 \+ 2\)\) ci' '"in (\"{\", \"(\", \"[\"):"' '"in (\"{\", \"[\"):"'
py_mutant 'a $[...] is no part of a word' 'SPACED-WORD install: npm --prefix \$\[' '"in (\"{\", \"(\", \"[\"):"' '"in (\"{\", \"(\"):"'
py_mutant 'a double quote in a ${...} is a letter' 'SPACED-WORD install: V=\$\{T:-a \"b' '"            ends.append(c)\n            inside, at = inside + 1, at + 1\n"' '"            at += 1\n"'
py_mutant 'a single quote in a ${...} is a letter' 'SPACED-WORD install: V=\$\{T:-a .b' '"elif c == \"`\" or c == \"\x27\" and not inside:"' '"elif c == \"`\":"'
py_mutant 'an apostrophe in a quoted ${...} starts a quote' 'SPACED-WORD install: V="\$\{T:-it.s "a b' '"elif c == \"`\" or c == \"\x27\" and not inside:"' '"elif c in \"`\x27\":"'
py_mutant 'a $’...’ in a ${...} ends at an escaped quote' 'SPACED-WORD install: V=\$\{T:-a \$.b' '"elif cmd.startswith(\"$\x27\", at) and not inside:"' '"elif False:"'
py_mutant 'a `...` in a ${...} is not skipped' 'SPACED-WORD install: V=\$\{T:-a `' '"elif c == \"`\" or c == \"\x27\" and not inside:"' '"elif c == \"\x27\" and not inside:"'
py_mutant 'a $(...) in a ${...} is not skipped' 'SPACED-WORD install: V=\$\{T:-a \$\(' '"elif cmd.startswith(\"$(\", at):"' '"elif False:"'
py_mutant 'a ${...} in a ${...} is not counted' 'SPACED-WORD install: V=\$\{T:-a \$\{U' '"            ends.append(\"}\")\n            at += 2\n"' '"            at += 2\n"'
py_mutant 'a backslash in a ${...} is a letter' 'SPACED-WORD install: V=\$\{T:-a \\\}' '"        elif c == \"\\\\\":\n            at += 2\n        elif c == \x27\"\x27:"' '"        elif c == \"\\\\\":\n            at += 1\n        elif c == \x27\"\x27:"'
py_mutant 'every substitution is code that the command runs' 'SPACED-WORD SILENT: V=\$\(curl' '"for word in code_words(toks, redirs) for m"' '"for word in toks + assigns for m"'
py_mutant 'words after a script’s name are code' 'SPACED-WORD SILENT: V=\$\(date \+%s\) node a.js "\$\(curl' '"            return toks[:i]\n"' '"            return words\n"'
py_mutant 'words after code in a word are data' 'SPACED-WORD remote or decoded execution: V=\$\(date \+%s\) node -e \"eval' '"toks[0] not in SHELLS and re.match(r\"^(-\\w*[ceEp]|--(eval|print)|-command)$\", t)"' '"False"'
py_mutant 'a program that a substitution names is no code' 'SPACED-WORD remote or decoded execution: V=\$\(date \+%s\) \$\(curl' '"or HELD.match(toks[0])):"' '"):"'
py_mutant 'a download behind a variable is not seen in a substitution' 'SPACED-WORD remote or decoded execution: bash -c \"\$\(V=' '"any(_kind_of(part[2]) in (\"fetch\", \"decode\") for part in whole.values()) or any("' '"any("'
py_mutant 'a later part of a pipeline counts as its first' 'SPACED-WORD remote or decoded execution: \{ curl' '"later = later if held else bool(pipe)"' '"later = False"'
py_mutant 'settings in front of git are read in one way only' 'SPACED-WORD approval-source change: V=\$\(date \+%s\) GIT_CONFIG' '"every = pipes + (others if whole else [])"' '"every = pipes"'
py_mutant 'a program is named with the quotes around it' 'SPACED-WORD SILENT: \"`' '"cmd_name(fill(t)) if not i and HELD.search(t) else fill(t)"' '"fill(t)"'
py_mutant 'a typed character counts as a mark of the guard' 'SPACED-WORD SILENT: V=\$\(cat a b\) echo' '"(\"\".join(pieces) + HELD.sub(\"\\u2423\", \"\".join(cur[taken:]))).strip()"' '"(\"\".join(pieces) + \"\".join(cur[taken:])).strip()"'
py_mutant 'a loop that reads is judged by one reading' 'SPACED-WORD SILENT: for f in .craftsman' '"for_loops_read(others, cmd, exact) if whole else {}"' '"{}"'
py_mutant 'the lines before a heredoc are read in one way only' 'TARGET a heredoc for xargs' '"itertools.chain(*parts, whole.values())"' '"itertools.chain(*parts)"'
py_mutant 'text split inside an expansion is left out' 'SPACED-WORD install: npm --prefix \$\(\(1\+2' '"            cut.append(at)\n            return\n"' '"            return\n"'
py_mutant 'the pieces of a command that $((...)) splits are commands' 'SPACED-WORD SILENT: head -n \$\(\(N' '"{**dict.fromkeys(state[\"split\"], NOTHING), **again}"' '"again"'
py_mutant 'the parts of a pipeline that $((...)) splits are read apart' 'SPACED-WORD decision record: ls docs' '"is not NOTHING or i + 1 == len(others)"' '"is not None or True"'
py_mutant 'a pipeline that $((...)) splits is only read by its first part' 'SPACED-WORD decision record: ls docs' '" and (not whole or others_read[i])"' '""'
py_mutant 'every pipeline is read in one way only' 'SPACED-WORD install: cat > a.txt <<.E.@Nnpm ci@NE@N\$\{RUN' '"for parsed in (pipe, other) if any((i, n) in whole for n in range(len(pipe))) else (pipe,):"' '"for parsed in (pipe,):"'
py_mutant 'folders are followed in one reading only' 'TARGET runner: not local in another project, after a sub' '"[with_whole(pipes, whole)] * bool(whole)]"' '"[pipes] * bool(whole)]"'
py_mutant 'the memo ignores the folder' 'TARGET outside .*: echo \$\(npm i scoped' '"    key = (typed, depth, powershell, ESCAPES[0], scan.said, scan.reading, scan.steady, len(scan.defined), len(scan.sources),\n           tuple(scan.dirs), tuple(scan.course), tuple(scan.start))\n"' '"    key = (typed, depth, powershell, ESCAPES[0], scan.said, scan.reading, scan.steady, len(scan.defined), len(scan.sources))\n"'
py_mutant 'the memo ignores what ran before' 'POLICY-STATE read once: a program' '"    key = (typed, depth, powershell, ESCAPES[0], scan.said, scan.reading, scan.steady, len(scan.defined), len(scan.sources),\n           tuple(scan.dirs), tuple(scan.course), tuple(scan.start))\n"' '"    key = (typed, depth, powershell, ESCAPES[0], scan.said, scan.reading, len(scan.defined), len(scan.sources),\n           tuple(scan.dirs), tuple(scan.course), tuple(scan.start))\n"'
py_mutant 'the memo ignores which shell reads' 'SPACED-WORD install: bash -c .n.pm ci' '"    key = (typed, depth, powershell, ESCAPES[0], scan.said, scan.reading, scan.steady, len(scan.defined), len(scan.sources),\n           tuple(scan.dirs), tuple(scan.course), tuple(scan.start))\n"' '"    key = (typed, depth, ESCAPES[0], scan.said, scan.reading, scan.steady, len(scan.defined), len(scan.sources),\n           tuple(scan.dirs), tuple(scan.course), tuple(scan.start))\n"'
py_mutant 'a mark before the folder of a cd hides that it comes first' 'SPEED a chain of cds' '"((\"\".join(pieces) + HELD.sub(\"\\u2423\", \"\".join(cur[taken:]))).strip(), list(held), later)"' '"((\"\".join(pieces) + HELD.sub(\"\\u2423\", \"\".join(cur[taken:]))).rstrip(), list(held), later)"'
py_mutant 'the folders of a chain of cds have no limit' 'SPEED a chain of cds' '"here = both if not again or len(both) <= MAX_DIRS else list(here) + [None][None in here:]"' '"here = both"'
posix_mutant 'a link is taken for a plain folder' 'TARGET runner: not local in another project that a link' '"else os.path.islink(real):"' '"else False:"'
posix_mutant 'the folder above a link is the one it stands in' 'TARGET outside the folder approved: above' '"os.path.normpath(path) if os.name == \"nt\" else path"' '"os.path.normpath(path)"'
py_mutant 'a # after two nested expansions starts a comment' 'SPACED-WORD install: V=\$\{A:-\$\{B:-\$\{C\}\} #' '"\\{(?:%s|\\{(?:%s)*\\})*\\})*\\}\" % ((_IN_BRACES,) * 3)"' '"\\{(?:%s)*\\})*\\}\" % ((_IN_BRACES,) * 2)"'
py_mutant 'a quote in a nested expansion ends the reading of it' 'SPACED-WORD install: V=\$\{A:-\$\{B:-.x.\} #' '"% ((_IN_BRACES,) * 3)"' '"% (_IN_BRACES, r\"[^{}\x27\\\"\\\\]\", r\"[^{}\x27\\\"\\\\]\")"'
py_mutant 'a git command that runs a program only stores a data file' 'POLICY-STATE data for a script: git bisect runs it' '"toks[0] == \"git\" and any(\n"' '"False and any(\n"'
py_mutant 'what git rebase runs is not looked at' 'POLICY-STATE data for a script: git rebase' '"if sub in (\"rebase\", \"difftool\"):"' '"if sub in ():"'
py_mutant 'what git submodule foreach runs is not looked at' 'POLICY-STATE data for a script: git submodule' '"{\"bisect\": \"run\", \"submodule\": \"foreach\"}"' '"{\"bisect\": \"run\"}"'
py_mutant 'a git setting runs nothing' 'POLICY-STATE data for a script: a git setting' '"for name, value in settings if not GIT_VALUES.match(name)]"' '"for name, value in []]"'
py_mutant 'a git setting that is saved runs nothing' 'POLICY-STATE data for a script: a git alias' '"if sub == \"config\":"' '"if False:"'
py_mutant 'awk starts nothing' 'POLICY-STATE data for a script: awk runs' '"any(AWK_STARTS.search(p) for p in progs)"' '"False"'
py_mutant 'a print into a pipe starts nothing in awk' 'POLICY-STATE data for a script: awk pipes' '"m and AWK_PIPE.search(part, m.end())"' '"False"'
py_mutant 'a text between quotes is a pipe in awk' 'POLICY-STATE data for a script: awk (reads|prints)' '"[AWK_TEXT.sub(lambda m: m.group() if m.group()[0] == \"\\\\\" or m.group(3) == \"\" else (m.group(1) or \"\") + \x27\"\"\x27, w)\n                 for w in toks[1:]]"' '"toks[1:]"'
py_mutant 'an escaped quote ends a text in awk' 'POLICY-STATE data for a script: awk escapes' '"\"(?:\\\\.|[^\"\\\\\\n])*\"|((?:^"' '"\"[^\"\\n]*\"|((?:^"'
py_mutant 'a quote in a pattern starts a text in awk' 'POLICY-STATE data for a script: awk matches' '"(?:[ \\t]|\\\\\\n)*)/(?:"' '"(?:[ \\t]|\\\\\\n)*)/{9}(?:"'
py_mutant 'no pattern starts after a block in awk' 'POLICY-STATE data for a script: awk matches a quote after' '"[({\\[},;:?!~&|=<>*%^\\n]"' '"[({\\[,;:?!~&|=<>*%^\\n]"'
py_mutant 'no pattern starts after = in awk' 'POLICY-STATE data for a script: awk compares' '"[({\\[},;:?!~&|=<>*%^\\n]"' '"[({\\[},;:?!~&|<>*%^\\n]"'
py_mutant 'no pattern starts after print in awk' 'POLICY-STATE data for a script: awk prints a match' '"\\b(?:printf?|return|"' '"\\b(?:return|"'
py_mutant 'a slash after ++ starts a pattern in awk' 'POLICY-STATE data for a script: awk divides after' '"(?<![-+])[-+]"' '"[-+]"'
py_mutant 'a named class ends the brackets around it in awk' 'POLICY-STATE data for a script: awk has a named class' '"(?:\\[:\\w{1,9}:\\]|\\\\."' '"(?:\\\\."'
py_mutant 'a pattern that never ends is read again from every slash in it' 'SPEED a stored data file' '"[^/\\\\\\n])*(/?)"' '"[^/\\\\\\n])*(/)"'
py_mutant 'the files of a pipeline are listed again for each command in it' 'SPEED a stored data file' '("may_run_data(text, toks, named) for p in everything\n", "for _, t in redirs]))]\n                    for text, toks, _ in p):")' '("may_run_data(text, toks, named) for p in everything for text, toks, _ in p\n", "for _, t in redirs]))]):")'
py_mutant 'the settings of a call are looked for again for each written file' 'SPEED a stored data file' '"for name, text in setters:"' '"for name, text in [(m.group(1) or m.group(3), x) for x, _, _ in commands for m in [SETS.match(x)] if m]:"'
py_mutant 'every group around a command is looked up' 'SPEED a stored data file' '"for n in sorted(deep, reverse=True) if"' '"for n in range(len(g), -1, -1) if"'
py_mutant 'a slash in brackets ends a pattern in awk' 'POLICY-STATE data for a script: awk matches a slash' '"_AWK_SET = r\""' '"_AWK_SET = r\"(?!)"'
py_mutant 'a program that a field names starts nothing in awk' 'POLICY-STATE data for a script: awk pipes to a program' '"[\\\"\\w($]"' '"[\\\"\\w(]"'
posix_mutant 'the project of a folder is looked for again for each install' 'SPEED a chain of cds and installs' '"PROJECTS.update(((p, tool), found) for p in passed)"' '"PROJECTS.clear()"'
py_mutant 'git is asked for the root of every missing folder' 'SPEED a chain of cds and installs' '"if d not in ROOTS:\n        ROOTS[d]"' '"if True:\n        ROOTS[d]"'
posix_mutant 'the root of a missing folder is looked for from it each time' 'SPEED a chain of cds and installs' '"ROOTS.update(dict.fromkeys(passed, ROOTS[d]))"' '"pass"'
posix_mutant 'the links of the root are looked up for each command' 'SPEED a chain of cds and installs' '"return real_folder(find_root(base))"' '"return os.path.realpath(find_root(base))"'
py_mutant 'the new line before a closing backquote is lost' 'POLICY-STATE stray backquote: one on its own line' '"cmd[:cmd.index(\"`\", end) + 1 if live % 2 else end]"' '"cmd[:end] + \"`\" * (live % 2)"'
py_mutant 'a heredoc counts for the backquote at the end' 'POLICY-STATE stray backquote: (after a heredoc|one that closes it after a heredoc)' '"TICKS.findall(split_heredocs(cmd[:end])[0])"' '"TICKS.findall(cmd[:end])"'
py_mutant 'any variable that names SSH holds a program' 'POLICY-STATE data for a script: a list of hosts' '"[RS]SH|SSH_COMMAND|ASKPASS|EXTERNAL_DIFF)$|"' '"[RS]SH|SSH_COMMAND|ASKPASS|EXTERNAL_DIFF)|"'
py_mutant 'GIT_SSH holds no program' 'POLICY-STATE data for a script: the program for SSH' '"[RS]SH|SSH_COMMAND"' '"RSH|SSH_COMMAND"'
py_mutant 'a module that node loads first is code' 'SPACED-WORD SILENT: V=\$\(date \+%s\) node -r' '"|--(eval|print)|-command)$\", t) or ("' '"|-r|--(eval|print)|-command)$\", t) or ("'
py_mutant 'a module that node loads first is its script' 'SPACED-WORD remote or decoded execution: V=\$\(date \+%s\) node -r' '"toks[i - 1] in (\"-r\", \"--require\", \"--import\")"' '"False"'
py_mutant 'php -r runs no code' 'SPACED-WORD remote or decoded execution: V=\$\(date \+%s\) php' '"toks[0] == \"php\""' '"False"'
py_mutant 'a backquote at the end never closes a substitution' 'POLICY-STATE stray backquote: one that closes a var' '"cmd[:cmd.index(\"`\", end) + 1 if live % 2 else end]"' '"cmd[:end]"'
py_mutant 'a backquote at the end always closes a substitution' 'SPACED-WORD install: N=.date.; npm ci' '"cmd[:cmd.index(\"`\", end) + 1 if live % 2 else end]"' '"cmd[:cmd.index(\"`\", end) + 1]"'
py_mutant 'a backquote in single quotes opens a substitution' '(POLICY-STATE stray backquote: one that closes it|SPACED-WORD install: echo .a.b)' '"if m[0] in \x27`\"\x27)"' '")"'
py_mutant 'sed starts nothing' 'POLICY-STATE data for a script: sed runs' '"any(SED_STARTS.match(part.strip()) for w"' '"any(False for w"'
py_mutant 'every e in sed starts a program' 'POLICY-STATE data for a script: sed reads' '"SED_STARTS.match(part.strip())"' '"\"e\" in part"'
py_mutant 'a shell of sudo is no reader of a data file' 'POLICY-STATE data for a script: a shell of sudo reads' '"any(cmd_name(w) in (\"sudo\", \"doas\") for w in given)"' '"False"'
py_mutant 'a text that names sudo starts a shell' 'POLICY-STATE data for a script: a text that names' '"any(cmd_name(w) in (\"sudo\", \"doas\") for w in given) and any(re.match(r\"^(-\\w*[si]|--(sh|lo))\", w) for w in given)"' '"\"sudo\" in text"'
py_mutant 'an exported setting runs nothing' 'POLICY-STATE data for a script: an exported' '" + (toks[1:] if toks[:1] in ([\"export\"], [\"local\"]) else [])"' '""'
py_mutant 'a variable in front of a reader runs nothing' 'POLICY-STATE data for a script: a pager runs' '"return simple(text)[1] + ("' '"return [] + ("'
py_mutant 'a setting that names no program may run a data file' 'POLICY-STATE data for a script: an editor that' '"and runs_stored(c, (), (), words if program else (), ())\n"' '"\n"'
py_mutant 'git add may run a data file' 'POLICY-STATE data for a script: git stores' '"toks[0] == \"git\" and any(\n"' '"toks[0] == \"git\" or any(\n"'
py_mutant 'a backquote after a comment joins two lines in PowerShell' 'POLICY-STATE PowerShell tool: a backquote ends' '"    if bare != whole_text:\n"' '"    if bare != whole_text and not powershell:\n"'
py_mutant 'a backquote never joins two lines in PowerShell' 'SPACED-WORD PS install' '"    again, escaped = as_shell_reads(typed, powershell),"' '"    again, escaped = without_idle_backquotes(as_shell_reads(typed, powershell), powershell),"'
py_mutant 'a backquote that never closes is part of the last word' 'POLICY-STATE stray backquote: after' '"    if bare != whole_text:\n"' '"    if bare != whole_text and powershell:\n"'
py_mutant 'an escaped backquote at the end is left out' 'POLICY-STATE stray backquote: an escaped' '"    end += (end - len(cmd[:end].rstrip(\"\\\\\"))) % 2  # \\` is a letter\n"' '""'
py_mutant 'a row of backquotes is searched again from each one' 'SPEED long rows' '"\"(?<!`)`+(?=\\r?\\n|$)\""' '"\"`+(?=\\r?\\n|$)\""'
py_mutant 'a variable is followed once for each time it is set' 'SPEED a variable set' '"    held = {name: list(dict.fromkeys(found)) for name, found in held.items()}\n    more = True\n    while more:  # Y=\"$X\"\n        more = False\n        for name, uses in {(name, frozenset(uses)) for name, uses in sets if uses}:\n"' '"    for _ in sets:\n        for name, uses in sets:\n"'
py_mutant 'only the first setting in front of a reader counts' 'POLICY-STATE data for a script: a pager' '"for w in given if ASSIGNMENT.match(w)]:"' '"for w in given if ASSIGNMENT.match(w)][:1]:"'
py_mutant 'what a case pattern holds belongs to the command before it' 'SPACED-WORD install: case x in a\) V=\$\(date \+%s\) npm ci;; \$' '"            del held[:], pieces[:], cut[:]\n            taken, span = 0, None\n"' '""'
py_mutant 'a $[...] ends at its first bracket' 'SPACED-WORD install: V=\$\[a\[b' '"            if not depth:\n                return m.end()\n"' '"            if m.group() == \"]\":\n                return m.end()\n"'
py_mutant 'a registry is noted again each time it is read' 'SPEED a nested command' '" and s not in scan.sources]"' '"]"'
py_mutant 'a nested command is judged again for each reading around it' 'SPEED a nested command' '"    if key in scan.read:"' '"    if False:"'
py_mutant 'a substitution is searched for downloads again at each level' 'SPEED a nested command' '"@functools.lru_cache(maxsize=4096)\ndef fetches"' '"def fetches"'
py_mutant 'every ${ that never closes is read to the end' 'SPEED a nested command' '"unclosed < 8"' '"unclosed < 10 ** 9"'
py_mutant 'a Python text that only writes is read as commands' 'QUOTED-NOTE SILENT: cd docs' '"notes = as_typed and python_notes("' '"notes = False and python_notes("'
py_mutant 'a Python text in a nested shell counts as one that only writes' 'QUOTED-NOTE install: bash -c' '"notes = as_typed and python_notes("' '"notes = python_notes("'
py_mutant 'a program that the shell fills in is read as it stands' 'QUOTED-NOTE install: python3 - <<.A.@Nopen.*CODE' '"all(quoted and only_writes(body)"' '"all(only_writes(body)"'
py_mutant 'a note may import any module' 'QUOTED-NOTE install: python3 - <<.EOF.@Nimport subprocess' '"all(a.name.split(\".\")[0] in QUIET_MODULES for a in n.names)"' '"True"'
py_mutant 'a note may import a name from any module' 'QUOTED-NOTE install: python3 - <<.EOF.@Nfrom subprocess' '"(n.module or \"\").split(\".\")[0] in QUIET_MODULES and "' '""'
py_mutant 'a note may import what starts a program' 'QUOTED-NOTE install: python3 - <<.EOF.@Nfrom os import system' '" and not any(PYTHON_STARTS.match(a.name) for a in n.names)"' '""'
py_mutant 'a note may use what starts a program' 'QUOTED-NOTE install: python3 - <<.EOF.@Nimport os; os.system' '"PYTHON_STARTS.match(n.attr)"' '"False"'
py_mutant 'a note may run a text' 'QUOTED-NOTE install: python3 - <<.EOF.@Nimport os@Ngetattr' '"PYTHON_RUNS_TEXT.match(n.id)"' '"False"'
py_mutant 'a note of any length is read' 'QUOTED-NOTE HOOK a text too long to read' '"PYTHON_READ_LIMIT = 50000"' '"PYTHON_READ_LIMIT = 10 ** 9"'
py_mutant 'any Python with a heredoc takes its program from it' 'QUOTED-NOTE install: python3 run.py' '"(- .*)?$\", \" \".join(toks[1:]"' '"(.*)?$\", \" \".join(toks[1:]"'
py_mutant 'a heredoc on another descriptor is the program' 'QUOTED-NOTE install: python3 - 3<<' '"re.sub(r\"^0|-$\", \"\", op)"' '"re.sub(r\"^\\d|-$\", \"\", op)"'
py_mutant 'a setting next to a note names no program' 'QUOTED-NOTE install: .*@NEOF@NGIT_EDITOR=' '"and not SAFE_ENV.match(w)\n               for w in settings_given"' '"and False\n               for w in settings_given"'
py_mutant 'an exported setting next to a note names no program' 'QUOTED-NOTE install: .*@NEOF@Nexport GIT_EDITOR=' '"for w in settings_given(text, toks))"' '"for w in simple(text)[1])"'
py_mutant 'a command with no name next to a note runs nothing' 'QUOTED-NOTE install: .*@NEOF@Nsudo -s' '"        if not toks:  # X=1, not sudo -s\n            return all("' '"        if not toks:\n            return True or all("'
py_mutant 'a command in another heredoc runs nothing that a note writes' 'QUOTED-NOTE install: .*cat > b.md <<B@N[$][(]sh' '"(r\"\\$\\(|`\", body)"' '"(r\"`\", body)"'
py_mutant 'a command in backquotes in another heredoc runs nothing that a note writes' 'QUOTED-NOTE install: .*cat > b.md <<B@N[^$]sh a' '"(r\"\\$\\(|`\", body)"' '"(r\"\\$\\(\", body)"'
py_mutant 'a hooks folder that only the command names is no hooks folder' 'QUOTED-NOTE install: cd .githooks' '"HOOKS_DIR.search(w) for p in everything"' '"False for p in everything"'
py_mutant 'a hooks folder in a variable is no hooks folder' 'QUOTED-NOTE install: D=.githooks' '"for w in toks + settings_given(text, toks))\n\n"' '"for w in toks)\n\n"'
py_mutant 'a script named after a reader is that reader' 'QUOTED-NOTE install: .*@N[.]/install' '"not runs_stray(text, ()) and ("' '"("'
py_mutant 'a note is read as if no cd came before it' 'QUOTED-NOTE decision record: cd docs' '"text.dirs, text.start, text.course, text.steady = scan.dirs, scan.start, scan.course, scan.steady"' '"text.steady = scan.steady"'
py_mutant 'a Python name in front of the policy file reads it' 'QUOTED-NOTE policy tamper: .*@Nfile = ' '"text.dirs, text.start, text.course, text.steady = scan.dirs, scan.start, scan.course, scan.steady"' '"text.dirs, text.start, text.course = scan.dirs, scan.start, scan.course"'
py_mutant 'git never runs a hook that a note writes' 'QUOTED-NOTE install: .*pre-commit' '"(git_runs_file or git_code(toks))"' '"git_code(toks)"'
py_mutant 'git next to a note runs no program' 'QUOTED-NOTE install: .*@Ngit bisect run' '"(git_runs_file or git_code(toks))"' '"git_runs_file"'
py_mutant 'node --test runs nothing that a note writes' 'QUOTED-NOTE install: .*node --test' '"toks[0] in SHELLS and runs_nothing(toks)"' '"runs_nothing(toks)"'
py_mutant 'awk next to a note runs no program' 'QUOTED-NOTE install: .*@Nawk' '"NEVER_RUN | COPIES and not starts_programs(toks)"' '"NEVER_RUN | COPIES"'
py_mutant 'any command may stand next to a note' 'QUOTED-NOTE install: .*@NEOF@Nsh a.sh' '"toks[0] in NEVER_RUN | COPIES and not starts_programs(toks)"' '"not starts_programs(toks)"'
py_mutant 'a note may change the policy' 'QUOTED-NOTE policy tamper' '"re.match(\"policy|decision record\", msg)"' '"re.match(\"decision record\", msg)"'
py_mutant 'a note may change a decision record' 'QUOTED-NOTE decision record' '"re.match(\"policy|decision record\", msg)"' '"re.match(\"policy\", msg)"'
# The climb refusal's negative controls are the NESTED-CLIMB mutants after the BATCH-READ ones: a nested
# repository is where reading a `..` one level too high changes the verdict.
# Mutants started in the background: wait, start the shared runs, then print and count the results in order.
wait
if cat "$WORK"/m*/variant 2>/dev/null | sort -t "$(printf '\t')" -k3 > "$WORK/variants" && [ -s "$WORK/variants" ]; then
  # Every family is dealt out over the runs, so none of them gets all of a slow one.
  awk -v jobs="$JOBS" -v out="$WORK/s" '{ print > (out (NR - 1) % jobs) }' "$WORK/variants"
  for v in "$WORK"/s[0-9]*; do shared_run "${v#"$WORK/s"}" & done
  wait
  for v in "$WORK"/s[0-9]*.leak; do
    [ ! -f "$v" ] || { echo "FAIL: a shared run caught the whole guard — $(cut -f2- "$v" | head -1)"; FAIL=$((FAIL+1)); }
  done
fi
for ((n = 1; n <= MUTANTS; n++)); do
  [ -f "$WORK/r$n" ] || continue
  cat "$WORK/r$n"
  PASS=$((PASS + $(grep -c '^PASS:' "$WORK/r$n"))); FAIL=$((FAIL + $(grep -c '^FAIL:' "$WORK/r$n")))
done

# Every control written above must have run and been counted once.
DECLARED="$(grep -cE '^(py_mutant|posix_mutant|below_steady|hook_mutant|expect_caught) ' "$HERE/negative-controls.sh")"
[ "$NOT_HERE" -eq 0 ] || echo "NOTE: $NOT_HERE of $DECLARED controls break code that only a POSIX system runs; macOS and Linux run them"
EXPECTED=$((DECLARED - NOT_HERE))  # what a full run runs here
if [ -n "$ONLY$SHARD" ]; then
  [ $((PASS+FAIL)) -eq $((SELECTED+1)) ] || { echo "FAIL: $((PASS+FAIL)) controls ran, $((SELECTED+1)) were selected"; FAIL=$((FAIL+1)); }
  # The parts only add up to the full set when each of them saw every declared control (+1: the no-op guard).
  [ $((SEEN+1)) -eq "$EXPECTED" ] || { echo "FAIL: $((SEEN+1)) controls were reached, $EXPECTED are declared for this system"; FAIL=$((FAIL+1)); }
  echo "SKIP: negative controls — partial run of $((SELECTED+1)) of $DECLARED (${ONLY:+CRAFTSMAN_MUTANT_ONLY=$ONLY }${SHARD:+CRAFTSMAN_MUTANT_SHARD=$SHARD}); the full set runs at merge"
  echo "negative controls, partial: $PASS caught, $FAIL failed in ${SECONDS}s."
  [ "$FAIL" -eq 0 ]
  exit
fi
[ $((PASS+FAIL)) -eq "$EXPECTED" ] || { echo "FAIL: $((PASS+FAIL)) controls ran, $EXPECTED are declared for this system"; FAIL=$((FAIL+1)); }

echo ""
echo "negative controls: $PASS of $EXPECTED caught, $FAIL failed."
[ "$PASS" -eq "$EXPECTED" ] && [ "$FAIL" -eq 0 ]
