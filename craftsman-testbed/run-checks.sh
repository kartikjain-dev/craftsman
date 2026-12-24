#!/usr/bin/env bash
# Testbed fixture validation script.
# Verifies that each fixture has the structural elements its description claims to prove.
# Exit 0 = all pass, 1 = any fail.

set -uo pipefail

TESTBED="$(cd "$(dirname "$0")" && pwd)"
. "$TESTBED/check-slot.sh"; craftsman_take_check_slot  # at most two runs at once per machine
# This run gates a merge: a filter, a short deadline or another copy of a script (or of the repository) left over
# in a shell may not narrow or redirect it.
unset CRAFTSMAN_EXPECTED_FAILURE_PATTERN CRAFTSMAN_KEEP_GOING CRAFTSMAN_VARIANTS CRAFTSMAN_MUTANT_ONLY \
  CRAFTSMAN_GUARD_UNDER_TEST CRAFTSMAN_GUARD_PY_UNDER_TEST CRAFTSMAN_GUARD_DEADLINE_S \
  STATE_AUDIT_PY REPO_INVENTORY_PY NODE_OPTIONS GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
PASS=0; FAIL=0

# Seconds since the last result, so a slow check is visible in the log.
LAST=$SECONDS
ok()   { echo "PASS: $* ($((SECONDS - LAST))s)"; LAST=$SECONDS; PASS=$((PASS+1)); }
fail() { echo "FAIL: $* ($((SECONDS - LAST))s)"; LAST=$SECONDS; FAIL=$((FAIL+1)); }

pick_python() {
  # Some machines only have `python3` on PATH, others only `python`; on some
  # Windows setups `python3` is a non-functional Microsoft Store app-execution
  # alias — `command -v python3` finds it, but running it fails. So each
  # candidate is sanity-checked by actually running it, not just located.
  for pybin in python3 python; do
    if command -v "$pybin" >/dev/null 2>&1 && "$pybin" -c "import sys" >/dev/null 2>&1; then
      printf '%s' "$pybin"
      return 0
    fi
  done
  return 1
}

json_field() {
  # Usage: json_field <file> <dotted.key>
  # Returns the string value at the given key path, or empty string.
  local pybin
  pybin=$(pick_python) || { echo ""; return 0; }
  "$pybin" - "$1" "$2" <<'PY'
import json, sys
try:
    with open(sys.argv[1]) as f:
        d = json.load(f)
    keys = sys.argv[2].split('.')
    for k in keys:
        d = d.get(k, {}) if isinstance(d, dict) else {}
    print(d if isinstance(d, str) else '')
except Exception:
    print('')
PY
}

# ---------------------------------------------------------------------------
# fixture: existing-node
# Proves: craftsman:init picks a CI-declared test command over npm-test default
# ---------------------------------------------------------------------------
PKG="$TESTBED/existing-node/package.json"
if [[ -f "$PKG" ]]; then
  SCRIPT=$(json_field "$PKG" "scripts.test")
  if [[ -n "$SCRIPT" && "$SCRIPT" != "echo \"Error: no test specified\"" && "$SCRIPT" != "test" ]]; then
    ok "existing-node: scripts.test = '$SCRIPT' (non-generic)"
  else
    fail "existing-node: scripts.test missing or generic (got: '$SCRIPT')"
  fi
  [[ -f "$TESTBED/existing-node/package-lock.json" ]] \
    && ok  "existing-node: package-lock.json present (npm lockfile)" \
    || fail "existing-node: package-lock.json missing"
  [[ -f "$TESTBED/existing-node/.github/workflows/ci.yml" ]] \
    && ok  "existing-node: .github/workflows/ci.yml present" \
    || fail "existing-node: .github/workflows/ci.yml missing"
else
  fail "existing-node: package.json missing"
fi

