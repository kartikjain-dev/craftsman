# Responsive layout harness

`harness.mjs` checks a running web UI against [STANDARD.md](STANDARD.md). It loads every
configured route across the test matrix and writes `report.md`, `report.json`, screenshots and,
with a baseline, visual diffs.

## Tool choice

| Option | Decision |
|---|---|
| Playwright (Apache-2.0) | **Used.** Drives Chromium, Firefox and WebKit; sets viewport, DPR, touch, color scheme and reduced motion per context. Resolved from the project under test, never bundled. `playwright-core` with `--channel chrome` reuses an installed Chrome, so no browser download is needed. |
| axe-core (MPL-2.0) | **Used when installed.** WCAG 2.0–2.2 A/AA rules per theme. Without it the report lists accessibility rules as not run. |
| Playwright Test `toHaveScreenshot` | Not used: the test runner must resolve from the project, and this harness also runs where a project has no Playwright Test setup. The harness compares screenshots itself, inside the browser, with no image library. |
| Lighthouse | Not used per viewport: it is slow, and its layout signals (CLS, tap targets) duplicate checks the harness makes directly. Keep using it for performance (see `SKILL.md`, "Measuring web startup"). |
| CSS container queries | A layout technique, not a test tool. The standard recommends them for component breakpoints. |
| Paid visual-testing services | Not used. |

## Run it

```sh
# In the project under test, once:
npm i -D playwright-core axe-core      # or: playwright (bundled browsers)

# Start the app, then:
node "<craftsman>/skills/ui-craft/responsive/harness.mjs" \
  --config responsive.config.json --suite smoke --channel chrome
```

`<craftsman>` is the plugin directory (Claude Code) or `.agents` in your home folder (Codex export). When the
project does not want Playwright as a dependency, install it once in the default tool directory,
which the harness finds without any setting:

```sh
npm --prefix ~/.cache/craftsman-responsive-tools i playwright-core axe-core
node ~/.cache/craftsman-responsive-tools/node_modules/playwright-core/cli.js install chromium
```

A different tool directory can be named with `CRAFTSMAN_PLAYWRIGHT_DIR`.

| Option | Meaning |
|---|---|
| `--suite smoke\|extended` | Smoke for every change (17 runs per route, plus 2 per state or view); extended for releases and periodic audits (67 per route, plus 4 per state or view). |
| `--baseline <dir>` | A previous run's `screenshots/` directory. Changed screenshots get a `visual-change` finding and a red-overlay diff in `diffs/`. |
| `--zoom-mode simulate\|css` | How zoom rows are produced. See the zoom table in the standard. There is no `real` mode, because browsers offer no automation API for page zoom. |
| `--strict` | Exit 1 when error findings remain. **Advisory is the default**: findings never fail the run unless a blocking gate has been approved. |
| `--routes a,b`, `--no-screenshots`, `--dry-run` | Narrow the run, skip screenshots, or print the planned matrix. |

The base URL comes from `--base-url`, then `RESPONSIVE_BASE_URL`, then `baseUrl` in the config.
`file://` URLs work for static pages.

## Config

```json
{
  "schema": 1,
  "baseUrl": "http://127.0.0.1:3000",
  "contentSelector": "main",
  "routes": [
    {
      "name": "catalog",
      "path": "/",
      "purpose": "catalog",
      "ready": ".card",
      "contentSelector": ".page",
      "gridSelector": "#results",
      "mocks": [ { "url": "**/api/items", "jsonFile": "fixtures/items-500.json" } ],
      "theme": { "dark": [ { "select": "#theme", "value": "dark" } ] },
      "states": [
        { "name": "empty", "mocks": [ { "url": "**/api/items", "json": { "items": [] } } ], "ready": ".empty-state" },
        { "name": "error", "mocks": [ { "url": "**/api/items", "status": 500, "body": "{}" } ], "ready": "[role=alert]" },
        { "name": "loading", "mocks": [ { "url": "**/api/items", "delayMs": 20000 } ], "ready": null }
      ],
      "variants": [
        { "name": "list", "actions": [ { "select": "#view", "value": "list" } ] },
        { "name": "long-text", "actions": [ { "stressText": ".card h3", "repeat": 5 } ] }
      ]
    },
    { "name": "article", "path": "/about", "purpose": "reading", "contentSelector": "article" }
  ],
  "exceptions": [
    { "route": "catalog", "check": "underused-width", "minWidth": 5120, "reason": "Card art is capped at 4K resolution; owner accepted margins at 5K." }
  ]
}
```

