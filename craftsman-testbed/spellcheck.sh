#!/usr/bin/env bash
# The one spellcheck of the prose: run-checks.sh and the hosted workflow both run this file,
# so what passes on your machine passes there. The workflow pins the codespell version.
# Exit 0 = clean, 3 = codespell not installed, anything else = codespell's own failure.

cd "$(dirname "$0")/.." || exit 1

codespell=()
if command -v codespell >/dev/null 2>&1; then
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
"${codespell[@]}" \
  --ignore-words-list "iff,missable" \
  --skip ".git,*.json,*.yml,*.yaml,*.lock,craftsman-testbed,docs/_config.yml,_site" \
  README.md craftsman-plugin/README.md CONTRIBUTING.md \
  craftsman-plugin/agents craftsman-plugin/skills craftsman-plugin/commands \
  craftsman-plugin/hooks docs
