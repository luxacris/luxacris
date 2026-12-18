// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
// docs/dev/fit-to-gpu-flow.html in jsdom, never a real browser (tests/test_fit_flow_page.py runs it; it prints
// one JSON object). Each part of a saved or imported state in turn (scenario, presets, rules, ladder,
// settings, notes, tab) has markup, an object or an array in every value, goes through the page's upgrade()
// as load() does, and every tab is rendered, once more with a frame that does not fit (more of the page
// shows): no markup of the state may become an element and no tab may throw. A saved state (localStorage, as
// the page opens) and the Import… file input are driven once each with markup in every value.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM, VirtualConsole} = require('jsdom');

const PAGE = process.argv[2] || path.join(__dirname, '..', 'docs', 'dev', 'fit-to-gpu-flow.html');
const HTML = fs.readFileSync(PAGE, 'utf8');
const KEY = 'luxacris.fitflow.v1';
const MARKUP = `1"'><i data-injected="1"></i>`;
const PAYLOADS = [MARKUP, {value: MARKUP}, [MARKUP]];      // in place of a number, a choice or a text

function open(state) {
  const errors = [];
  const console = new VirtualConsole();
  console.on('jsdomError', e => errors.push(String(e.message || e)));
  const dom = new JSDOM(HTML, {runScripts: 'dangerously', url: 'http://localhost/', virtualConsole: console,
    beforeParse(window) {
      if (state) window.localStorage.setItem(KEY, JSON.stringify(state));
      window.matchMedia = () => ({matches: false, addEventListener() {}});
    }});
  return {dom, errors};
}

function leaves(value, at = '', out = []) {
  if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) leaves(v, Array.isArray(value) ? `${at}[${k}]` : `${at}.${k}`, out);
  } else out.push(at);
  return out;
}

function poison(value, only, payload = MARKUP, at = '') {
  if (Array.isArray(value)) return value.map((v, i) => poison(v, only, payload, `${at}[${i}]`));
  if (value && typeof value === 'object')
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, poison(v, only, payload, `${at}.${k}`)]));
  return only(at) ? payload : value;
}

function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
  if (value && typeof value === 'object')
    return `{${Object.keys(value).sort().map(k => `${JSON.stringify(k)}:${canonical(value[k])}`).join(',')}}`;
  return JSON.stringify(value);
}

function tabs(dom) {
  const doc = dom.window.document, shown = [];
  for (const tab of [...doc.querySelectorAll('#tabs button')].map(b => b.dataset.tab)) {
    doc.querySelector(`#tabs button[data-tab="${tab}"]`).click();
    if (doc.querySelector('[data-injected]')) shown.push(tab);
  }
  return shown;
}