# ---------------------------------------------------------------------------
# fixture: existing-node-with-graph
# Proves: graphify detection works alongside Node stack detection
# ---------------------------------------------------------------------------
PKG2="$TESTBED/existing-node-with-graph/package.json"
GRAPH="$TESTBED/existing-node-with-graph/graphify-out/graph.json"
if [[ -f "$PKG2" ]]; then
  SCRIPT2=$(json_field "$PKG2" "scripts.test")
  if [[ -n "$SCRIPT2" ]]; then
    ok  "existing-node-with-graph: scripts.test = '$SCRIPT2'"
  else
    fail "existing-node-with-graph: scripts.test missing"
  fi
else
  fail "existing-node-with-graph: package.json missing"
fi
if [[ -f "$GRAPH" ]]; then
  if pybin=$(pick_python); then
    "$pybin" - "$GRAPH" <<'PY' && ok "existing-node-with-graph: graphify-out/graph.json is valid JSON" || fail "existing-node-with-graph: graphify-out/graph.json is not valid JSON"
import json, sys
with open(sys.argv[1]) as f:
    json.load(f)
PY
  else
    fail "existing-node-with-graph: no working python3/python found — cannot validate graph.json"
  fi
else
  fail "existing-node-with-graph: graphify-out/graph.json missing"
fi

# ---------------------------------------------------------------------------
# fixture: existing-python
# Proves: Poetry stack is detected; 'poetry run pytest' preferred over 'pytest'
# ---------------------------------------------------------------------------
PYPROJ="$TESTBED/existing-python/pyproject.toml"
if [[ -f "$PYPROJ" ]]; then
  if grep -q '\[tool\.poetry\]' "$PYPROJ"; then
    ok  "existing-python: pyproject.toml has [tool.poetry] section"
  else
    fail "existing-python: pyproject.toml missing [tool.poetry] section"
  fi
else
  fail "existing-python: pyproject.toml missing"
fi

# ---------------------------------------------------------------------------
# fixture: new-empty
# Proves: craftsman:init does not guess a stack when no markers are present
# ---------------------------------------------------------------------------
EMPTY_FAIL=0
for marker in package.json pyproject.toml Cargo.toml go.mod requirements.txt pom.xml build.gradle; do
  if [[ -f "$TESTBED/new-empty/$marker" ]]; then
    fail "new-empty: unexpected stack marker '$marker' found"
    EMPTY_FAIL=1
  fi
done
[[ $EMPTY_FAIL -eq 0 ]] && ok "new-empty: no stack markers present (correct for empty project)"

# ---------------------------------------------------------------------------
# fixture: integration-first
# Proves: the 12 discovery-gate scenarios are documented with an expected
# outcome each, and the hook-enforceable part of them holds (check-hooks.sh)
# ---------------------------------------------------------------------------
SCEN="$TESTBED/integration-first/scenarios.md"
if [[ -f "$SCEN" ]]; then
  missing=""
  for n in 01 02 03 04 05 06 07 08 09 10 11 12; do
    grep -qE "^\| F$n \|[^|]+\|[^|]+\| [^|]*[A-Za-z][^|]* \|" "$SCEN" || missing="$missing F$n"
  done
  [[ -z "$missing" ]] \
    && ok  "integration-first: scenarios F01-F12 each have a prompt and an expected outcome" \
    || fail "integration-first: scenarios missing or incomplete:$missing"
else
  fail "integration-first: scenarios.md missing"
fi
IF_LOG="$(mktemp)"
if CRAFTSMAN_FAST_JUDGE="" bash "$TESTBED/integration-first/check-hooks.sh" >"$IF_LOG" 2>&1; then
  if grep -q '^SKIP' "$IF_LOG"; then
    echo "SKIP: integration-first hook checks — $(grep '^SKIP' "$IF_LOG" | head -1)"
  else
    ok "integration-first: $(tail -1 "$IF_LOG")"
  fi
else
  grep -E '^FAIL' "$IF_LOG" || true
  fail "integration-first: hook checks failed ($(tail -1 "$IF_LOG"))"
