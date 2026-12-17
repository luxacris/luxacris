// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* Picture processing on other sites: the decisions, with no browser API (tests/extension.test.cjs).
   docs/dev/browser-processing.md is the design. */
globalThis.LuxAcrisLogic = (() => {
  // The plugin stages: the plane stages in the player's order (config.PIPELINE), then the output
  // stages (OUTPUT), which work on the picture as shown, after the picture's levels.
  const STAGES = ['denoise', 'restore', 'deband', 'double', 'sharpen'];
  const OUTPUT = ['sharpen'];
  const CHOICES = {
    denoise: {off: 'Off', medium: 'Denoise · keeps grain', strong: 'Denoise · removes grain'},
    deband: {off: 'Off', compressed: 'Deband · compressed video', quality: 'Deband · detail-preserving'},
    restore: {off: 'Off', compressed: 'Restore · compressed video', detail: 'Restore · detail-preserving'},
    double: {on: 'On', off: 'Off'},
    sharpen: {off: 'Off', low: 'Low', medium: 'Medium', high: 'High'},
  };
  // test_browser_shaders checks the presets and row labels against the players' stream choices.
  // Store the mode, use the preset to draw and time the video.
  const STREAM_AUTO = {
    "restore": ["detail", "Auto · Restore detail"],
    "deband": ["compressed", "Auto · Deband compressed"],
    "sharpen": ["medium", "Auto · Medium"]
  };
  for (const [stage, [, label]] of Object.entries(STREAM_AUTO))
    CHOICES[stage] = {auto: label, ...CHOICES[stage]};
  // The page cannot read a video's bitrate: it takes the video for the usual web stream of the largest usual
  // size whose frame (long side, short side) it holds, and answers as the players answer that stream. Auto
  // leaves these stages off on a video that holds this frame, the smallest usual stream the players leave off
  // (test_browser_shaders checks it), and runs them on a smaller one.
  const AUTO_OFF = {"restore": [2560, 1440]};
  // Fit to this GPU (the players' choice, config.GPU_FIT; test_browser_shaders checks it): Auto steps down where the
  // chain does not fit the frame interval; Keep my choices runs it as chosen, and frames may drop.
  const GPU_FIT = {"auto": "Auto", "keep": "Keep my choices"};
  // Missing fields in a saved site keep their original meaning, including every stage off.
  const DEFAULTS = {on: false, denoise: 'off', deband: 'off', restore: 'off', double: 'off', sharpen: 'off',
    brightness: 0, contrast: 100, saturation: 100, expand: false, gpuFit: 'auto'};
  const LIMITS = {brightness: [-20, 20], contrast: [50, 150], saturation: [0, 200]};
  const OFF = {
    protected: 'Off · protected video',
    'cross-origin': "Off · this site's video cannot be read",
    hdr: 'Off · HDR video is not processed in the browser',
    'colours-unknown': 'Off · the browser does not say whether this video is HDR',
    'no-webgpu': 'Off · no WebGPU',
    'no-canvas': 'Off · this browser cannot show the processed picture',
    'device-lost': 'Off · the GPU stopped; reload the page to try again',
    'video-fullscreen': 'Off · the site shows the video alone in full screen',
    anamorphic: "Off · this video's pixels are not square",
    'too-large': 'Off · this video is too large for Restore on this GPU',
    'auto-source': 'Auto · off · web video of this size is usually a high quality source',
    'too-small': 'Off · picture too small',
    'not-translated': 'Off · not available in the browser in this version',
    'double-too-large': 'Off · this video is too large for Double on this GPU',
    'same-size': 'On · Not needed (1:1)',
    empty: 'Off · the picture has no visible size',
    'no-size': 'Off · the picture position cannot be matched',
    'scale-limit': 'Off · this picture is too large for this GPU',
    'not-loaded': 'Off · could not be loaded; reload the page to try again',
    'gpu-memory': 'Off · not enough GPU memory',
    'gpu-error': 'Off · the GPU could not run it',
    controls: "Off · the browser's own video controls would be covered",
    captions: "Off · the browser's subtitles would be covered",
    'captions-style': "Off · the site's subtitle style cannot be matched",
    'captions-unread': "Off · the site's subtitle style cannot be read",
    'captions-reading': "Off · reading the site's subtitles",
    'captions-layout': "Off · the subtitles' placement cannot be matched",
    depth: 'Off · the site moves the video in depth',
    transformed: 'Off · the site turns, skews or mirrors the video',
    pip: 'Off · the video plays in picture-in-picture',
    unsupported: 'Off · this video format is not processed',
  };

  function settings(sites, origin) {
    const own = sites && typeof sites === 'object' ? sites[origin] : null;
    const out = {...DEFAULTS};
    if (!own || typeof own !== 'object') return out;
    out.on = own.on === true;
    for (const stage of STAGES) if (own[stage] in CHOICES[stage]) out[stage] = own[stage];
    if (own.double === 'rescale') out.double = 'on';
    for (const [key, [lo, hi]] of Object.entries(LIMITS))
      if (Number.isFinite(own[key])) out[key] = Math.min(hi, Math.max(lo, Math.round(own[key])));
    out.expand = own.expand === true;
    if (Object.hasOwn(GPU_FIT, own.gpuFit)) out.gpuFit = own.gpuFit;
    return out;
  }
  // The preset a stage runs at on a video of this size: the site's choice, or Auto's answer; null where
  // Auto leaves the stage off for this video.
  function preset(s, stage, width, height) {
    if (s[stage] !== 'auto') return s[stage];
    const frame = AUTO_OFF[stage];
    if (frame && Math.max(width, height) >= frame[0] && Math.min(width, height) >= frame[1]) return null;
    return STREAM_AUTO[stage][0];
  }
  // What a video of this size runs with these settings: each stage at its preset.
  function resolved(s, width, height) {
    return {...s, ...Object.fromEntries(STAGES.map(stage => [stage, preset(s, stage, width, height)]))};
  }
  // Auto's pick for each stage that has an Auto, on a video of this size (null: off).
  function autoPicks(width, height) {
    return Object.fromEntries(Object.keys(STREAM_AUTO).map(stage => [stage, preset({[stage]: 'auto'}, stage, width, height)]));
  }
  // The Auto choice's label for Auto's pick, in the players' words; the fixed label with no pick (no video).
  function autoLabel(stage, pick) {
    return pick === null ? 'Auto · off' : CHOICES[stage].auto;
  }
  function levelsChosen(s) {
    return s.brightness !== 0 || s.contrast !== 100 || s.saturation !== 100 || s.expand;
  }
  // The stages a site's settings ask for, in chain order: the plane stages, the levels, the output stages.
  function wanted(s) {
    const chosen = stage => s[stage] && s[stage] !== 'off';
    return [...STAGES.filter(stage => !OUTPUT.includes(stage) && chosen(stage)), ...(s.double === 'on' ? ['upscale', 'downscale'] : []),
      ...(levelsChosen(s) ? ['levels'] : []),
      ...OUTPUT.filter(chosen)];
  }

  // Whole-picture device pixels, including the part cropped by the page.
  function rescale(input, shown, doubled) {
    if (!shown || shown.some(n => n < 1)) return 'no-size';
    const [w, h] = input.map(n => doubled ? n * 2 : n);
    const [x, y] = shown;
    if (x === w && y === h) return 'same-size';
    if (x >= w && y >= h) return 'upscale';
    if (x < w && y < h) return 'downscale';
    return 'stretched';
  }
  // The picture keeps its raster size as it moves. Its crop starts on the same raster.
  function pictureGrid(fit, dpr) {
    if (!fit) return null;
    const {dest, visible} = fit;
    const px = n => Math.round(n * dpr);
    const w = px(dest.width), h = px(dest.height), width = px(visible.width), height = px(visible.height);
    if (!(width > 0 && height > 0)) return null;
    const left = Math.min(w - width, -px(dest.x - visible.x));
    const top = Math.min(h - height, -px(dest.y - visible.y));
    return {x: px(visible.x) / dpr, y: px(visible.y) / dpr, size: [width, height], fullSize: [w, h],
      rect: {x: left / w, y: top / h, width: width / w, height: height / h}};
  }

  // The video's colours as the browser decodes them: the luma weights and the code range of
  // the planes the plane stages work on (the player's own code units: 8-bit codes for 8-bit video).
  const MATRICES = {bt709: [0.2126, 0.0722], bt470bg: [0.299, 0.114], smpte170m: [0.299, 0.114],
    'bt2020-ncl': [0.2627, 0.0593]};
  function colours(space, bits) {
    const [kr, kb] = MATRICES[space?.matrix] || MATRICES.bt709;
    const s = 2 ** (bits - 8);
    const full = space?.fullRange === true;
    return {kr, kg: 1 - kr - kb, kb, yoff: full ? 0 : 16 * s, yscale: (full ? 255 : 219) * s,
      coff: 128 * s, cscale: (full ? 255 : 224) * s};
  }
  function bits(format) {
    const m = /P(10|12)/.exec(format || '');
    return m ? Number(m[1]) : 8;
  }
  // Why a video is not processed, from what the page can see before reading a frame.
  function precheck(video) {
    if (video.mediaKeys) return 'protected';
    return null;
  }
  // Why reading a frame failed: an exception from VideoFrame or importExternalTexture.
  function readFailure(error, video) {
    if (video?.mediaKeys) return 'protected';
    if (error?.name === 'SecurityError') return 'cross-origin';
    if (error?.name === 'OperationError' || error?.name === 'InvalidStateError') return 'protected';
    return 'unsupported';
  }
  function hdr(space) {
    return ['pq', 'hlg', 'smpte2084', 'arib-std-b67'].includes(space?.transfer);
  }
  // The browser reports nothing of a frame's colours (Firefox: all four fields null), so HDR cannot be told
  // apart. Chromium reports fullRange for decoded video, and a transfer of its own six only (HDR's among them): its null
  // transfer is an SDR one it does not name (bt470bg, smpte240m, BT.2020's), processed as before.
  function coloursUnknown(space) {
    return ['primaries', 'transfer', 'matrix', 'fullRange'].every(k => space?.[k] == null);
  }

  // Where the picture is drawn inside the video element (object-fit, object-position), in the
  // element's coordinates: `box` is the content box {x, y, width, height}; returns the
  // destination of the whole picture and the part of it that is visible.
  function position(value, free) {
    const v = String(value || '50%').trim();
    if (v === 'left' || v === 'top') return 0;
    if (v === 'right' || v === 'bottom') return free;
    if (v === 'center') return free / 2;
    if (v.endsWith('%')) return free * Number.parseFloat(v) / 100;
    if (v.endsWith('px')) return Number.parseFloat(v);
    return free / 2;
  }
  function fit(box, width, height, objectFit = 'contain', objectPosition = '50% 50%') {
    if (!(width > 0 && height > 0 && box.width > 0 && box.height > 0)) return null;
    let w = width, h = height;
    const scale = {fill: null, contain: Math.min(box.width / width, box.height / height),
      cover: Math.max(box.width / width, box.height / height), none: 1,
      'scale-down': Math.min(1, box.width / width, box.height / height)}[objectFit];
    if (scale === null) { w = box.width; h = box.height; }
    else { const k = scale ?? Math.min(box.width / width, box.height / height); w = width * k; h = height * k; }
    const parts = String(objectPosition || '50% 50%').split(/\s+/);
    if (parts.length > 2 || parts.some(p => p.includes('('))) return null;
    const [px, py] = parts;
    const dest = {x: box.x + position(px, box.width - w), y: box.y + position(py ?? '50%', box.height - h),
      width: w, height: h};
    const x0 = Math.max(dest.x, box.x), y0 = Math.max(dest.y, box.y);
    const x1 = Math.min(dest.x + w, box.x + box.width), y1 = Math.min(dest.y + h, box.y + box.height);
    if (!(x1 - x0 >= 1 && y1 - y0 >= 1)) return null;
    const visible = {x: x0, y: y0, width: x1 - x0, height: y1 - y0};
    // The visible part in the picture's own coordinates (0..1): what the canvas shows.
    const uv = {x: (x0 - dest.x) / w, y: (y0 - dest.y) / h, width: (x1 - x0) / w, height: (y1 - y0) / h};
    return {dest, visible, uv};
  }
  function contentBox(rect, style) {
    const px = name => Number.parseFloat(style[name]) || 0;
    const left = px('borderLeftWidth') + px('paddingLeft'), top = px('borderTopWidth') + px('paddingTop');
    const right = px('borderRightWidth') + px('paddingRight'), bottom = px('borderBottomWidth') + px('paddingBottom');
    return {x: rect.left + left, y: rect.top + top, width: Math.max(0, rect.width - left - right),
      height: Math.max(0, rect.height - top - bottom)};
  }

  // The source's frame interval (ms) from the media times of presented frames, at the playback
  // speed; null until enough frames were seen.
  function interval(times, rate = 1) {
    const d = [];
    for (let i = 1; i < times.length; i++) {
      const step = times[i] - times[i - 1];
      if (step > 0 && step < 1) d.push(step);
    }
    if (d.length < 3) return null;
    d.sort((a, b) => a - b);
    return d[Math.floor(d.length / 2)] * 1000 / (rate > 0 ? rate : 1);
  }
  // Fit to this GPU on the page. STEPS: the players' steps the page's stages have, in the order the players take
  // them (luxacris/quality_tiers.py LADDER, as shipped; test_browser_shaders checks it): Restore luma only, Restore
  // off, Upscale in place of Double, Bilinear in place of Downscale (the players' Mitchell), Sharpen off, Deband
  // off (the players' mpv built-in; the page has none). LAST: the stages the players never give up (frames drop
  // there); the page, which never runs a chain late, turns them off only after every step, the later in the chain first.
  const STEPS = ["restore_chroma", "restore", "double", "downscale", "sharpen", "deband"];
  const LAST = ['levels', 'upscale', 'denoise'];
  const LADDER = [...STEPS, ...LAST];
  // A lighter form's name in a chain: its stage and the form (Restore luma only: its luma net alone).
  const FORMS = {'restore-luma': ['restore', 'luma']};
  function form(name) {
    return FORMS[name] || [name, null];
  }
  // The chain of `wanted` with the steps in `taken`. `rescale`: Rescale's chains, which stand for its stages
  // (content.js: Double's with the scaler after it first, then the scaler from the source; none where the
  // picture is not scaled). Upscale in place of Double gives the scaler from the source, which its own step
  // leaves out.
  function stepped(wanted, rescale, taken) {
    const list = [];
    for (const stage of wanted) {
      if (rescale && (stage === 'upscale' || stage === 'downscale')) continue;
      if (rescale && stage === 'double') {
        const chain = (taken.has('double') ? rescale.at(-1) : rescale[0]) || [];
        list.push(...(chain.includes('double') ? chain : chain.filter(s => !taken.has(s))));
      } else if (stage === 'restore' && taken.has('restore_chroma') && !taken.has('restore')) list.push('restore-luma');
      else if (!taken.has(stage)) list.push(stage);
    }
    return list;
  }
  // Whether a chain's reading lets it run: a time (not a reason it cannot run) that fits the frame
  // interval `ms`; any time with Keep my choices, and while the interval is not known.
  function allowed(t, ms, keep = false) {
    return typeof t === 'number' && (keep || ms === null || t <= ms);
  }
  // The per-machine gate. `wanted`: stages in chain order; `timing(list)`: the measured ms per
  // frame of the chain with those stages, undefined while not measured, or {reason, stage}: that
  // stage cannot run in this chain; `ms`: the frame interval (null: unknown, as while paused before
  // playback: nothing is too slow yet); `keep`: Keep my choices, where nothing is given up for time.
  // A stage that cannot run is off with its reason (its own step taken), and the gate decides again
  // without it: never a step for time. Then the whole chain runs where it is allowed. Else the
  // ladder's steps are added one by one, in its order (the players' first combinations), until the
  // chain is allowed; then each step before the last one added is left out again, from the last back,
  // where the chain stays allowed without it. Where no step adds time, the steps taken are the first in
  // the players' order that make the chain fit. A step that changes nothing here is passed over.
  // `pending`: the chain to time next, `stepping` where it is a step's (the whole chain known over the
  // interval); `steps`: those taken for time; `late`: the chain that runs is over the interval (only
  // with Keep my choices).
  function gate(wanted, timing, ms, rescale, keep = false) {
    const off = {};
    let taken, why, t;
    const chain = () => stepped(wanted, rescale, taken);
    const time = list => list.length ? timing(list) : 0;
    const measuring = (list, stepping) => ({running: [], pending: list, stepping, steps: 0, late: false,
      verdicts: Object.fromEntries(wanted.map(stage => [stage, {state: 'measuring'}]))});
    // A reading of `list`: undefined (to be timed), a time, or a stage that cannot run: its step is
    // taken, off with the reason (a scaler after Double: Double's, whose chain is given up whole).
    const cannot = (t, list) => {
      if (!t || typeof t !== 'object') return false;
      const after = ['upscale', 'downscale'].includes(t.stage) && list.indexOf('double') >= 0 &&
        list.indexOf('double') < list.indexOf(t.stage);
      off[after ? 'double' : form(t.stage)[0]] = {reason: t.reason};
      return true;
    };
    decide: for (;;) {
      taken = new Set(Object.keys(off));
      why = {...off};
      t = time(chain());
      if (t === undefined) return measuring(chain(), false);
      if (cannot(t, chain())) continue;
      if (!allowed(t, ms, keep)) {
        let last = -1;
        for (let k = 0; k < LADDER.length && last < 0; k++) {
          const before = chain().join();
          taken.add(LADDER[k]);
          const list = chain();
          if (list.join() === before) continue;
          why[LADDER[k]] = {reason: 'slow', ms: t};
          t = time(list);
          if (t === undefined) return measuring(list, true);
          if (cannot(t, list)) continue decide;
          if (allowed(t, ms, keep)) last = k;
        }
        for (let k = last - 1; k >= 0; k--) {
          const step = LADDER[k];
          if (off[step]) continue;
          taken.delete(step);
          const list = chain();
          taken.add(step);
          if (list.join() !== chain().join()) {
            const tried = time(list);
            if (tried === undefined) return measuring(list, true);
            if (cannot(tried, list)) continue decide;
            if (!allowed(tried, ms, keep)) { why[step] = {reason: 'slow', ms: tried}; continue; }
            t = tried;
          }
          taken.delete(step);
          delete why[step];
        }
      }
      break;
    }
    const running = chain(), verdicts = {};
    const verdict = name => running.includes(name) ? {state: 'on'} : {state: 'off', ...why[name]};
    for (const stage of wanted) {
      if (rescale && (stage === 'upscale' || stage === 'downscale')) continue;
      if (rescale && stage === 'double') {
        if (rescale[0]?.includes('double')) verdicts.double = verdict('double');
        const chain = running.includes('double') ? rescale[0] : rescale.at(-1);
        for (const name of chain || []) if (name !== 'double') verdicts[name] = verdict(name);
      } else if (stage === 'restore' && running.includes('restore-luma')) verdicts.restore = {state: 'on', form: 'luma'};
      else verdicts[stage] = verdict(stage);
    }
    return {running, verdicts, steps: Object.values(why).filter(w => w.reason === 'slow').length,
      late: typeof t === 'number' && !allowed(t, ms)};
  }
  // A stored gate timing, as `gate`'s timing function returns it: the ms of a chain that ran, or
  // undefined when it must be timed again. A timing too slow for the current interval `frameMs` is
  // timed again after a day (the GPU may have been busy or clocked down); any timing after 30 days.
  // Older stores held bare numbers, and failures with the timings: timed again.
  const DAY = 864e5;
  function gateEntry(entry, now, frameMs) {
    if (!entry || typeof entry !== 'object') return undefined;
    const age = now - (Number(entry.at) || 0);
    if (!(entry.ms > 0) || age > 30 * DAY) return undefined;
    if (frameMs !== null && entry.ms > frameMs && age > DAY) return undefined;
    return entry.ms;
  }
  // A stored failure of a stage to be made here (its own key, apart from the timings): the reason, for a day.
  function failure(entry, now) {
    return typeof entry?.fail === 'string' && now - (Number(entry.at) || 0) < DAY ? entry.fail : null;
  }
  // The stored timings without those past 30 days, at most `max` (the newest).
  function pruneGates(gates, now, max = 200) {
    const kept = Object.entries(gates || {}).filter(([, e]) => e && typeof e === 'object' && now - (Number(e.at) || 0) <= 30 * DAY);
    kept.sort((a, b) => (Number(b[1].at) || 0) - (Number(a[1].at) || 0));
    return Object.fromEntries(kept.slice(0, max));
  }
  // The reason for an error the GPU reported (a GPUError).
  function gpuFailure(error) {
    return error?.constructor?.name === 'GPUOutOfMemoryError' || /out of memory/i.test(error?.message || '')
      ? 'gpu-memory' : 'gpu-error';
  }
  // The canvas shares its ancestors' transforms but stays in its own plane beside the video.
  function transformReason(style, separateDepth = false) {
    const t = style.transform;
    let depth = Number.parseFloat(style.translate?.split(/\s+/)[2]) || 0;
    if (t && t !== 'none') {
      const match = /^matrix(3d)?\(([^)]*)\)$/.exec(t);
      if (!match) return 'transformed';
      const m = match[2].split(',').map(Number);
      if (match[1]) {
        if (!(m[0] > 0 && m[5] > 0 && m[15] > 0) || [1, 2, 3, 4, 6, 7].some(i => Math.abs(m[i]) > 1e-6))
          return 'transformed';
        depth += m[14] / m[15];
      } else if (!(m[0] > 0 && m[3] > 0) || Math.abs(m[1]) > 1e-6 || Math.abs(m[2]) > 1e-6) return 'transformed';
    }
    const rotate = style.rotate;
    if (rotate && rotate !== 'none' && Number.parseFloat(rotate.split(/\s+/).at(-1)) !== 0) return 'transformed';
    const scale = style.scale;
    if (scale && scale !== 'none' && scale.trim().split(/\s+/).slice(0, 2).some(v => !(Number.parseFloat(v) > 0)))
      return 'transformed';
    return separateDepth && depth !== 0 ? 'depth' : null;
  }
  function slowText(ms) {
    return `Off · too slow on this GPU (${ms < 10 ? ms.toFixed(1) : Math.round(ms)} ms per frame)`;
  }
  // The Fit to this GPU row, in the players' words (quality_tiers.value): `steps` taken for time, `late` (Keep my
  // choices over the interval), `measuring` (a chain being timed).
  function fitText(gpuFit, steps, late, measuring, compare = false) {
    if (compare) return `${GPU_FIT[gpuFit]} · held while Compare original is on`;
    if (gpuFit === 'keep') return 'Keep my choices' + (late ? ' · frames drop' : '');
    if (steps) return `Auto · ${steps} step${steps > 1 ? 's' : ''} down`;
    return measuring ? 'Auto · measuring…' : 'Auto';
  }
  // A lighter form's row (the players' words, player_shaders.RESTORE_LUMA_ONLY).
  const FORM_TEXT = {luma: 'On · luma only for this GPU'};
  function verdictText(v, compare = false) {
    if (!v) return 'Off';
    if (v.state === 'on') return compare ? 'Held while Compare original is on' : FORM_TEXT[v.form] || 'On';
    if (v.state === 'measuring') return 'Timing this GPU…';
    if (v.reason === 'slow') return slowText(v.ms);
    return OFF[v.reason] || 'Off';
  }
  // The gate's cache key: what a reading is of. A new GPU, driver-visible adapter, browser version or processing
  // code (`scripts`: the identity of the scripts that made the reading, content.js) measures again.
  function gateKey(adapter, browser, scripts, width, height, stages) {
    const a = adapter || {};
    return [a.vendor, a.architecture, a.device, a.description, browser, scripts, `${width}x${height}`, stages.join('+')]
      .map(v => String(v ?? '')).join('|');
  }

  // The source's frame rate from the media times of presented frames: the frames from the first to the last over
  // that time, each step counted in frames of the median step (one the page missed is two); null until three steps
  // were seen. Media time: the playback speed does not change it.
  function sourceRate(times) {
    const steps = [];
    for (let i = 1; i < times.length; i++) {
      const step = times[i] - times[i - 1];
      if (step > 0 && step < 1) steps.push(step);
    }
    if (steps.length < 3) return null;
    const median = [...steps].sort((a, b) => a - b)[Math.floor(steps.length / 2)];
    return steps.reduce((n, s) => n + Math.round(s / median), 0) / steps.reduce((t, s) => t + s, 0);
  }

  // Playback info (the players' I overlay, player_info.info_rows) as far as the page has it, in the players' words and
  // order: the source's size, rate and pixel format; Compare original, else Fit to this GPU with the gate's time for
  // the chain drawn against the playback's frame interval (quality_tiers.timing), and the size it was timed at where
  // that is not the size drawn; then, while the processed picture is drawn or held, the canvas's depth and the
  // graphics card. `page`: a document's report, `video` its video's. test_browser_words checks the words against the
  // players'.
  const DEPTHS = {rgba16float: '16-bit float', bgra8unorm: '8-bit', rgba8unorm: '8-bit'};
  const COMPARE_LINE = 'Compare: original picture, effects off';
  function pixelLayout(format) {
    const chroma = /^(I420|NV12)/.test(format) ? '4:2:0' : /^I422/.test(format) ? '4:2:2' : /^I444/.test(format) ? '4:4:4'
      : /^(RGB|BGR)/.test(format) ? 'RGB' : null;
    return chroma && `${bits(format)}-bit ${chroma}`;
  }
  function timingText(ms, frameMs, fps) {
    return `${oneDecimal(ms)} of ${oneDecimal(frameMs)} ms per frame at ${Math.round(fps * 1000) / 1000} fps`;
  }
  // A rate as the players' Input line writes it: three decimals, trailing zeros dropped.
  const rateText = rate => rate.toFixed(3).replace(/\.?0+$/, '');
  // One decimal as the players write it (Python's '.1f'): a value halfway, which only a quarter (x.25) is, goes to the
  // even digit.
  const oneDecimal = x => (Number.isInteger(x * 4) && x * 4 % 4 === 1 ? x - 0.05 : x).toFixed(1);
  function infoLines(page, video) {
    const lines = [], [dw, dh] = video.display || [video.width, video.height];
    const size = `${video.width}×${video.height}` + (dw !== video.width || dh !== video.height ? ` (shown ${dw}×${dh})` : '');
    if (video.width) lines.push('Input: ' + [size, video.rate && `${rateText(video.rate)} fps`, pixelLayout(video.format)]
      .filter(Boolean).join(' · '));
    if (video.compare) lines.push(COMPARE_LINE);
    else if (video.fit) lines.push('Fit to this GPU: ' + video.fit + (video.gpuMs != null && video.frameMs
      ? ' · ' + timingText(video.gpuMs, video.frameMs, video.rate * video.speed) +
        (video.gpuAt ? ` · timed at ${video.gpuAt[0]}×${video.gpuAt[1]}` : '') : ''));
    if (video.shown) lines.push(`Output: SDR · ${DEPTHS[page.canvas]}`, 'Renderer: WebGPU' + (page.adapter ? ` · ${page.adapter}` : ''));
    return lines;
  }

  // Screenshots (the players' Video ▸ Screenshots): a shot's file name as the players name a web video's
  // (local_media.stream_name, view_math.screenshot_path; test_browser_words checks it): the page's title, else its
  // host and the last part of its address, made safe as a Windows file name and cut to 70 characters, then the time in
  // the video (h-mm-ss.mmm) and the kind of shot (' original', ' processed').
  const SPACE = '[\\x1c-\\x1f\\x85]|[^\\S\\ufeff]';
  const UNSAFE_NAME = new RegExp(`(?:[<>:"/\\\\|?*\\x00-\\x1f]|${SPACE})+`, 'gu');
  const TRIM = new RegExp(`^(?:${SPACE})+|(?:${SPACE})+$`, 'gu');
  function shotName(title, url, seconds, kind = '') {
    let name = String(title || '').replace(TRIM, '');
    if (!name || name === url) {
      let host = '', stem = '', address = null;
      try { address = new URL(url); } catch {}
      if (address) {
        const path = address.pathname.replace(/\/+$/, '');
        // The address's path is ASCII, its other characters written as %XX: their bytes, read as UTF-8.
        const decoded = new TextDecoder().decode(Uint8Array.from(path.replace(/%([0-9a-f]{2})/gi,
          (text, hex) => String.fromCharCode(parseInt(hex, 16))), c => c.charCodeAt(0)));
        const last = decoded.split(/[\\/]/).pop(), dot = last.lastIndexOf('.');
        host = address.hostname.replace(/^\[|\]$/g, '');
        stem = dot > 0 ? last.slice(0, dot) : last;
      }
      name = [host, stem].filter(Boolean).join(' · ');
    }
    name = [...name.replace(UNSAFE_NAME, ' ').replace(/^[ .]+|[ .]+$/g, '')].slice(0, 70).join('').replace(/ +$/, '') || 'Stream';
    const millis = Math.max(0, roundHalfEven((seconds || 0) * 1000));
    const pad = (n, width) => String(n).padStart(width, '0');
    const time = `${Math.floor(millis / 3600000)}-${pad(Math.floor(millis / 60000) % 60, 2)}-` +
      `${pad(Math.floor(millis / 1000) % 60, 2)}.${pad(millis % 1000, 3)}`;
    return `${name} ${time}${kind}.png`;
  }
  // Python's round(): a value halfway between two whole numbers goes to the even one.
  function roundHalfEven(x) {
    const r = Math.round(x);
    return r - x === 0.5 && r % 2 ? r - 1 : r;
  }
  // A shot or a pair (`pair`, which fails whole) that could not be made, in the players' words: `reason` an OFF key, or
  // none where no processed picture is drawn now.
  function shotFailed(reason, pair = false) {
    return (pair ? 'Screenshot pair failed (both) · ' : 'Screenshot failed · ') +
      (OFF[reason]?.replace(/^Off · /, '') || 'no processed picture now');
  }
  // Why the shots are off in a private window (`edge`: Edge's name for it): the toolbar menu's download would go into
  // the download list of the browser's normal windows.
  function shotsPrivate(edge) {
    return `Off in ${edge ? 'InPrivate' : 'incognito'} windows: the browser would list the files among the downloads ` +
      'of its normal windows.';
  }

  // The browser's subtitles, drawn over the processed picture as the browser lays them out (Chromium's WebVTT
  // rendering: docs/dev/browser-processing.md, "The browser's subtitles"). The browser draws the cues of a track of
  // these kinds while it shows.
  function drawnTrack(track) {
    return track.mode === 'showing' && (track.kind === 'subtitles' || track.kind === 'captions');
  }
  // The direction of a cue's text: that of its first strongly directional character (the caller leaves ruby text out).
  const RTL = /[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc\u200f\u{10800}-\u{10fff}\u{1e800}-\u{1efff}]/u;
  function textDirection(text) {
    const first = /[\p{L}\u200e\u200f]/u.exec(text);
    return first && RTL.test(first[0]) ? 'rtl' : 'ltr';
  }
  // Whether the browser's VTTCue gives pages this setting (Chrome 159 and Edge 158 give neither lineAlign nor
  // positionAlign); a page's own property of that name is not the browser's.
  const gives = (cue, setting) => Reflect.has(Object.getPrototypeOf(cue), setting);
  // A cue's place along its lines, in percent of the video's box: [start, size], by its computed position alignment as
  // Chrome 159 and Edge 158 place it: VTTCue's own where the browser gives it, else its file's (`file`, vttFile), else
  // auto, which a start or end text alignment turns to the line's left or right by the direction of the cue's text. A
  // size of 0 shows nothing.
  function cueInline(cue, direction, file) {
    const align = cue.align;
    const position = cue.position === 'auto' ? ({start: 0, left: 0, end: 100, right: 100}[align] ?? 50) : cue.position;
    const given = gives(cue, 'positionAlign') ? cue.positionAlign : file?.positionAlign ?? 'auto', rtl = direction === 'rtl';
    const anchor = given !== 'auto' ? given : {left: 'line-left', right: 'line-right', start: rtl ? 'line-right' : 'line-left',
      end: rtl ? 'line-left' : 'line-right'}[align] ?? 'center';
    const most = anchor === 'line-left' ? 100 - position : anchor === 'line-right' ? position
      : Math.min(position, 100 - position) * 2;
    const size = Math.min(cue.size, most);
    return [position - (anchor === 'line-left' ? 0 : anchor === 'line-right' ? size : size / 2), size];
  }
  // Whether the layer places a cue as the browser does: not one in a region (the browser lays regions out on its own,
  // behind a flag), nor a cue that is no WebVTT cue.
  function cuePlaceable(cue) {
    return !cue.region && typeof cue.getCueAsHTML === 'function';
  }
  // A cue's box before the browser moves it off others (Chromium's VTTCue display parameters), in percent of the video's
  // box. `before`: the drawn tracks ahead of the cue's own; `file`: the alignments its WebVTT file gives (vttFile), for a
  // file's cue. `line`: the line a snap-to-lines cue starts from, else null; `lineAlign`: VTTCue's where the browser gives
  // it, else the file's, else the default.
  function cueBox(cue, direction, before, file) {
    const vertical = cue.vertical === 'rl' || cue.vertical === 'lr';
    const [inline, size] = cueInline(cue, direction, file);
    let line = cue.line === 'auto' ? (cue.snapToLines ? -(before + 1) : 100) : cue.line;
    if (!cue.snapToLines && (line < 0 || line > 100)) line = 100;
    const block = cue.snapToLines ? 0 : line;
    return {writingMode: vertical ? `vertical-${cue.vertical}` : 'horizontal-tb', direction, textAlign: cue.align,
      left: vertical ? block : inline, top: vertical ? inline : block, size, vertical,
      line: cue.snapToLines ? line : null, lineAlign: gives(cue, 'lineAlign') ? cue.lineAlign : file?.lineAlign ?? 'start'};
  }
  // A WebVTT file as the browser reads it (the WebVTT parser), for what the browser gives the page no way to read: each
  // cue's line and position alignments as the file sets them (`line:70%,end`, `position:30%,line-left`), by its key
  // (cueKey; null where cues sharing a key differ in them), and the CSS of its STYLE blocks. null where it is no WebVTT
  // file (no signature).
  function vttFile(text) {
    const lines = text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n').split('\n');
    if (!/^WEBVTT(?:[ \t]|$)/.test(lines[0])) return null;
    const cues = new Map(), styles = [];
    let i = 1, cueSeen = false;
    while (i < lines.length && lines[i] !== '' && !lines[i].includes('-->')) i++;      // the header
    while (i < lines.length) {
      if (lines[i] === '') { i++; continue; }
      // A block: up to an empty line, or a line with "-->" that cannot be its timings (the next block's).
      let count = 0, arrow = false, cue = null, style = false;
      const buffer = [];
      for (; i < lines.length && lines[i] !== ''; i++) {
        const line = lines[i];
        count++;
        if (line.includes('-->')) {
          if (count > 2 || count === 2 && arrow) break;
          arrow = true;
          cue = cueTimings(line, count === 2 ? buffer[0] : '');
          if (cue) cueSeen = true;
          buffer.length = 0;
          continue;
        }
        if (count === 2 && !cueSeen && /^(STYLE|REGION)[ \t]*$/.test(buffer[0] ?? '')) {
          style = buffer[0].startsWith('STYLE');
          buffer.length = 0;
        }
        buffer.push(line);
      }
      if (cue) {
        const key = `${cue.start}>${cue.end} ${cue.id}\n${buffer.join('\n')}`, aligns = cue.aligns;
        const kept = cues.get(key);
        cues.set(key, kept === undefined || kept && kept.lineAlign === aligns.lineAlign &&
          kept.positionAlign === aligns.positionAlign ? aligns : null);
      } else if (style) styles.push(buffer.join('\n'));
    }
    return {cues, styles};
  }
  // A cue's timings line (its times in whole milliseconds; spaces around the arrow optional) and the alignments its
  // settings give, or null.
  function cueTimings(line, id) {
    const m = /^[ \t\f]*((?:\d+:)?\d+:\d+\.\d+)[ \t\f]*-->[ \t\f]*((?:\d+:)?\d+:\d+\.\d+)(.*)$/.exec(line);
    const start = m && vttTime(m[1]), end = m && vttTime(m[2]);
    if (start === null || end === null) return null;
    const aligns = {lineAlign: 'start', positionAlign: 'auto'};
    for (const setting of m[3].split(/[ \t\f]+/)) {
      const at = setting.indexOf(':');
      const name = setting.slice(0, at), [value, align, ...more] = setting.slice(at + 1).split(',');
      if (at < 1 || more.length) continue;
      if (name === 'line' && (/^\d+(\.\d+)?%$/.test(value) && parseFloat(value) <= 100 || /^-?\d+(\.\d+)?$/.test(value))) {
        if (align === undefined) continue;
        if (['start', 'center', 'end'].includes(align)) aligns.lineAlign = align;
      } else if (name === 'position' && /^\d+(\.\d+)?%$/.test(value) && parseFloat(value) <= 100) {
        if (align !== undefined && ['line-left', 'center', 'line-right'].includes(align)) aligns.positionAlign = align;
      }
    }
    return {start, end, id, aligns};
  }
  // A WebVTT timestamp in whole milliseconds, or null.
  function vttTime(text) {
    const m = /^(?:(\d+):(?=\d{2}:))?(\d+):(\d{2})\.(\d{3})$/.exec(text);
    if (!m || +m[3] > 59 || (m[1] === undefined ? m[2].length !== 2 || +m[2] > 59 : m[2].length !== 2 || +m[2] > 59))
      return null;
    return ((+(m[1] ?? 0) * 60 + +m[2]) * 60 + +m[3]) * 1000 + +m[4];
  }
  // The encoding the browser decodes a style sheet's `bytes` in (CSS Syntax, "determine the fallback encoding", under
  // the Encoding Standard's byte order mark): a BOM's, else its `type`'s charset, else its @charset (a UTF-16 one read as
  // UTF-8), else `environment` (an import's parent sheet's, else the page's), else UTF-8; each a label TextDecoder takes.
  function cssEncoding(bytes, type, environment) {
    const known = label => { try { return label && new TextDecoder(label).encoding; } catch { return null; } };
    const bom = bytes[0] === 0xEF && bytes[1] === 0xBB && bytes[2] === 0xBF ? 'utf-8'
      : bytes[0] === 0xFE && bytes[1] === 0xFF ? 'utf-16be' : bytes[0] === 0xFF && bytes[1] === 0xFE ? 'utf-16le' : null;
    const rule = known(/^@charset "([^"]*)";/.exec(String.fromCharCode(...bytes.subarray(0, 1024)))?.[1]);
    return bom || known(/charset=\s*"?([^";\s]+)/i.exec(type || '')?.[1]) || (rule?.startsWith('utf-16') ? 'utf-8' : rule) ||
      known(environment) || 'utf-8';
  }
  // A cue's key in its file (vttFile): its times to the millisecond, its identifier and its text.
  const cueKey = cue => `${Math.round(cue.startTime * 1000)}>${Math.round(cue.endTime * 1000)} ${cue.id}\n${cue.text}`;
  const inside = (r, area) => r.x >= 0 && r.y >= 0 && r.x + r.width <= area.width && r.y + r.height <= area.height;
  const overlaps = (a, b) => a.width > 0 && a.height > 0 && b.width > 0 && b.height > 0 &&
    a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
  // Where the browser moves a snap-to-lines cue box (Chromium's VttCueLayoutAlgorithm): from its line, in steps of its
  // first line, off the earlier boxes `others` and into the video's box `area`, the other way once (past the places
  // found taken); null where no place is free (the browser leaves the cue out). Boxes are {x, y, width, height} in the
  // area's pixels; `box` is laid out at the top (at the left for vertical text, `flipped` where its lines go right to
  // left). Returns its top (left).
  function snapPosition(box, step, line, area, vertical, flipped, others) {
    const full = vertical ? area.width : area.height, size = vertical ? box.width : box.height;
    if (!(step > 0)) return 0;          // no line box: the browser leaves it where it is
    const s = step;
    line = Math.floor(line + 0.5);
    if (flipped) line = -(line + 1);
    // The browser's layout unit holds at most 2^25 px either way.
    let position = Math.min(Math.max(step * line, -(2 ** 25)), 2 ** 25 - 1 / 64);
    if (flipped) position += step - size;
    if (line < 0) { position += full; step = -step; }
    // A start outside the area moves, whole lines at a time, to the nearest line in it: the places between are never
    // free (the browser passes them one by one, which a crafted line number makes long).
    if (position < 0) position += Math.ceil(-position / s) * s;
    else if (position > full - size) position -= Math.ceil((position - full + size) / s) * s;
    const at = p => vertical ? {...box, x: p} : {...box, y: p};
    let switched = false;
    while (!inside(at(position), area) || others.some(o => overlaps(at(position), o))) {
      if (!(step < 0 && position < 0 || step > 0 && position + size > full)) { position += step; continue; }
      if (switched) return null;
      step = -step;
      switched = true;
    }
    return position;
  }
  // Where the browser moves a cue placed by percentage (Chromium's VttCueLayoutAlgorithm): `box` at its line, back by
  // its line alignment; where it leaves `area` or covers an earlier box, the nearest free place among its clamped start
  // and the earlier boxes' edges (the topmost, then the leftmost of equals); where none is free, where it was.
  function freePlace(box, lineAlign, area, vertical, others) {
    const back = {center: 0.5, end: 1}[lineAlign] || 0;
    const start = vertical ? {...box, x: box.x - box.width * back} : {...box, y: box.y - box.height * back};
    const fits = r => inside(r, area) && !others.some(o => overlaps(r, o));
    if (fits(start)) return start;
    const xs = [Math.min(Math.max(start.x, 0), area.width - box.width),
      ...others.flatMap(o => [o.x - box.width, o.x + o.width])];
    const ys = [Math.min(Math.max(start.y, 0), area.height - box.height),
      ...others.flatMap(o => [o.y - box.height, o.y + o.height])];
    let best = null, distance = 0;
    for (const x of xs) for (const y of ys) {
      const r = {...box, x, y}, d = (x - start.x) ** 2 + (y - start.y) ** 2;
      if (fits(r) && (!best || d < distance || d === distance && (y < best.y || y === best.y && x < best.x))) {
        best = r;
        distance = d;
      }
    }
    return best || start;
  }
  // A moved cue's place as the browser keeps it: a percentage of the video's box in its layout unit (1/64 px places, a
  // 1/64 % percentage, rounded down: Chromium's LayoutUnit), so that the layer's cue lands where the browser's does.
  function layoutPercent(px, full) {
    return Math.floor(6400 * Math.round(px * 64) / Math.round(full * 64)) / 64;
  }
  // A WebVTT timestamp (hh:mm:ss.ttt or mm:ss.ttt) in seconds.
  function cueTime(stamp) {
    return String(stamp).split(':').reduce((t, part) => t * 60 + Number(part), 0);
  }
  // A selector list's selectors, split at its own commas (not those inside brackets).
  function selectorList(text) {
    const out = [];
    let depth = 0, from = 0;
    for (let i = 0; i <= text.length; i++) {
      const c = text[i];
      if (c === '(' || c === '[') depth++;
      else if (c === ')' || c === ']') depth--;
      else if (i === text.length || c === ',' && !depth) {
        out.push(text.slice(from, i).trim());
        from = i + 1;
      }
    }
    return out;
  }
  // A nested style rule's selectors on their own: `&`, written or implied, is the parent rule's.
  function nestedSelectors(text, parent) {
    return selectorList(text).map(s => s.includes('&') ? s.replaceAll('&', `:is(${parent})`) : `:is(${parent}) ${s}`)
      .join(', ');
  }
  // The selectors of a list that style the browser's subtitles (::cue, ::-webkit-media-text-track-…), each cut before
  // that pseudo-element: what the video must match for the rule to apply to its subtitles.
  function cueSelectors(text) {
    const out = [];
    for (const selector of selectorList(text)) {
      let depth = 0;
      for (let i = 0; i < selector.length; i++) {
        const c = selector[i];
        if (c === '(' || c === '[') depth++;
        else if (c === ')' || c === ']') depth--;
        else if (!depth && /^::(cue\b|-webkit-media-text-track-)/i.test(selector.slice(i, i + 32))) {
          const before = selector.slice(0, i);
          out.push(!before.trim() || /[\s>+~]$/.test(before) ? `${before.trim()} *`.trim() : before.trim());
          break;
        }
      }
    }
    return out;
  }
  // The caption style Chrome and Edge give a video's subtitles on Windows (Chromium's caption_style_win.cc: a sheet of
  // the browser's own over its video::cue of mediaControls.css), from the values of Windows' ClosedCaptionProperties the
  // browser connection reads (luxacris/caption_style.py; 0 where Windows gives its default): the cue's CSS.
  const CAPTION_FONTS = [null, ['Courier New'], ['Times New Roman'], ['Consolas'], ['Tahoma'], ['Segoe Print'],
    ['Segoe Script'], ['Tahoma', 'small-caps']];
  const CAPTION_SIZES = [null, '50%', '100%', '150%', '200%'];
  const CAPTION_EDGES = [null, 'none',
    '-1px 0px 0px silver, 0px -1px 0px silver, 1px 1px 0px black, 2px 2px 0px black, 3px 3px 0px black',
    '1px 1px 0px silver, 0px 1px 0px silver, -1px -1px 0px black, -1px 0px 0px black',
    '0px 0px 4px black, 0px 0px 4px black, 0px 0px 4px black, 0px 0px 4px black',
    '0px 0px 2px rgba(0, 0, 0, 0.5), 2px 2px 2px black'];
  const CAPTION_COLOURS = [null, '255,255,255', '0,0,0', '255,0,0', '0,255,0', '0,0,255', '255,255,0', '255,0,255',
    '0,255,255'];
  const CAPTION_ALPHAS = [255, 255, 191, 64, 0];     // its default, 100 %, 75 %, 25 %, 0 %: 255 times the opacity, rounded
  function captionStyle(windows) {
    const alpha = opacity => CAPTION_ALPHAS[opacity];
    const colour = (c, opacity) => CAPTION_COLOURS[c] && `rgba(${CAPTION_COLOURS[c]},${alpha(opacity) / 255})`;
    const [family, variant = 'normal'] = CAPTION_FONTS[windows.fontStyle] || [];
    // The window's colour where it is not see-through, else the background's (the browser's rule).
    const window = alpha(windows.regionOpacity) > 0 && colour(windows.regionColor, windows.regionOpacity);
    const chosen = {fontFamily: family, fontVariant: family && variant, fontSize: CAPTION_SIZES[windows.fontSize],
      textShadow: CAPTION_EDGES[windows.fontEffect], color: colour(windows.fontColor, windows.fontOpacity),
      backgroundColor: window || colour(windows.backgroundColor, windows.backgroundOpacity)};
    // The browser's cue box: an isolate in its line (a right-to-left cue's line is laid out left to right around it).
    const style = {display: 'inline', unicodeBidi: 'isolate', lineHeight: 'normal', backgroundColor: 'rgba(0, 0, 0, 0.8)'};
    for (const [property, value] of Object.entries(chosen)) if (value) style[property] = value;
    return style;
  }
  // The style the layer draws the browser's subtitles in, decided from each source the page can establish, in the
  // browser's order (Windows' caption style over the page's cue rules over the browser's own video::cue): {style} where
  // every source is known, else {reason}: 'captions' where Windows' caption style was not read (no browser connection,
  // not Windows), 'captions-style' where the page's rules or a subtitle file's STYLE blocks style the subtitles
  // (`page`: 'styled'), 'captions-unread' where a sheet or file cannot be read (`page`: 'unknown'); {pending} while one
  // is still to be read (`page`: 'pending'). The browser puts a theme other than Windows' default over the page's rules
  // (!important); the layer keeps a page's rules off all the same.
  function cueStyle(windows, page) {
    if (!windows) return {reason: 'captions'};
    if (page === 'styled') return {reason: 'captions-style'};
    if (page === 'unknown') return {reason: 'captions-unread'};
    if (page === 'pending') return {pending: true};
    return {style: captionStyle(windows)};
  }

  return {STAGES, OUTPUT, rescale, pictureGrid, CHOICES, GPU_FIT, DEFAULTS, LIMITS, OFF, settings, preset, resolved, autoPicks,
    autoLabel, levelsChosen, wanted,
    colours, bits, precheck, readFailure, hdr, coloursUnknown, fit, contentBox, interval, LADDER, form, allowed, gate,
    gateEntry, failure, pruneGates, gpuFailure,
    transformReason, slowText, fitText, verdictText, gateKey, sourceRate, pixelLayout, timingText, infoLines, shotName,
    shotFailed, shotsPrivate, drawnTrack, textDirection, cuePlaceable, cueBox, snapPosition, freePlace, layoutPercent,
    cueTime, nestedSelectors, cueSelectors, cueStyle, vttFile, cueKey, cssEncoding};
})();
