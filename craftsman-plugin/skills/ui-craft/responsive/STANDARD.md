# Responsive UI and adaptive layout standard

Version 1.0.0. Part of the `ui-craft` skill. The harness in this directory checks the measurable
parts; everything else is reviewed against this text.

The standard applies to every UI surface on every target the project ships: web pages and web
apps (DOM or canvas), and native Android, iOS and Flutter apps. Change the version when a rule
changes meaning, and record the change at the end of this file.

## 1. Decide the page's purpose first

Layout follows what the page is for. Give every route or screen one purpose and record it in the
harness config (`purpose`). The purpose decides which width rules apply.

| Purpose | Examples | Width rule |
|---|---|---|
| `reading` | articles, docs, long descriptions | Cap the text column at a readable measure (45–75 characters, never over 90). Extra width becomes margin or a side rail, never longer lines. |
| `form` | sign-in, settings, checkout, a focused editor | Cap the form at a comfortable width (about 32–48rem). Do not stretch inputs across a wide screen. |
| `landing` | marketing and home heroes | Text keeps a reading measure, while art and backgrounds may span the full width. |
| `catalog` | card grids, search results, galleries | Use the available width. Add columns as the container grows, and keep card width within a min/max range. |
| `dashboard` | widgets, metrics, overviews | Use the available width with an adaptive grid. Panels reflow; no fixed desktop canvas. |
| `workspace`, `data` | editors, boards, tables, engineering tools | Use the full width. Add panes, rails or columns before adding whitespace. |
| `mixed` | anything else | Apply each region's rule to that region. |

Full width is a decision, not a default. Never stretch a reading column or a focused form to fill
a 4K screen, and never centre a catalog or dashboard in a fixed 1280px box with half the screen
empty.

## 2. Fluid by default

- Size containers with fluid units and clamps: `width: calc(100% - 2 * var(--gutter))`,
  `clamp()`, `min()`, `max()`, `minmax()`. A fixed `width: 1280px` or `max-width: 1200px` on a
  wide-purpose page's main container is a defect.
- Gutters scale with the viewport inside a range, e.g. `clamp(12px, 2vw, 48px)`.
- Grids add columns from the container's width:
  `grid-template-columns: repeat(auto-fill, minmax(min(100%, 16rem), 1fr))`. Choose the minimum
  from the component's content, not from a breakpoint list.
- Components get a minimum and a maximum size. A card narrower than its content clips text; a
  card wider than about two minimum widths wastes space and should become another column.
- Give flex and grid children `min-width: 0` so long words and URLs wrap instead of widening the
  page, and use `overflow-wrap: anywhere` on user content.
- Measure the slot, not the window (see `SKILL.md`): container queries (`@container`) on the
  web, `LayoutBuilder` in Flutter, window size classes in Compose. Viewport media queries are for
  page-level structure only.

## 3. Regions and components

| Region | Narrow (< 640px) | Medium (640–1023px) | Wide (≥ 1024px) | Very wide (≥ 1920px) |
|---|---|---|---|---|
| Navigation | Bottom bar or menu button with a sheet; at most 5 primary destinations visible | Rail or collapsible drawer | Rail or sidebar | Sidebar; may show labels and secondary sections |
| Sidebars and filters | Behind a button, opening as a sheet; applied filters stay visible as chips | Collapsible panel | Inline panel with a clamped width (e.g. `clamp(12rem, 15vw, 18rem)`) | Same panel; extra width goes to content |
| Cards | 1 column | 2–3 columns | auto-fill | auto-fill; consider a larger minimum card width |
| Tables | Reflow to stacked cards, or keep a horizontally scrollable table **inside its own container** with a sticky first column | Scroll container | Full table | Full table; avoid line lengths over about 120 characters in text cells |
| Dialogs | Full-screen or bottom sheet | Centered, `width: min(100% - 2rem, 32rem)` | Same | Same; a dialog never grows with the screen |
| Forms | One column, full width | One column, capped | Capped; related short fields may share a row | Capped |

Horizontal scrolling is allowed only inside a component designed for it (a table, a carousel, a
code block), never on the page.

## 4. Touch, pointer and keyboard

- Touch targets are at least 24×24 CSS px (WCAG 2.5.8) and should be 44–48px for primary
  actions. Inline links in running text are exempt.
- Nothing depends on hover on touch devices. Gate hover styles with `@media (hover: hover)`.
- Every interactive element is reachable by Tab in a logical order, shows a visible focus
  indicator, and stays in view when focused (no focus behind a sticky header).
- Size full-height layouts with `dvh`, respect safe-area insets, and keep the focused field
  visible above the soft keyboard.

## 5. Zoom, text scaling and reflow

- At 400% zoom on a 1280px-wide window (equivalent to a 320px viewport) content reflows into one
  column with no two-dimensional scrolling (WCAG 1.4.10). The 320px row of the matrix covers it.
- At 200% text size nothing clips, overlaps or disappears (WCAG 1.4.4). Size text in `rem`/`em`,
  let containers grow with their content, and never put scaled text in a fixed-height box.