fi
rm -f "$IF_LOG"
# Negative controls: the hook checks must fail against deliberately broken guards
# (no-op, mandatory boundaries removed, self-approval, mode ignored, no version
# binding, fail-open without python, empty preflight, permissive validator).
NC_LOG="$(mktemp)"
# Only hosted CI may leave them out (on Windows they run in parts on machines of their own), and this script never
# runs a part: neither variable, left over in a shell, may shorten the check that gates a merge.
if [[ "${CRAFTSMAN_SKIP_NEGATIVE_CONTROLS:-}" == 1 && "${GITHUB_ACTIONS:-}" == true ]]; then
  echo "SKIP: integration-first negative controls — CRAFTSMAN_SKIP_NEGATIVE_CONTROLS=1"
elif CRAFTSMAN_MUTANT_SHARD= bash "$TESTBED/integration-first/negative-controls.sh" >"$NC_LOG" 2>&1; then
  if grep -q '^SKIP' "$NC_LOG"; then
    echo "SKIP: integration-first negative controls — $(grep '^SKIP' "$NC_LOG" | head -1)"
  else
    ok "integration-first: $(tail -1 "$NC_LOG")"
  fi
else
  grep -E '^FAIL' "$NC_LOG" || true
  fail "integration-first: a broken guard went undetected ($(tail -1 "$NC_LOG"))"
fi
rm -f "$NC_LOG"

# ---------------------------------------------------------------------------
# scripts/state_audit.py
# Proves: concurrent hooks keep every project's audit row, claim a reminder
# once, and only refresh audit freshness after full completion (temp dirs only)
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if audit_out=$("$pybin" "$TESTBED/tests/test_state_audit.py" 2>&1); then
    ok "state_audit: concurrency and compatibility tests"
  else
    printf '%s\n' "$audit_out"
    fail "state_audit: concurrency and compatibility tests"
  fi
  # Native Windows Python can resolve System32's WSL launcher ahead of Git Bash.
  audit_bash="$BASH"
  case "${OSTYPE:-}" in
    msys*|cygwin*) audit_bash="$(cygpath -aw "$BASH")" ;;
  esac
  if audit_out=$(CRAFTSMAN_TEST_BASH="$audit_bash" "$pybin" "$TESTBED/tests/test_state_audit_completion.py" 2>&1); then
    ok "state_audit: completion and reminder tests"
  else
    printf '%s\n' "$audit_out"
    fail "state_audit: completion and reminder tests"
  fi
else
  fail "state_audit: no working python3/python found"
fi

# ---------------------------------------------------------------------------
# scripts/repo_inventory.py (doctor check 5)
# Proves: five made-up repos list every hook, server and permission with file
# and line; only differences after accept; unreadable never clean; runs nothing
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if inv_out=$("$pybin" -B "$TESTBED/tests/test_repo_inventory.py" 2>&1); then
    ok "repo_inventory: inventory, accepted-list and read-only tests"
  else
    printf '%s\n' "$inv_out"
    fail "repo_inventory: inventory, accepted-list and read-only tests"
  fi
else
  echo "SKIP: repo_inventory — no working python3/python found"
fi

# ---------------------------------------------------------------------------
# hooks/posttooluse-trim-output + scripts/trim_output.py
# Proves: the trim is off by default, keeps head, tail and a full copy, and
# leaves the result alone when anything is wrong (temp dirs only)
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  trim_bash="$BASH"
  case "${OSTYPE:-}" in
    msys*|cygwin*) trim_bash="$(cygpath -aw "$BASH")" ;;
  esac
  if trim_out=$(CRAFTSMAN_TEST_BASH="$trim_bash" "$pybin" -B "$TESTBED/tests/test_trim_output.py" 2>&1); then
    ok "trim output: opt-in, full copy and fail-open tests"
  else
    printf '%s\n' "$trim_out" | tail -60
    fail "trim output: opt-in, full copy and fail-open tests"
  fi
else
  fail "trim output: no working python3/python found"
fi

