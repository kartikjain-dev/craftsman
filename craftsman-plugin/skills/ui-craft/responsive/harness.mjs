#!/usr/bin/env node
// Responsive layout harness for web UIs (Responsive UI standard v1).
//
// Loads each configured route across a matrix of CSS viewport widths, zoom
// levels, themes, text scales, orientations, UI states and view variants, then
// records measurable layout diagnostics, screenshots, optional axe-core
// results and optional visual-regression diffs.
//
// Playwright and axe-core are NOT bundled. They are resolved from the project
// under test (its node_modules), then from CRAFTSMAN_PLAYWRIGHT_DIR, then from
// the default tool directory ~/.cache/craftsman-responsive-tools. See README.md
// next to this file.
//
// Advisory by default: findings never change the exit status unless --strict
// is passed. Exit codes: 0 ok/advisory, 1 strict failure, 2 usage/config error.

import { createRequire } from 'node:module';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import os from 'node:os';

export const STANDARD_VERSION = '1.0.0';
export const ALL_WIDTHS = [320, 360, 390, 430, 640, 768, 1024, 1280, 1440, 1920, 2560, 3440, 3840, 5120];
export const ALL_ZOOMS = [50, 67, 80, 100, 125, 150, 200, 400];
const HEIGHT_FOR_WIDTH = {
  320: 568, 360: 800, 390: 844, 430: 932, 640: 960, 768: 1024, 1024: 1366,
  1280: 800, 1440: 900, 1920: 1080, 2560: 1440, 3440: 1440, 3840: 2160, 5120: 2880,
};
const WIDE_PURPOSES = new Set(['dashboard', 'catalog', 'workspace', 'data']);
const MEASURE_PURPOSES = new Set(['reading', 'form', 'landing']);

// Shared tool directory used when neither the project nor CRAFTSMAN_PLAYWRIGHT_DIR provides Playwright.
export const DEFAULT_TOOL_DIR = path.join(os.homedir(), '.cache', 'craftsman-responsive-tools');

export const SUITES = {
  smoke: {
    widths: [320, 390, 768, 1280, 1920, 3840],
    themes: ['light', 'dark'],
    themeWidths: [390, 1440],
    zooms: [50, 100, 200],
    zoomBaseWidths: [1440],
    textScales: [2],
    textScaleWidths: [390, 1280],
    landscapeWidths: [],
    axeWidths: [390, 1440],
    keyboardWidths: [1280],
    stateWidths: [390, 1440],
  },
  extended: {
    widths: ALL_WIDTHS,
    themes: ['light', 'dark'],
    themeWidths: ALL_WIDTHS,
    zooms: ALL_ZOOMS,
    zoomBaseWidths: [1440, 1920],
    textScales: [1.5, 2],
    textScaleWidths: [320, 390, 768, 1280, 1920],
    landscapeWidths: [360, 390, 430, 768, 1024],
    axeWidths: [320, 768, 1440, 2560],
    keyboardWidths: [390, 1280],
    stateWidths: [320, 768, 1440, 2560],
  },
};

export const DEFAULT_THRESHOLDS = {
  // Wide purposes: horizontal space left unused by the content container.
  maxUnusedFraction: 0.2, // of viewport width
  minUnusedPx: 160, // never flag less than this much
  utilizationMinWidth: 1280,
  // Reading measure (characters per line) for running text.
  maxMeasureCh: 90,
  maxMeasureChWide: 130,
  minMeasureCh: 20,
  // Touch targets (WCAG 2.5.8 minimum) on touch profiles.
  minTargetPx: 24,
  touchMaxWidth: 768,
  // Interactive overlap smaller than this area (px²) is ignored.
  overlapMinArea: 16,
  // Visual regression.
  pixelThreshold: 32,
  maxDiffRatio: 0.002,
};

const ZOOM_LABELS = {
  simulate: 'zoom-equivalent viewport simulation (CSS viewport = window ÷ zoom, devicePixelRatio × zoom); not real browser zoom',
  css: 'CSS `zoom` on the root element (diagnostic only: media queries and vw do not change, unlike browser zoom)',
};

function usage() {
  return `Usage: harness.mjs --config <file> [options]

  --config <file>      Harness config (JSON). Required.
  --suite <name>       smoke (default) or extended.
  --out <dir>          Output directory (default: responsive-report/<timestamp>).
  --base-url <url>     Override config.baseUrl.
  --routes <a,b>       Only run these route names.
  --baseline <dir>     Compare screenshots with a previous run's screenshots dir.
  --zoom-mode <mode>   simulate (default) or css.
  --browser <name>     chromium (default), firefox or webkit.
  --channel <name>     Browser channel, e.g. chrome (uses the installed Chrome).
  --project <dir>      Where to resolve playwright/axe-core from (default: config dir).
  --no-screenshots     Skip screenshots (faster).
  --strict             Exit 1 when any error-severity finding remains.
  --dry-run            Print the planned matrix without launching a browser.
`;
}

export function parseArgs(argv) {
  const opts = { suite: 'smoke', zoomMode: 'simulate', browser: 'chromium', screenshots: true, strict: false, dryRun: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const next = () => {
      if (i + 1 >= argv.length) throw new UsageError(`${a} needs a value`);
      return argv[++i];
    };
    switch (a) {
      case '--config': opts.config = next(); break;
      case '--suite': opts.suite = next(); break;
      case '--out': opts.out = next(); break;
      case '--base-url': opts.baseUrl = next(); break;
      case '--routes': opts.routes = next().split(',').map((s) => s.trim()).filter(Boolean); break;
      case '--baseline': opts.baseline = next(); break;
      case '--zoom-mode': opts.zoomMode = next(); break;
      case '--browser': opts.browser = next(); break;
      case '--channel': opts.channel = next(); break;
      case '--project': opts.project = next(); break;
      case '--no-screenshots': opts.screenshots = false; break;
      case '--strict': opts.strict = true; break;
      case '--dry-run': opts.dryRun = true; break;
      case '-h': case '--help': opts.help = true; break;
      default: throw new UsageError(`unknown option ${a}`);
    }
  }
  return opts;
}

