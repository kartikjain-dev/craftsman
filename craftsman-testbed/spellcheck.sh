#!/usr/bin/env bash
# The one spellcheck of the prose: run-checks.sh and the hosted workflow both run this file,
# so both check the same files with the same ignored words. The workflow pins the codespell version;
# another version's dictionary can differ.
# Exit 0 = clean, 3 = codespell not installed, 1 = a finding or codespell's own failure.

cd "$(dirname "$0")/.." || exit 1

codespell=()
if codespell --version >/dev/null 2>&1; then
  codespell=(codespell)
else
  # Installed as a module only. Each candidate is run, not just located (see pick_python in run-checks.sh).
  for pybin in python3 python; do
    if "$pybin" -m codespell_lib --version >/dev/null 2>&1; then
      codespell=("$pybin" -m codespell_lib)
      break
    fi
  done
fi
if [[ ${#codespell[@]} -eq 0 ]]; then
  echo "codespell is not installed (pip install codespell==2.4.3)"
  exit 3
fi

echo "codespell $("${codespell[@]}" --version)"
# codespell before 2.3 exits with the number of findings: 3 would read as "not installed", and 256 as clean.
found=$("${codespell[@]}" \
  --ignore-words-list "iff,missable" \
  --skip ".git,*.json,*.yml,*.yaml,*.lock,craftsman-testbed,docs/_config.yml,_site" \
  README.md craftsman-plugin/README.md CONTRIBUTING.md \
  craftsman-plugin/agents craftsman-plugin/skills craftsman-plugin/commands \
  craftsman-plugin/hooks docs); status=$?
[[ -n $found ]] && printf '%s\n' "$found"
[[ $status -eq 0 && $found != *"==>"* ]] || exit 1
exit 0
