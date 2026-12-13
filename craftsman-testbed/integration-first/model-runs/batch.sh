#!/usr/bin/env bash
# batch.sh <specfile> [parallel]  — each spec line: id|path|variant|policy|offline(0/1)|permission-mode|prompt
# Stops launching new runs once any run reports a usage-limit error.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
P="${2:-4}"
run_one() {
  IFS='|' read -r id path variant policy offline pmode prompt <<<"$1"
  [ -z "$id" ] && return 0
  case "$id" in \#*) return 0 ;; esac
  if [ -f /tmp/us189-runs/STOP ]; then echo "{\"id\":\"$id\",\"skipped\":\"usage limit\"}"; return 0; fi
  extra=(); [ "$offline" = 1 ] && extra+=(--offline)
  python3 "$HERE/run.py" --id "$id" --path "$path" --variant "$variant" --policy "$policy" --permission-mode "${pmode:-acceptEdits}" "${extra[@]}" --prompt "$prompt" 2>&1 | tail -1
  if grep -qiE 'usage limit|rate_limit_error|hit your limit|limit reached' "/tmp/us189-runs/$id.jsonl" 2>/dev/null; then touch /tmp/us189-runs/STOP; fi
}
export -f run_one; export HERE
grep -v '^[[:space:]]*$' "$1" | tr '\n' '\0' | xargs -0 -P "$P" -I{} bash -c 'run_one "$@"' _ {}