class UsageError extends Error {}

const ROUTE_PURPOSES = new Set([...WIDE_PURPOSES, ...MEASURE_PURPOSES, 'mixed']);

export function validateConfig(config) {
  const errors = [];
  if (!config || typeof config !== 'object' || Array.isArray(config)) return ['config must be a JSON object'];
  if (config.schema !== undefined && config.schema !== 1) errors.push(`unsupported schema ${config.schema} (expected 1)`);
  if (config.baseUrl !== undefined && typeof config.baseUrl !== 'string') errors.push('baseUrl must be a string');
  if (!Array.isArray(config.routes) || config.routes.length === 0) errors.push('routes must be a non-empty array');
  const names = new Set();
  for (const [i, r] of (Array.isArray(config.routes) ? config.routes : []).entries()) {
    const where = `routes[${i}]`;
    if (!r || typeof r !== 'object') { errors.push(`${where} must be an object`); continue; }
    if (typeof r.name !== 'string' || !/^[A-Za-z0-9._-]+$/.test(r.name)) errors.push(`${where}.name must match [A-Za-z0-9._-]+`);
    else if (names.has(r.name)) errors.push(`${where}.name "${r.name}" is duplicated`);
    else names.add(r.name);
    if (typeof r.path !== 'string') errors.push(`${where}.path must be a string`);
    if (r.purpose !== undefined && !ROUTE_PURPOSES.has(r.purpose)) errors.push(`${where}.purpose must be one of ${[...ROUTE_PURPOSES].join(', ')}`);
    for (const key of ['states', 'variants']) {
      if (r[key] !== undefined && !Array.isArray(r[key])) errors.push(`${where}.${key} must be an array`);
    }
  }
  if (config.exceptions !== undefined) {
    if (!Array.isArray(config.exceptions)) errors.push('exceptions must be an array');
    else for (const [i, e] of config.exceptions.entries()) {
      if (!e || typeof e.reason !== 'string' || e.reason.trim().length < 8) errors.push(`exceptions[${i}] needs a reason (8+ characters)`);
      if (!e || typeof e.check !== 'string') errors.push(`exceptions[${i}].check must name a check`);
    }
  }
  if (config.suites !== undefined && (typeof config.suites !== 'object' || Array.isArray(config.suites))) errors.push('suites must be an object');
  return errors;
}

function heightFor(width) {
  return HEIGHT_FOR_WIDTH[width] ?? Math.round(width * 0.5625);
}

// Builds the run matrix as independent axes around a baseline rather than a
// full cartesian product, so the extended suite stays tractable.
export function planMatrix(config, suiteName, zoomMode = 'simulate') {
  const suite = { ...(SUITES[suiteName] ?? {}), ...((config.suites ?? {})[suiteName] ?? {}) };
  if (!SUITES[suiteName] && !(config.suites ?? {})[suiteName]) throw new UsageError(`unknown suite ${suiteName}`);
  const runs = [];
  const add = (r) => runs.push({ theme: 'light', zoom: 100, textScale: 1, orientation: 'portrait', state: 'default', variant: 'default', ...r });
  for (const route of config.routes) {
    const states = [{ name: 'default' }, ...(route.states ?? [])];
    const variants = [{ name: 'default' }, ...(route.variants ?? [])];
    for (const width of suite.widths) {
      add({ route: route.name, axis: 'width', width, height: heightFor(width) });
    }
    for (const theme of suite.themes.filter((t) => t !== 'light')) {
      for (const width of suite.themeWidths) {
        add({ route: route.name, axis: 'theme', width, height: heightFor(width), theme });
      }
    }
    for (const base of suite.zoomBaseWidths) {
      for (const zoom of suite.zooms.filter((z) => z !== 100)) {
        add({ route: route.name, axis: 'zoom', zoomMode, baseWidth: base, width: base, height: heightFor(base), zoom });
      }
    }
    for (const scale of suite.textScales) {
      for (const width of suite.textScaleWidths) add({ route: route.name, axis: 'text-scale', width, height: heightFor(width), textScale: scale });
    }
    for (const width of suite.landscapeWidths) {
      add({ route: route.name, axis: 'orientation', width: heightFor(width), height: width, orientation: 'landscape', portraitWidth: width });
    }
    for (const state of states.slice(1)) {
      for (const width of suite.stateWidths) add({ route: route.name, axis: 'state', width, height: heightFor(width), state: state.name });
    }
    for (const variant of variants.slice(1)) {
      for (const width of suite.stateWidths) add({ route: route.name, axis: 'variant', width, height: heightFor(width), variant: variant.name });
    }
    for (const width of suite.axeWidths) {
      for (const theme of suite.themes) add({ route: route.name, axis: 'axe', width, height: heightFor(width), theme, axe: true, screenshot: false });
    }
    for (const width of suite.keyboardWidths) add({ route: route.name, axis: 'keyboard', width, height: heightFor(width), keyboard: true, screenshot: false });
  }
  return { suite, runs };
}

