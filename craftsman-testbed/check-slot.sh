# Limits how many copies of the testbed checks run at once on one machine.
# Sourced, not run, by run-checks.sh, integration-first/check-hooks.sh and
# integration-first/negative-controls.sh, before they do any work.
#
# A slot is a directory holding the pid of the script that took it. A slot whose
# pid is gone is free, so nothing has to release it, whatever traps a script
# sets or however it ends. This is a throttle, not a lock: in a rare race
# between two reclaims of a dead slot, three runs can briefly hold two slots.
#
#   CRAFTSMAN_CHECK_SLOTS=N      runs at once (default 2; 0 turns the limit off)
#   CRAFTSMAN_CHECK_WAIT_S=N     seconds to wait for a slot before running anyway (default 1800)
#   CRAFTSMAN_CHECK_LOCK_DIR=D   where the slots live (default ~/.cache/craftsman-checks)
#
# Not applied on GitHub Actions (one run per machine). A script started by one
# that holds a slot (CRAFTSMAN_CHECK_SLOT_HELD) doesn't take another.

craftsman_take_check_slot() {
  local slots="${CRAFTSMAN_CHECK_SLOTS:-2}" wait_s="${CRAFTSMAN_CHECK_WAIT_S:-1800}"
  local dir i pid told="" start="$SECONDS"
  case "$slots" in ""|*[!0-9]*) slots=2 ;; esac
  case "$wait_s" in ""|*[!0-9]*) wait_s=1800 ;; esac
  [ "$slots" -gt 0 ] || return 0
  [ -z "${CRAFTSMAN_CHECK_SLOT_HELD:-}" ] || return 0
  [ -z "${GITHUB_ACTIONS:-}" ] || return 0
  dir="${CRAFTSMAN_CHECK_LOCK_DIR:-${HOME:-/tmp}/.cache/craftsman-checks}"
  # If the folder can't be made, run without a limit rather than not at all.
  mkdir -p "$dir" 2>/dev/null || return 0

  while :; do
    for ((i = 1; i <= slots; i++)); do
      if mkdir "$dir/slot$i" 2>/dev/null; then
        echo "$$" > "$dir/slot$i/pid"
        export CRAFTSMAN_CHECK_SLOT_HELD=1
        return 0
      fi
      pid="$(cat "$dir/slot$i/pid" 2>/dev/null)"
      if [ -n "$pid" ]; then
        # Its owner is gone: free the slot and take it on the next pass.
        if ! kill -0 "$pid" 2>/dev/null; then
          rm -rf "$dir/slot$i"
          [ -d "$dir/slot$i" ] || i=$((i - 1))
        fi
      elif [ -n "$(find "$dir/slot$i" -maxdepth 0 -mmin +1 2>/dev/null)" ]; then
        # No pid for over a minute: its owner stopped before writing it.
        rm -rf "$dir/slot$i"
        [ -d "$dir/slot$i" ] || i=$((i - 1))
      fi
    done
    if [ $((SECONDS - start)) -ge "$wait_s" ]; then
      echo "checks: no free slot after ${wait_s}s; running anyway." >&2
      return 0
    fi
    if [ -z "$told" ]; then
      echo "checks: $slots runs are already going on this machine; waiting for a free slot (CRAFTSMAN_CHECK_SLOTS=0 skips the wait)." >&2
      told=1
    fi
    sleep 3
  done
}
