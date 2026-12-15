// Tests for the responsive harness: pure functions always run; the browser
// integration (positive and negative controls) runs when Playwright resolves
// from CRAFTSMAN_PLAYWRIGHT_DIR, the default tool directory or this repository,
// and is skipped otherwise.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  DEFAULT_TOOL_DIR,
  ALL_WIDTHS, ALL_ZOOMS, SUITES, matchesException, parseArgs, planMatrix, runId, validateConfig,
} from '../../craftsman-plugin/skills/ui-craft/responsive/harness.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const harness = path.resolve(here, '../../craftsman-plugin/skills/ui-craft/responsive/harness.mjs');
const fixtureConfig = JSON.parse(readFileSync(path.join(here, 'fixture.config.json'), 'utf8'));

test('the extended suite covers the full required width and zoom matrix', () => {
  assert.deepEqual(ALL_WIDTHS, [320, 360, 390, 430, 640, 768, 1024, 1280, 1440, 1920, 2560, 3440, 3840, 5120]);
  assert.deepEqual(ALL_ZOOMS, [50, 67, 80, 100, 125, 150, 200, 400]);
  assert.deepEqual(SUITES.extended.widths, ALL_WIDTHS);
  assert.deepEqual(SUITES.extended.zooms, ALL_ZOOMS);
  const { runs } = planMatrix(fixtureConfig, 'extended');
  const route = runs.filter((r) => r.route === 'catalog-fluid');
  assert.deepEqual([...new Set(route.filter((r) => r.axis === 'width').map((r) => r.width))], ALL_WIDTHS);
  assert.deepEqual([...new Set(route.filter((r) => r.axis === 'zoom').map((r) => r.zoom))].sort((a, b) => a - b), ALL_ZOOMS.filter((z) => z !== 100));
  assert.ok(route.some((r) => r.orientation === 'landscape'));
  assert.ok(route.some((r) => r.theme === 'dark'));
  assert.ok(route.some((r) => r.textScale === 2));
  assert.ok(route.some((r) => r.keyboard) && route.some((r) => r.axe));
  assert.ok(route.some((r) => r.variant === 'long-text'));
});

test('smoke is a strict subset of extended and much smaller', () => {
  const smoke = planMatrix(fixtureConfig, 'smoke').runs.length;
  const extended = planMatrix(fixtureConfig, 'extended').runs.length;
  assert.ok(smoke * 2 < extended, `${smoke} vs ${extended}`);
  for (const w of SUITES.smoke.widths) assert.ok(ALL_WIDTHS.includes(w));
});

test('run ids are deterministic and unique', () => {
  const a = planMatrix(fixtureConfig, 'extended').runs.map(runId);
  const b = planMatrix(fixtureConfig, 'extended').runs.map(runId);
  assert.deepEqual(a, b);
  assert.equal(new Set(a).size, a.length);
});

test('config validation rejects malformed configs with specific messages', () => {
  assert.deepEqual(validateConfig(fixtureConfig), []);
  assert.match(validateConfig([]).join(), /JSON object/);
  assert.match(validateConfig({ routes: [] }).join(), /non-empty/);
  assert.match(validateConfig({ routes: [{ name: 'a b', path: '/' }] }).join(), /name must match/);
  assert.match(validateConfig({ routes: [{ name: 'a', path: '/' }, { name: 'a', path: '/x' }] }).join(), /duplicated/);
  assert.match(validateConfig({ routes: [{ name: 'a', path: '/', purpose: 'wide' }] }).join(), /purpose must be/);
  assert.match(validateConfig({ schema: 2, routes: [{ name: 'a', path: '/' }] }).join(), /schema/);
  assert.match(validateConfig({ routes: [{ name: 'a', path: '/' }], exceptions: [{ check: 'x', reason: 'no' }] }).join(), /reason/);
});

test('exceptions only suppress the matching route, check and width range', () => {
  const exc = { route: 'home', check: 'underused-width', minWidth: 3000, reason: 'Hero art is intentionally centred' };
  const finding = { check: 'underused-width' };
  assert.equal(matchesException(exc, { route: 'home', width: 3840, state: 'default' }, finding, 'catalog'), true);
  assert.equal(matchesException(exc, { route: 'home', width: 1920, state: 'default' }, finding, 'catalog'), false);
  assert.equal(matchesException(exc, { route: 'other', width: 3840, state: 'default' }, finding, 'catalog'), false);
  assert.equal(matchesException(exc, { route: 'home', width: 3840, state: 'default' }, { check: 'horizontal-overflow' }, 'catalog'), false);
});

test('argument parsing refuses unknown options and real zoom mode', () => {
  assert.throws(() => parseArgs(['--nope']), /unknown option/);
  assert.equal(parseArgs(['--config', 'x', '--suite', 'extended']).suite, 'extended');
  const r = spawnSync(process.execPath, [harness, '--config', path.join(here, 'fixture.config.json'), '--zoom-mode', 'real'], { encoding: 'utf8' });
  assert.equal(r.status, 2);
  assert.match(r.stderr, /no automation API/);
});