- **purpose:** `reading`, `form`, `landing`, `catalog`, `dashboard`, `workspace`, `data` or
  `mixed`. Wide purposes get the unused-width check; reading purposes get the line-length check.
- **ready:** a selector to wait for, or `null` (for loading states).
- **mocks:** Playwright route globs answered with `json`, `jsonFile`, `body`, `status`,
  `delayMs` or `abort`. Use them for empty, error, loading and large-data states, with synthetic
  data only.
- **actions** (`route.actions`, `theme.<name>`, `states[].actions`, `variants[].actions`):
  `click`, `select`+`value`, `fill`+`value`, `press`, `waitFor`, `wait` (ms),
  `stressText`+`repeat`, `scriptFile`, and `evaluate` (a JavaScript string; the config is trusted
  project code).
- **thresholds:** override any value in `DEFAULT_THRESHOLDS` in `harness.mjs`.
- **suites:** override any axis of a suite, e.g.
  `"suites": { "smoke": { "widths": [320, 1280, 2560] } }`.
- **exceptions:** suppress one check for a route, purpose, width range or state. A reason is
  required, and applied exceptions are listed in every report.

A config that fails validation exits 2 with a list of the problems, before any browser starts.

## Checks

| Check | Severity | Measures |
|---|---|---|
| `horizontal-overflow` | error | Page `scrollWidth` exceeds the CSS viewport (reflow at 320px = WCAG 1.4.10). |
| `offscreen-content` | warn | Text or controls outside the viewport and not inside a scroll container. |
| `clipped-text` | warn | Text cut off by `overflow: hidden` without an ellipsis or line clamp. |
| `interactive-overlap` | warn | Two interactive elements overlap. |
| `touch-target` | warn | Targets under 24×24px at touch widths (≤ 768px). |
| `line-length` / `line-length-narrow` | warn / info | Characters per line of running text, against 90ch (130ch on wide purposes) and 20ch. |
| `underused-width` | warn | On wide purposes at ≥ 1280px, the content container leaves more than 20% of the viewport (and at least 160px) unused. |
| `focus-visible`, `focus-in-view`, `keyboard` | warn / info | Tab walk: each stop has an outline or box-shadow and is in view. |
| `axe:<rule>` | error (serious/critical) or warn | axe-core WCAG A/AA rules. |
| `page-error`, `run-error` | error | Uncaught errors, console errors, failed navigation or actions. |
| `visual-change` | warn | Pixel difference against the baseline above `maxDiffRatio`. |

Metrics per run include the content width and fraction, grid column count, minimum item width,
maximum measure and tab-stop count, so a report shows that a grid really gains columns on 4K.

## Quality-gate integration (advisory)

- **ui-designer / coder:** run the smoke suite on the routes a UI change touches, and attach
  `report.md` to the handoff.
- **reviewer:** a UI diff without a responsive report is a review comment, not a block.
- **Pre-merge CI (optional):** run the smoke suite without `--strict` and upload the report
  directory as an artifact.
- **Periodic audit:** run the extended suite on a schedule the project chooses. This repository
  defines the suite but activates no schedule.
- **Blocking:** add `--strict` only after the owner approves a blocking gate. Workspace overlays
  cannot switch `quality_gates.responsive.mode` to blocking (see `workspace-overlays`).

## Rollback

The harness changes nothing in the project under test. To stop using it, delete the project's
`responsive.config.json` and the CI step that calls it. Reports and screenshots go to
`responsive-report/` unless `--out` says otherwise; add that directory to `.gitignore`.
