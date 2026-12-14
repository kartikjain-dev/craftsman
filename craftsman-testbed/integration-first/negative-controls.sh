#!/usr/bin/env bash
# Negative controls for check-hooks.sh: run the suite against deliberately broken
# copies of the dependency guard and require each one to be caught. A suite that
# still passes against a broken guard proves nothing. Each mutant breaks one
# control; the run must report at least one FAIL in the named check family.
# No network, no installs; mutants live in a temp dir and are deleted after.

set -uo pipefail
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
HERE="$(cd "$(dirname "$0")" && pwd)"
PLUGIN="$(cd "$HERE/../../craftsman-plugin" && pwd)"
PASS=0; FAIL=0
ok()   { echo "PASS: $*"; PASS=$((PASS+1)); }
fail() { echo "FAIL: $*"; FAIL=$((FAIL+1)); }
PY=""
for p in python3 python; do command -v "$p" >/dev/null 2>&1 && "$p" -c "import sys" 2>/dev/null && { PY="$p"; break; }; done
[ -n "$PY" ] || { echo "SKIP: no python"; exit 0; }

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

# mutant <name> <python: edits the copy in place; gets paths as argv[1]=guard.py argv[2]=wrapper>
mutant() {
  local d="$WORK/$1"; mkdir -p "$d/hooks" "$d/scripts"
  cp "$PLUGIN/hooks/pretooluse-dependency-guard" "$d/hooks/"; cp "$PLUGIN/scripts/dependency_guard.py" "$d/scripts/"
  "$PY" - "$d/scripts/dependency_guard.py" "$d/hooks/pretooluse-dependency-guard" <<<"$2" || { fail "$1: mutation did not apply"; return 1; }
  echo "$d"
}
# expect_caught <name> <dir> <family substring> — the family's checks must fail
expect_caught() {
  local out fails
  out="$(CRAFTSMAN_GUARD_UNDER_TEST="$2/hooks/pretooluse-dependency-guard" CRAFTSMAN_GUARD_PY_UNDER_TEST="$2/scripts/dependency_guard.py" bash "$HERE/check-hooks.sh" 2>&1)"
  fails="$(printf '%s\n' "$out" | grep -cE '^FAIL:.*('"$3"')')"
  if [ "$fails" -gt 0 ]; then ok "$1 is caught: $fails '$3' checks fail ($(printf '%s\n' "$out" | grep -c '^FAIL:') total)"; else fail "$1 is NOT caught by any '$3' check"; fi
}

edit='import sys,re
p=sys.argv[1]; s=open(p).read()
OLD,NEW=%s
assert OLD in s, "pattern missing"
open(p,"w").write(s.replace(OLD,NEW))'

d="$WORK/noop"; mkdir -p "$d/hooks" "$d/scripts"; cp "$PLUGIN/scripts/dependency_guard.py" "$d/scripts/"
printf '#!/usr/bin/env bash\ncat >/dev/null\nexit 0\n' > "$d/hooks/pretooluse-dependency-guard"
expect_caught "no-op guard (always silent)" "$d" "guard"

# py_mutant <name> <family> <old> <new> — replace one exact snippet in the guard
# and require the checks tagged <family> to fail.
py_mutant() {
  local d
  d="$(mutant "$1" "$(printf "$edit" "$3, $4")")" && expect_caught "$1" "$d" "$2"
}

py_mutant "mandatory boundaries removed" "MANDATORY|ADV" \
  '"    def floor(self, decision, msg):\n"' '"    def floor(self, decision, msg):\n        return\n"'
py_mutant "approvals read from the working tree (self-approval)" "H1|fake owner" \
  '"on_base = approvals_from(records_at(root, pol.sha), today) if pol.sha else {}"' '"on_base = approvals_from(records_local(root), today)"'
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
  '"        if any(t in (\"--ignore-scripts\", \"--ignore-scripts=true\") for t in rest):"' '"        if \"--ignore-scripts\" in \" \".join(rest) or \"--ignore-scripts\" in \" \".join(assigns):"'
py_mutant "unnamed installs allowed (finding 3)" "UNNAMED" \
  '"    if scan.project_installs and not pol.trusted_flag(\"project_install_scripts\"):"' '"    if False:"'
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

# Hook-script mutants: a guard that answers a failed helper with silence, and
# the old raw-text prefilter (findings 6 and 12).
d="$(mutant helper-fail-silent "$(printf "$edit" '"x", "x"')")" && {
  "$PY" - "$d/hooks/pretooluse-dependency-guard" <<'EOF'
import sys
p=sys.argv[1]; s=open(p).read()
s=s.replace('if [ -n "$ran" ]; then', 'if [ -n "$ran" ]; then\n  exit 0', 1)
open(p,"w").write(s)
EOF
  expect_caught "helper failure answered with silence (finding 6)" "$d" "HELPER-FAIL"; }
d="$(mutant raw-prefilter "$(printf "$edit" '"x", "x"')")" && {
  "$PY" - "$d/hooks/pretooluse-dependency-guard" <<'EOF'
import sys
p=sys.argv[1]; s=open(p).read()
s=s.replace('ran=""\n', 'ran=""\nprintf \'%s\' "$input" | grep -qiE \'npx|npm|pip|curl|integration-policy|package\\.json\' || exit 0\n', 1)
open(p,"w").write(s)
EOF
  expect_caught "raw-text prefilter in front of the parser (finding 6)" "$d" "QUOTED"; }
d="$(mutant no-python-fails-open "$(printf "$edit" '"x", "x"')")" && {
  "$PY" - "$d/hooks/pretooluse-dependency-guard" <<'EOF'
import sys
p=sys.argv[1]; s=open(p).read()
i=s.rindex('if printf \'%s\' "$input" | grep -qiE "$MANDATORY_RE"; then')
s=s[:i]+"exit 0\n"+s[i:]
open(p,"w").write(s)
EOF
  expect_caught "fail-open without python" "$d" "no python"; }

echo ""
echo "negative controls: $PASS caught, $FAIL not caught."
[ "$FAIL" -eq 0 ]