async function main() {
  const page = open(null);
  const {window} = page.dom;
  const first = window.defaultState();
  // upgrade() keeps a state the page made as it is
  const edited = JSON.parse(JSON.stringify(first));
  Object.assign(edited.scenario, {srcRes: 'custom', srcW: 1000, srcH: 562, sync: true, gpu: 1.5, speed: 1.25});
  Object.assign(edited.settings, {mode: 'least', noneFits: 'keep', margin: 10});
  Object.assign(edited.ladder[0], {loss: '0.5', note: 'mine', enabled: !edited.ladder[0].enabled});
  Object.assign(edited.presets[1], {motion: 'even', fit: 'keep', locks: {sharpen: true}, mine: true});
  edited.notes['step:chroma'] = 'a note';
  const kept = [first, edited].every(state =>
    canonical(window.upgrade(JSON.parse(JSON.stringify(state)))) === canonical(state));
  const heavy = JSON.parse(JSON.stringify(first));
  Object.assign(heavy.scenario, {outRes: '4320p', outW: 7680, outH: 4320, gpu: 0.25, fps: 60, refresh: 120});
  const result = {kept, values: 0, injected: {}, errors: {}};
  result.deband = [];
  for (const api of ['vk', 'vk_mc', 'd3d11']) {
    for (const [srcW, srcH] of [[1280,720], [1920,1080], [2048,960], [1920,1081], [3840,2160]]) {
      const s = {...first.scenario, api, srcW, srcH, chroma:'420', gpu:1};
      const c = window.ctxOf(s);
      const step = window.decide(s).ladder.find(e => e.e.id === 'deband_builtin').def;
      const cost = g => window.costOf(g, s, c).find(p => p.id === 'deband');
      for (const deband of ['detail', 'compressed', 'off', 'builtin']) {
        const g = window.resolve({...first.presets[0], deband}, s, c);
        const before = cost(g);
        const applies = step.applies(g);
        if (applies) step.apply(g);
        const after = cost(g);
        result.deband.push([api, srcW * srcH, deband, applies, before.ms, after.ms, after.stepped]);
      }
    }
  }
  // a ladder from before Denoise without Temporal shipped (no ladderVersion) holds it off at the candidates' place:
  // upgrade() gives it its shipped place, on; one the viewer had turned on keeps its place
  const old = JSON.parse(JSON.stringify(first));
  delete old.ladderVersion;
  const [entry] = old.ladder.splice(old.ladder.findIndex(e => e.id === 'denoise_temporal_off'), 1);
  old.ladder.splice(old.ladder.findIndex(e => e.id === 'denoise_off'), 0, {...entry, enabled: false});
  const promoted = window.upgrade(JSON.parse(JSON.stringify(old)));
  const turnedOn = JSON.parse(JSON.stringify(old));
  turnedOn.ladder.find(e => e.id === 'denoise_temporal_off').enabled = true;
  const at = state => state.ladder.findIndex(e => e.id === 'denoise_temporal_off');
  result.promoted = {order: JSON.stringify(promoted.ladder.map(e => e.id)) === JSON.stringify(first.ladder.map(e => e.id)),
    on: promoted.ladder[at(promoted)].enabled, version: promoted.ladderVersion,
    kept: at(window.upgrade(JSON.parse(JSON.stringify(turnedOn)))) === at(turnedOn)};
  // a version-2 ladder holds Sharpen off and mpv built-in in place of Deband off at their candidate places (Deband's
  // after the shipped steps, Sharpen's last): upgrade() puts them last, Sharpen's then Deband's, on
  const v2 = JSON.parse(JSON.stringify(first));
  v2.ladderVersion = 2;
  const take = id => ({...v2.ladder.splice(v2.ladder.findIndex(e => e.id === id), 1)[0], enabled: false});
  const [sharpen, deband] = [take('sharpen_off'), take('deband_builtin')];
  v2.ladder.splice(v2.ladder.findIndex(e => e.id === 'double_upscale') + 1, 0, deband);
  v2.ladder.push(sharpen);
  const last = window.upgrade(JSON.parse(JSON.stringify(v2)));
  result.lastSteps = {order: JSON.stringify(last.ladder.map(e => e.id)) === JSON.stringify(first.ladder.map(e => e.id)),
    ids: last.ladder.slice(-2).map(e => e.id), on: last.ladder.slice(-2).every(e => e.enabled), version: last.ladderVersion};
  // a preset saved with static blue noise (bns), no longer a choice of the page
  const still = JSON.parse(JSON.stringify(first));
  still.presets[0].dither = 'bns';
  result.folded = window.upgrade(still).presets[0].dither;
  const check = (name, dom, errors) => {
    const shown = tabs(dom);
    if (shown.length) result.injected[name] = shown;
    if (errors.length) result.errors[name] = errors.slice(0, 2);
    errors.length = 0;
  };
  // one part at a time, so that a part falling back to its defaults cannot hide another's
  for (const [name, base] of [['', first], ['not fitting, ', heavy]]) {
    for (const part of Object.keys(base).filter(k => k !== 'version')) {
      if (base === first) result.values += leaves(base[part], `.${part}`).length;
      PAYLOADS.forEach((payload, n) => {
        const state = JSON.stringify(poison(base, at => at.startsWith(`.${part}`), payload));
        try { window.eval(`S = upgrade(${state}); render();`); }
        catch (e) { page.errors.push(String(e && e.message || e)); }
        check(`${name}${part}, payload ${n}`, page.dom, page.errors);
      });
    }
  }
  window.close();
  // a saved state whose every value is markup, loaded as the page opens
  const saved = open(poison(heavy, at => at !== '.version'));
  check('saved state', saved.dom, saved.errors);
  saved.dom.window.close();
  // Import…: a file whose every value is markup, through the page's own file input
  const imported = open(null);
  const win = imported.dom.window;
  const file = JSON.stringify({kind: 'luxacris-fit-flow', ...poison(first, at => at !== '.version'), version: 1});
  const input = win.document.getElementById('fImport');
  Object.defineProperty(input, 'files', {value: [new win.File([file], 'presets.json', {type: 'application/json'})]});
  input.dispatchEvent(new win.Event('change'));
  const toast = () => win.document.getElementById('toast').textContent;
  const deadline = Date.now() + 5000;
  while (!/Import/.test(toast()) && Date.now() < deadline) await new Promise(r => setTimeout(r, 20));
  result.imported = toast();
  check('Import…', imported.dom, imported.errors);
  win.close();
  // the page's Sharpen Auto on a grid of local-file classes (compared with sharpen.auto_local by the Python test)
  result.sharpenAuto = [];
  for (const quality of ['high', 'detail', 'compressed'])
    for (const scale of [1, 1.24, 1.25, 1.5, 1.74, 1.75, 2, 2.49, 2.5, 3])
      for (const doubled of [false, true]) for (const restored of [false, true]) for (const hdr of [false, true])
        result.sharpenAuto.push([[quality, scale, doubled, restored, hdr], window.sharpenAuto(quality, scale, doubled, restored, hdr)]);
  process.stdout.write(JSON.stringify(result));
}

main().catch(e => { process.stdout.write(JSON.stringify({failed: String(e && e.stack || e)})); });