test('malformed or missing config exits 2 without launching a browser', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'responsive-bad-'));
  writeFileSync(path.join(dir, 'bad.json'), '{ not json');
  writeFileSync(path.join(dir, 'empty.json'), '{"routes": []}');
  for (const f of ['bad.json', 'empty.json', 'missing.json']) {
    const r = spawnSync(process.execPath, [harness, '--config', path.join(dir, f), '--base-url', 'file:///x/'], { encoding: 'utf8' });
    assert.equal(r.status, 2, f);
  }
});

function playwrightDir() {
  for (const dir of [process.env.CRAFTSMAN_PLAYWRIGHT_DIR, DEFAULT_TOOL_DIR, path.resolve(here, '../..')].filter(Boolean)) {
    for (const name of ['playwright', 'playwright-core']) {
      try { createRequire(path.join(dir, 'x.js')).resolve(name); return dir; } catch { /* next */ }
    }
  }
  return null;
}

const pwDir = playwrightDir();
test('browser integration: findings appear on broken pages and not on correct ones', { skip: pwDir ? false : 'Playwright not installed (set CRAFTSMAN_PLAYWRIGHT_DIR)', timeout: 300000 }, () => {
  const out = mkdtempSync(path.join(tmpdir(), 'responsive-run-'));
  const args = [harness, '--config', path.join(here, 'fixture.config.json'), '--base-url', `file://${here}/`, '--out', out, '--no-screenshots'];
  const channel = process.env.CRAFTSMAN_BROWSER_CHANNEL;
  if (channel) args.push('--channel', channel);
  const r = spawnSync(process.execPath, args, { encoding: 'utf8', env: { ...process.env, CRAFTSMAN_PLAYWRIGHT_DIR: pwDir } });
  assert.equal(r.status, 0, `advisory mode must exit 0\n${r.stderr}`);
  const report = JSON.parse(readFileSync(path.join(out, 'report.json'), 'utf8'));
  const checks = (pred) => new Set(report.runs.filter(pred).flatMap((x) => x.findings.map((f) => f.check)));
  const run = (id) => report.runs.find((x) => x.id === id);

  // Positive controls: the fixed-width catalog wastes space when wide or zoomed out.
  assert.ok(checks((x) => x.id === 'catalog-fixed__width__1920x1080').has('underused-width'));
  assert.ok(checks((x) => x.id === 'catalog-fixed__zoom__1440x900__zoom50-simulate').has('underused-width'));
  // The broken page overflows on phones, has tiny and overlapping targets and no focus ring.
  assert.ok(checks((x) => x.route === 'broken' && x.width === 320).has('horizontal-overflow'));
  assert.ok(checks((x) => x.route === 'broken' && x.width === 390).has('touch-target'));
  assert.ok(checks((x) => x.route === 'broken').has('interactive-overlap'));
  assert.ok(checks((x) => x.route === 'broken' && x.keyboard).has('focus-visible'));
  assert.ok(checks((x) => x.route === 'broken').has('scroll-overflow-x'));

  // Negative controls: no false positives on the fluid catalog or the reading page.
  for (const id of ['catalog-fluid', 'reading']) {
    const found = checks((x) => x.route === id);
    for (const bad of ['horizontal-overflow', 'underused-width', 'offscreen-content', 'interactive-overlap', 'page-error', 'run-error', 'clipped-text', 'touch-target', 'scroll-overflow-x']) {
      assert.ok(!found.has(bad), `${id} must not report ${bad}`);
    }
  }
  assert.ok(run('catalog-fluid__width__3840x2160').metrics.gridColumns >= 10, 'fluid grid adds columns on 4K');
  assert.ok(run('catalog-fixed__width__3840x2160').metrics.gridColumns <= 4, 'fixed grid stays at desktop columns');
  // Reading pages keep their measure and are never flagged as underused.
  assert.ok(run('reading__width__3840x2160').metrics.maxMeasureCh <= 90);
  // Exceptions are reported, not silently dropped.
  const excepted = run('catalog-fixed__width__3840x2160');
  assert.ok(!excepted.findings.some((f) => f.check === 'underused-width'));
  assert.ok(excepted.excepted.some((e) => e.check === 'underused-width' && e.reason.startsWith('Fixture')));
  // Zoom rows say how zoom was produced; real browser zoom is declared not run.
  assert.match(run('catalog-fixed__zoom__1440x900__zoom50-simulate').zoomMethod, /not real browser zoom/);
  assert.deepEqual(run('catalog-fixed__zoom__1440x900__zoom50-simulate').cssViewport, [2880, 1800]);
  assert.ok(report.notRun.some((n) => n.startsWith('real browser zoom')));
  assert.equal(report.mode, 'advisory');

  // Strict mode turns error findings into a failing exit status.
  const strict = spawnSync(process.execPath, [...args.filter((a) => a !== out), '--strict', '--routes', 'broken', '--out', path.join(out, 'strict')], { encoding: 'utf8', env: { ...process.env, CRAFTSMAN_PLAYWRIGHT_DIR: pwDir } });
  assert.equal(strict.status, 1, strict.stdout.slice(-400));
});