export function runId(r) {
  const parts = [r.route, r.axis, `${r.width}x${r.height}`];
  if (r.zoom !== 100) parts.push(`zoom${r.zoom}-${r.zoomMode}`);
  if (r.theme !== 'light') parts.push(r.theme);
  if (r.textScale !== 1) parts.push(`text${r.textScale}x`);
  if (r.orientation !== 'portrait') parts.push(r.orientation);
  if (r.state !== 'default') parts.push(`state-${r.state}`);
  if (r.variant !== 'default') parts.push(`view-${r.variant}`);
  return parts.join('__').replace(/[^A-Za-z0-9._-]/g, '_');
}

function resolveModule(name, dirs) {
  for (const dir of dirs.filter(Boolean)) {
    try {
      const req = createRequire(path.join(path.resolve(dir), 'noop.js'));
      return { mod: req(name), version: req(`${name}/package.json`).version, from: dir };
    } catch { /* try next */ }
  }
  return null;
}

// Pure diagnostics that run inside the page. Kept self-contained: it is
// serialized and evaluated by the browser.
function collectDiagnostics(opts) {
  // Mobile emulation widens the layout viewport to fit oversized content, so
  // measure against the configured CSS viewport, not innerWidth.
  const vw = opts.viewportWidth ?? window.innerWidth;
  const vh = opts.viewportHeight ?? window.innerHeight;
  const doc = document.documentElement;
  const visible = (el) => {
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none' || Number(s.opacity) === 0) return false;
    // Content of a closed <details> (or content-visibility: hidden) keeps a box but is not shown.
    if (el.checkVisibility && !el.checkVisibility()) return false;
    const r = el.getBoundingClientRect();
    // Visually hidden helpers (sr-only text, skip links until focused) are 1px boxes.
    if (r.width <= 2 || r.height <= 2) return false;
    if (s.clipPath === 'inset(50%)' || /rect\(0(px)?,? 0(px)?,? 0(px)?,? 0(px)?\)/.test(s.clip)) return false;
    return true;
  };
  const describe = (el) => {
    let d = el.tagName.toLowerCase();
    if (el.id) d += `#${el.id}`;
    const cls = typeof el.className === 'string' ? el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2) : [];
    if (cls.length) d += `.${cls.join('.')}`;
    return d;
  };
  const scrollsX = (el) => {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX;
      if ((o === 'auto' || o === 'scroll') && p.scrollWidth > p.clientWidth) return true;
      if (o === 'hidden' || o === 'clip') return true;
    }
    return false;
  };
  const out = { viewport: { width: vw, height: vh, dpr: window.devicePixelRatio }, findings: [], metrics: {} };
  const add = (check, severity, message, data) => out.findings.push({ check, severity, message, ...(data ? { data } : {}) });

  // 1. Horizontal overflow / reflow.
  const scrollWidth = Math.max(doc.scrollWidth, document.body ? document.body.scrollWidth : 0);
  out.metrics.scrollWidth = scrollWidth;
  if (scrollWidth > vw + 1) add('horizontal-overflow', 'error', `page scrolls horizontally: ${scrollWidth}px content in a ${vw}px viewport`, { scrollWidth });

  const all = [...document.querySelectorAll('body *')].slice(0, opts.maxElements);
  // 2. Elements escaping the viewport (clipping when overflow is hidden).
  const escaping = [];
  for (const el of all) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect();
    if ((r.right > vw + 1 || r.left < -1) && getComputedStyle(el).position !== 'fixed' && !scrollsX(el)) {
      const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
      if (hasText || el.matches('a,button,input,select,textarea,img,svg,[role]')) escaping.push(`${describe(el)} [${Math.round(r.left)}..${Math.round(r.right)}]`);
    }
  }
  if (escaping.length) add('offscreen-content', 'warn', `${escaping.length} element(s) extend outside the viewport`, { examples: escaping.slice(0, 8) });

  // 2b. Sideways scrolling inside a container that is not built for it
  // (tables, code and opted-in carousels are). Catches sidebars and panels whose
  // fixed width no longer fits scaled text.
  const sideways = [];
  for (const el of all) {
    const s = getComputedStyle(el);
    if (!['auto', 'scroll'].includes(s.overflowX) || el.scrollWidth <= el.clientWidth + 1 || !visible(el)) continue;
    if (el.matches('pre, code, textarea, [data-scroll-x], [role=tablist]') || el.querySelector('table, pre') || el.closest('[data-scroll-x]')) continue;
    sideways.push(`${describe(el)} (${el.scrollWidth}px content in ${el.clientWidth}px)`);
  }
  if (sideways.length) add('scroll-overflow-x', 'warn', `${sideways.length} container(s) scroll sideways; their content no longer fits`, { examples: sideways.slice(0, 8) });

  // 3. Clipped text (text cut by overflow:hidden without an ellipsis).
  const clipped = [];
  for (const el of all) {
    if (!visible(el)) continue;
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    const s = getComputedStyle(el);
    const hides = ['hidden', 'clip'].includes(s.overflowX) || ['hidden', 'clip'].includes(s.overflowY);
    if (!hides || s.textOverflow === 'ellipsis' || Number(s.webkitLineClamp) > 0) continue;
    if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 2) clipped.push(describe(el));
  }
  if (clipped.length) add('clipped-text', 'warn', `${clipped.length} text element(s) are cut off by overflow without an ellipsis`, { examples: clipped.slice(0, 8) });

  // 4. Interactive elements overlapping each other.
  const interactive = [...document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[tabindex]:not([tabindex="-1"])')]
    .filter(visible).slice(0, 300);
  const rects = interactive.map((el) => el.getBoundingClientRect());
  const overlaps = [];
  for (let i = 0; i < interactive.length; i++) {
    for (let j = i + 1; j < interactive.length; j++) {
      if (interactive[i].contains(interactive[j]) || interactive[j].contains(interactive[i])) continue;
      const a = rects[i]; const b = rects[j];
      const w = Math.min(a.right, b.right) - Math.max(a.left, b.left);
      const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (w > 0 && h > 0 && w * h >= opts.thresholds.overlapMinArea) overlaps.push(`${describe(interactive[i])} × ${describe(interactive[j])}`);
    }
  }
  if (overlaps.length) add('interactive-overlap', 'warn', `${overlaps.length} pair(s) of interactive elements overlap`, { examples: overlaps.slice(0, 8) });

  // 5. Touch target size on touch profiles (inline links in running text are exempt, per WCAG 2.5.8).
  if (opts.touch) {
    const small = [];
    const min = opts.thresholds.minTargetPx;
    // Effective target: a control's own box joined with its label's box.
    const targets = interactive.map((el, i) => {
      let { left, top, right, bottom } = rects[i];
      for (const label of el.labels ?? []) {
        const l = label.getBoundingClientRect();
        if (l.width && l.height) { left = Math.min(left, l.left); top = Math.min(top, l.top); right = Math.max(right, l.right); bottom = Math.max(bottom, l.bottom); }
      }
      return { left, top, right, bottom, width: right - left, height: bottom - top };
    });
    const hit = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    const zone = (t) => {
      const cx = (t.left + t.right) / 2; const cy = (t.top + t.bottom) / 2;
      return { left: cx - min / 2, right: cx + min / 2, top: cy - min / 2, bottom: cy + min / 2 };
    };
    interactive.forEach((el, i) => {
      const t = targets[i];
      if (t.width >= min && t.height >= min) return;
      // WCAG 2.5.8 exceptions: inline links in text, and undersized targets with clear spacing.
      if (el.tagName === 'A' && el.closest('p,li,dd,td')) return;
      const z = zone(t);
      const crowded = targets.some((o, j) => j !== i && !interactive[j].contains(el) && !el.contains(interactive[j])
        && (hit(z, o) || ((o.width < min || o.height < min) && hit(z, zone(o)))));
      if (crowded) small.push(`${describe(el)} ${Math.round(t.width)}×${Math.round(t.height)}`);
    });
    if (small.length) add('touch-target', 'warn', `${small.length} touch target(s) smaller than ${opts.thresholds.minTargetPx}×${opts.thresholds.minTargetPx}px without clear spacing`, { examples: small.slice(0, 8) });
  }

  // 6. Readable measure for running text.
  const canvas = document.createElement('canvas').getContext('2d');
  const measures = [];
  for (const el of document.querySelectorAll(opts.textSelector)) {
    if (!visible(el) || el.textContent.trim().length < 140) continue;
    const s = getComputedStyle(el);
    canvas.font = `${s.fontStyle} ${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    const avg = canvas.measureText('abcdefghijklmnopqrstuvwxyz').width / 26 || parseFloat(s.fontSize) * 0.5;
    const inner = el.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
    measures.push({ el: describe(el), ch: Math.round(inner / avg) });
  }
  if (measures.length) {
    out.metrics.maxMeasureCh = Math.max(...measures.map((m) => m.ch));
    const limit = opts.wide ? opts.thresholds.maxMeasureChWide : opts.thresholds.maxMeasureCh;
    const long = measures.filter((m) => m.ch > limit);
    if (long.length) add('line-length', 'warn', `${long.length} text block(s) exceed ${limit} characters per line`, { examples: long.slice(0, 6).map((m) => `${m.el} ≈${m.ch}ch`) });
    const narrow = measures.filter((m) => m.ch < opts.thresholds.minMeasureCh);
    if (narrow.length && vw >= 360) add('line-length-narrow', 'info', `${narrow.length} text block(s) are narrower than ${opts.thresholds.minMeasureCh} characters per line`, { examples: narrow.slice(0, 6).map((m) => `${m.el} ≈${m.ch}ch`) });
  }

  // 7. Space utilization for wide purposes (dashboards, catalogs, workspaces).
  const content = opts.contentSelector ? document.querySelector(opts.contentSelector) : null;
  if (content && visible(content)) {
    const r = content.getBoundingClientRect();
    out.metrics.content = { left: Math.round(r.left), width: Math.round(r.width), fraction: +(r.width / vw).toFixed(3) };
    const unused = vw - r.width;
    if (opts.wide && vw >= opts.thresholds.utilizationMinWidth && unused > Math.max(opts.thresholds.minUnusedPx, vw * opts.thresholds.maxUnusedFraction)) {
      add('underused-width', 'warn', `content uses ${Math.round(r.width)}px of a ${vw}px viewport (${Math.round(unused)}px unused) on a ${opts.purpose} page`, { contentWidth: Math.round(r.width), unused: Math.round(unused) });
    }
  } else if (opts.contentSelector) {
    add('config', 'info', `contentSelector ${opts.contentSelector} matched nothing visible`);
  }
  // Grid column counts are useful evidence for adaptive grids.
  if (opts.gridSelector) {
    const grid = document.querySelector(opts.gridSelector);
    if (grid) {
      const kids = [...grid.children].filter(visible).map((c) => c.getBoundingClientRect());
      if (kids.length) {
        out.metrics.gridColumns = kids.filter((k) => Math.abs(k.top - kids[0].top) < 2).length;
        out.metrics.gridMinItemWidth = Math.round(Math.min(...kids.map((k) => k.width)));
      }
    }
  }
  return out;
}

function applyStressText({ selector, repeat }) {
  for (const el of document.querySelectorAll(selector)) {
    for (const n of [...el.childNodes]) if (n.nodeType === 3 && n.textContent.trim()) n.textContent = Array(repeat).fill(n.textContent.trim()).join(' ');
  }
}

async function runActions(page, actions = [], configDir) {
  for (const a of actions) {
    if (a.click) await page.locator(a.click).first().click();
    else if (a.select) await page.locator(a.select).first().selectOption(a.value);
    else if (a.fill) await page.locator(a.fill).first().fill(String(a.value ?? ''));
    else if (a.press) await page.keyboard.press(a.press);
    else if (a.waitFor) await page.locator(a.waitFor).first().waitFor({ timeout: a.timeout ?? 10000 });
    else if (a.wait) await page.waitForTimeout(a.wait);
    else if (a.stressText) await page.evaluate(applyStressText, { selector: a.stressText, repeat: a.repeat ?? 4 });
    else if (a.evaluate) await page.evaluate(a.evaluate);
    else if (a.scriptFile) await page.addScriptTag({ path: path.resolve(configDir, a.scriptFile) });
  }
}

async function installMocks(page, mocks = [], configDir) {
  for (const m of mocks) {
    let body = m.body;
    if (m.jsonFile) body = await readFile(path.resolve(configDir, m.jsonFile), 'utf8');
    else if (m.json !== undefined) body = JSON.stringify(m.json);
    await page.route(m.url, async (route) => {
      if (m.delayMs) await new Promise((r) => setTimeout(r, m.delayMs));
      if (m.abort) return route.abort().catch(() => {});
      return route.fulfill({ status: m.status ?? 200, contentType: m.contentType ?? (m.json !== undefined || m.jsonFile ? 'application/json' : 'text/plain'), body: body ?? '' }).catch(() => {});
    });
  }
}

// Late data, images and fonts shift layout after the ready selector appears.
// Measure only once the page height and the first elements' boxes stop moving.
async function waitForStableLayout(page, maxMs) {
  const snapshot = () => page.evaluate(() => {
    const els = [...document.querySelectorAll('body *')].slice(0, 400);
    return `${document.documentElement.scrollHeight}|${els.map((e) => { const r = e.getBoundingClientRect(); return `${Math.round(r.top)},${Math.round(r.height)}`; }).join(';')}`;
  });
  const end = Date.now() + maxMs;
  let previous = await snapshot();
  let stable = 0;
  while (Date.now() < end && stable < 2) {
    await page.waitForTimeout(120);
    const next = await snapshot();
    stable = next === previous ? stable + 1 : 0;
    previous = next;
  }
  return stable >= 2;
}

async function keyboardWalk(page, maxStops) {
  const stops = [];
  const seen = new Map();
  for (let i = 0; i < maxStops; i++) {
    await page.keyboard.press('Tab');
    const info = await page.evaluate(() => {
      const el = document.activeElement;
      if (!el || el === document.body) return null;
      const s = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      const indicator = (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || (s.boxShadow && s.boxShadow !== 'none');
      let d = el.tagName.toLowerCase();
      if (el.id) d += `#${el.id}`;
      const name = (el.getAttribute('aria-label') || el.textContent || el.value || '').trim().slice(0, 40);
      return { el: d, name, indicator, inView: r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth, size: [Math.round(r.width), Math.round(r.height)] };
    });
    if (!info) break;
    const key = `${info.el}|${info.name}`;
    if (seen.has(key) && seen.get(key) === 0) { stops.push({ ...info, repeat: true }); break; }
    seen.set(key, seen.has(key) ? seen.get(key) : stops.length);
    stops.push(info);
  }
  return stops;
}