# ---------------------------------------------------------------------------
# hooks/pretooluse-destructive-guard
# Proves: destructive commands get permissionDecision "ask", the must-pass
# table stays silent, the opt-out works and bad input fails open
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  guard_bash="$BASH"
  case "${OSTYPE:-}" in
    msys*|cygwin*) guard_bash="$(cygpath -aw "$BASH")" ;;
  esac
  if guard_out=$(CRAFTSMAN_TEST_BASH="$guard_bash" "$pybin" -B "$TESTBED/tests/test_destructive_guard.py" 2>&1); then
    ok "destructive-guard: must-ask / must-pass table, opt-out, fail-open"
  else
    printf '%s\n' "$guard_out" | tail -60
    fail "destructive-guard: must-ask / must-pass table, opt-out, fail-open"
  fi
else
  fail "destructive-guard: no working python3/python found"
fi

# ---------------------------------------------------------------------------
# hooks/run-hook.cmd + hooks.json for the dependency guard
# Proves: the guard blocks when it can't run (no bash, a broken or missing
# script, a hook that can't start); cmd.exe and PowerShell cases on Windows
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if dispatch_out=$("$pybin" -B "$TESTBED/tests/test_guard_dispatch.py" 2>&1); then
    ok "guard dispatch: fails closed when the guard can't run ($(printf '%s\n' "$dispatch_out" | grep -E '^Ran ') $(printf '%s\n' "$dispatch_out" | tail -1))"
  else
    printf '%s\n' "$dispatch_out" | tail -60
    fail "guard dispatch: fails closed when the guard can't run"
  fi
else
  fail "guard dispatch: no working python3/python found"
fi

# ---------------------------------------------------------------------------
# profiles/ + scripts/profiles.py
# Proves: shipped profiles are valid, unsafe edits are rejected, and resolving
# a profile never adds a tool or drops a denial or approval gate
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if profile_out=$("$pybin" -B "$TESTBED/tests/test_profiles.py" 2>&1); then
    ok "profiles: schema, narrowing-only and preservation tests"
  else
    printf '%s\n' "$profile_out"
    fail "profiles: schema, narrowing-only and preservation tests"
  fi
  # Text added to every session: triggers and rules kept, size bounded.
  startup_bash="$BASH"
  case "${OSTYPE:-}" in
    msys*|cygwin*) startup_bash="$(cygpath -aw "$BASH")" ;;
  esac
  # craftsman-models: exact pins and rollback, no override values printed; command frontmatter is quoted.
  if setup_out=$(CRAFTSMAN_TEST_BASH="$startup_bash" "$pybin" -B "$TESTBED/tests/test_models_setup.py" 2>&1); then
    ok "model setup: pins, rollback, redaction and frontmatter tests"
  else
    printf '%s\n' "$setup_out"
    fail "model setup: pins, rollback, redaction and frontmatter tests"
  fi
  if startup_out=$(CRAFTSMAN_TEST_BASH="$startup_bash" "$pybin" -B "$TESTBED/tests/test_startup_text.py" 2>&1); then
    ok "startup text: triggers, rules and size tests"
  else
    printf '%s\n' "$startup_out"
    fail "startup text: triggers, rules and size tests"
  fi
fi

# ---------------------------------------------------------------------------
# skills/workspace-overlays + privacy scan
# Proves: layered config precedence, isolation, malformed/secret handling,
# Claude hook and Codex bootstrap discovery; no private data in tracked files
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  overlay_bash="$BASH"
  case "${OSTYPE:-}" in
    msys*|cygwin*) overlay_bash="$(cygpath -aw "$BASH")" ;;
  esac
  if overlay_out=$(CRAFTSMAN_TEST_BASH="$overlay_bash" "$pybin" -B "$TESTBED/tests/test_workspace_overlays.py" 2>&1); then
    ok "workspace-overlays: precedence, isolation, privacy and discovery tests"
  else
    printf '%s\n' "$overlay_out"
    fail "workspace-overlays: precedence, isolation, privacy and discovery tests"
  fi
  if privacy_out=$("$pybin" -B "$TESTBED/privacy_scan.py" --self-test 2>&1) && privacy_out=$("$pybin" -B "$TESTBED/privacy_scan.py" 2>&1); then
    ok "privacy scan: self-test and tracked files clean"
  else
    printf '%s\n' "$privacy_out"
    fail "privacy scan"
  fi
