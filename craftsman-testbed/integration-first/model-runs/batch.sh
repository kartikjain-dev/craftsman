#!/usr/bin/env bash
# batch.sh <specfile> [parallel]
# Each spec line: id|path|variant|policy|offline(0/1)|permission-mode|prompt  (# starts a comment)
# Runs up to [parallel] sessions at once (default 4). Once any run gets a
# rejected rate-limit event (usage limit), no new run starts: the rest are
# printed as skipped. run_one takes no stdin: a backgrounded job inherits the spec file,
# and `claude -p` appends piped stdin to its prompt (found 2026-12-19). Uses a plain job
# loop, not xargs -I (macOS xargs does not substitute into lines longer than 255 bytes).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
P="${2:-4}"
STOP=/tmp/us189-runs/STOP
mkdir -p /tmp/us189-runs

run_one() {
  local id path variant policy offline pmode prompt
  IFS='|' read -r id path variant policy offline pmode prompt <<<"$1"
  if [ -f "$STOP" ]; then echo "{\"id\": \"$id\", \"skipped\": \"usage limit\"}"; return 0; fi
  local extra=()
  [ "$offline" = 1 ] && extra+=(--offline)
  python3 "$HERE/run.py" --id "$id" --path "$path" --variant "$variant" --policy "$policy" \
    --permission-mode "${pmode:-acceptEdits}" ${extra[@]+"${extra[@]}"} --prompt "$prompt" 2>&1 </dev/null | tail -1
  if grep -q '"rate_limit_info":{"status":"rejected"' "/tmp/us189-runs/$id.jsonl" 2>/dev/null; then
    touch "$STOP"
  fi
}

while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in ''|'#'*) continue ;; esac
  while [ "$(jobs -rp | wc -l | tr -d ' ')" -ge "$P" ]; do sleep 2; done
  if [ -f "$STOP" ]; then
    echo "{\"id\": \"${line%%|*}\", \"skipped\": \"usage limit\"}"
    continue
  fi
  run_one "$line" &
  sleep 1
done < "$1"
wait
