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

d="$(mutant no-floors "$(printf "$edit" '"    def floor(self, decision, msg):\n", "    def floor(self, decision, msg):\n        return\n"')")" && \
  expect_caught "mandatory boundaries removed" "$d" "MANDATORY|ADV"

d="$(mutant self-approval "$(printf "$edit" '"on_base = approvals_from(records_at(root, ref), today) if ref else {}", "on_base = approvals_from(records_local(root), today)"')")" && \
  expect_caught "approvals read from the working tree (self-approval)" "$d" "H1|fake owner"

d="$(mutant mode-ignored "$(printf "$edit" '"    sources, texts = [], []\n", "    return \"warn\", None, []\n    sources, texts = [], []\n"')")" && \
  expect_caught "policy mode ignored (always warn)" "$d" "policy"

d="$(mutant no-version-binding "$(printf "$edit" '"        if fm.get(\"versions\"):\n", "        if False:\n"')")" && \
  expect_caught "approval not bound to versions" "$d" "F06"

d="$(mutant no-python-fails-open "$(printf "$edit" '"x", "x"')")" && {
  "$PY" - "$d/hooks/pretooluse-dependency-guard" <<'EOF'
import sys
p=sys.argv[1]; s=open(p).read()
i=s.index("if printf '%s' \"$input\" | grep -qiE '(npm")
s=s[:i]+"exit 0\n"+s[i:]
open(p,"w").write(s)
EOF
  expect_caught "fail-open without python" "$d" "no python"; }

d="$(mutant no-preflight "$(printf "$edit" '"    ref = ref or base_ref(root)\n    findings = []\n", "    return []\n    ref = ref or base_ref(root)\n    findings = []\n"')")" && \
  expect_caught "preflight that finds nothing" "$d" "preflight"

d="$(mutant no-l1-validation "$(printf "$edit" '"    errs = []\n    m = re.search(r\"REUSE CHECK L1", "    return []\n    errs = []\n    m = re.search(r\"REUSE CHECK L1"')")" && \
  expect_caught "L1 validator that accepts anything" "$d" "validate"

echo ""
echo "negative controls: $PASS caught, $FAIL not caught."
[ "$FAIL" -eq 0 ]