fi

# ---------------------------------------------------------------------------
# craftsman-testbed/spellcheck.sh
# Proves: the prose passes the same codespell command the hosted workflow runs
# ---------------------------------------------------------------------------
spell_out=$(bash "$TESTBED/spellcheck.sh" 2>&1); spell_rc=$?
if [[ $spell_rc -eq 0 ]]; then
  ok "spellcheck: prose is clean ($(printf '%s\n' "$spell_out" | head -1))"
elif [[ $spell_rc -eq 3 ]]; then
  echo "SKIP: spellcheck — $spell_out"
else
  printf '%s\n' "$spell_out"
  fail "spellcheck: codespell"
fi

# Proves: a finding fails the run whatever status that codespell gives, so none reads as "not installed"
spell_fake=$(mktemp -d)
cat > "$spell_fake/codespell" <<'FAKE'
#!/bin/sh
[ "$1" = --version ] && { echo 2.2.6; exit 0; }
printf '%s' "$FAKE_FOUND"
exit "$FAKE_STATUS"
FAKE
chmod +x "$spell_fake/codespell"
spell_wrong=""
for spell_case in "0 none 0" "3 finding 1" "0 finding 1" "65 none 1"; do
  read -r spell_status spell_kind spell_want <<<"$spell_case"
  spell_found=""
  [[ $spell_kind == finding ]] && spell_found='a.md:1: teh ==> the'
  FAKE_STATUS=$spell_status FAKE_FOUND=$spell_found PATH="$spell_fake:$PATH" bash "$TESTBED/spellcheck.sh" >/dev/null 2>&1
  spell_got=$?
  [[ $spell_got -eq $spell_want ]] || spell_wrong+=" status $spell_status with $spell_kind gave $spell_got;"
done
rm -rf "$spell_fake"
if [[ -z $spell_wrong ]]; then
  ok "spellcheck: a finding fails whatever status codespell exits with"
else
  fail "spellcheck: codespell status handling:$spell_wrong"
fi

# ---------------------------------------------------------------------------
# skills/ui-craft/responsive harness
# Proves: matrix coverage, config validation, exceptions; with Playwright
# available, positive and negative controls in a real browser
# ---------------------------------------------------------------------------
if command -v node >/dev/null 2>&1; then
  if harness_out=$(node --test "$TESTBED/responsive/harness.test.mjs" 2>&1); then
    if printf '%s' "$harness_out" | grep -q '^# skipped 0'; then
      ok "responsive harness: unit and browser integration tests"
    else
      ok "responsive harness: unit tests (browser integration skipped: Playwright not installed)"
    fi
  else
    printf '%s\n' "$harness_out" | tail -40
    fail "responsive harness tests"
  fi
else
  echo "SKIP: responsive harness tests (node not found)"
fi

# ---------------------------------------------------------------------------
# The version report uses the standard-library TOML parser in Python 3.11+.
report_python=""
for candidate in python3 python3.11 python; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -IB -c 'import tomllib' 2>/dev/null; then
    report_python="$candidate"
    break
  fi
done
if [[ -n "$report_python" ]] && "$report_python" -IB "$TESTBED/distribution_checks.py"; then
  ok "distribution and version report regression fixtures"
else
  fail "distribution and version report fixtures (requires Python 3.11 or newer)"
fi

if pybin=$(pick_python); then
  launch_bash="$BASH"
  case "${OSTYPE:-}" in
    msys*|cygwin*) launch_bash="$(cygpath -aw "$BASH")" ;;
  esac
  if launch_out=$(CRAFTSMAN_TEST_BASH="$launch_bash" "$pybin" -B "$TESTBED/tests/test_open_source_launch.py" 2>&1); then
    ok "open-source launch: local inventory and routing tests"
  else
    printf '%s\n' "$launch_out"
    fail "open-source launch tests"
  fi
