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
  // Missing fields in a saved site keep their original meaning, including every stage off.
  const DEFAULTS = {on: false, denoise: 'off', deband: 'off', restore: 'off', double: 'off', sharpen: 'off',
    brightness: 0, contrast: 100, saturation: 100, expand: false};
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
    untimed: 'Off · could not be timed on this GPU',
    controls: "Off · the browser's own video controls would be covered",
    captions: "Off · the browser's subtitles would be covered",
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
  // The per-machine gate. `wanted`: stages in chain order; `timing(list)`: the measured ms per
  // frame of the chain with those stages (undefined while not measured, null when it failed, a
  // reason key when the last stage cannot run here); `ms`: the frame interval
  // (null: unknown, as while paused before playback: nothing is too slow yet). A stage runs only
  // when the chain with it and the earlier stages that run fits the interval.
  function gate(wanted, timing, ms, rescale) {
    const running = [], verdicts = {};
    for (const stage of wanted) {
      if (rescale && (stage === 'upscale' || stage === 'downscale')) continue;
      const choices = stage === 'double' && rescale ? rescale : [[stage]];
      for (const steps of choices) {
        const list = [...running, ...steps], t = timing(list);
        const first = steps[0];
        if (t === undefined) {
          verdicts[first] = {state: 'measuring'};
          return {running, verdicts, pending: list};
        }
        if (t === null || typeof t === 'string') verdicts[first] = {state: 'off', reason: t || 'unsupported'};
        else if (ms !== null && t > ms) verdicts[first] = {state: 'off', reason: 'slow', ms: t};
        else {
          running.push(...steps);
          for (const name of steps) verdicts[name] = {state: 'on', ms: t};
          break;
        }
      }
    }
    return {running, verdicts};
  }
  // A stored gate timing, as `gate`'s timing function returns it: the ms of a chain that ran,
  // a failure's reason, or undefined when it must be timed again. A failure, and a timing too
  // slow for the current interval `frameMs`, are timed again after a day (the GPU may have been
  // busy or clocked down); any timing after 30 days. Older stores held bare numbers: timed again.
  const DAY = 864e5;
  function gateEntry(entry, now, frameMs) {
    if (!entry || typeof entry !== 'object') return undefined;
    const age = now - (Number(entry.at) || 0);
    if (typeof entry.fail === 'string') return age < DAY ? entry.fail : undefined;
    if (!(entry.ms > 0) || age > 30 * DAY) return undefined;
    if (frameMs !== null && entry.ms > frameMs && age > DAY) return undefined;
    return entry.ms;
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
  function verdictText(v, compare = false) {
    if (!v) return 'Off';
    if (v.state === 'on') return compare ? 'Held while Compare original is on' : 'On';
    if (v.state === 'measuring') return 'Timing this GPU…';
    if (v.reason === 'slow') return slowText(v.ms);
    return OFF[v.reason] || 'Off';
  }
  // The gate's cache key: a new GPU, driver-visible adapter or browser version measures again.
  function gateKey(adapter, browser, width, height, stages) {
    const a = adapter || {};
    return [a.vendor, a.architecture, a.device, a.description, browser, `${width}x${height}`, stages.join('+')]
      .map(v => String(v ?? '')).join('|');
  }

  return {STAGES, OUTPUT, rescale, pictureGrid, CHOICES, DEFAULTS, LIMITS, OFF, settings, preset, resolved, autoPicks, autoLabel,
    levelsChosen, wanted,
    colours, bits, precheck, readFailure, hdr, coloursUnknown, fit, contentBox, interval, gate, gateEntry, pruneGates, gpuFailure,
    transformReason, slowText, verdictText, gateKey};
})();
