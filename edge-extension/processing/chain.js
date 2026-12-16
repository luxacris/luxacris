// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 The Lux Acris authors
/* The WebGPU chain for one video: the decoded frame (imported, never copied by the page) is split
   into the planes the plane stages work on, the stages run in the player's order, and the planes'
   change is drawn into the overlay canvas with the browser's own picture, sampled where it is shown,
   and the levels. When a scaler resizes the picture it reads the browser's picture at each pixel, with
   the change added, from a picture the chain makes. With no plane stage and no scaler the frame goes
   straight to the canvas. With an
   output stage (Sharpen) the picture is drawn with the levels into a picture of the canvas's
   size first, the output stages work on it as shown, and the result is copied to the canvas. */
globalThis.LuxAcrisChain = (() => {
  const FULL = `
struct VO { @builtin(position) pos: vec4f, @location(0) uv: vec2f }
@vertex fn vs(@builtin(vertex_index) i: u32) -> VO {
  var p = array<vec2f, 3>(vec2f(-1.0, -1.0), vec2f(3.0, -1.0), vec2f(-1.0, 3.0));
  var o: VO;
  o.pos = vec4f(p[i], 0.0, 1.0);
  o.uv = vec2f((p[i].x + 1.0) * 0.5, (1.0 - p[i].y) * 0.5);
  return o;
}`;
  // Colour uniform: k = (Kr, Kg, Kb, 0), codes = (Y offset, Y scale, C offset, C scale),
  // size = (luma w, h, chroma w, h).
  const COLOUR = 'struct Colour { k: vec4f, codes: vec4f, size: vec4i }';
  // The browser's picture, one owner for every step that reads it: the frame, or a picture the chain
  // made from it, sampled with the chain's linear sampler at uv as it is shown (Present), or (reader) at
  // the centre of a pixel of a grid over it (Pack, and Picture for the scalers, which read only what the
  // chain makes). Unpack alone loads the frame's pixels.
  const SOURCES = {
    external: {type: 'texture_external', load: q => `textureLoad(ext, ${q})`,
      sample: (t, s, uv) => `textureSampleBaseClampToEdge(${t}, ${s}, ${uv})`},
    texture: {type: 'texture_2d<f32>', load: q => `textureLoad(ext, ${q}, 0)`,
      sample: (t, s, uv) => `textureSampleLevel(${t}, ${s}, ${uv}, 0.0)`},
  };
  // A step's reading of the picture of `kind` bound as `texture`, its sampler bound at `binding`: the
  // texture's type, the sampler's declaration, and at(q, n) the picture at pixel q of a grid of size n.
  function reader(kind, texture, binding) {
    const s = SOURCES[kind], smp = `smp${binding}`;
    return {type: s.type, decl: `@group(0) @binding(${binding}) var ${smp}: sampler;\n`,
      at: (q, n) => s.sample(texture, smp, `(vec2f(${q}) + 0.5) / (${n})`)};
  }
  const UNPACK = s => `${COLOUR}
@group(0) @binding(0) var ext: ${s.type};
@group(0) @binding(1) var<uniform> c: Colour;
@group(0) @binding(2) var<storage, read_write> Y: array<f32>;
@group(0) @binding(3) var<storage, read_write> C: array<f32>;
fn rgb(p: vec2i) -> vec3f { let q = clamp(p, vec2i(0), c.size.xy - 1); return ${s.load('q')}.rgb; }
@compute @workgroup_size(8, 8) fn unpack(@builtin(global_invocation_id) id: vec3u) {
  let q = vec2i(id.xy);
  if (any(q >= c.size.zw)) { return; }
  var cb = 0.0;
  var cr = 0.0;
  for (var j = 0; j < 2; j++) {
    for (var i = 0; i < 2; i++) {
      let p = q * 2 + vec2i(i, j);
      let v = rgb(p);
      let y = dot(c.k.xyz, v);
      if (all(p < c.size.xy)) { Y[p.y * c.size.x + p.x] = c.codes.x + c.codes.y * y; }
      cb += (v.b - y) / (2.0 * (1.0 - c.k.z));
      cr += (v.r - y) / (2.0 * (1.0 - c.k.x));
    }
  }
  let i = q.y * c.size.z + q.x;
  C[i] = c.codes.z + c.codes.w * cb * 0.25;
  C[c.size.z * c.size.w + i] = c.codes.z + c.codes.w * cr * 0.25;
}`;
  // Pack: the planes' change in RGB at each pixel of the chain's picture; with `kind` (a scaler reads
  // the picture next), the browser's picture there plus that change, else the change alone (Present
  // adds it where it samples the browser's picture).
  const PACK = kind => { const r = kind && reader(kind, 'ext', 7); return `${COLOUR}
${r ? `@group(0) @binding(0) var ext: ${r.type};\n${r.decl}` : ''}@group(0) @binding(1) var<uniform> c: Colour;
@group(0) @binding(2) var<storage, read> Y0: array<f32>;
@group(0) @binding(3) var<storage, read> C0: array<f32>;
@group(0) @binding(4) var<storage, read> Y1: array<f32>;
@group(0) @binding(5) var<storage, read> C1: array<f32>;
@group(0) @binding(6) var out: texture_storage_2d<rgba16float, write>;
fn dc(q0: vec2i) -> vec2f {
  let q = clamp(q0, vec2i(0), c.size.zw - 1);
  let i = q.y * c.size.z + q.x;
  let n = c.size.z * c.size.w;
  return vec2f(C1[i] - C0[i], C1[n + i] - C0[n + i]);
}
@compute @workgroup_size(8, 8) fn pack(@builtin(global_invocation_id) id: vec3u) {
  let p = vec2i(id.xy);
  if (any(p >= c.size.xy)) { return; }
  let i = p.y * c.size.x + p.x;
  let dy = (Y1[i] - Y0[i]) / c.codes.y;
  let u = (vec2f(p) + 0.5) * 0.5 - 0.5;
  let f = floor(u);
  let t = u - f;
  let q = vec2i(f);
  let d = mix(mix(dc(q), dc(q + vec2i(1, 0)), t.x), mix(dc(q + vec2i(0, 1)), dc(q + vec2i(1, 1)), t.x), t.y) / c.codes.w;
  let dr = dy + 2.0 * (1.0 - c.k.x) * d.y;
  let db = dy + 2.0 * (1.0 - c.k.z) * d.x;
  let dg = (dy - c.k.x * dr - c.k.z * db) / c.k.y;
  textureStore(out, p, vec4f(${r ? `${r.at('p', 'vec2f(c.size.xy)')}.rgb + ` : ''}vec3f(dr, dg, db), 1.0));
}`; };
  // Pack after Double, on a grid of twice the size: the change of the luma (the doubled plane against
  // the same bilinear enlargement of the source luma) and of the chroma, as Pack.
  const PACK2 = kind => { const r = kind && reader(kind, 'ext', 7); return `${COLOUR}
${r ? `@group(0) @binding(0) var ext: ${r.type};\n${r.decl}` : ''}@group(0) @binding(1) var<uniform> c: Colour;
@group(0) @binding(2) var<storage, read> Y0: array<f32>;
@group(0) @binding(3) var<storage, read> C0: array<f32>;
@group(0) @binding(4) var<storage, read> Y2: array<f32>;
@group(0) @binding(5) var<storage, read> C1: array<f32>;
@group(0) @binding(6) var out: texture_storage_2d<rgba16float, write>;
fn y0(p: vec2i) -> f32 { let q = clamp(p, vec2i(0), c.size.xy - 1); return Y0[q.y * c.size.x + q.x]; }
fn dc(q0: vec2i) -> vec2f {
  let q = clamp(q0, vec2i(0), c.size.zw - 1);
  let i = q.y * c.size.z + q.x;
  let n = c.size.z * c.size.w;
  return vec2f(C1[i] - C0[i], C1[n + i] - C0[n + i]);
}
@compute @workgroup_size(8, 8) fn pack(@builtin(global_invocation_id) id: vec3u) {
  let p = vec2i(id.xy);
  if (any(p >= c.size.xy * 2)) { return; }
  let u = (vec2f(p) + 0.5) * 0.5 - 0.5;
  let f = floor(u);
  let t = u - f;
  let q = vec2i(f);
  let e = vec2i(1, 0);
  let s = vec2i(0, 1);
  let yb = mix(mix(y0(q), y0(q + e), t.x), mix(y0(q + s), y0(q + e + s), t.x), t.y);
  let dy = (Y2[p.y * 2 * c.size.x + p.x] - yb) / c.codes.y;
  let uc = (vec2f(p) + 0.5) * 0.25 - 0.5;
  let fc = floor(uc);
  let tc = uc - fc;
  let r = vec2i(fc);
  let d = mix(mix(dc(r), dc(r + e), tc.x), mix(dc(r + s), dc(r + e + s), tc.x), tc.y) / c.codes.w;
  let dr = dy + 2.0 * (1.0 - c.k.x) * d.y;
  let db = dy + 2.0 * (1.0 - c.k.z) * d.x;
  let dg = (dy - c.k.x * dr - c.k.z * db) / c.k.y;
  textureStore(out, p, vec4f(${r ? `${r.at('p', '2.0 * vec2f(c.size.xy)')}.rgb + ` : ''}vec3f(dr, dg, db), 1.0));
}`; };
  // Picture: the browser's picture at each pixel, for a scaler when no plane stage runs.
  const PICTURE = kind => { const r = reader(kind, 'ext', 1); return `@group(0) @binding(0) var ext: ${r.type};
${r.decl}@group(0) @binding(2) var out: texture_storage_2d<rgba16float, write>;
@compute @workgroup_size(8, 8) fn picture(@builtin(global_invocation_id) id: vec3u) {
  let n = textureDimensions(out);
  if (any(id.xy >= n)) { return; }
  textureStore(out, vec2i(id.xy), vec4f(${r.at('vec2i(id.xy)', 'vec2f(n)')}.rgb, 1.0));
}`; };
  // Present: rect = (u0, v0, du, dv) of the picture shown; k = the luma weights; lv = (brightness,
  // contrast, saturation, expand limited range). With `change`, the planes' change sampled at the same
  // place is added to the browser's picture.
  const PRESENT = (kind, change) => `${FULL}
struct Present { rect: vec4f, k: vec4f, lv: vec4f }
@group(0) @binding(0) var ext: ${SOURCES[kind].type};
@group(0) @binding(1) var smp: sampler;
@group(0) @binding(2) var<uniform> pr: Present;
${change ? '@group(0) @binding(3) var dv: texture_2d<f32>;\n' : ''}@fragment fn fs(in: VO) -> @location(0) vec4f {
  let uv = pr.rect.xy + in.uv * pr.rect.zw;
  var v = ${SOURCES[kind].sample('ext', 'smp', 'uv')}.rgb${change ? ` + ${SOURCES.texture.sample('dv', 'smp', 'uv')}.rgb` : ''};
  if (pr.lv.w > 0.5) { v = (v - 16.0 / 255.0) * (255.0 / 219.0); }
  let k = pr.k.xyz;
  var y = dot(k, v);
  var cb = (v.b - y) / (2.0 * (1.0 - k.z));
  var cr = (v.r - y) / (2.0 * (1.0 - k.x));
  y = (y - 0.5) * pr.lv.y + 0.5 + pr.lv.x;
  cb *= pr.lv.z;
  cr *= pr.lv.z;
  let r = y + 2.0 * (1.0 - k.x) * cr;
  let b = y + 2.0 * (1.0 - k.z) * cb;
  let g = (y - k.x * r - k.z * b) / k.y;
  return vec4f(clamp(vec3f(r, g, b), vec3f(0.0), vec3f(1.0)), 1.0);
}`;
  // Copy: the output stages' picture to the canvas, pixel for pixel (the canvas's own range).
  const BLIT = `${FULL}
@group(0) @binding(0) var pic: texture_2d<f32>;
@fragment fn fs(in: VO) -> @location(0) vec4f {
  return vec4f(clamp(textureLoad(pic, vec2i(in.pos.xy), 0).rgb, vec3f(0.0), vec3f(1.0)), 1.0);
}`;
  // The format of the pictures the output stages read and write.
  const SHOWN = 'rgba16float';
  const SRC = {
    external: {externalTexture: {}},
    texture: {texture: {sampleType: 'unfilterable-float'}},
  };
  const SRC_FILTERED = {external: {externalTexture: {}}, texture: {texture: {sampleType: 'float'}}};

  async function open() {
    if (!globalThis.navigator?.gpu) return {error: 'no-webgpu'};
    let adapter;
    try { adapter = await navigator.gpu.requestAdapter({powerPreference: 'high-performance'}); } catch { adapter = null; }
    if (!adapter) return {error: 'no-webgpu'};
    const features = ['timestamp-query', 'shader-f16'].filter(f => adapter.features.has(f));
    let device;
    // Double's feature maps need large storage buffers, and Denoise more workgroup memory and threads
    // than the default: ask for what the adapter allows.
    const requiredLimits = {};
    for (const name of ['maxStorageBufferBindingSize', 'maxBufferSize', 'maxComputeWorkgroupStorageSize',
      'maxComputeInvocationsPerWorkgroup'])
      if (adapter.limits?.[name]) requiredLimits[name] = adapter.limits[name];
    try { device = await adapter.requestDevice({requiredFeatures: features, requiredLimits}); }
    catch { return {error: 'no-webgpu'}; }
    const info = adapter.info || {};
    return {adapter, device, features,
      info: {vendor: info.vendor, architecture: info.architecture, device: info.device, description: info.description}};
  }

  // Runs `work` (async) with the device's out-of-memory and validation errors caught: its result,
  // or a thrown {reason: 'gpu-memory' | 'gpu-error' | a reason the extension threw in `work`}. Only
  // one runs at a time per device (the content script builds one chain at a time), so the scopes
  // stay paired. The browser's own exceptions are the GPU's: a pipeline the GPU cannot make rejects
  // with a GPUPipelineError, whose reason ('validation', 'internal') is the browser's, not one of ours.
  async function guarded(device, work) {
    // The stage a failure names ({stage}, from the work) stays on it.
    let thrown = null;
    const fail = reason => Object.assign(new Error(reason), {reason, stage: thrown?.stage});
    const own = () => (thrown instanceof DOMException ? null : thrown?.reason);
    if (!device.pushErrorScope) {
      try { return await work(); } catch (error) { thrown = error; throw fail(own() || 'gpu-error'); }
    }
    device.pushErrorScope('out-of-memory');
    device.pushErrorScope('validation');
    let value;
    try { value = await work(); } catch (error) { thrown = error || new Error('failed'); }
    const invalid = await device.popErrorScope().catch(() => null);
    const memory = await device.popErrorScope().catch(() => null);
    if (memory) throw fail('gpu-memory');
    if (own()) throw fail(own());
    if (invalid || thrown) throw fail('gpu-error');
    return value;
  }

  const cache = new WeakMap(), computeCache = new WeakMap();
  // The device's pipelines: the compute ones once per device, the drawing ones per target format.
  function programs(device, format) {
    let p = cache.get(device)?.[format];
    if (p) return p;
    const module = code => device.createShaderModule({code});
    let c = computeCache.get(device);
    if (!c) {
      const compute = (code, entryPoint, entries) => {
        const layout = device.createBindGroupLayout({entries: entries.map((e, binding) =>
          ({binding, visibility: GPUShaderStage.COMPUTE, ...e}))});
        return {layout, pipeline: device.createComputePipeline({
          layout: device.createPipelineLayout({bindGroupLayouts: [layout]}), compute: {module: module(code), entryPoint}})};
      };
      const storage = type => ({buffer: {type}});
      const packed = [storage('uniform'), ...[0, 1, 2, 3].map(() => storage('read-only-storage')),
        {storageTexture: {access: 'write-only', format: 'rgba16float'}}];
      c = {};
      for (const kind of ['external', 'texture']) {
        c[`unpack-${kind}`] = compute(UNPACK(SOURCES[kind]), 'unpack', [SRC[kind], storage('uniform'), storage('storage'), storage('storage')]);
        for (const [name, code] of [['pack', PACK], ['pack2', PACK2]])
          c[`${name}-${kind}`] = compute(code(kind), 'pack', [SRC_FILTERED[kind], ...packed, {sampler: {}}]);
        c[`picture-${kind}`] = compute(PICTURE(kind), 'picture', [SRC_FILTERED[kind], {sampler: {}},
          {storageTexture: {access: 'write-only', format: 'rgba16float'}}]);
      }
      for (const [name, code] of [['pack', PACK], ['pack2', PACK2]])
        c[`${name}-change`] = compute(code(null), 'pack', packed.map((e, i) => ({...e, binding: i + 1})));
      computeCache.set(device, c);
    }
    p = {...c};
    for (const kind of ['external', 'texture'])
      for (const change of [false, true]) {
        const layout = device.createBindGroupLayout({entries: [
          {binding: 0, visibility: GPUShaderStage.FRAGMENT, ...SRC_FILTERED[kind]},
          {binding: 1, visibility: GPUShaderStage.FRAGMENT, sampler: {}},
          {binding: 2, visibility: GPUShaderStage.FRAGMENT, buffer: {type: 'uniform'}},
          ...(change ? [{binding: 3, visibility: GPUShaderStage.FRAGMENT, texture: {sampleType: 'float'}}] : [])]});
        const m = module(PRESENT(kind, change));
        p[`present-${kind}${change ? '-change' : ''}`] = {layout, pipeline: device.createRenderPipeline({
          layout: device.createPipelineLayout({bindGroupLayouts: [layout]}),
          vertex: {module: m, entryPoint: 'vs'}, fragment: {module: m, entryPoint: 'fs', targets: [{format}]},
          primitive: {topology: 'triangle-list'}})};
      }
    const blitLayout = device.createBindGroupLayout({entries: [
      {binding: 0, visibility: GPUShaderStage.FRAGMENT, texture: {sampleType: 'unfilterable-float'}}]});
    const blit = module(BLIT);
    p.blit = {layout: blitLayout, pipeline: device.createRenderPipeline({
      layout: device.createPipelineLayout({bindGroupLayouts: [blitLayout]}),
      vertex: {module: blit, entryPoint: 'vs'}, fragment: {module: blit, entryPoint: 'fs', targets: [{format}]},
      primitive: {topology: 'triangle-list'}})};
    p.pixelSampler = device.createSampler();
    p.sampler = device.createSampler({magFilter: 'linear', minFilter: 'linear'});
    cache.set(device, {...cache.get(device), [format]: p});
    return p;
  }

  /* One chain for a video's planes. video: {width, height, bits, colour (LuxAcrisLogic.colours)};
     stages: [{name, stage}] made for these planes (stage.encode(pass, inputs, outputs)). A stage
     with `lumaOnly` (Restore luma only) writes the luma alone: the chroma after it is the one it
     read. A stage with `doubles` (Double) comes last of the plane stages: it reads the luma and writes its own 2x
     luma plane (stage.output), and the chain's picture is then twice the video's size. A stage with
     `shown: true` (Sharpen) works on the picture as shown (stage.encode(pass, input view, output
     view, width, height)), after the levels, in the order given. */
  function create(device, video, stages, format) {
    const prog = programs(device, format);
    const scaler = stages.find(s => s.stage.resizes)?.stage;
    const post = stages.filter(s => s.stage.shown === true);
    const shown = post.length ? programs(device, SHOWN) : null;
    stages = stages.filter(s => !s.stage.resizes && !s.stage.shown);
    const {width: w, height: h} = video;
    const [, {width: cw, height: ch}] = stagePlanes(w, h);
    const doubling = stages.findIndex(s => s.stage.doubles);
    if (doubling >= 0 && doubling !== stages.length - 1) throw new Error('Double must be the last plane stage');
    const scale = doubling >= 0 ? 2 : 1, ow = w * scale, oh = h * scale;
    const owned = [];
    const buffer = (size, usage, label) => {
      const b = device.createBuffer({size: Math.max(16, size), usage, label});
      owned.push(b);
      return b;
    };
    const storage = GPUBufferUsage.STORAGE;
    const k = video.colour;
    const colour = buffer(48, GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST, 'colour');
    const cbuf = new ArrayBuffer(48), cf = new Float32Array(cbuf), ci = new Int32Array(cbuf);
    cf.set([k.kr, k.kg, k.kb, 0, k.yoff, k.yscale, k.coff, k.cscale]);
    ci.set([w, h, cw, ch], 8);
    device.queue.writeBuffer(colour, 0, cbuf);
    const present = buffer(48, GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST, 'present');
    const planes = stages.length ? [0, 1, 2].map(n => [buffer(w * h * 4, storage, `y${n}`),
      buffer(2 * cw * ch * 4, storage, `c${n}`)]) : null;
    // The planes' change for Present, or the picture a scaler reads.
    let result = null;
    if (planes || scaler) {
      result = device.createTexture({size: [ow, oh], format: 'rgba16float',
        usage: GPUTextureUsage.STORAGE_BINDING | GPUTextureUsage.TEXTURE_BINDING});
      owned.push(result);
    }
    const resultView = result?.createView();
    // The output stages' two pictures at the size shown, made again when that changes.
    let pictures = null;
    function picturesFor(width, height) {
      if (pictures?.width === width && pictures?.height === height) return pictures;
      pictures?.textures.forEach(t => t.destroy());
      const textures = [0, 1].map(() => device.createTexture({size: [width, height], format: SHOWN,
        usage: GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.STORAGE_BINDING}));
      pictures = {width, height, textures, views: textures.map(t => t.createView())};
      return pictures;
    }
    let last = '';
    function setPresent(view) {
      const r = view.rect || {x: 0, y: 0, width: 1, height: 1};
      const lv = view.levels || {brightness: 0, contrast: 100, saturation: 100, expand: false};
      const values = [r.x, r.y, r.width, r.height, k.kr, k.kg, k.kb, 0,
        lv.brightness / 100, lv.contrast / 100, lv.saturation / 100, lv.expand ? 1 : 0];
      const key = values.join(',');
      if (key !== last) { device.queue.writeBuffer(present, 0, new Float32Array(values)); last = key; }
    }
    // Encode one frame. source: a GPUExternalTexture (kind 'external') or a GPUTexture view
    // ('texture', the gate's synthetic frame); target: the view drawn into, view.size its size in
    // pixels (the output stages run at it; the chain's picture size when not given). timestamps:
    // optional {querySet, begin, end} around the whole chain.
    function encode(encoder, source, kind, target, view, timestamps) {
      setPresent(view);
      // The first pass writes the beginning timestamp, the last one the end.
      let begin = !!timestamps;
      const writes = isLast => {
        if (!timestamps || !(begin || isLast)) return {};
        const w = {querySet: timestamps.querySet};
        if (begin) w.beginningOfPassWriteIndex = timestamps.begin;
        if (isLast) w.endOfPassWriteIndex = timestamps.end;
        begin = false;
        return {timestampWrites: w};
      };
      let presentSource = source;
      let presentKind = kind;
      let change = null;
      if (planes) {
        const pass = encoder.beginComputePass(writes(false));
        const u = prog[`unpack-${kind}`];
        pass.setPipeline(u.pipeline);
        pass.setBindGroup(0, device.createBindGroup({layout: u.layout, entries: [
          {binding: 0, resource: source}, {binding: 1, resource: {buffer: colour}},
          {binding: 2, resource: {buffer: planes[0][0]}}, {binding: 3, resource: {buffer: planes[0][1]}}]}));
        pass.dispatchWorkgroups(Math.ceil(cw / 8), Math.ceil(ch / 8));
        // Each plane's set (0: the unpacked picture; 1 and 2 in turn) as the next stage reads it.
        let y = 0, c = 0;
        const next = n => n === 1 ? 2 : 1;
        for (const s of stages) {
          const inputs = [planes[y][0], planes[c][1]];
          if (s.stage.doubles) { s.stage.encode(pass, inputs); continue; }
          s.stage.encode(pass, inputs, [planes[next(y)][0], planes[next(c)][1]]);
          y = next(y);
          if (!s.stage.lumaOnly) c = next(c);
        }
        // A scaler next reads the whole picture (the browser's plus the change); else Present adds the
        // change to the browser's picture where it samples it for the canvas.
        const pk = prog[`${scale === 2 ? 'pack2' : 'pack'}-${scaler ? kind : 'change'}`];
        const luma = scale === 2 ? stages[doubling].stage.output : planes[y][0];
        const entries = [{binding: 1, resource: {buffer: colour}},
          {binding: 2, resource: {buffer: planes[0][0]}}, {binding: 3, resource: {buffer: planes[0][1]}},
          {binding: 4, resource: {buffer: luma}}, {binding: 5, resource: {buffer: planes[c][1]}},
          {binding: 6, resource: resultView}];
        if (scaler) entries.push({binding: 0, resource: source}, {binding: 7, resource: prog.sampler});
        pass.setPipeline(pk.pipeline);
        pass.setBindGroup(0, device.createBindGroup({layout: pk.layout, entries}));
        pass.dispatchWorkgroups(Math.ceil(ow / 8), Math.ceil(oh / 8));
        pass.end();
        if (!scaler) change = resultView;
      }
      const [tw, th] = view.size || [ow, oh];
      if (scaler) {
        const [width, height] = view.rasterSize || view.fullSize || [tw, th];
        const pass = encoder.beginComputePass(writes(false));
        if (!planes) {
          const pc = prog[`picture-${kind}`];
          pass.setPipeline(pc.pipeline);
          pass.setBindGroup(0, device.createBindGroup({layout: pc.layout, entries: [{binding: 0, resource: source},
            {binding: 1, resource: prog.sampler}, {binding: 2, resource: resultView}]}));
          pass.dispatchWorkgroups(Math.ceil(ow / 8), Math.ceil(oh / 8));
        }
        presentSource = scaler.encode(pass, resultView, ow, oh, width, height);
        pass.end();
        presentKind = 'texture';
      }
      const pics = post.length ? picturesFor(tw, th) : null;
      const pr = (pics ? shown : prog)[`present-${presentKind}${change ? '-change' : ''}`];
      const rp = encoder.beginRenderPass({colorAttachments: [{view: pics ? pics.views[0] : target, loadOp: 'clear',
        storeOp: 'store', clearValue: {r: 0, g: 0, b: 0, a: 1}}], ...writes(!pics)});
      rp.setPipeline(pr.pipeline);
      rp.setBindGroup(0, device.createBindGroup({layout: pr.layout, entries: [
        {binding: 0, resource: presentSource}, {binding: 1, resource: scaler && !view.rasterSize ? prog.pixelSampler : prog.sampler},
        {binding: 2, resource: {buffer: present}}, ...(change ? [{binding: 3, resource: change}] : [])]}));
      rp.draw(3);
      rp.end();
      if (!pics) return;
      let from = 0;
      const pass = encoder.beginComputePass(writes(false));
      for (const s of post) {
        s.stage.encode(pass, pics.views[from], pics.views[1 - from], tw, th);
        from = 1 - from;
      }
      pass.end();
      const bp = encoder.beginRenderPass({colorAttachments: [{view: target, loadOp: 'clear', storeOp: 'store',
        clearValue: {r: 0, g: 0, b: 0, a: 1}}], ...writes(true)});
      bp.setPipeline(prog.blit.pipeline);
      bp.setBindGroup(0, device.createBindGroup({layout: prog.blit.layout, entries: [
        {binding: 0, resource: pics.views[from]}]}));
      bp.draw(3);
      bp.end();
    }
    return {
      encode, width: w, height: h, outWidth: ow, outHeight: oh, planes, output: post.length > 0,
      destroy() {
        stages.forEach(s => s.stage.destroy?.());
        scaler?.destroy();
        post.forEach(s => s.stage.destroy?.());
        owned.forEach(o => o.destroy());
        pictures?.textures.forEach(t => t.destroy());
        pictures = null;
      },
    };
  }

  // A synthetic frame at the video's size for the gate: gradients and fine detail, so that no
  // stage can skip its work on a flat picture.
  function syntheticFrame(device, w, h) {
    const texture = device.createTexture({size: [w, h], format: 'rgba8unorm',
      usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST});
    const row = Math.ceil(w * 4 / 256) * 256;
    const rows = 64;
    const data = new Uint8Array(row * rows);
    for (let y = 0; y < rows; y++)
      for (let x = 0; x < w; x++) {
        const o = y * row + x * 4, ramp = Math.round(255 * x / Math.max(1, w - 1));
        data[o] = ramp; data[o + 1] = (ramp + 7 * y) & 255; data[o + 2] = ((x * 13) ^ (y * 7)) & 255; data[o + 3] = 255;
      }
    for (let y = 0; y < h; y += rows)
      device.queue.writeTexture({texture, origin: [0, y]}, data, {bytesPerRow: row},
        {width: w, height: Math.min(rows, h - y)});
    return texture;
  }

  // The planes the chain unpacks a picture into, which its plane stages work on: Y at the picture's size
  // and Cb/Cr at half its size, rounded up; `index`: the plane's place in a stage's inputs and outputs.
  function stagePlanes(width, height) {
    return [{index: 0, width, height, components: 1},
      {index: 1, width: Math.ceil(width / 2), height: Math.ceil(height / 2), components: 2}];
  }

  /* GPU time per frame (ms) of `chain` on the synthetic frame, drawn into an off-screen target
     of the canvas format: the median of `runs` frames after `warm` untimed ones. Timestamp
     queries when the device has them, else the wall time of each frame's submission until the
     GPU is done (an upper bound). `size`: the target's size, [width, height] (by default the
     chain's picture); the picture is drawn at it, and the output stages run at it. A browser rounds
     its clock: a frame shorter than one step of it can read 0, and a run with no longer frame reads
     as that step (the smallest between two of the run's readings, at least the nanosecond they count
     in): within one step of the clock, never no time. A submission the device refuses is an error its
     scope reports (`guarded`), not a reading. */
  async function time(device, chain, format, {runs = 24, warm = 4, features = [], size = null, fullSize = null} = {}) {
    const frame = syntheticFrame(device, chain.width, chain.height);
    const [tw, th] = size || [chain.outWidth || chain.width, chain.outHeight || chain.height];
    const target = device.createTexture({size: [tw, th], format, usage: GPUTextureUsage.RENDER_ATTACHMENT});
    const view = target.createView(), source = frame.createView(), shownAt = {size: [tw, th], fullSize};
    const stamps = features.includes('timestamp-query');
    // The clock's readings, in its own unit: `perMs` of them a millisecond.
    const out = [], marks = [];
    let perMs = 1;
    try {
      for (let i = 0; i < warm; i++) {
        const e = device.createCommandEncoder();
        chain.encode(e, source, 'texture', view, shownAt);
        device.queue.submit([e.finish()]);
      }
      await device.queue.onSubmittedWorkDone();
      if (stamps) {
        const querySet = device.createQuerySet({type: 'timestamp', count: 2 * runs});
        const resolve = device.createBuffer({size: 16 * runs, usage: GPUBufferUsage.QUERY_RESOLVE | GPUBufferUsage.COPY_SRC});
        const read = device.createBuffer({size: 16 * runs, usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST});
        for (let i = 0; i < runs; i++) {
          const e = device.createCommandEncoder();
          chain.encode(e, source, 'texture', view, shownAt, {querySet, begin: 2 * i, end: 2 * i + 1});
          if (i === runs - 1) {
            e.resolveQuerySet(querySet, 0, 2 * runs, resolve, 0);
            e.copyBufferToBuffer(resolve, 0, read, 0, 16 * runs);
          }
          device.queue.submit([e.finish()]);
        }
        await read.mapAsync(GPUMapMode.READ);
        const t = new BigInt64Array(read.getMappedRange());
        for (let i = 0; i < runs; i++) out.push(Number(t[2 * i + 1] - t[2 * i]) / 1e6);
        for (const v of t) marks.push(Number(v - t[0]));
        perMs = 1e6;
        read.unmap();
        [querySet, resolve, read].forEach(o => o.destroy());
      } else {
        for (let i = 0; i < runs; i++) {
          const e = device.createCommandEncoder();
          chain.encode(e, source, 'texture', view, shownAt);
          const t0 = performance.now();
          device.queue.submit([e.finish()]);
          await device.queue.onSubmittedWorkDone();
          const t1 = performance.now();
          out.push(t1 - t0);
          marks.push(t0, t1);
        }
      }
    } finally {
      frame.destroy();
      target.destroy();
    }
    const valid = out.filter(v => Number.isFinite(v) && v > 0).sort((a, b) => a - b);
    if (valid.length) return valid[Math.floor(valid.length / 2)];
    marks.sort((a, b) => a - b);
    const steps = marks.map((v, i) => v - marks[i - 1]).filter(d => d > 0);
    return steps.length ? Math.min(...steps) / perMs : 1e-6;
  }

  return {open, create, time, programs, guarded, stagePlanes};
})();