const AXE_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

async function runAxe(page, axeSource) {
  await page.addScriptTag({ content: axeSource });
  return page.evaluate(async (tags) => {
    const res = await window.axe.run(document, { runOnly: { type: 'tag', values: tags }, resultTypes: ['violations'] });
    return res.violations.map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, targets: v.nodes.slice(0, 4).map((n) => n.target.join(' ')) }));
  }, AXE_TAGS);
}

async function compareImages(page, aPath, bPath, thresholds) {
  const [a, b] = await Promise.all([readFile(aPath), readFile(bPath)]);
  return page.evaluate(async ({ a, b, t }) => {
    const load = (src) => new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = src; });
    const [ia, ib] = await Promise.all([load(a), load(b)]);
    if (ia.width !== ib.width || ia.height !== ib.height) return { sizeChanged: true, before: [ib.width, ib.height], after: [ia.width, ia.height] };
    const c = document.createElement('canvas'); c.width = ia.width; c.height = ia.height;
    const x = c.getContext('2d');
    x.drawImage(ia, 0, 0); const da = x.getImageData(0, 0, c.width, c.height);
    x.clearRect(0, 0, c.width, c.height); x.drawImage(ib, 0, 0); const db = x.getImageData(0, 0, c.width, c.height);
    const out = x.createImageData(c.width, c.height);
    let diff = 0;
    for (let i = 0; i < da.data.length; i += 4) {
      const d = Math.max(Math.abs(da.data[i] - db.data[i]), Math.abs(da.data[i + 1] - db.data[i + 1]), Math.abs(da.data[i + 2] - db.data[i + 2]));
      if (d > t.pixelThreshold) { diff++; out.data[i] = 255; out.data[i + 3] = 255; } else { out.data[i] = out.data[i + 1] = out.data[i + 2] = (da.data[i] + da.data[i + 1] + da.data[i + 2]) / 3; out.data[i + 3] = 60; }
    }
    x.putImageData(out, 0, 0);
    return { ratio: diff / (c.width * c.height), diffPixels: diff, diffPng: diff ? c.toDataURL('image/png') : null };
  }, { a: `data:image/png;base64,${a.toString('base64')}`, b: `data:image/png;base64,${b.toString('base64')}`, t: thresholds });
}