else
  fail "open-source launch: no working Python"
fi

# ---------------------------------------------------------------------------
# commands/autopilot + skills/autopilot-rules/scripts/run_ledger.py
# Proves: blocked pieces park while the rest continues, the review cap parks,
# no question after the brief, hard limits hold with any brief, approvals in
# content are ignored, and the other commands keep their rules
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if autopilot_out=$("$pybin" -B "$TESTBED/tests/test_autopilot.py" 2>&1); then
    ok "autopilot: run ledger and rule tests ($(printf '%s\n' "$autopilot_out" | grep -E '^Ran '))"
  else
    printf '%s\n' "$autopilot_out" | tail -40
    fail "autopilot: run ledger and rule tests"
  fi
else
  fail "autopilot: no working Python"
fi

# ---------------------------------------------------------------------------
# skills/spec-verification and its scripts/spec_verify.py
# Proves: the reconcile check fails closed on leakage, identity, stale head,
# changed intent, unsealed/tampered/late seals, unknown fields and bad
# outcomes; unexpected scope is reported, not approved; defaults unchanged
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if spec_out=$("$pybin" -B "$TESTBED/tests/test_spec_verification.py" 2>&1); then
    ok "spec verification: intent, receipt and reconcile tests ($(printf '%s\n' "$spec_out" | grep -E '^Ran '))"
  else
    printf '%s\n' "$spec_out" | tail -40
    fail "spec verification: intent, receipt and reconcile tests"
  fi
else
  fail "spec verification: no working Python"
fi

# ---------------------------------------------------------------------------
# benchmark/compare_models.py, on synthetic records only (no model)
# Covers: a failed gate in either arm, unknown or overridden models, settings that
# differ or are missing, incomplete token counts and missing runs are not counted
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if compare_out=$("$pybin" -B "$TESTBED/tests/test_compare_models.py" 2>&1); then
    ok "benchmark comparison: model evidence and matching tests ($(printf '%s\n' "$compare_out" | grep -E '^Ran '))"
  else
    printf '%s\n' "$compare_out" | tail -40
    fail "benchmark comparison: model evidence and matching tests"
  fi
else
  fail "benchmark comparison: no working Python"
fi

# ---------------------------------------------------------------------------
# benchmark/run_bench.py records, using a fake CLI (no model)
# Covers: subagent tokens are included, a missing count is not zero, each
# agent's model comes from its own messages, override values are not recorded
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if runner_out=$("$pybin" -B "$TESTBED/tests/test_run_bench.py" 2>&1); then
    ok "benchmark runner: model and token record tests ($(printf '%s\n' "$runner_out" | grep -E '^(Ran |OK \()' | paste -sd ' ' -))"
  else
    printf '%s\n' "$runner_out" | tail -40
    fail "benchmark runner: model and token record tests"
  fi
else
  fail "benchmark runner: no working Python"
fi

# ---------------------------------------------------------------------------
# benchmark/review_bench.py, using a fake CLI (no model), and its fixtures
# Covers: what counts as found, missed and false, no reviewer sees what it must
# not, a failed session counts as missed, each fixture's defects are real
# ---------------------------------------------------------------------------
if pybin=$(pick_python); then
  if review_out=$("$pybin" -B "$TESTBED/tests/test_review_bench.py" 2>&1 && "$pybin" -B "$TESTBED/benchmark/review_bench.py" --self-test 2>&1); then
    ok "review comparison: scoring tests ($(printf '%s\n' "$review_out" | grep -E '^(Ran |OK \()' | paste -sd ' ' -)) and fixtures ($(printf '%s\n' "$review_out" | tail -1))"
  else
    printf '%s\n' "$review_out" | tail -40
    fail "review comparison: scoring tests and fixtures"
  fi
else
  fail "review comparison: no working Python"
fi

echo ""
echo "Testbed checks: $PASS passed, $FAIL failed in ${SECONDS}s."
[[ $FAIL -eq 0 ]]
