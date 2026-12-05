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
      settings = L.videoSettings(got?.sites, origin);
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

  function stageFactory(name) {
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
  function unavailable(name, video, doubled) {
    if (name === 'levels') return null;
    if (scales(name)) {
      const reason = scaleReason(video, doubled);
      if (reason) return reason;
    }
    if (!video.square) return 'anamorphic';
    const factory = stageFactory(name);
    if (!factory) return 'not-loaded';
    return factory.available?.(gpu, video) || null;
  }
  // The plane stages of `list` for this video, made on the device; throws a failure ({reason,
  // stage}) when one cannot be made (the ones already made are destroyed).
  async function makeStages(list, video) {
    const w = video.width, h = video.height;
    const planes = [{index: 0, width: w, height: h, components: 1},
      {index: 1, width: Math.ceil(w / 2), height: Math.ceil(h / 2), components: 2}];
    const out = [];
    let name = null;
    try {
      for (name of list) {
        if (name === 'levels') continue;
        const why = unavailable(name, video, out.some(s => s.name === 'double'));
        if (why) throw Object.assign(new Error(why), {reason: why});
        out.push({name, stage: await stageFactory(name).create(gpu.device, planes, settings[name], video.bits, gpu)});
      }
    } catch (error) {
      out.forEach(s => s.stage.destroy?.());
      throw Object.assign(error || new Error('failed'), {stage: name});
    }
    return out;
  }
  // A chain of `list` on the device, or a thrown failure ({reason}); every error the device
  // reports while it is made counts.
  function makeChain(list, info) {
    return Chain.guarded(gpu.device, async () => {
      const stages = await makeStages(list, info);
      try { return Chain.create(gpu.device, info, stages, gpu.format); }
      catch (error) { stages.forEach(s => s.stage.destroy?.()); throw error; }
    });
  }
  function label(list) {
    return list.map(s => s === 'levels' || scales(s) ? s : s + ':' + settings[s]);
  }

  // The visible target, followed by the whole picture when a scaler draws it.
  function targetSize(list, info, screenSized = false) {
    const scaler = list.find(scales);
    if (!scaler && !list.includes('double') && !list.some(s => L.OUTPUT.includes(s))) return [];
    if (!screenSized || scaler === 'downscale') return scaler ? [...info.visible, ...info.shown] : info.visible;
    const screenSize = [screen.width, screen.height].map(n => Math.min(limit(), Math.round(n * devicePixelRatio)));
    const full = info.shown.map((n, i) => Math.max(n, screenSize[i]));
    const visible = info.visible.map((n, i) => Math.max(n, Math.min(full[i], screenSize[i])));
    return scaler ? [...visible, ...full] : visible;
  }
  function timingKey(list, info, size) {
    const base = L.gateKey(gpu.info, browser, info.width, info.height, label(list));
    return size.length ? base + '@' + size.join('x') : base;
  }
  function reading(list, info, ms) {
    const size = targetSize(list, info), key = timingKey(list, info, size), now = Date.now();
    const exact = L.gateEntry(gates[key], now, ms);
    if (exact !== undefined || !size.length || list.includes('downscale')) return exact;
    const prefix = timingKey(list, info, []) + '@';
    for (const [other, entry] of Object.entries(gates)) {
      if (!other.startsWith(prefix)) continue;
      const at = other.slice(prefix.length).split('x').map(Number);
      if (at.length !== size.length) continue;
      const time = L.gateEntry(entry, now, ms);
      if (typeof time !== 'number') continue;
      const fits = ms === null || time <= ms;
      if (size.every((n, i) => fits ? n <= at[i] : n >= at[i])) return time;
    }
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
      this.onEvent = () => this.schedule();
      this.onSource = () => { this.times = []; this.seen = 0; this.start(); };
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
    hide() { if (this.canvas) this.canvas.style.visibility = 'hidden'; }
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
      this.rebuilt = 0;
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
      const square = frame.displayWidth === rect.width && frame.displayHeight === rect.height;
      frame.close();
      if (L.hdr(space)) return this.off('hdr');
      // No colour space at all (Firefox): an HDR video could not be told apart.
      if (L.coloursUnknown(space)) return this.off('colours-unknown');
      await Promise.all(L.wanted(settings).map(loadStage));
      if (version !== this.version) return;
      const bits = L.bits(format);
      const geometry = this.geometry(getComputedStyle(v));
      this.info = {width: rect.width, height: rect.height, bits, colour: L.colours(space, bits), square,
        shown: geometry?.fullSize, visible: geometry?.size};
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
    timingOf(info) {
      return list => {
        for (const [i, name] of list.entries()) {
          if (!info.visible) return 'no-size';
          if (info.visible.some(n => n > limit())) return 'scale-limit';
          const why = unavailable(name, info, list.indexOf('double') >= 0 && list.indexOf('double') < i);
          if (why) return why;
        }
        return reading(list, info, this.interval());
      };
    }
    // Times what is not timed yet, then builds the chain of the stages the gate lets run.
    async build(version) {
      const info = this.info;
      if (!info || this.reason || !gpu?.device) return;
      const wanted = L.wanted(settings), choices = rescaleChoices(info);
      const timing = this.timingOf(info);
      while (this.info === info && this.version === version) {
        const {verdicts, pending: list} = L.gate(wanted, timing, this.interval(), choices);
        if (!list) break;
        let at = targetSize(list, info, true);
        if (L.gateEntry(gates[timingKey(list, info, at)], Date.now(), this.interval()) !== undefined)
          at = targetSize(list, info);
        const key = timingKey(list, info, at);
        this.verdicts = verdicts;
        if (!this.ready) this.dropChain();
        report();
        let entry;
        try {
          const ms = await Chain.guarded(gpu.device, async () => {
            const chain = await makeChain(list, info);
            const size = at.length ? at.slice(0, 2) : null;
            const fullSize = at.length === 4 ? at.slice(2) : null;
            try { return await Chain.time(gpu.device, chain, gpu.format, {features: gpu.features, size, fullSize}); }
            finally { chain.destroy(); }
          });
          entry = ms > 0 ? {ms} : {fail: 'untimed'};
        } catch (error) { entry = {fail: error?.reason || 'gpu-error'}; }
        if (version !== this.version || gpu.error) return;
        await saveGate(key, entry);
      }
      if (version !== this.version || info !== this.info) return;
      const decision = L.gate(wanted, timing, this.interval(), choices);
      const key = `${label(decision.running).join('+')}@${info.width}x${info.height}:${info.bits}:` +
        JSON.stringify(info.colour);
      if (key !== this.chainKey || !this.chain) {
        let chain = null;
        if (decision.running.length) {
          try { chain = await makeChain(decision.running, info); }
          catch (error) {
            if (version !== this.version) return;
            // A lost device keeps its own reason; otherwise the stage that failed is off with its
            // reason (stored like a failed timing) and the chain is made again without it.
            if (gpu.error) return this.off(gpu.error);
            const reason = error?.reason || 'gpu-error';
            const failed = decision.running.includes(error?.stage) ? error.stage : decision.running.at(-1);
            const end = decision.running.indexOf(failed) + 1;
            const prefix = decision.running.slice(0, failed === 'double' && scales(decision.running[end]) ? end + 1 : end);
            if ((this.rebuilt = (this.rebuilt || 0) + 1) > wanted.length) return this.off(reason);
            await saveGate(timingKey(prefix, info, targetSize(prefix, info)), {fail: reason});
            if (version !== this.version) return;
            return this.build(version);
          }
        }
        if (version !== this.version || info !== this.info) { chain?.destroy(); return; }
        this.chain?.destroy();
        this.chain = chain;
        this.chainKey = key;
      }
      this.rebuilt = 0;
      this.verdicts = decision.verdicts;
      this.running = decision.running;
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
      // Not while start() reads the video again: its own build follows.
      if (!this.info || !this.ready) return;
      if (this.building) { this.dirty = true; return; }
      const decision = L.gate(L.wanted(settings), this.timingOf(this.info), this.interval(), rescaleChoices(this.info));
      if (decision.pending || decision.running.join() !== this.running.join()) this.request();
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
    draw() {
      if (this.reason || !this.ready || !gpu?.device || this.video.readyState < 2) return;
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
          ['hidden', 'collapse'].includes(style.visibility) || style.opacity === '0') {
        this.hide();
        return;
      }
      if (this.video.mediaKeys) return this.off('protected');
      // A replacement may still be timing when a resize crosses a stage's supported range.
      // Keep presenting fresh frames at its last supported raster until the new chain is ready.
      const scaler = this.running.find(scales), doubled = this.running.includes('double');
      const previous = this.applied !== this.info && scaler && (direction(this.info, doubled) !== scaler || scaleReason(this.info, doubled));
      const view = previous ? {...geometry, rasterSize: this.applied.shown} : geometry;
      if (!this.place(geometry, style)) return;
      if (compare) return;
      // The draw has its own error scopes, so an error it makes is never counted against a build
      // whose scopes are open at the same time; it stops drawing like an uncaught one.
      const device = gpu.device, scoped = !!device.pushErrorScope;
      if (scoped) { device.pushErrorScope('out-of-memory'); device.pushErrorScope('validation'); }
      try {
        let source;
        try { source = device.importExternalTexture({source: this.video}); }
        catch (error) { return this.off(L.readFailure(error, this.video)); }
        const encoder = device.createCommandEncoder();
        this.chain.encode(encoder, source, 'external', this.context.getCurrentTexture().createView(),
          {...view, levels: this.running.includes('levels') ? settings : undefined});
        device.queue.submit([encoder.finish()]);
      } finally {
        if (scoped) {
          Promise.all([device.popErrorScope(), device.popErrorScope()]).then(([invalid, memory]) => {
            const error = memory || invalid;
            if (error && this === session) this.off(L.gpuFailure(error));
          }, () => {});
        }
      }
      if (this.reason) return;
      this.canvas.style.visibility = 'visible';
      this.drawn = (this.drawn || 0) + 1;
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
      return {width: this.info?.width ?? this.video.videoWidth, height: this.info?.height ?? this.video.videoHeight,
        fps: ms ? Math.round(10000 / ms) / 10 : null, status: status || null, stages,
        compare, canCompare: this.canCompare, running: this.showing ? this.running : [], frames: this.drawn || 0};
    }
  }

  let choice = null, playbackIntent;
  function playerAt(video) {
    return {video, parent: video.parentElement, left: video.offsetLeft, top: video.offsetTop};
  }
  function samePlayer(player, video) {
    return player && (player.video === video || ((!player.video.isConnected || player.video.ended) &&
      video.parentElement === player.parent && video.offsetLeft === player.left && video.offsetTop === player.top));
  }
  function playbackInput(event) {
    if (!settings.on || stopped || !event.isTrusted) return;
    for (const element of event.composedPath()) {
      if (element === document.body || !element.querySelectorAll) break;
      const controlled = element.ariaControlsElements;
      const player = controlled?.length === 1 ? controlled[0] : element;
      if (player instanceof HTMLVideoElement) { playbackIntent = playerAt(player); return; }
      const videos = player.querySelectorAll('video');
      if (videos.length === 1) { playbackIntent = playerAt(videos[0]); return; }
      if (videos.length) break;
    }
    playbackIntent = new Set([...document.querySelectorAll('video')].filter(video => !video.paused));
  }
  function viewerStarted(video) {
    if (!navigator.userActivation?.isActive) return false;
    if (playbackIntent?.video) return samePlayer(playbackIntent, video);
    const previous = choice?.video;
    if (previous?.isConnected && !previous.paused && !previous.ended) return false;
    if (!playbackIntent) return true;
    return ![...document.querySelectorAll('video')].some(other =>
      other !== video && !other.paused && !playbackIntent.has(other));
  }
  function playbackStarted(event) {
    const video = event.target;
    if (settings.on && !stopped && event.isTrusted && video instanceof HTMLVideoElement) {
      if (viewerStarted(video)) {
        choice = playbackIntent = playerAt(video);
      } else if (samePlayer(choice, video)) choice = playerAt(video);
    }
    refresh();
  }
  function mainVideo(entries) {
    let best = null, owner = null;
    for (const {target: video, boundingClientRect: r, intersectionRect: clip} of entries) {
      if (!video.isConnected || !video.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
      const fit = fittedPicture(video, getComputedStyle(video), r)?.visible;
      const x = fit?.x ?? r.left, y = fit?.y ?? r.top;
      const w = fit?.width ?? r.width, h = fit?.height ?? r.height;
      const width = Math.max(0, Math.min(clip.right, x + w) - Math.max(clip.left, x));
      const height = Math.max(0, Math.min(clip.bottom, y + h) - Math.max(clip.top, y));
      const area = width * height;
      if (area < 64 * 36) continue;
      if (video === choice?.video) {
        choice = playerAt(video);
        return video;
      }
      // Either clipped edge can move one CSS pixel across equal visible areas.
      const dx = width < w ? 1 : 0, dy = height < h ? 1 : 0;
      const candidate = {video, area, low: Math.max(0, width - dx) * Math.max(0, height - dy),
        high: Math.min(w, width + dx) * Math.min(h, height + dy)};
      if (!best || area > best.area) best = candidate;
      if (video === session?.video) owner = candidate;
    }
    return owner && owner.high >= best.low ? owner.video : best?.video;
  }
  let selection = null;
  function refresh() {
    if (stopped) return;
    if (orphaned()) return shutdown();
    if (!settings.on) return selectVideo(null);
    if (choice && !choice.video.isConnected && !choice.parent?.isConnected) choice = null;
    if (!navigator.userActivation?.isActive) playbackIntent = undefined;
    if (selection) return;
    const videos = document.querySelectorAll('video');
    if (!videos.length) return selectVideo(null);
    // Initial entries give all candidates' current intersections in the same layout snapshot.
    selection = new IntersectionObserver((entries, observer) => {
      observer.disconnect();
      if (selection !== observer) return;
      selection = null;
      if (settings.on && !stopped) selectVideo(mainVideo(entries));
    });
    for (const video of videos) selection.observe(video);
  }
  function selectVideo(v) {
    if (session && session.video !== v) { session.stop(); session = null; }
    if (v && !session) { session = new Session(v); session.start(); }
    else session?.schedule();
    report();
  }
  function shutdown() {
    compare = false;
    stopped = true;
    choice = null;
    playbackIntent = undefined;
    selection?.disconnect();
    selection = null;
    clearInterval(scan);
    session?.stop();
    session = null;
  }
  function report() {
    const out = {host: location.host, on: settings.on, videos: document.querySelectorAll('video').length,
      video: session ? session.report() : null, adapter: gpu?.info?.description || gpu?.info?.architecture || null,
      canvas: gpu?.format || null};
    globalThis.LuxAcrisProcessing.last = out;
    return out;
  }
  function setCompare(original) {
    if (original === compare || (original && !session?.canCompare)) return;
    compare = original;
    session?.notice?.remove();
    if (original) session.hide();
    else session?.draw();
    return report();
  }
  globalThis.LuxAcrisProcessing = {report, last: null, setCompare, toggleCompare: () => setCompare(!compare)};

  globalThis.chrome?.storage?.onChanged?.addListener((changes, area) => {
    if (area !== 'local' || stopped) return;
    if (changes.gates)
      gates = changes.gates.newValue && typeof changes.gates.newValue === 'object' ? changes.gates.newValue : {};
    if (changes.sites) {
      const before = JSON.stringify(settings);
      settings = L.videoSettings(changes.sites.newValue, origin);
      if (JSON.stringify(settings) !== before) {
        if (!settings.on) {
          compare = false; choice = null; playbackIntent = undefined;
          session?.stop(); session = null; return report();
        }
        if (session) session.start(); else refresh();
        return;
      }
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
  for (const e of ['scroll', 'resize']) addEventListener(e, refresh, {capture: true, passive: true});
  for (const e of ['pointerdown', 'click', 'keydown']) addEventListener(e, playbackInput, true);
  document.addEventListener('play', playbackStarted, true);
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
