// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* Picture processing on a site the user turned it on for (docs/dev/browser-processing.md). The
   page's main video gets a WebGPU canvas over its picture, drawn on every presented frame. A video
   that cannot be processed gets no canvas at all, and the popup says why. */
(() => {
  if (globalThis.LuxAcrisProcessing) return;
  const L = LuxAcrisLogic, Chain = LuxAcrisChain;
  const origin = location.origin;
  const browser = (/(Edg|Chrome|Firefox)\/([\d.]+)/.exec(navigator.userAgent) || []).slice(1).join(' ');
  // The processing code a reading is made with (L.gateKey): a digest of the scripts the page runs for processing,
  // written by `python -m luxacris.browser_shaders`.
  const scripts = '118bc4ba92a8e8bb';
  // Started by the extension (not a test page): its runtime goes away when the extension is
  // disabled, removed or reloaded, and this copy of the script must then stop.
  const extension = !!globalThis.chrome?.runtime?.id;
  const EVENTS = ['seeked', 'pause', 'play', 'resize', 'encrypted', 'enterpictureinpicture', 'leavepictureinpicture'];
  const SOURCE = ['loadstart', 'emptied', 'loadeddata'];
  let settings = {...L.DEFAULTS}, compare = false;
  let gpu = null, gpuOpening = null, session = null, scan = null, gates = {}, stopped = false;

  function storage() { return globalThis.chrome?.storage?.local; }
  function orphaned() { return extension && !globalThis.chrome?.runtime?.id; }
  async function load() {
    try {
      const got = await storage()?.get(['sites', 'gates']);
      settings = L.settings(got?.sites, origin);
      gates = got?.gates && typeof got.gates === 'object' ? got.gates : {};
    } catch { settings = {...L.DEFAULTS}; }
  }
  async function saveGate(key, entry) {
    const value = {...entry, at: Date.now()};
    gates = L.pruneGates({...gates, [key]: value}, value.at);
    try {
      const got = await storage()?.get('gates');
      await storage()?.set({gates: L.pruneGates({...(got?.gates || {}), [key]: value}, value.at)});
    } catch {}
  }
  // The canvas's format: 16-bit float where the browser takes it (Edge, Chrome), else the browser's own 8-bit
  // format (Firefox has no rgba16float canvas yet); null where it takes neither.
  function canvasFormat(device) {
    let preferred = null;
    try { preferred = navigator.gpu.getPreferredCanvasFormat(); } catch {}
    for (const format of ['rgba16float', preferred]) {
      if (!format) continue;
      try {
        const context = document.createElement('canvas').getContext('webgpu');
        context.configure({device, format, alphaMode: 'opaque'});
        context.unconfigure?.();
        return format;
      } catch {}
    }
    return null;
  }
  function openGpu() {
    if (!gpuOpening) gpuOpening = Chain.open().then(g => {
      if (g.device && !(g.format = canvasFormat(g.device))) g = {...g, error: 'no-canvas'};
      gpu = g;
      g.device?.lost.then(() => { gpu = {error: 'device-lost'}; session?.off('device-lost'); });
      // An error no scope caught (a frame's draw): nothing more is drawn until the session starts again.
      g.device?.addEventListener?.('uncapturederror', event => {
        event.preventDefault?.();
        session?.off(L.gpuFailure(event.error));
      });
      return g;
    });
    return gpuOpening;
  }

  // A stage's script, also for a lighter form of it (L.form).
  function stageFactory(name) {
    name = L.form(name)[0];
    if (name === 'denoise') return globalThis.LuxAcrisDenoise;
    if (name === 'deband') return globalThis.LuxAcrisDeband;
    if (name === 'restore') return globalThis.LuxAcrisRestore;
    if (name === 'double') return globalThis.LuxAcrisDouble;
    if (name === 'upscale') return globalThis.LuxAcrisUpscale;
    if (name === 'downscale') return globalThis.LuxAcrisDownscale;
    if (name === 'sharpen') return globalThis.LuxAcrisSharpen;
    return null;
  }
  // A plane stage's script is injected into this frame only when the site asks for that stage.
  const loading = {};
  function loadStage(name) {
    if (stageFactory(name) || name === 'levels') return Promise.resolve(true);
    const runtime = globalThis.chrome?.runtime;
    if (!extension || !runtime?.sendMessage) return Promise.resolve(false);
    if (!loading[name]) loading[name] = runtime.sendMessage({type: 'processing-stage', stage: name})
      .then(() => !!stageFactory(name), () => false)
      .then(ok => { if (!ok) delete loading[name]; return ok; });
    return loading[name];
  }
  const scales = name => name === 'upscale' || name === 'downscale';
  const limit = () => gpu?.device?.limits?.maxTextureDimension2D || 8192;
  const sourceSize = video => [video.width, video.height];
  function direction(video, doubled) {
    return L.rescale(sourceSize(video), video.shown, doubled);
  }
  function scaleReason(video, doubled) {
    const dir = direction(video, doubled);
    if (!scales(dir)) return dir;
    if (video.shown.some(n => n > limit())) return 'scale-limit';
    if (dir === 'downscale' && video.shown.some((n, i) =>
      n <= sourceSize(video)[i] * (doubled ? 2 : 1) * globalThis.LuxAcrisDownscale?.minimum)) return 'scale-range';
    return null;
  }
  function rescaleChoices(video) {
    const dir = direction(video, false);
    if (!scales(dir)) return [];
    const choices = [];
    const activate = stageFactory('double')?.activate;
    if (dir === 'upscale' && video.shown.every((n, i) => n > sourceSize(video)[i] * activate)) {
      const after = direction(video, true);
      choices.push(scales(after) ? ['double', after] : ['double']);
    }
    choices.push([dir]);
    return choices;
  }
  // Why stage `name` cannot run here, or null; `size`: the size its chain is drawn at, where a stage
  // that could not be made at that size is off with its reason.
  function unavailable(name, video, doubled, size = null) {
    const failed = size && L.failure(gates[failKey(name, video, size)], Date.now());
    if (failed) return failed;
    if (name === 'levels') return null;
    if (scales(name)) {
      const reason = scaleReason(video, doubled);
      if (reason) return reason;
    }
    if (!video.square) return 'anamorphic';
    if (L.preset(settings, L.form(name)[0], video.width, video.height) === null) return 'auto-source';
    const factory = stageFactory(name);
    if (!factory) return 'not-loaded';
    return factory.available?.(gpu, video) || null;
  }
  // The plane stages of `list` for this video, made on the device; throws a failure ({reason,
  // stage}) when one cannot be made (the ones already made are destroyed): its own throw, or an
  // error the device reports while it is made (each stage is made in error scopes of its own).
  async function makeStages(list, video) {
    const out = [], device = gpu.device, scoped = !!device.pushErrorScope;
    let name = null;
    try {
      for (name of list) {
        if (name === 'levels') continue;
        const why = unavailable(name, video, out.some(s => s.name === 'double'));
        if (why) throw Object.assign(new Error(why), {reason: why});
        const [base, form] = L.form(name);
        const preset = L.preset(settings, base, video.width, video.height);
        if (scoped) { device.pushErrorScope('out-of-memory'); device.pushErrorScope('validation'); }
        let stage = null, thrown = null;
        try { stage = await stageFactory(name).create(device, video.planes, preset, video.bits, gpu, form); }
        catch (error) { thrown = error || new Error('failed'); }
        const invalid = scoped && await device.popErrorScope(), memory = scoped && await device.popErrorScope();
        if (stage) out.push({name, stage});
        if (thrown) throw thrown;
        if (memory || invalid) throw Object.assign(new Error('failed'), {reason: memory ? 'gpu-memory' : 'gpu-error'});
      }
    } catch (error) {
      out.forEach(s => s.stage.destroy?.());
      throw Object.assign(error, {stage: name});
    }
    return out;
  }
  // A chain of `list` on the device, or a thrown failure ({reason}); every error the device
  // reports while it is made counts.
  async function makeChain(list, info) {
    let chain = null;
    try {
      return await Chain.guarded(gpu.device, async () => {
        const stages = await makeStages(list, info);
        try { return chain = Chain.create(gpu.device, info, stages, gpu.format); }
        catch (error) { stages.forEach(s => s.stage.destroy?.()); throw error; }
      });
    } catch (error) {
      // An error the device reports after the chain was made: the chain goes with it.
      chain?.destroy();
      throw error;
    }
  }
  function label(list, info) {
    return list.map(s => s === 'levels' || scales(s) ? s : s + ':' + L.preset(settings, L.form(s)[0], info.width, info.height));
  }

  // The visible target (the canvas drawn), followed by the whole picture when a scaler draws it. A chain with a
  // scaler is timed at the size drawn only: a scaler's cost is not ordered by the size it draws.
  function targetSize(list, info, screenSized = false) {
    if (list.some(scales)) return [...info.visible, ...info.shown];
    if (!screenSized) return info.visible;
    const screenSize = [screen.width, screen.height].map(n => Math.min(limit(), Math.round(n * devicePixelRatio)));
    return info.visible.map((n, i) => Math.max(n, screenSize[i]));
  }
  function timingKey(list, info, size) {
    const base = L.gateKey(gpu.info, browser, scripts, info.width, info.height, label(list, info));
    return size.length ? base + '@' + size.join('x') : base;
  }
  // Where a stage that could not be made here, in a chain drawn at `size`, is kept: apart from every
  // timing, by its stage and preset (a failure applies only to the size it was made at).
  function failKey(name, info, size) {
    return L.gateKey(gpu.info, browser, scripts, info.width, info.height, label([L.form(name)[0]], info)) + '|failed@' +
      size.join('x');
  }
  // Where a chain that could not be made here (its own buffers: no stage named) is kept, beside its timing.
  function chainFailKey(list, info, size) {
    return timingKey(list, info, size) + '|failed';
  }
  // Keeps a failure to make `list` at `size` with what failed: the stage it names, else the chain.
  function saveFailure(error, list, info, size) {
    const fail = {fail: error?.reason || 'gpu-error'};
    return saveGate(list.includes(error?.stage) ? failKey(error.stage, info, size) : chainFailKey(list, info, size), fail);
  }
  // The stored timing of `list` drawn at its size now, and the size it was timed at: {time, at}, or undefined.
  function readingAt(list, info, ms) {
    const size = targetSize(list, info), key = timingKey(list, info, size), now = Date.now();
    const exact = L.gateEntry(gates[key], now, ms);
    if (exact !== undefined) return {time: exact, at: size};
    if (list.some(scales)) return undefined;
    const prefix = timingKey(list, info, []) + '@';
    for (const [other, entry] of Object.entries(gates)) {
      if (!other.startsWith(prefix)) continue;
      const at = other.slice(prefix.length).split('x').map(Number);
      if (at.length !== size.length) continue;
      const time = L.gateEntry(entry, now, ms);
      if (typeof time !== 'number') continue;
      const fits = ms === null || time <= ms;
      if (size.every((n, i) => fits ? n <= at[i] : n >= at[i])) return {time, at};
    }
  }
  function reading(list, info, ms) {
    return readingAt(list, info, ms)?.time;
  }

  // The video's content box in its own CSS pixels, and `project`, which maps a rectangle in them to where the page
  // shows it; null where it has no size.
  function contentArea(v, style, r = v.getBoundingClientRect()) {
    const box = L.contentBox({left: 0, top: 0, width: r.width, height: r.height}, style);
    // Computed width and height are local CSS lengths. The viewport rectangle includes zoom and scale.
    const borderBox = style.boxSizing === 'border-box';
    const local = (css, shown, content) => css?.endsWith('px')
      ? parseFloat(css) + (borderBox ? 0 : shown - content) : shown;
    const w = local(style.width, r.width, box.width), h = local(style.height, r.height, box.height);
    if (!(w > 0 && h > 0)) return null;
    const project = p => ({x: r.left + p.x * r.width / w, y: r.top + p.y * r.height / h,
      width: p.width * r.width / w, height: p.height * r.height / h});
    return {content: L.contentBox({left: 0, top: 0, width: w, height: h}, style), project};
  }
  function fittedPicture(v, style, r) {
    const area = contentArea(v, style, r);
    const fit = area && L.fit(area.content, v.videoWidth, v.videoHeight, style.objectFit, style.objectPosition);
    if (!fit) return null;
    return {dest: area.project(fit.dest), visible: area.project(fit.visible)};
  }

  // The browser's subtitles over the processed picture (docs/dev/browser-processing.md, "The browser's subtitles"). The
  // browser draws a showing track's cues inside the video, under the canvas; the layer draws them over it as the
  // browser lays them out, in a closed shadow root: the page reads neither the cues it shows nor their style.

  // The active cues of the tracks the browser draws, in its order: [{cue, before: the drawn tracks ahead of its own,
  // file: the alignments its WebVTT file gives a file's cue (fileAligns)}].
  function drawnCues(video) {
    const out = [];
    Array.from(video.textTracks).filter(L.drawnTrack).forEach((track, before) => {
      for (const cue of Array.from(track.activeCues)) out.push({cue, before, file: fileAligns.get(cue) || undefined});
    });
    return out.sort((a, b) => a.cue.startTime - b.cue.startTime);
  }
  // A cue's text as the browser reads its direction: the text of its markup without ruby text.
  function cueText(node) {
    let out = '';
    for (const child of node.childNodes)
      out += child.nodeType === Node.TEXT_NODE ? child.data : child.nodeName === 'RT' ? '' : cueText(child);
    return out;
  }
  // What makes a cue's box, and each setting whose change makes the browser lay the cue out again (after the cues
  // shown): a cue the page edits while it shows is made again, and so is a file's cue when its file's alignments
  // (`file`, fileAligns) come or change.
  const cueSnapshot = (cue, file) => JSON.stringify([cue.text, cue.id, cue.startTime, cue.endTime, cue.pauseOnExit, cue.line,
    cue.snapToLines, cue.position, cue.size, cue.align, cue.vertical, cue.lineAlign, cue.positionAlign, file?.lineAlign,
    file?.positionAlign]);
  // Whether every cue of a drawn track is one the layer places (L.cuePlaceable), and for a track from a WebVTT file
  // (`file`: its file's reading, readAgain) found in its file; the verdict is worked out again when the track's cues
  // change in number or its file's reading comes.
  const placeable = new WeakMap();
  function trackPlaceable(track, file) {
    const kept = placeable.get(track);
    if (kept?.count === track.cues.length && kept.file === file) return kept.ok;
    const ok = Array.from(track.cues).every(cue => L.cuePlaceable(cue) && (!file || aligned(cue, file)));
    placeable.set(track, {count: track.cues.length, file, ok});
    return ok;
  }
  // A file cue's alignments as its file gives them (L.vttFile), found by its key (L.cueKey) when the layer first sees
  // it: the page may edit it later, and the browser keeps them. null where the file has no such cue.
  const fileAligns = new WeakMap();
  function aligned(cue, file) {
    if (!fileAligns.has(cue)) fileAligns.set(cue, file.cues.get(L.cueKey(cue)) || null);
    return fileAligns.get(cue);
  }
  // Each style sheet's rules for the browser's subtitles (::cue, ::-webkit-media-text-track-…), read once for the sheet
  // as it is (its object and the number of rules in each of its rule lists, nested ones too): each with the selectors
  // the video must match (a nested rule by its parent's) and the conditions it sits under (media rules, imports), its
  // imports (for a sheet read again, `base` and `encoding`: their addresses, resolved against its own, and its encoding,
  // theirs to start from). A sheet the page cannot read (another site's without CORS) is taken from its reading again
  // (readingOf): undefined until it is read, null where it cannot be (a <link>'s `error` is no sign of its own: it also
  // fires where only an import of a sheet that loaded failed). @supports is read with the sheet; a condition the page
  // cannot test (a container query, a scope) counts as holding.
  const sheetRules = new WeakMap(), NO_RULES = {rules: [], imports: []};
  function cueRulesOf(sheet, base, encoding) {
    let list;
    try { list = sheet.cssRules; } catch {
      return sheet.href ? readingOf(sheet.href, 'sheet', document.characterSet) : null;
    }
    const kept = sheetRules.get(sheet);
    if (kept?.lists.every(([rules, count]) => rules.length === count)) return kept;
    const read = {lists: [], rules: [], imports: []};
    const walk = (rules, parent, conditions) => {
      read.lists.push([rules, rules.length]);
      for (const rule of rules) {
        if ('styleSheet' in rule) {
          if (!rule.supportsText || CSS.supports(rule.supportsText))
            read.imports.push(base ? {href: new URL(rule.href, base).href, conditions: [...conditions, rule], encoding}
              : {sheet: rule.styleSheet, conditions: [...conditions, rule]});
          continue;
        }
        const tested = !rule.media && typeof rule.conditionText === 'string' && !('containerName' in rule);
        if (tested && !CSS.supports(rule.conditionText)) continue;
        const under = rule.media ? [...conditions, rule] : conditions;
        const own = rule.selectorText === undefined ? parent
          : parent ? L.nestedSelectors(rule.selectorText, parent) : rule.selectorText;
        if (rule.selectorText !== undefined) {
          const selectors = L.cueSelectors(own);
          if (selectors.length) read.rules.push({selectors, conditions: under});
        }
        if (rule.cssRules) walk(rule.cssRules, own, under);
      }
    };
    walk(list, null, []);
    sheetRules.set(sheet, read);
    return read;
  }
  // The browser's own loads of the page's <track> files, as the content script hears them from when it starts (their
  // `load` and `error` do not bubble: heard on their way down): {ok, url} by element. A load draws again: its file may
  // be read now.
  const loads = new WeakMap();
  for (const type of ['load', 'error']) {
    document.addEventListener(type, event => {
      if (event.target?.localName !== 'track') return;
      loads.set(event.target, {ok: type === 'load', url: event.target.src});
      session?.schedule();
    }, true);
  }
  // Where the browser loaded a <track>'s file from: the address of its load the content script heard, else (a load
  // before it started) its address now.
  function trackFile(element) {
    const heard = loads.get(element);
    return !heard ? element.src : heard.ok ? heard.url : null;
  }
  // The page's subtitle files and the style sheets it cannot read, read again (docs/dev/browser-processing.md, "Files
  // read again"): each only once the browser's own load of it ended well and the processed picture would show, at the
  // address the browser loaded it from, once for the page's life whatever its outcome, with no cookies or other
  // credentials, no Referer and no redirect followed; kept here for the page's life, for the subtitles alone. A track's
  // file from here, from the browser's cache where it answers (the browser's own load of a file at another origin was a
  // CORS one, which told its site the page's origin); another site's sheet from an opaque origin (the worker's
  // processing-read: processing/read.js), with `Origin: null`, nothing of the page or of the extension. By address:
  // undefined while it is read, null where it cannot be (no answer, an answer not of the type the page loaded, a refusal
  // of the read), else its reading: a sheet's rules (cueRulesOf), decoded as the browser decodes it (L.cssEncoding), none
  // for a sheet at an address that has nothing (404, 410: the browser applied nothing from it, also where the content
  // script did not hear its load fail: an import, a sheet before it started), a file's cues and the rules of its STYLE
  // blocks (L.vttFile; their imports left out, as the browsers leave them).
  const readings = new Map();
  // Addresses a draw needs read: [kind, the encoding a sheet's starts from] by address, asked for by the draw that would
  // show the processed picture (Session.draw).
  const wanted = new Map();
  let inert = null;
  // A reading: its outcome, or undefined until it comes (an address not asked for yet is wanted).
  function readingOf(url, kind, environment) {
    if (readings.has(url)) return readings.get(url).read;
    wanted.set(url, [kind, environment]);
    return undefined;
  }
  function readAgain(url, kind, environment) {
    if (readings.has(url)) return;
    const entry = {read: undefined};
    readings.set(url, entry);
    const answer = kind === 'sheet'
      ? Promise.resolve(globalThis.chrome?.runtime?.sendMessage?.({type: 'processing-read', url}))
        .then(a => a && {ok: a.ok, status: a.status, type: a.type, bytes: Uint8Array.from(atob(a.data), c => c.charCodeAt(0))})
      : /^(https?|data|blob):/.test(url) ? fetch(url, {credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'force-cache',
        redirect: 'error'}).then(async a => ({ok: a.ok, status: a.status, type: a.headers.get('content-type'),
          bytes: new Uint8Array(await a.arrayBuffer())}))
      : null;
    Promise.resolve(answer).then(a => {
      if (kind === 'sheet' && (a?.status === 404 || a?.status === 410)) return NO_RULES;
      if (!a?.ok) return null;
      if (kind === 'track') {
        const file = L.vttFile(new TextDecoder().decode(a.bytes));
        return file && {cues: file.cues, ...sheetRead(file.styles.join('\n')), imports: []};
      }
      if ((a.type || '').split(';')[0].trim().toLowerCase() !== 'text/css') return null;
      const encoding = L.cssEncoding(a.bytes, a.type, environment);
      return sheetRead(new TextDecoder(encoding).decode(a.bytes), url, encoding);
    }).catch(() => null).then(read => {
      entry.read = read;
      session?.schedule();
    });
  }
  // CSS read again, as the page's own sheets are (cueRulesOf): in a style element of a document of its own, which loads
  // nothing (no import, no font); for a sheet (`url`), its imports by their addresses, with its `encoding`; a STYLE
  // block's imports, which the browsers leave out, resolved by nothing.
  function sheetRead(text, url, encoding) {
    inert ||= document.implementation.createHTMLDocument('');
    const style = inert.createElement('style');
    style.textContent = text;
    inert.head.append(style);
    return cueRulesOf(style.sheet, url, encoding);
  }
  // How the page's style sheets, and the STYLE blocks of its subtitle files (`files`: their readings, readingOf), style
  // this video's subtitles in the browser, as far as the extension can read them: 'styled' where a rule that applies
  // now styles them, else 'unknown' where a sheet or file cannot be read, else 'pending' while one is still to be read,
  // else 'none'. The sheets of the video's own tree (the document, or the shadow root it is in), adopted ones too,
  // imports followed (an import of a sheet read again is read again too: Chrome and Edge load each import whose
  // supports() holds, and it is followed only where its media applies now; one already followed, as in an import cycle,
  // adds nothing), disabled ones left out; each sheet's rules read again only when it changed (cueRulesOf), their media
  // queries and selectors tested as they hold now.
  function pageCueRules(video, files) {
    const root = video.getRootNode(), followed = new Set();
    let unknown = false, pending = false;
    const applies = media => !media?.mediaText || matchMedia(media.mediaText).matches;
    const matches = selector => { try { return video.matches(selector); } catch { return true; } };
    const styles = read => {
      if (read === undefined) pending = true;
      if (!read) { unknown ||= read === null; return false; }
      return read.rules.some(r => r.conditions.every(c => applies(c.media)) && r.selectors.some(matches)) ||
        read.imports.some(i => i.conditions.every(c => applies(c.media)) && (i.href ? !followed.has(i.href) &&
          followed.add(i.href) && styles(readingOf(i.href, 'sheet', i.encoding)) : styled(i.sheet)));
    };
    const styled = sheet => !!sheet && !sheet.disabled && applies(sheet.media) && styles(cueRulesOf(sheet));
    return files.some(styles) || [...root.styleSheets, ...(root.adoptedStyleSheets || [])].some(styled) ? 'styled'
      : unknown ? 'unknown' : pending ? 'pending' : 'none';
  }

  class Captions {
    constructor() {
      const host = this.host = document.createElement('div');
      host.className = 'luxacris-captions';
      host.setAttribute('aria-hidden', 'true');
      Object.assign(host.style, {position: 'absolute', left: '0px', top: '0px', margin: '0', padding: '0', border: '0',
        pointerEvents: 'none', display: 'block', visibility: 'hidden', transformOrigin: '0 0'});
      // The browser's box for a video's subtitles (Chromium's mediaControls.css): the video's content box.
      this.frame = document.createElement('div');
      Object.assign(this.frame.style, {position: 'relative', width: '100%', height: '100%', overflow: 'hidden',
        font: '22px sans-serif', textAlign: 'center', color: 'rgb(255, 255, 255)', letterSpacing: 'normal',
        wordSpacing: 'normal', textTransform: 'none', textIndent: '0', textDecoration: 'none', userSelect: 'none',
        wordBreak: 'break-word'});
      host.attachShadow({mode: 'closed'}).append(this.frame);
      this.shown = new Map();     // cue → its box, in the order the boxes were laid out
      this.scale = [1, 1];
      this.size = null;
      this.style = null;
      this.area = null;
    }
    // Follows what the browser shows now: `cues` (drawnCues) in the video's content box (`area`, contentArea), in
    // `style` (L.cueStyle), in the browser's order of laying them out. A cue that ends goes; one unchanged keeps its box
    // and place, also when the tracks ahead of its own change; a new one, and one whose snapshot changed (the page edited
    // it), is laid out after all those shown; a new size or style makes them all again in their order.
    // Returns the time of the next timestamp to come in a cue shown (Infinity: none).
    update(video, cues, area, style) {
      const {content} = this.area = area, s = this.host.style;
      if (!this.host.isConnected) video.after(this.host);
      s.width = `${content.width}px`;
      s.height = `${content.height}px`;
      const size = `${content.width}x${content.height}`, look = JSON.stringify(style), again = size !== this.size || look !== this.style;
      // The browser's font: 5 % of the box's smaller side, times the video's CSS zoom (which it then zooms again), set
      // when the box's size changes (a zoom alone changes no size, and the browser keeps its font).
      if (size !== this.size) this.frame.style.fontSize = `${0.05 * Math.min(content.width, content.height) * (video.currentCSSZoom ?? 1)}px`;
      this.size = size;
      this.style = look;
      for (const [cue, entry] of this.shown)
        if (!cues.some(c => c.cue === cue)) { entry.box.remove(); this.shown.delete(cue); }
      const made = new Set();
      for (const {cue, before, file} of cues) {
        const was = this.shown.get(cue), snapshot = cueSnapshot(cue, file);
        if (!again && was?.snapshot === snapshot) continue;
        const entry = this.make(cue, before, file, snapshot, style);
        if (again && was) was.box.replaceWith(entry.box);
        else {
          was?.box.remove();
          this.shown.delete(cue);
          this.frame.append(entry.box);
        }
        this.shown.set(cue, entry);
        made.add(entry);
      }
      const all = [...this.shown.values()];
      // The browser lays them out in its layout pixels: the video's CSS pixels times its zoom and the device's pixels.
      this.unit = devicePixelRatio * (video.currentCSSZoom ?? 1);
      all.forEach((entry, i) => { if (made.has(entry)) this.layout(entry, all.slice(0, i), content); });
      const now = video.currentTime;
      let next = Infinity;
      for (const {timed} of all) for (const [element, time] of timed) {
        const colour = time > now ? 'gray' : '';
        if (element.style.color !== colour) element.style.color = colour;
        if (time > now) next = Math.min(next, time);
      }
      return next;
    }
    // A cue's box as the browser builds it: the cue's markup in the caption style, in a box with its settings. The
    // elements after a timestamp still to come are grey (the browser's own rule), kept with their times.
    make(cue, before, file, snapshot, style) {
      const fragment = cue.getCueAsHTML();
      const params = L.cueBox(cue, L.textDirection(cueText(fragment)), before, file);
      const box = document.createElement('div');
      Object.assign(box.style, {position: 'absolute', unicodeBidi: 'plaintext', direction: params.direction,
        writingMode: params.writingMode, top: `${params.top}%`, left: `${params.left}%`,
        width: params.vertical ? 'auto' : `${params.size}%`, height: params.vertical ? `${params.size}%` : 'auto',
        textAlign: params.textAlign, lineHeight: '0', whiteSpace: params.line === null ? 'pre' : 'pre-wrap',
        overflow: 'hidden', boxSizing: 'border-box'});
      const text = document.createElement('span');
      Object.assign(text.style, style);
      const timed = [];
      let time = cue.startTime;
      const walk = node => {
        for (const child of node.childNodes) {
          if (child.nodeType === Node.PROCESSING_INSTRUCTION_NODE && child.target === 'timestamp')
            time = Math.max(time, L.cueTime(child.data));
          else if (child.nodeType === Node.ELEMENT_NODE) {
            timed.push([child, time]);
            walk(child);
          }
        }
      };
      walk(fragment);
      text.append(fragment);
      box.append(text);
      return {box, params, timed, snapshot};
    }
    // A rectangle of the page's (getBoundingClientRect) in the browser's layout pixels of the frame, to its layout unit
    // (1/64 px), in which steps add up exactly.
    local(b, content) {
      const a = this.frame.getBoundingClientRect(), kx = a.width / content.width, ky = a.height / content.height;
      const unit = n => Math.round(n * this.unit * 64) / 64;
      return {x: unit((b.left - a.left) / kx), y: unit((b.top - a.top) / ky), width: unit(b.width / kx),
        height: unit(b.height / ky)};
    }
    // Moves a box off `before` (the boxes laid out ahead of it) as the browser does, from its first place, keeps its
    // place as the browser keeps it (L.layoutPercent) and the place it computed (the browser's adjusted position) for
    // the boxes after it.
    layout(entry, before, content) {
      const {box, params} = entry, s = box.style;
      s.top = `${params.top}%`;
      s.left = `${params.left}%`;
      const pixels = n => Math.round(n * this.unit * 64) / 64;
      const area = {width: pixels(content.width), height: pixels(content.height)}, others = before.map(e => e.rect);
      const r = this.local(box.getBoundingClientRect(), content);
      if (params.line === null) {
        const at = entry.rect = L.freePlace(r, params.lineAlign, area, params.vertical, others);
        s.left = `${L.layoutPercent(at.x, area.width)}%`;
        s.top = `${L.layoutPercent(at.y, area.height)}%`;
      } else {
        // The step is the box's first line box, measured on a copy held to that one line, without the ruby text, which
        // the browser sets above its line box.
        const first = box.cloneNode(true);
        first.querySelectorAll('rt').forEach(element => element.remove());
        Object.assign(first.style, {display: '-webkit-box', webkitBoxOrient: 'vertical', webkitLineClamp: '1',
          visibility: 'hidden'});
        this.frame.append(first);
        const line = this.local(first.getBoundingClientRect(), content);
        first.remove();
        const full = params.vertical ? area.width : area.height, side = params.vertical ? 'x' : 'y';
        const at = L.snapPosition(r, params.vertical ? line.width : line.height, params.line, area, params.vertical,
          params.writingMode === 'vertical-rl', others) ?? full + 1;
        s[params.vertical ? 'left' : 'top'] = `${L.layoutPercent(at, full)}%`;
        entry.rect = {...r, [side]: at};
      }
    }
    // Over the canvas while the layer has cues, scaled onto where the page shows the video's content box and clipped
    // to the canvas (in the picture's bars the browser's own cues show); with none, hidden and not placed.
    show(canvas) {
      if (!this.shown.size) return this.hide();
      const s = this.host.style, {content} = this.area, shown = this.area.project(content);
      if (canvas.nextSibling !== this.host) canvas.after(this.host);
      s.position = canvas.style.position;
      s.zIndex = canvas.style.zIndex;
      const now = this.host.getBoundingClientRect(), [sx, sy] = this.scale;
      // The page's pixels per pixel of the layer's parent.
      const kx = now.width / (content.width * sx), ky = now.height / (content.height * sy);
      this.scale = [shown.width / (content.width * kx), shown.height / (content.height * ky)];
      s.left = `${Number.parseFloat(s.left) + (shown.x - now.left) / kx}px`;
      s.top = `${Number.parseFloat(s.top) + (shown.y - now.top) / ky}px`;
      s.transform = `scale(${this.scale[0]}, ${this.scale[1]})`;
      const c = canvas.getBoundingClientRect(), x = this.scale[0] * kx, y = this.scale[1] * ky;
      s.clipPath = `inset(${(c.top - shown.y) / y}px ${(shown.x + shown.width - c.right) / x}px ` +
        `${(shown.y + shown.height - c.bottom) / y}px ${(c.left - shown.x) / x}px)`;
      s.visibility = 'visible';
    }
    hide() { this.host.style.visibility = 'hidden'; }
    // No cue to show (none, or a style not known): hidden, and nothing kept to lay others out against.
    clear() {
      for (const entry of this.shown.values()) entry.box.remove();
      this.shown.clear();
      this.hide();
    }
  }

  class Session {
    constructor(video) {
      this.video = video;
      this.viewport = new IntersectionObserver(entries => {
        this.onScreen = entries.at(-1).intersectionRatio > 0;
      }, {threshold: Number.EPSILON}); // Notify when the picture crosses from touching the edge to visible.
      this.viewport.observe(video);
      this.reason = null;
      this.times = [];
      this.seen = 0;
      this.verdicts = {};
      this.chain = null;
      this.running = [];
      this.info = null;
      this.canvas = null;
      this.handle = null;
      this.version = 0;
      this.ready = false;
      this.building = null;
      this.steps = 0;
      this.late = false;
      this.onEvent = () => this.schedule();
      this.onSource = () => { this.times = []; this.seen = 0; this.info = null; this.start(); };
      this.onRate = () => { this.times = []; this.seen = 0; this.onCues(); };
      // The browser's subtitles: each track's cue changes (the browser's cue timeline), the track list's changes.
      this.tracksSeen = new Set();
      this.onCues = () => {
        if (this.updateCaptions() && this.showing) this.captions.show(this.canvas);
        this.schedule();
      };
      this.onTracks = () => { this.listenTracks(); this.onCues(); };
      for (const e of EVENTS) video.addEventListener(e, this.onEvent);
      for (const e of SOURCE) video.addEventListener(e, this.onSource);
      video.addEventListener('ratechange', this.onRate);
      for (const e of ['change', 'addtrack', 'removetrack']) video.textTracks.addEventListener(e, this.onTracks);
      this.listenTracks();
      this.askCaptionStyle();
      // A paused video's picture moves with the layout too (a sidebar, a theatre mode).
      if (globalThis.ResizeObserver) {
        this.observer = new ResizeObserver(() => this.schedule());
        this.observer.observe(video);
        if (video.parentElement) this.observer.observe(video.parentElement);
      }
    }
    off(reason) {
      this.reason = reason;
      this.dropChain();
      report();
    }
    hide() {
      if (this.canvas) this.canvas.style.visibility = 'hidden';
      this.shown = null;
      this.captions?.hide();
    }
    get showing() { return this.canvas?.style.visibility === 'visible'; }
    get canCompare() { return compare || this.showing; }
    announcePicture(picture) {
      const note = this.notice = document.createElement('span');
      note.className = 'luxacris-compare-notice';
      note.setAttribute('role', 'status');
      note.textContent = picture.status || (picture.compare ? 'Original' : 'Processed');
      const anchor = this.canvas?.isConnected ? this.canvas : this.video;
      // Use the picture's corner, or its outside edge if the video cannot be drawn over.
      Object.assign(note.style, {position: 'absolute', pointerEvents: 'none', left: `${anchor.offsetLeft}px`,
        top: `${anchor.offsetTop + (picture.status ? anchor.offsetHeight : 0)}px`, zIndex: getComputedStyle(this.video).zIndex,
        background: '#1c1c1f', color: '#f5f5f7', font: '16px "Segoe UI", sans-serif', padding: '4px 8px'});
      anchor.after(note);
      setTimeout(() => note.remove(), 2000);
    }
    dropChain() {
      this.hide();
      this.chain?.destroy();
      this.chain = null;
      this.chainKey = null;
    }
    // Where the page shows the picture (L.fit: the whole picture and its visible part), or null.
    geometry(style, bounds) {
      return L.pictureGrid(fittedPicture(this.video, style, bounds), devicePixelRatio || 1);
    }
    // Reads the video again (a new source, coded size, colour space or setting): nothing is drawn
    // until the chain for what it found exists.
    async start(presented = false) {
      this.notice?.remove();
      const v = this.video, version = ++this.version;
      this.ready = false;
      this.hide();
      this.reason = L.precheck(v);
      if (this.reason) return this.off(this.reason);
      if (!L.wanted(settings).length) {
        this.dropChain();
        this.verdicts = {};
        return report();
      }
      const g = gpu || await openGpu();
      if (version !== this.version) return;
      if (g.error) return this.off(g.error);
      if (v.readyState < 2) { this.waiting = 'data'; return report(); }
      this.waiting = null;
      let frame;
      try { frame = new VideoFrame(v); } catch (error) {
        if (!presented && !v.mediaKeys && error.name !== 'SecurityError' && v.requestVideoFrameCallback) {
          this.waiting = 'frame';
          this.loop();
          return report();
        }
        return this.off(L.readFailure(error, v));
      }
      const space = frame.colorSpace, format = frame.format, rect = frame.visibleRect;
      const display = [frame.displayWidth, frame.displayHeight];
      const square = frame.displayWidth === rect.width && frame.displayHeight === rect.height;
      frame.close();
      if (L.hdr(space)) return this.off('hdr');
      // No colour space at all (Firefox): an HDR video could not be told apart.
      if (L.coloursUnknown(space)) return this.off('colours-unknown');
      await Promise.all(L.wanted(settings).map(loadStage));
      if (version !== this.version) return;
      const bits = L.bits(format);
      const geometry = this.geometry(getComputedStyle(v));
      this.info = {width: rect.width, height: rect.height, bits, colour: L.colours(space, bits), square, format,
        display, planes: Chain.stagePlanes(rect.width, rect.height), shown: geometry?.fullSize, visible: geometry?.size};
      this.reason = null;
      return this.request();
    }
    // One build at a time: a request while one runs builds once more when it ends.
    request() {
      this.dirty = true;
      if (!this.building) this.building = (async () => {
        try {
          while (this.dirty && this === session && !stopped) {
            this.dirty = false;
            await this.build(this.version);
          }
        } finally { this.building = null; }
      })();
      return this.building;
    }
    // The gate's reading of a chain: its time, undefined, or {reason, stage}: that stage cannot run in it
    // (a chain that could not be made here names its last stage, for that chain only).
    timingOf(info) {
      return list => {
        const size = info.visible && targetSize(list, info);
        for (const [i, name] of list.entries()) {
          const why = !info.visible ? 'no-size' : info.visible.some(n => n > limit()) ? 'scale-limit'
            : unavailable(name, info, list.indexOf('double') >= 0 && list.indexOf('double') < i, size);
          if (why) return {reason: why, stage: name};
        }
        const failed = L.failure(gates[chainFailKey(list, info, size)], Date.now());
        if (failed) return {reason: failed, stage: list.at(-1)};
        return reading(list, info, this.interval());
      };
    }
    // Times what is not timed yet, then builds the chain of the stages the gate lets run.
    async build(version) {
      const info = this.info;
      if (!info || this.reason || !gpu?.device) return;
      const wanted = L.wanted(settings), choices = rescaleChoices(info), keep = settings.gpuFit === 'keep';
      const timing = this.timingOf(info);
      while (this.info === info && this.version === version) {
        const {verdicts, pending: list, stepping} = L.gate(wanted, timing, this.interval(), choices, keep);
        // The chain drawn goes on while the next one is timed or made, unless its own reading does not let
        // it run: then it goes at once, and the browser's own picture shows meanwhile.
        const drawn = this.chain && timing(this.running);
        if (typeof drawn === 'number' && !L.allowed(drawn, this.interval(), keep)) this.dropChain();
        if (!list) break;
        // The whole chain at the screen's size first (covering a larger picture later), unless that was timed
        // or failed already; a step's chain at the size drawn, which decides.
        const screenSized = targetSize(list, info, true), now = Date.now();
        const at = !stepping && L.gateEntry(gates[timingKey(list, info, screenSized)], now, this.interval()) === undefined &&
          !L.failure(gates[chainFailKey(list, info, screenSized)], now) &&
          !list.some(name => L.failure(gates[failKey(name, info, screenSized)], now)) ? screenSized : targetSize(list, info);
        const key = timingKey(list, info, at);
        this.verdicts = verdicts;
        if (!this.ready) this.dropChain();
        report();
        let ms = null, failure = null;
        try {
          ms = await Chain.guarded(gpu.device, async () => {
            const chain = await makeChain(list, info);
            const fullSize = at.length === 4 ? at.slice(2) : null;
            try { return await Chain.time(gpu.device, chain, gpu.format, {features: gpu.features, size: at.slice(0, 2), fullSize}); }
            finally { chain.destroy(); }
          });
        } catch (error) { failure = error; }
        if (version !== this.version || gpu.error) return;
        // What could not be made is kept apart from the timings: it is off with its reason, never a step.
        if (failure) await saveFailure(failure, list, info, at);
        else await saveGate(key, {ms});
      }
      if (version !== this.version || info !== this.info) return;
      const decision = L.gate(wanted, timing, this.interval(), choices, keep);
      const key = `${label(decision.running, info).join('+')}@${info.width}x${info.height}:${info.bits}:` +
        JSON.stringify(info.colour);
      if (key !== this.chainKey || !this.chain) {
        let chain = null;
        if (decision.running.length) {
          try { chain = await makeChain(decision.running, info); }
          catch (error) {
            if (version !== this.version) return;
            // A lost device keeps its own reason; otherwise what could not be made is kept with its
            // reason, and the gate decides again without it: each time one stage fewer in that chain.
            if (gpu.error) return this.off(gpu.error);
            await saveFailure(error, decision.running, info, targetSize(decision.running, info));
            if (version !== this.version) return;
            return this.build(version);
          }
        }
        if (version !== this.version || info !== this.info) { chain?.destroy(); return; }
        this.chain?.destroy();
        this.chain = chain;
        this.chainKey = key;
      }
      this.verdicts = decision.verdicts;
      this.running = decision.running;
      this.steps = decision.steps;
      this.late = decision.late;
      this.applied = info;
      this.ready = true;
      if (!this.chain) this.hide();
      this.loop();
      report();
      this.schedule();
    }
    interval() { return L.interval(this.times, this.video.playbackRate); }
    // A new interval can make a stage too slow, or fast enough again.
    regate() {
      // Not while start() reads the video again (its own build follows), nor under Compare original,
      // which holds the processed decision until it ends.
      if (!this.info || !this.ready || compare) return;
      if (this.building) { this.dirty = true; return; }
      const decision = L.gate(L.wanted(settings), this.timingOf(this.info), this.interval(), rescaleChoices(this.info),
        settings.gpuFit === 'keep');
      if (decision.pending || decision.running.join() !== this.running.join()) this.request();
      else this.late = decision.late;
    }
    loop() {
      if (this.handle !== null || !this.video.requestVideoFrameCallback) return;
      const step = (now, meta) => {
        this.handle = null;
        if (this !== session) return;
        if (orphaned()) return shutdown();
        if (this.waiting === 'frame') return this.start(true);
        this.times.push(meta.mediaTime);
        if (this.times.length > 13) this.times.shift();
        this.seen++;
        if (this.info && (meta.width !== this.info.width || meta.height !== this.info.height)) {
          this.times = [];
          this.seen = 0;
          this.start();
          return;
        }
        if (this.seen === 4 || this.seen === 13 || this.seen % 240 === 0) this.regate();
        this.draw();
        this.loop();
      };
      this.handle = this.video.requestVideoFrameCallback(step);
    }
    schedule() {
      if (this.scheduled) return;
      this.scheduled = true;
      requestAnimationFrame(() => {
        this.scheduled = false;
        if (this !== session) return;
        if (this.waiting === 'data' && this.video.readyState >= 2) return this.start();
        if (this.video.mediaKeys && this.reason !== 'protected') return this.off('protected');
        this.draw();
      });
    }
    // Why the page's view of the video cannot be drawn over now, or null.
    covered(style) {
      const v = this.video;
      if (document.fullscreenElement === v) return 'video-fullscreen';
      if (document.pictureInPictureElement === v) return 'pip';
      if (v.controls) return 'controls';
      const captions = this.captionsReason();
      if (captions) return captions;
      for (let el = v; el; el = el.parentElement) {
        const separate = el === v && v.parentElement && getComputedStyle(v.parentElement).transformStyle === 'preserve-3d';
        const reason = L.transformReason(el === v ? style : getComputedStyle(el), separate);
        if (reason) return reason;
      }
      return null;
    }
    listenTracks() {
      for (const track of this.video.textTracks) {
        if (this.tracksSeen.has(track)) continue;
        this.tracksSeen.add(track);
        track.addEventListener('cuechange', this.onCues);
      }
    }
    // Why the layer cannot draw the browser's subtitles now, or null, and their style (L.cueStyle), from each source as it
    // is at this draw: the drawn tracks, the WebVTT file of a track from one (a <track>, its file's reading: readingOf,
    // wanted only once the browser loaded it), their cues' placeability, Windows' caption style (the worker's reading)
    // and the page's rules (pageCueRules, a sheet read again only when it changed). Nothing is read from here: what is
    // still to be read is asked for by a draw that would show the subtitles (draw), and keeps the subtitles' style
    // pending. Cue changes and the grey parts' timer read none of it.
    captionsReason() {
      wanted.clear();
      const v = this.video, tracks = Array.from(v.textTracks).filter(L.drawnTrack);
      this.captionsOn = tracks.length > 0;
      if (!tracks.length) {
        this.cueStyle = null;
        return null;
      }
      // A <track> the browser could not load (readyState 3) shows nothing: nothing to read; one it is loading
      // (readyState 0 or 1) is read once it has loaded it (2), at the address it loaded it from (trackFile).
      const elements = new Map(Array.from(v.querySelectorAll('track'), element => [element.track, element])
        .filter(([, element]) => element.readyState !== 3));
      const fileOf = element => element.readyState !== 2 ? undefined
        : (at => at === null ? null : readingOf(at, 'track'))(trackFile(element));
      const files = new Map(tracks.filter(t => elements.has(t)).map(t => [t, fileOf(elements.get(t))]));
      this.cueStyle = L.cueStyle(this.windows, pageCueRules(v, [...files.values()]));
      return tracks.every(t => trackPlaceable(t, files.get(t))) ? this.cueStyle.reason || null : 'captions-layout';
    }
    // Windows' caption style, the worker's reading for the browser session (worker.js): asked when processing starts here,
    // ahead of any subtitles, and on the 1 s scan while subtitles show, so that a reading made or renewed meanwhile
    // reaches this page. Until there is one, the subtitles keep processing off.
    askCaptionStyle() {
      const asked = this.asked = Promise.resolve(globalThis.chrome?.runtime?.sendMessage?.({type: 'processing-captions'}))
        .then(answer => answer?.ok && answer.values && typeof answer.values === 'object' ? answer.values : null, () => null)
        .then(values => {
          if (asked !== this.asked || this !== session) return;
          this.windows = values;
          this.schedule();
        });
    }
    // The layer follows the browser's cues whether the canvas shows or not (the browser keeps laying them out), with a
    // timer to the next timestamp to come in a cue shown while the video plays. Returns whether it has cues.
    updateCaptions() {
      const v = this.video, style = this.cueStyle?.style, cues = style && !this.reason ? drawnCues(v) : [];
      clearTimeout(this.captionTimer);
      if (!cues.length) {
        this.captions?.clear();
        return false;
      }
      const area = contentArea(v, getComputedStyle(v));
      if (!area) return false;
      const next = (this.captions ||= new Captions()).update(v, cues, area, style);
      if (next < Infinity && !v.paused && v.playbackRate > 0)
        this.captionTimer = setTimeout(this.onCues, (next - v.currentTime) * 1000 / v.playbackRate);
      return cues.length > 0;
    }
    place(geometry, style) {
      const v = this.video;
      if (!this.canvas) {
        const c = document.createElement('canvas');
        c.className = 'luxacris-processing';
        c.setAttribute('aria-hidden', 'true');
        Object.assign(c.style, {position: 'absolute', left: '0px', top: '0px', margin: '0', padding: '0', border: '0',
          pointerEvents: 'none', display: 'block', visibility: 'hidden', width: '1px', height: '1px'});
        // A canvas the browser does not configure is never kept: nothing could be drawn on it.
        try {
          const context = c.getContext('webgpu');
          context.configure({device: gpu.device, format: gpu.format, alphaMode: 'opaque'});
          this.canvas = c;
          this.context = context;
        } catch {
          this.off('no-canvas');
          return null;
        }
      }
      if (v.nextSibling !== this.canvas) v.after(this.canvas);
      const [pw, ph] = geometry.size, dpr = devicePixelRatio || 1;
      const c = this.canvas, s = c.style;
      s.position = style.position === 'fixed' ? 'fixed' : 'absolute';
      s.zIndex = style.zIndex === 'auto' ? '' : style.zIndex;
      const width = pw / dpr, height = ph / dpr;
      const now = c.getBoundingClientRect();
      const used = getComputedStyle(c);
      const kx = now.width > 0 ? Number.parseFloat(used.width) / now.width : 1;
      const ky = now.height > 0 ? Number.parseFloat(used.height) / now.height : 1;
      s.left = `${Number.parseFloat(s.left) + (geometry.x - now.left) * kx}px`;
      s.top = `${Number.parseFloat(s.top) + (geometry.y - now.top) * ky}px`;
      s.width = `${width * kx}px`;
      s.height = `${height * ky}px`;
      if (c.width !== pw) c.width = pw;
      if (c.height !== ph) c.height = ph;
      return true;
    }
    // Where and how the chain draws the picture now: {geometry, style, view} (the view encode() takes), or null where
    // it draws none (reasonShown says why where there is a reason). A new size asks for a build.
    layout() {
      const style = getComputedStyle(this.video);
      this.reasonShown = this.covered(style);
      const bounds = this.video.getBoundingClientRect();
      const geometry = this.geometry(style, bounds);
      this.reasonShown ||= !bounds.width || !bounds.height ? 'empty' : !geometry ? 'no-size' : geometry.size.some(n => n > limit()) ? 'scale-limit' : null;
      if (String(geometry?.fullSize) !== String(this.info.shown) || String(geometry?.size) !== String(this.info.visible)) {
        this.info = {...this.info, shown: geometry?.fullSize, visible: geometry?.size};
        this.request();
      }
      if (!this.chain || this.reasonShown || !geometry || style.display === 'none' ||
          ['hidden', 'collapse'].includes(style.visibility) || style.opacity === '0') return null;
      // A replacement may still be timing when a resize crosses a stage's supported range.
      // Keep presenting fresh frames at its last supported raster until the new chain is ready.
      const scaler = this.running.find(scales), doubled = this.running.includes('double');
      const previous = this.applied !== this.info && scaler && (direction(this.info, doubled) !== scaler || scaleReason(this.info, doubled));
      const view = previous ? {...geometry, rasterSize: this.applied.shown} : geometry;
      return {geometry, style, view: {...view, levels: this.running.includes('levels') ? settings : undefined}};
    }
    // Draws the frame shown now and says what the page shows (this.shown, which a shot takes): {picture: 'processed'
    // or, under Compare original, 'original', at: the layout}; null where it draws nothing now.
    draw() {
      if (this.reason || !this.ready || !gpu?.device || this.video.readyState < 2) return null;
      const at = this.layout();
      if (!at) {
        this.hide();
        return null;
      }
      if (this.video.mediaKeys) return this.off('protected');
      if (!this.place(at.geometry, at.style)) return null;
      // The layer would draw: what its subtitles still need from the page's files and sheets is read now (readAgain), once
      // the processed picture shows (not while Compare original does: the cues are followed meanwhile, the reads wait).
      // While it is read, a cue to show keeps the picture off (captions-reading); with none, the picture stays processed.
      if (!compare) for (const [url, [kind, environment]] of wanted) readAgain(url, kind, environment);
      wanted.clear();
      if (!compare && this.cueStyle?.pending && drawnCues(this.video).length) {
        this.reasonShown = 'captions-reading';
        this.hide();
        return null;
      }
      // The subtitles follow the cues also while Compare original shows the browser's own, so as to keep their places;
      // a cue the page edits shows its change at the next frame.
      this.updateCaptions();
      if (compare) return this.shown = {picture: 'original', at};
      // The draw has its own error scopes, so an error it makes is never counted against a build
      // whose scopes are open at the same time; it stops drawing like an uncaught one.
      const device = gpu.device, scoped = !!device.pushErrorScope;
      if (scoped) { device.pushErrorScope('out-of-memory'); device.pushErrorScope('validation'); }
      try {
        let source;
        try { source = device.importExternalTexture({source: this.video}); }
        catch (error) { return this.off(L.readFailure(error, this.video)); }
        const encoder = device.createCommandEncoder();
        this.chain.encode(encoder, source, 'external', this.context.getCurrentTexture().createView(), at.view);
        device.queue.submit([encoder.finish()]);
      } finally {
        if (scoped) {
          Promise.all([device.popErrorScope(), device.popErrorScope()]).then(([invalid, memory]) => {
            const error = memory || invalid;
            if (error && this === session) this.off(L.gpuFailure(error));
          }, () => {});
        }
      }
      if (this.reason) return null;
      this.canvas.style.visibility = 'visible';
      this.captions?.show(this.canvas);
      this.drawn = (this.drawn || 0) + 1;
      return this.shown = {picture: 'processed', at};
    }
    // The players' screenshots that the page can make (docs/dev/browser-processing.md, "Playback info and
    // screenshots"), of the picture the page shows now, which a draw decides first (this.shown): the processed one,
    // or under Compare original the page's own; with `pair` both, from one frame and one layout. PNG files with the
    // frame's time and the document's title and address: {time, title, url, processed, original}, or {error}.
    async shot(pair) {
      const now = this.draw();
      if (!now) return {error: L.shotFailed(this.reason || this.reasonShown, pair)};
      let frame;
      try { frame = new VideoFrame(this.video); } catch (error) {
        return {error: L.shotFailed(L.readFailure(error, this.video), pair)};
      }
      const out = {time: this.video.currentTime, title: navigator.mediaSession?.metadata?.title || document.title,
        url: location.href};
      try {
        if (frame.visibleRect.width !== this.info.width || frame.visibleRect.height !== this.info.height)
          return {error: L.shotFailed(null, pair)};
        const {geometry, view} = now.at, [width, height] = geometry.size;
        // The chain just drawn makes its picture first, in this task.
        const processed = pair || now.picture === 'processed' ? await this.render(frame, view, width, height) : null;
        if (pair || now.picture === 'original') out.original = await png(original(frame, geometry.rect, width, height));
        if (processed) out.processed = await png(processed);
        return out;
      } catch (error) {
        return {error: L.shotFailed(error?.reason, pair)};
      } finally { frame.close(); }
    }
    // The chain's picture of `frame` with `view` at `width`×`height`, made as the page's canvas is (a canvas of its
    // format on the GPU), then drawn by the browser into an 8-bit picture: no pixel is touched on the page's thread.
    // The GPU's calls are made in one task between their own error scopes, as a draw's: a build's scopes stay paired.
    async render(frame, view, width, height) {
      const device = gpu.device, scoped = !!device.pushErrorScope;
      const canvas = new OffscreenCanvas(width, height), picture = new OffscreenCanvas(width, height);
      let popped = null;
      if (scoped) { device.pushErrorScope('out-of-memory'); device.pushErrorScope('validation'); }
      try {
        const context = canvas.getContext('webgpu');
        context.configure({device, format: gpu.format, alphaMode: 'opaque'});
        const encoder = device.createCommandEncoder();
        this.chain.encode(encoder, device.importExternalTexture({source: frame}), 'external',
          context.getCurrentTexture().createView(), view);
        device.queue.submit([encoder.finish()]);
        picture.getContext('2d').drawImage(canvas.transferToImageBitmap(), 0, 0);
      } finally {
        popped = scoped ? Promise.all([device.popErrorScope(), device.popErrorScope()]) : null;
      }
      const [invalid, memory] = (await popped) || [];
      if (memory || invalid) throw {reason: L.gpuFailure(memory || invalid)};
      return picture;
    }
    stop() {
      this.notice?.remove();
      ++this.version;
      if (this.handle !== null) this.video.cancelVideoFrameCallback?.(this.handle);
      this.handle = null;
      for (const e of EVENTS) this.video.removeEventListener(e, this.onEvent);
      for (const e of SOURCE) this.video.removeEventListener(e, this.onSource);
      this.video.removeEventListener('ratechange', this.onRate);
      for (const e of ['change', 'addtrack', 'removetrack']) this.video.textTracks.removeEventListener(e, this.onTracks);
      for (const track of this.tracksSeen) track.removeEventListener('cuechange', this.onCues);
      clearTimeout(this.captionTimer);
      this.observer?.disconnect();
      this.viewport.disconnect();
      this.chain?.destroy();
      this.chain = null;
      this.canvas?.remove();
      this.captions?.host.remove();
    }
    report() {
      const reason = this.reason || this.reasonShown;
      const stages = {};
      for (const s of L.wanted(settings))
        stages[s] = reason ? L.OFF[reason] : this.waiting ? 'Waiting for the video…' : L.verdictText(this.verdicts[s], compare);
      if (settings.double === 'on') {
        const names = {double: 'Double', upscale: 'Upscale', downscale: 'Downscale'};
        const doubled = this.verdicts.double?.state === 'on';
        const dir = this.info && direction(this.info, doubled);
        const chain = [], notes = [];
        for (const s of [dir, 'double']) {
          const v = this.verdicts[s];
          if (v?.state !== 'off') continue;
          notes.push(v.reason === 'scale-range' ? 'very small picture' : v.reason === 'slow'
            ? names[s] + ' too slow on this GPU' : names[s] + ' off · ' + L.verdictText(v).replace(/^Off · /, ''));
        }
        if (doubled && this.late) notes.push('frames drop');
        for (const s of ['double', dir]) if (this.verdicts[s]?.state === 'on') chain.push(names[s]);
        if (dir === 'stretched' || scales(dir) && this.verdicts[dir]?.state === 'off') {
          if (dir === 'stretched') notes.unshift('stretched one way');
          chain.push(this.running.length ? 'Bilinear' : 'Browser scaling');
        }
        let state = chain.length ? 'On · ' + chain.join(' → ') : dir === 'same-size' ? (globalThis.visualViewport?.scale > 1 ? 'On · Browser scaling (pinch zoom)' : L.OFF[dir]) : 'On';
        if (notes.length) state += ' (' + notes.join('; ') + ')';
        if (this.building && Object.keys(names).some(s => this.verdicts[s]?.state === 'measuring')) state = 'Timing this GPU…';
        stages.double = reason || this.waiting ? stages.double : compare && chain.length ? 'Held while Compare original is on' : state;
        delete stages.upscale;
        delete stages.downscale;
      }
      const status = reason ? L.OFF[reason] : this.ready && !this.chain && !this.building ? Object.values(stages)[0] : null;
      const ms = this.interval();
      const width = this.info?.width ?? this.video.videoWidth, height = this.info?.height ?? this.video.videoHeight;
      const measuring = !!this.building && Object.values(this.verdicts).some(v => v?.state === 'measuring');
      const fit = reason || this.waiting || !Object.keys(stages).length ? null
        : L.fitText(settings.gpuFit, this.steps, this.late, measuring, compare);
      // The gate's time per frame for the chain drawn (or held), and the size it was timed at where that is not
      // the size drawn.
      const read = this.chain && this.info?.visible ? readingAt(this.running, this.info, ms) : undefined;
      const drawnAt = read && targetSize(this.running, this.info);
      return {width, height, fps: ms ? Math.round(10000 / ms) / 10 : null, status: status || null, stages, fit,
        auto: L.autoPicks(width, height), format: this.info?.format || null, display: this.info?.display || null,
        rate: L.sourceRate(this.times), speed: this.video.playbackRate, frameMs: ms, gpuMs: read ? read.time : null,
        gpuAt: read && String(read.at) !== String(drawnAt) ? read.at.slice(0, 2) : null, shown: this.shown?.picture || null,
        compare, canCompare: this.canCompare, running: this.showing ? this.running : [], frames: this.drawn || 0};
    }
  }

  // The page's own picture of `frame` as the browser draws it: its part `rect` (L.pictureGrid's, in fractions of the
  // whole picture) at `width`×`height`.
  function original(frame, rect, width, height) {
    const canvas = new OffscreenCanvas(width, height), w = frame.displayWidth, h = frame.displayHeight;
    canvas.getContext('2d').drawImage(frame, rect.x * w, rect.y * h, rect.width * w, rect.height * h, 0, 0, width, height);
    return canvas;
  }
  async function png(canvas) {
    return (await canvas.convertToBlob({type: 'image/png'})).arrayBuffer();
  }

  // The largest eligible video element by box area, including elements outside the viewport.
  function mainVideo() {
    let best = null, area = 0;
    for (const v of document.querySelectorAll('video')) {
      if (v.readyState >= v.HAVE_METADATA && v.videoWidth === 0) continue;
      const r = v.getBoundingClientRect();
      const a = Math.max(0, r.width) * Math.max(0, r.height);
      if (a > area && a >= 64 * 36) { best = v; area = a; }
    }
    return best;
  }
  function refresh() {
    if (stopped) return;
    if (orphaned()) return shutdown();
    const v = settings.on ? mainVideo() : null;
    if (session && session.video !== v) { session.stop(); session = null; }
    if (v && !session) { session = new Session(v); session.start(); }
    else {
      if (session?.captionsOn) session.askCaptionStyle();
      session?.schedule();
    }
    report();
  }
  function shutdown() {
    compare = false;
    stopped = true;
    clearInterval(scan);
    session?.stop();
    session = null;
  }
  function report() {
    const out = {host: location.host, on: settings.on, videos: document.querySelectorAll('video').length,
      video: session ? session.report() : null,
      adapter: gpu?.info?.description || [gpu?.info?.vendor, gpu?.info?.architecture].filter(Boolean).join(' ') || null,
      canvas: gpu?.format || null};
    globalThis.LuxAcrisProcessing.last = out;
    return out;
  }
  function setCompare(original) {
    if (original === compare || (original && !session?.canCompare)) return;
    compare = original;
    session?.notice?.remove();
    if (original) session.hide();
    else session?.regate();
    session?.draw();
    return report();
  }
  globalThis.LuxAcrisProcessing = {report, last: null, setCompare, toggleCompare: () => setCompare(!compare),
    shot: pair => session?.shot(pair)};

  globalThis.chrome?.storage?.onChanged?.addListener((changes, area) => {
    if (area !== 'local' || stopped) return;
    if (changes.gates)
      gates = changes.gates.newValue && typeof changes.gates.newValue === 'object' ? changes.gates.newValue : {};
    if (changes.sites) {
      const before = settings;
      settings = L.settings(changes.sites.newValue, origin);
      // Processing starts again only when what the playing video runs changes: another stored choice that runs
      // the same (Auto and its pick) keeps the picture.
      const info = session?.info;
      const runs = s => JSON.stringify(info ? L.resolved(s, info.width, info.height) : s);
      if (runs(settings) !== runs(before)) {
        if (!settings.on) { compare = false; session?.stop(); session = null; return report(); }
        if (session) session.start(); else refresh();
        return;
      }
      report();
    }
    if (changes.gates && !Object.keys(gates).length) session?.start();
  });
  function ownsCompareKey(event) {
    if (!session?.canCompare || !session.onScreen || event.isComposing ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
    const key = event.key;
    if (key.toLowerCase() !== 'b' && !(key.length === 1 && key.charCodeAt(0) > 127 && event.code === 'KeyB')) return false;
    const video = session.video, path = event.composedPath(), target = path[0];
    if (!(target instanceof HTMLElement) || target.isContentEditable ||
        path.some(el => el.matches?.('textarea,select,[role=textbox],[role=searchbox],[role=combobox]'))) return false;
    if (target instanceof HTMLInputElement &&
        !['button', 'checkbox', 'color', 'file', 'image', 'radio', 'range', 'reset', 'submit'].includes(target.type)) return false;
    if (chrome.dom?.openOrClosedShadowRoot(target)?.mode === 'closed') return false;
    if (!video.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
    if (target === document.body || target === video) return true;
    const picture = video.getBoundingClientRect(), rect = target.getBoundingClientRect();
    // A player's border and padding can frame its video. An overlay control uses its whole box.
    const box = target.contains(video) ? L.contentBox(rect, getComputedStyle(target)) : rect;
    return box.width > 0 && box.height > 0 && box.x >= picture.left && box.y >= picture.top &&
      box.x + box.width <= picture.right && box.y + box.height <= picture.bottom;
  }
  let handledKey = null;
  function compareKey(event) {
    if (!event.isTrusted) return;
    const code = event.code || event.key;
    if (event.type === 'keydown' && !event.repeat) {
      if (!ownsCompareKey(event)) return;
      handledKey = code;
      session.announcePicture(setCompare(!compare).video);
    } else {
      if (code !== handledKey) return;
      if (event.type === 'keyup') handledKey = null;
    }
    event.preventDefault();
    event.stopImmediatePropagation();
  }
  addEventListener('keydown', compareKey, true);
  addEventListener('keyup', compareKey, true);
  addEventListener('blur', () => { handledKey = null; });
  document.addEventListener('fullscreenchange', () => session?.schedule());
  for (const e of ['scroll', 'resize']) addEventListener(e, () => session?.schedule(), {capture: true, passive: true});
  document.addEventListener('play', refresh, true);
  document.addEventListener('loadedmetadata', refresh, true);
  load().then(() => {
    refresh();
    if (!stopped) scan = setInterval(refresh, 1000);
  });
  // A page back from the back/forward cache missed every settings change made meanwhile (the
  // listener ignores them while stopped): it reads them again before it draws.
  let turns = 0;   // hides and shows: a show whose read outlived another one does nothing
  addEventListener('pagehide', () => { ++turns; shutdown(); });
  addEventListener('pageshow', async event => {
    if (!event.persisted || orphaned()) return;
    const turn = ++turns;
    await load();
    if (turn !== turns || !stopped || orphaned()) return;
    stopped = false;
    clearInterval(scan);
    scan = setInterval(refresh, 1000);
    refresh();
  });
})();
