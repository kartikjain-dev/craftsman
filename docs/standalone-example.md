---
title: Standalone example
---

# Using craftsman on an unrelated project

This walk-through uses a fictional static site, `acme-docs`, with no prior craftsman setup.

## 1. Install

```sh
claude plugin marketplace add kartikjain-dev/craftsman
claude plugin install craftsman@craftsman
```

For Codex, export the agents and skills once:

```sh
<plugin-dir>/scripts/craftsman-export codex
```

Nothing else is required. With no overlays, sessions get the framework defaults only, and the
`workspace-overlays` index stays empty.

## 2. Optional: private overlays

Say the project lives in `~/work/acme/acme-docs` and the team keeps other repositories in
`~/work/acme/`. Add shared team rules and repository notes outside the repository:

```text
~/work/acme/.craftsman/overlay.md                      # team conventions (layer 3)
~/work/acme/.craftsman/repos/acme-docs/overlay.md      # routes and exceptions for this repo (layer 4)
~/work/acme/.craftsman/repos/acme-docs/overlay.json
```

```json
{ "schema": 1, "layer": "acme-docs", "settings": { "responsive": { "config": "~/work/acme/.craftsman/repos/acme-docs/responsive.config.json" } } }
```

Check the result, then wire Codex:

```sh
python3 <skills-dir>/workspace-overlays/scripts/resolve.py check ~/work/acme/acme-docs
python3 <skills-dir>/workspace-overlays/scripts/resolve.py codex
```

## 3. Responsive checks

```sh
cd ~/work/acme/acme-docs
npm i -D playwright-core axe-core
cat > responsive.config.json <<'EOF'
{
  "schema": 1,
  "baseUrl": "http://127.0.0.1:8080",
  "routes": [
    { "name": "home", "path": "/", "purpose": "landing", "contentSelector": "main" },
    { "name": "guide", "path": "/guide/", "purpose": "reading", "contentSelector": "article" },
    { "name": "search", "path": "/search/?q=api", "purpose": "catalog", "contentSelector": ".results", "gridSelector": ".results ul" }
  ]
}
EOF
npx serve -l 8080 . &      # or the project's own dev server
node <skills-dir>/ui-craft/responsive/harness.mjs --config responsive.config.json --channel chrome
```

Open `responsive-report/<timestamp>/report.md`. The run is advisory: it lists findings and exits 0.
Add `responsive-report/` to `.gitignore`.

## 4. Verify it works without any configuration

```sh
CRAFTSMAN_OVERLAYS=off python3 <skills-dir>/workspace-overlays/scripts/resolve.py resolve .
```

The output shows only `framework defaults` as a source.