export function matchesException(exc, run, finding, purpose) {
  if (exc.check !== finding.check && exc.check !== '*') return false;
  if (exc.route && exc.route !== run.route) return false;
  if (exc.purpose && exc.purpose !== purpose) return false;
  if (exc.minWidth && run.width < exc.minWidth) return false;
  if (exc.maxWidth && run.width > exc.maxWidth) return false;
  if (exc.state && exc.state !== run.state) return false;
  return true;
}

async function main() {
  let opts;
  try { opts = parseArgs(process.argv.slice(2)); } catch (e) { process.stderr.write(`${e.message}\n\n${usage()}`); return 2; }
  if (opts.help) { process.stdout.write(usage()); return 0; }
  if (!opts.config) { process.stderr.write(usage()); return 2; }
  if (!['simulate', 'css'].includes(opts.zoomMode)) { process.stderr.write(`--zoom-mode must be simulate or css (real browser zoom has no automation API; see README)\n`); return 2; }

  const configPath = path.resolve(opts.config);
  const configDir = path.dirname(configPath);
  let config;
  try { config = JSON.parse(await readFile(configPath, 'utf8')); } catch (e) { process.stderr.write(`cannot read config ${configPath}: ${e.message}\n`); return 2; }
  const problems = validateConfig(config);
  if (problems.length) { process.stderr.write(`invalid config:\n- ${problems.join('\n- ')}\n`); return 2; }
  if (opts.routes) config.routes = config.routes.filter((r) => opts.routes.includes(r.name));
  const baseUrl = opts.baseUrl ?? process.env.RESPONSIVE_BASE_URL ?? config.baseUrl;
  if (!baseUrl) { process.stderr.write('no baseUrl: set it in the config, RESPONSIVE_BASE_URL or --base-url\n'); return 2; }
  const thresholds = { ...DEFAULT_THRESHOLDS, ...(config.thresholds ?? {}) };
  let plan;
  try { plan = planMatrix(config, opts.suite, opts.zoomMode); } catch (e) { process.stderr.write(`${e.message}\n`); return 2; }

  if (opts.dryRun) {
    process.stdout.write(`${JSON.stringify({ suite: opts.suite, runs: plan.runs.length, ids: plan.runs.map(runId) }, null, 2)}\n`);
    return 0;
  }

  const searchDirs = [opts.project, configDir, process.cwd(), process.env.CRAFTSMAN_PLAYWRIGHT_DIR, DEFAULT_TOOL_DIR];
  const pw = resolveModule('playwright', searchDirs) ?? resolveModule('playwright-core', searchDirs);
  if (!pw) {
    process.stderr.write(`Playwright not found. Install it in the project under test (npm i -D playwright), install playwright-core in ${DEFAULT_TOOL_DIR}, or set CRAFTSMAN_PLAYWRIGHT_DIR to a directory whose node_modules has playwright or playwright-core.\n`);
    return 2;
  }
  const axe = resolveModule('axe-core', searchDirs);

  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const outDir = path.resolve(opts.out ?? path.join('responsive-report', stamp));
  const shotDir = path.join(outDir, 'screenshots');
  const diffDir = path.join(outDir, 'diffs');
  await mkdir(shotDir, { recursive: true });

  const engine = pw.mod[opts.browser];
  if (!engine) { process.stderr.write(`unknown browser ${opts.browser}\n`); return 2; }
  const channel = opts.channel ?? process.env.CRAFTSMAN_BROWSER_CHANNEL ?? config.browser?.channel;
  const browser = await engine.launch(channel ? { channel } : {});
  const routes = new Map(config.routes.map((r) => [r.name, r]));
  const results = [];
  const freezeCss = '*,*::before,*::after{animation-duration:0s!important;animation-delay:0s!important;transition-duration:0s!important;transition-delay:0s!important;caret-color:transparent!important}';

  for (const run of plan.runs) {
    const route = routes.get(run.route);
    const purpose = route.purpose ?? 'mixed';
    const id = runId(run);
    const touch = run.width <= thresholds.touchMaxWidth || (run.orientation === 'landscape' && run.portraitWidth <= thresholds.touchMaxWidth);
    let cssWidth = run.width; let cssHeight = run.height; let dpr = 1;
    if (run.axis === 'zoom' && run.zoomMode === 'simulate') {
      cssWidth = Math.round(run.width / (run.zoom / 100));
      cssHeight = Math.round(run.height / (run.zoom / 100));
      dpr = run.zoom / 100;
    }
    const record = { id, ...run, purpose, cssViewport: [cssWidth, cssHeight], deviceScaleFactor: dpr, findings: [], metrics: {}, excepted: [] };
    if (run.axis === 'zoom') record.zoomMethod = ZOOM_LABELS[run.zoomMode];
    if (run.axis === 'text-scale') record.textScaleMethod = 'root font-size scaled (models the browser default font size setting; px-sized text does not grow)';
    let context;
    try {
      context = await browser.newContext({
        viewport: { width: cssWidth, height: cssHeight },
        deviceScaleFactor: opts.browser === 'firefox' ? undefined : dpr,
        isMobile: opts.browser === 'chromium' ? touch : undefined,
        hasTouch: touch,
        colorScheme: run.theme === 'dark' ? 'dark' : 'light',
        reducedMotion: 'reduce',
      });
      const page = await context.newPage();
      const pageErrors = [];
      page.on('pageerror', (e) => pageErrors.push(String(e.message ?? e)));
      const networkErrors = [];
      page.on('console', (m) => {
        if (m.type() !== 'error') return;
        // The browser logs every failed request; those are often mocked states, not app bugs.
        if (/^Failed to load resource/.test(m.text())) networkErrors.push(m.text()); else pageErrors.push(`console: ${m.text()}`);
      });
      const state = (route.states ?? []).find((s) => s.name === run.state);
      const variant = (route.variants ?? []).find((v) => v.name === run.variant);
      // Playwright gives the most recently registered route priority, so state
      // mocks go last to override the route's defaults.
      await installMocks(page, [...(route.mocks ?? []), ...(state?.mocks ?? [])], configDir);
      const url = new URL(route.path, baseUrl).toString();
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: config.timeoutMs ?? 30000 });
      const ready = state && 'ready' in state ? state.ready : route.ready;
      if (ready) await page.locator(ready).first().waitFor({ timeout: config.timeoutMs ?? 30000 });
      await page.evaluate(() => document.fonts && document.fonts.ready);
      if (config.freezeAnimations !== false) await page.addStyleTag({ content: freezeCss });
      if (route.theme?.[run.theme]) await runActions(page, route.theme[run.theme], configDir);
      await runActions(page, route.actions, configDir);
      await runActions(page, state?.actions, configDir);
      await runActions(page, variant?.actions, configDir);
      if (run.axis === 'zoom' && run.zoomMode === 'css') await page.evaluate((z) => { document.documentElement.style.zoom = String(z / 100); }, run.zoom);
      if (run.textScale !== 1) await page.addStyleTag({ content: `html{font-size:${run.textScale * 100}% !important}` });
      await page.waitForTimeout(config.settleMs ?? 150);
      await waitForStableLayout(page, config.stableLayoutMs ?? 3000);

      const wide = WIDE_PURPOSES.has(purpose);
      const diag = await page.evaluate(collectDiagnostics, {
        thresholds, touch, wide, purpose, viewportWidth: cssWidth, viewportHeight: cssHeight,
        contentSelector: route.contentSelector ?? config.contentSelector ?? null,
        gridSelector: route.gridSelector ?? null,
        textSelector: route.textSelector ?? config.textSelector ?? 'p, li, dd, blockquote, figcaption',
        maxElements: config.maxElements ?? 4000,
      });
      record.metrics = diag.metrics;
      record.findings.push(...diag.findings);
      if (run.keyboard) {
        const stops = await keyboardWalk(page, config.maxTabStops ?? 40);
        record.metrics.tabStops = stops.length;
        const noIndicator = stops.filter((s) => !s.indicator);
        const hidden = stops.filter((s) => !s.inView);
        if (!stops.length) record.findings.push({ check: 'keyboard', severity: 'info', message: 'Tab reached no focusable element (expected only on pages without controls or links)' });
        if (noIndicator.length) record.findings.push({ check: 'focus-visible', severity: 'warn', message: `${noIndicator.length} of ${stops.length} focus stop(s) show no outline or box-shadow`, data: { examples: noIndicator.slice(0, 8).map((s) => `${s.el} "${s.name}"`) } });
        if (hidden.length) record.findings.push({ check: 'focus-in-view', severity: 'warn', message: `${hidden.length} focused element(s) were outside the viewport`, data: { examples: hidden.slice(0, 8).map((s) => s.el) } });
        record.metrics.tabOrder = stops.slice(0, 15).map((s) => `${s.el} "${s.name}"`);
      }
      if (run.axe) {
        if (!axe) record.findings.push({ check: 'axe', severity: 'info', message: 'axe-core not installed: accessibility rules not run' });
        else {
          const violations = await runAxe(page, axe.mod.source);
          for (const v of violations) {
            record.findings.push({ check: `axe:${v.id}`, severity: ['critical', 'serious'].includes(v.impact) ? 'error' : 'warn', message: `${v.help} (${v.nodes} node(s), impact ${v.impact})`, data: { targets: v.targets } });
          }
        }
      }
      for (const e of pageErrors) record.findings.push({ check: 'page-error', severity: 'error', message: e.slice(0, 300) });
      if (networkErrors.length) record.findings.push({ check: 'network-error', severity: 'info', message: `${networkErrors.length} failed request(s): ${[...new Set(networkErrors)].slice(0, 3).join(' | ').slice(0, 280)}` });
      if (opts.screenshots && run.screenshot !== false) {
        const file = path.join(shotDir, `${id}.png`);
        await page.screenshot({ path: file, fullPage: config.fullPage ?? false });
        record.screenshot = path.relative(outDir, file);
        if (opts.baseline) {
          const before = path.join(path.resolve(opts.baseline), `${id}.png`);
          if (existsSync(before)) {
            const cmp = await compareImages(page, file, before, thresholds);
            record.visual = { baseline: before, ...cmp, diffPng: undefined };
            if (cmp.sizeChanged || cmp.ratio > thresholds.maxDiffRatio) {
              record.findings.push({ check: 'visual-change', severity: 'warn', message: cmp.sizeChanged ? `screenshot size changed ${cmp.before} → ${cmp.after}` : `${(cmp.ratio * 100).toFixed(2)}% of pixels changed` });
              if (cmp.diffPng) {
                await mkdir(diffDir, { recursive: true });
                const diffFile = path.join(diffDir, `${id}.png`);
                await writeFile(diffFile, Buffer.from(cmp.diffPng.split(',')[1], 'base64'));
                record.visual.diff = path.relative(outDir, diffFile);
              }
            }
          } else record.visual = { baseline: null };
        }
      }
    } catch (e) {
      record.findings.push({ check: 'run-error', severity: 'error', message: String(e.message ?? e).split('\n')[0].slice(0, 300) });
    } finally {
      await context?.close().catch(() => {});
    }
    const kept = [];
    for (const f of record.findings) {
      const exc = (config.exceptions ?? []).find((x) => matchesException(x, run, f, purpose));
      if (exc) record.excepted.push({ ...f, reason: exc.reason }); else kept.push(f);
    }
    record.findings = kept;
    results.push(record);
    const worst = kept.some((f) => f.severity === 'error') ? 'ERROR' : kept.some((f) => f.severity === 'warn') ? 'WARN' : 'ok';
    process.stdout.write(`${worst.padEnd(5)} ${id}${kept.length ? `  (${kept.map((f) => f.check).join(', ')})` : ''}\n`);
  }
  const browserVersion = browser.version();
  await browser.close();

  const counts = { error: 0, warn: 0, info: 0 };
  const byCheck = {};
  for (const r of results) for (const f of r.findings) { counts[f.severity]++; byCheck[f.check] = (byCheck[f.check] ?? 0) + 1; }
  const report = {
    standard: `Responsive UI standard ${STANDARD_VERSION}`,
    mode: opts.strict ? 'strict' : 'advisory',
    suite: opts.suite,
    generatedAt: new Date().toISOString(),
    environment: {
      node: process.version, platform: `${os.platform()} ${os.release()}`,
      playwright: `${pw.version}`,
      browser: `${opts.browser}${channel ? ` (${channel})` : ''} ${browserVersion}`,
      axe: axe ? axe.version : 'not installed',
      zoom: ZOOM_LABELS[opts.zoomMode],
      realBrowserZoom: 'not executed: browsers expose no automation API for page zoom; zoom rows use the method named in each run',
    },
    baseUrl, configFile: configPath, counts, byCheck,
    notRun: [
      'real browser zoom (Ctrl/Cmd +/-): no automation API; see zoomMethod per run',
      ...(axe ? [] : ['axe-core accessibility rules: axe-core not installed']),
      'native (Android/Flutter) targets: use the platform test harness described in the standard',
    ],
    runs: results,
  };
  await writeFile(path.join(outDir, 'report.json'), `${JSON.stringify(report, null, 2)}\n`);
  await writeFile(path.join(outDir, 'report.md'), renderMarkdown(report));
  process.stdout.write(`\n${results.length} runs · ${counts.error} error · ${counts.warn} warn · ${counts.info} info (${report.mode})\nReport: ${path.join(outDir, 'report.md')}\n`);
  return opts.strict && counts.error > 0 ? 1 : 0;
}