- Zooming out (50–80%) behaves like a wider screen. A wide-purpose page must use the extra width
  then too. This is the most common source of "huge empty margins" reports.
- Native: honour the platform font scale (Android font size, iOS Dynamic Type, Flutter
  `TextScaler`). Cap it only where a fixed layout is unavoidable, and never disable it.

### How zoom is tested, and what that does not prove

| Method | What it does | Where used |
|---|---|---|
| Real browser zoom (Ctrl/Cmd +/−) | Changes CSS px per device px for the page; media queries, `vw` and `devicePixelRatio` all change. | **No automation API exists** in Playwright or the DevTools protocol. Check manually when a finding depends on it. |
| Zoom-equivalent viewport simulation (harness default) | CSS viewport = window ÷ zoom, `deviceScaleFactor` = zoom. Media queries, `vw` and DPR match browser zoom; the browser's minimum font size and scrollbar width can still differ. | Harness `--zoom-mode simulate`. Reports label it "not real browser zoom". |
| CSS `zoom` on the root element | Scales rendering, but media queries and `vw` still see the unzoomed viewport. | Harness `--zoom-mode css`, for diagnosis only. |
| Device scaling (OS display scale, `--force-device-scale-factor`) | Changes DPR for the whole browser. | Not a substitute for page zoom. |
| Viewport resize | Changes width only, at DPR 1. | The width matrix. |

Never report a zoom check as passed without naming the method.

## 6. Themes

Support light, dark and system themes, following `prefers-color-scheme` unless the user picked
one. Test both themes: contrast failures and invisible borders are usually theme-specific. Theme
changes must not change layout.

## 7. Content stress

Every list, grid and table is checked with:

- **Long text:** unbroken URLs, 60-character words, three-line titles, translated strings about
  40% longer than English.
- **Large data sets:** hundreds of rows, virtualized where the platform needs it, with no layout
  shift as data loads.
- **Empty, loading and error states:** same container sizes as the loaded state (skeletons, not
  collapsed blank areas). Errors explain what happened and how to recover.
- **Views:** grid, list and compact views each follow the rules for their purpose.

## 8. Test matrix

CSS viewport widths: 320, 360, 390, 430, 640, 768, 1024, 1280, 1440, 1920, 2560, 3440, 3840, 5120.
Zoom levels: 50, 67, 80, 100, 125, 150, 200, 400%.

The harness runs each axis around a baseline instead of the full cartesian product:

| Axis | Smoke (every change) | Extended (release, periodic audit) |
|---|---|---|
| Width (light theme, portrait) | 320, 390, 768, 1280, 1920, 3840 | all 14 widths |
| Theme (dark) | 390, 1440 | all 14 widths |
| Zoom (simulated, at 1440 and 1920 windows) | 50, 200% at 1440 | all 8 levels at 1440 and 1920 |
| Text scale | 200% at 390, 1280 | 150% and 200% at 320, 390, 768, 1280, 1920 |
| Landscape | none | 360, 390, 430, 768, 1024 |
| States and views (from config) | 390, 1440 | 320, 768, 1440, 2560 |
| axe-core (light and dark) | 390, 1440 | 320, 768, 1440, 2560 |
| Keyboard walk | 1280 | 390, 1280 |

Projects may add axes or widths in their config. They may not remove a width from the extended
suite without an exception that gives a reason.

### Native targets

The web harness does not run native UIs. Use the platform's own tools and the same matrix
concepts:

- **Flutter:** widget or golden tests that loop over sizes with `tester.view.physicalSize` and
  `devicePixelRatio`, `MediaQuery` `textScaler` at 1.0, 1.5 and 2.0, both `ThemeMode`s, and
  `tester.takeException()` to catch `RenderFlex overflowed` errors. Flutter web renders to a
  canvas, so DOM checks in the web harness do not see its layout; use the harness there for
  screenshots, page errors and zoom simulation only.
- **Android (Compose/Views):** Compose UI tests or screenshot tests (Roborazzi, Paparazzi) with
  `DeviceConfigurationOverride` for font scale, screen size and dark mode, plus the Accessibility
  Test Framework checks in Espresso.
- **iOS (SwiftUI):** previews or snapshot tests across size classes and Dynamic Type sizes.

## 9. Severity and acceptance

| Severity | Examples | Expected action |
|---|---|---|
| error | page-level horizontal scroll, content unreachable, page error, axe serious/critical | Fix before release. Blocks only where a blocking gate has been approved. |
| warn | underused width on a wide-purpose page, overlap, clipped text, small touch target, missing focus ring, line length over the limit, visual change | Fix, or record an exception with a reason. |
| info | narrow measure on a phone, missing optional tool | Review. |

An intentional deviation is an **exception** in the harness config: route, check, optional width
range or state, and a reason. Exceptions are reported in every run, never silently dropped.

Acceptance is evidence-based: a report with screenshots, metrics and the method used for each
row. "Looks fine" without a report is not acceptance.

## Changelog

- 1.0.0: first version.
