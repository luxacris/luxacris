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
  function doubleNeeded(video) {
    if (settings.double !== 'rescale')
      return !!stageFactory('double') && !stageFactory('double').available?.(gpu, video);
    return video.shown?.every((n, i) => n > sourceSize(video)[i] * 1.6);
  }
  function unavailable(name, video, doubled) {
    if (name === 'levels') return null;
    if (name === 'double' && settings.double === 'rescale' && !doubleNeeded(video)) return 'not-needed';
    if (scales(name)) {
      if (direction(video, doubled) !== name) return 'not-needed';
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
  // The size an output stage (Sharpen) is timed at, in device pixels (it runs at the size shown): on
  // each side the larger of the screen's and the visible picture's (`visible`, the canvas's size; a page
  // zoomed in can show it larger than the screen), at most the largest texture the device makes. The
  // screen's size keeps it the same through the layout changes within the screen; a side at most SNAP_PX
  // past the screen's counts as the screen's (a screen-wide picture at a fractional position or zoom, its
  // canvas snapped outwards), so the stage draws at most that much wider than it was timed.
  const SNAP_PX = 2;
  function outputSize(visible) {
    const dpr = devicePixelRatio || 1, sc = globalThis.screen;
    const most = gpu?.device?.limits?.maxTextureDimension2D || 8192;
    const screen = [Math.round((sc?.width || 1920) * dpr), Math.round((sc?.height || 1080) * dpr)];
    const past = (n, v) => (v > n + SNAP_PX ? v : n);
    return screen.map((n, i) => Math.min(most, Math.max(1, past(n, visible?.[i] || 0))));
  }
  // The canvas's size (device pixels) for the visible part of the picture (L.fit's `visible`, CSS
  // pixels): its edges snapped outwards to device pixels.
  function canvasPixels(visible, dpr) {
    const side = (a, n) => Math.max(1, Math.ceil((a + n) * dpr) - Math.floor(a * dpr));
    return [side(visible.x, visible.width), side(visible.y, visible.height)];
  }
  // A chain's stages as the gate keys them; an output stage with the size it is timed at (`at`).
  function timingSize(list, info) {
    return list.some(scales) ? L.timeSize(sourceSize(info), info.shown, list.includes('double'), limit()) : null;
  }
  function label(list, at, info) {
    return list.map(s => s === 'levels' ? s : scales(s) ? `${s}@${timingSize(list, info).join('x')}`
      : L.OUTPUT.includes(s) ? `${s}:${settings[s]}@${at.join('x')}` : `${s}:${settings[s]}`);
  }
  function layout(info) {
    if (settings.double === 'off') return '';
    const states = [!!doubleNeeded(info)];
    if (settings.double === 'rescale') {
      for (const doubled of doubleNeeded(info) ? [false, true] : [false]) {
        const reason = scaleReason(info, doubled);
        states.push(reason || [direction(info, doubled), ...L.timeSize(sourceSize(info), info.shown, doubled, limit())]);
      }
    }
    return states.join('|');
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
    fitted() {
      const v = this.video, style = getComputedStyle(v);
      return L.fit(L.contentBox(v.getBoundingClientRect(), style), v.videoWidth, v.videoHeight,
        style.objectFit, style.objectPosition);
    }
    // The size (device pixels) the page shows the whole picture at, or null.
    shown() {
      const f = this.fitted(), dpr = devicePixelRatio || 1;
      return f ? [Math.round(f.dest.width * dpr), Math.round(f.dest.height * dpr)] : null;
    }
    // The size (device pixels) of the canvas that holds the part of it that is visible, or null.
    visible() {
      const f = this.fitted();
      return f ? canvasPixels(f.visible, devicePixelRatio || 1) : null;
    }
    // An output stage wanted, built for a size the page's picture no longer fits (another screen, a
    // zoom past the screen's size, or back): a new build for the new size, timed first if that size has
    // no entry (nothing drawn while it is timed; with one, the chain in use draws until then). True then.
    retime() {
      if (!L.wanted(settings).some(s => L.OUTPUT.includes(s))) return false;
      if (String(outputSize(this.visible())) === String(this.outputAt)) return false;
      this.request();
      return true;
    }
    // Reads the video again (a new source, size, colour space or setting): nothing is drawn
    // until the chain for what it found exists.
    async start() {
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
      if (v.readyState < 2) { this.waiting = true; return report(); }
      this.waiting = false;
      let frame;
      try { frame = new VideoFrame(v); } catch (error) { return this.off(L.readFailure(error, v)); }
      const space = frame.colorSpace, format = frame.format, rect = frame.visibleRect;
      const square = frame.displayWidth === rect.width && frame.displayHeight === rect.height;
      frame.close();
      if (L.hdr(space)) return this.off('hdr');
      // No colour space at all (Firefox): an HDR video could not be told apart.
      if (L.coloursUnknown(space)) return this.off('colours-unknown');
      await Promise.all(L.wanted(settings).map(loadStage));
      if (version !== this.version) return;
      const bits = L.bits(format);
      this.info = {width: rect.width, height: rect.height, bits, colour: L.colours(space, bits), square,
        shown: this.shown()};
      this.layout = layout(this.info);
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
        const why = unavailable(list.at(-1), info, list.includes('double') && list.at(-1) !== 'double');
        if (why) return why;
        return L.gateEntry(gates[L.gateKey(gpu.info, browser, info.width, info.height, label(list, this.outputAt, info))],
          Date.now(), this.interval());
      };
    }
    // Times what is not timed yet, then builds the chain of the stages the gate lets run.
    async build(version) {
      const info = this.info;
      if (!info || this.reason || !gpu?.device) return;
      // The output stages are timed and keyed at this size; place() asks for a new build when it changes.
      const at = this.outputAt = outputSize(this.visible());
      const wanted = L.wanted(settings);
      const timing = this.timingOf(info);
      for (let guard = 0; guard < wanted.length; guard++) {
        const frameMs = this.interval();
        const {verdicts} = L.gate(wanted, timing, frameMs);
        const pending = wanted.find(s => verdicts[s].state === 'measuring');
        if (!pending) break;
        const running = L.gate(wanted.slice(0, wanted.indexOf(pending)), timing, frameMs).running;
        const list = [...running, pending];
        const key = L.gateKey(gpu.info, browser, info.width, info.height, label(list, at, info));
        this.verdicts = verdicts;
        // The running chain is let go first, so the one timed has the GPU memory to itself.
        this.dropChain();
        report();
        let entry;
        try {
          const ms = await Chain.guarded(gpu.device, async () => {
            const chain = await makeChain(list, info);
            const fullSize = timingSize(list, info);
            const size = list.some(s => L.OUTPUT.includes(s)) ? at : fullSize;
            try { return await Chain.time(gpu.device, chain, gpu.format, {features: gpu.features, size, fullSize}); }
            finally { chain.destroy(); }
          });
          entry = ms > 0 ? {ms} : {fail: 'untimed'};
        } catch (error) { entry = {fail: error?.reason || 'gpu-error'}; }
        if (version !== this.version || gpu.error) return;
        await saveGate(key, entry);
      }
      if (version !== this.version) return;
      const decision = L.gate(wanted, timing, this.interval());
      const key = `${label(decision.running, at, info).join('+')}@${info.width}x${info.height}:${info.bits}:` +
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
            const prefix = decision.running.slice(0, decision.running.indexOf(failed) + 1);
            if ((this.rebuilt = (this.rebuilt || 0) + 1) > wanted.length) return this.off(reason);
            await saveGate(L.gateKey(gpu.info, browser, info.width, info.height, label(prefix, at, info)), {fail: reason});
            if (version !== this.version) return;
            return this.build(version);
          }
        }
        if (version !== this.version) { chain?.destroy(); return; }
        this.chain?.destroy();
        this.chain = chain;
        this.chainKey = key;
      }
      this.rebuilt = 0;
      this.timing = timing;
      this.verdicts = decision.verdicts;
      this.running = decision.running;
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
      if (!this.timing || !this.info || !this.ready) return;
      if (this.building) { this.dirty = true; return; }
      const decision = L.gate(L.wanted(settings), this.timing, this.interval());
      if (decision.running.join() !== this.running.join()) this.request();
    }
    loop() {
      if (this.handle !== null || !this.video.requestVideoFrameCallback) return;
      const step = (now, meta) => {
        this.handle = null;
        if (this !== session) return;
        if (orphaned()) return shutdown();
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
        if (this.waiting && this.video.readyState >= 2) return this.start();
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
      if (L.transformed(style)) return 'transformed';
      return null;
    }
    place() {
      const v = this.video;
      if (!this.canvas) {
        const c = document.createElement('canvas');
        c.className = 'luxacris-processing';
        c.setAttribute('aria-hidden', 'true');
        Object.assign(c.style, {position: 'absolute', left: '0px', top: '0px', margin: '0', padding: '0', border: '0',
          pointerEvents: 'none', display: 'block', visibility: 'hidden'});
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
      const style = getComputedStyle(v);
      this.reasonShown = this.covered(style);
      if (this.reasonShown) return null;
      if (v.nextSibling !== this.canvas) v.after(this.canvas);
      if (style.display === 'none' || ['hidden', 'collapse'].includes(style.visibility) || style.opacity === '0') return null;
      const f = L.fit(L.contentBox(v.getBoundingClientRect(), style), v.videoWidth, v.videoHeight,
        style.objectFit, style.objectPosition);
      if (!f) return null;
      const dpr = devicePixelRatio || 1;
      const snap = (a, b) => [Math.floor(a * dpr) / dpr, Math.ceil(b * dpr) / dpr];
      const [x0, x1] = snap(f.visible.x, f.visible.x + f.visible.width);
      const [y0, y1] = snap(f.visible.y, f.visible.y + f.visible.height);
      const c = this.canvas, s = c.style;
      s.zIndex = style.zIndex === 'auto' ? '' : style.zIndex;
      const width = x1 - x0, height = y1 - y0;
      s.width = `${width}px`;
      s.height = `${height}px`;
      const now = c.getBoundingClientRect();
      const k = now.width > 0 ? width / now.width : 1;
      s.left = `${(Number.parseFloat(s.left) || 0) + (x0 - now.left) * k}px`;
      s.top = `${(Number.parseFloat(s.top) || 0) + (y0 - now.top) * k}px`;
      const [pw, ph] = canvasPixels(f.visible, dpr);
      if (c.width !== pw) c.width = pw;
      if (c.height !== ph) c.height = ph;
      const fx = (x0 - f.dest.x) / f.dest.width, fy = (y0 - f.dest.y) / f.dest.height;
      return {fullSize: [Math.round(f.dest.width * dpr), Math.round(f.dest.height * dpr)], rect: {x: fx, y: fy, width: width / f.dest.width, height: height / f.dest.height}, size: [pw, ph]};
    }
    draw() {
      if (this.reason || !this.ready || !gpu?.device || this.video.readyState < 2) return;
      // Also when the gate let no stage run: an output stage too slow at a zoomed size may fit back at it.
      if (settings.double !== 'off' && layout({...this.info, shown: this.shown()}) !== this.layout) {
        this.start();
        return;
      }
      if (this.retime()) return this.hide();
      if (!this.chain) return;
      if (this.video.mediaKeys) return this.off('protected');
      const geometry = this.place();
      if (this.reason) return;
      if (!geometry) { this.hide(); return report(); }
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
          {...geometry, levels: this.running.includes('levels') ? settings : undefined});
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
      if (settings.double === 'rescale') {
        const names = {double: 'Double', upscale: 'Upscale', downscale: 'Downscale'};
        const doubled = this.verdicts.double?.state === 'on';
        const dir = this.info && direction(this.info, doubled);
        const chain = [], notes = [];
        for (const [s, name] of Object.entries(names)) {
          if (s === 'double' ? !this.info || !doubleNeeded(this.info) : s !== dir) continue;
          const v = this.verdicts[s];
          if (v?.state === 'on') chain.push(name);
          else if (v?.state === 'off') notes.push(name + ' ' + L.verdictText(v).replace(/^Off · /, ''));
        }
        const plain = dir === 'stretched' || scales(dir) && this.verdicts[dir]?.state === 'off';
        if (plain) {
          if (dir === 'stretched') notes.push('stretched one way');
          chain.push(this.running.length ? 'Bilinear' : 'Browser scaling');
        }
        let state = chain.length ? 'On · ' + chain.join(' → ') : 'Off';
        if (notes.length) state += ' (' + notes.join(' · ') + ')';
        else if (!chain.length && dir && !scales(dir)) state = L.OFF[dir];
        if (this.building && Object.keys(names).some(s => this.verdicts[s]?.state === 'measuring')) state = 'Timing this GPU…';
        stages.double = reason ? L.OFF[reason] : this.waiting ? 'Waiting for the video…'
          : compare && chain.length ? 'Held while Compare original is on' : state;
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

  // The page's main video: the largest one on screen.
  function mainVideo() {
    let best = null, area = 0;
    for (const v of document.querySelectorAll('video')) {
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
        if (!settings.on) { compare = false; session?.stop(); session = null; return report(); }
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
