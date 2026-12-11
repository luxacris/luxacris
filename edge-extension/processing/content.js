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

  // The visible target (the canvas drawn), followed by the whole picture when a scaler draws it.
  function targetSize(list, info, screenSized = false) {
    const scaler = list.find(scales);
    if (!screenSized || scaler === 'downscale') return scaler ? [...info.visible, ...info.shown] : info.visible;
    const screenSize = [screen.width, screen.height].map(n => Math.min(limit(), Math.round(n * devicePixelRatio)));
    const full = info.shown.map((n, i) => Math.max(n, screenSize[i]));
    const visible = info.visible.map((n, i) => Math.max(n, Math.min(full[i], screenSize[i])));
    return scaler ? [...visible, ...full] : visible;
  }
  function timingKey(list, info, size) {
    const base = L.gateKey(gpu.info, browser, info.width, info.height, label(list, info));
    return size.length ? base + '@' + size.join('x') : base;
  }
  // Where a stage that could not be made here, in a chain drawn at `size`, is kept: apart from every
  // timing, by its stage and preset (a failure applies only to the size it was made at).
  function failKey(name, info, size) {
    return L.gateKey(gpu.info, browser, info.width, info.height, label([L.form(name)[0]], info)) + '|failed@' +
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
    if (list.includes('downscale')) return undefined;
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

  function fittedPicture(v, style, r = v.getBoundingClientRect()) {
    const box = L.contentBox({left: 0, top: 0, width: r.width, height: r.height}, style);
    // Computed width and height are local CSS lengths. The viewport rectangle includes zoom and scale.
    const borderBox = style.boxSizing === 'border-box';
    const local = (css, shown, content) => css?.endsWith('px')
      ? parseFloat(css) + (borderBox ? 0 : shown - content) : shown;
    const w = local(style.width, r.width, box.width), h = local(style.height, r.height, box.height);
    if (!(w > 0 && h > 0)) return null;
    const fit = L.fit(L.contentBox({left: 0, top: 0, width: w, height: h}, style),
      v.videoWidth, v.videoHeight, style.objectFit, style.objectPosition);
    if (!fit) return null;
    const project = p => ({x: r.left + p.x * r.width / w, y: r.top + p.y * r.height / h,
      width: p.width * r.width / w, height: p.height * r.height / h});
    return {dest: project(fit.dest), visible: project(fit.visible)};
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
      this.onRate = () => { this.times = []; this.seen = 0; };
      for (const e of EVENTS) video.addEventListener(e, this.onEvent);
      for (const e of SOURCE) video.addEventListener(e, this.onSource);
      video.addEventListener('ratechange', this.onRate);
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
      if (Array.from(v.textTracks || []).some(t => t.mode === 'showing')) return 'captions';
      for (let el = v; el; el = el.parentElement) {
        const separate = el === v && v.parentElement && getComputedStyle(v.parentElement).transformStyle === 'preserve-3d';
        const reason = L.transformReason(el === v ? style : getComputedStyle(el), separate);
        if (reason) return reason;
      }
      return null;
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
      this.observer?.disconnect();
      this.viewport.disconnect();
      this.chain?.destroy();
      this.chain = null;
      this.canvas?.remove();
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
    else session?.schedule();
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