export function renderMarkdown(report) {
  const lines = [
    `# Responsive layout report`, '',
    `- Standard: ${report.standard}`,
    `- Suite: ${report.suite} · mode: **${report.mode}** (findings ${report.mode === 'advisory' ? 'do not' : 'do'} fail the run)`,
    `- Target: ${report.baseUrl}`,
    `- Browser: ${report.environment.browser} · Playwright ${report.environment.playwright} · axe-core ${report.environment.axe}`,
    `- Zoom method: ${report.environment.zoom}`,
    `- Real browser zoom: ${report.environment.realBrowserZoom}`,
    `- Totals: ${report.runs.length} runs · ${report.counts.error} error · ${report.counts.warn} warn · ${report.counts.info} info`, '',
    '## Findings by check', '',
    '| Check | Count |', '|---|---|',
    ...Object.entries(report.byCheck).sort((a, b) => b[1] - a[1]).map(([k, v]) => `| ${k} | ${v} |`),
    '', '## Runs', '',
    '| Run | CSS viewport | DPR | Metrics | Findings |', '|---|---|---|---|---|',
  ];
  for (const r of report.runs) {
    const m = [];
    if (r.metrics.content) m.push(`content ${r.metrics.content.width}px (${Math.round(r.metrics.content.fraction * 100)}%)`);
    if (r.metrics.gridColumns) m.push(`${r.metrics.gridColumns} col`);
    if (r.metrics.maxMeasureCh) m.push(`≤${r.metrics.maxMeasureCh}ch`);
    if (r.metrics.tabStops !== undefined) m.push(`${r.metrics.tabStops} tab stops`);
    const f = r.findings.map((x) => `**${x.severity}** ${x.check}: ${x.message}`).join('<br>') || 'none';
    const shot = r.screenshot ? ` [png](${r.screenshot})` : '';
    lines.push(`| ${r.id}${shot} | ${r.cssViewport.join('×')} | ${r.deviceScaleFactor} | ${m.join(', ')} | ${f} |`);
  }
  const exc = report.runs.flatMap((r) => r.excepted.map((e) => `- ${r.id}: ${e.check} — ${e.reason}`));
  if (exc.length) lines.push('', '## Intentional exceptions applied', '', ...exc);
  lines.push('', '## Not run', '', ...report.notRun.map((n) => `- ${n}`), '');
  return lines.join('\n');
}

if (import.meta.url === `file://${process.argv[1]}` || process.argv[1]?.endsWith('harness.mjs')) {
  main().then((code) => process.exit(code), (e) => { process.stderr.write(`${e.stack ?? e}\n`); process.exit(2); });
}
