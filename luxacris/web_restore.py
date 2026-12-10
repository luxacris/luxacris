# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""The Restore WGSL for the browser (edge-extension/processing/restore.js).

The player's Restore passes (the plain path, luxacris/rca/glsl.py: the text the player's shader file
holds for every pass), translated to WGSL by luxacris.web_glsl, one compute module per pass: the luma
net, then the chroma net, with the player's weights, fp16-packed feature maps and
strength conditioning. Only the glue differs, as it does between mpv and the browser: the planes
are storage buffers in the extension's code units (8-bit codes scaled by 2^(bits-8)), the plane
sizes and the strength (the preset's SDR rca_sigma) are uniforms, and the restored luma that the
chroma net reads is the luma output buffer (in the player, the copy RCA Y guide saves).

`script(gen)` returns the file's text; `gen` is the player's Restore package (luxacris.rca), passed in
by luxacris.browser_shaders. When a pass cannot be translated (luxacris.web_glsl.Untranslatable), the
script it returns keeps Restore off in the browser and says why (its `available` gives the reason
key 'not-translated', edge-extension/processing/logic.js OFF); nothing else
stands in for it.
"""
import json

from . import web_glsl

HEADER = '// SPDX-' 'License-Identifier: Apache-2.0\n// Copyright 2026 The Lux Acris authors\n'

PRELUDE = '''struct U { img: vec2i, imgc: vec2i, s8: f32, sigma: f32 }
@group(0) @binding(0) var<uniform> rst: U;
@group(0) @binding(1) var<storage, read_write> FA: array<vec4u>;
@group(0) @binding(2) var<storage, read_write> FB: array<vec4u>;
@group(0) @binding(3) var<storage, read> srcY: array<f32>;
@group(0) @binding(4) var<storage, read> srcC: array<f32>;
@group(0) @binding(5) var<storage, read_write> dstY: array<f32>;
@group(0) @binding(6) var<storage, read_write> dstC: array<f32>;
fn LOADPIX(q: vec2i) -> f32 { return srcY[q.y * rst.img.x + q.x] / rst.s8; }
fn LOADY(q: vec2i) -> f32 { return dstY[q.y * rst.img.x + q.x] / rst.s8; }
fn STOREPIX(p: vec2i, v: f32) { dstY[p.y * rst.img.x + p.x] = v * rst.s8; }
fn LOADC(q: vec2i) -> vec2f {
  let i = q.y * rst.imgc.x + q.x;
  return vec2f(srcC[i], srcC[i + rst.imgc.x * rst.imgc.y]) / rst.s8;
}
fn STOREC(p: vec2i, v: vec2f) {
  let i = p.y * rst.imgc.x + p.x;
  dstC[i] = v.x * rst.s8;
  dstC[i + rst.imgc.x * rst.imgc.y] = v.y * rst.s8;
}
'''
# The player's glue macros per plane (luxacris.rca.shader.glue / glue_c), as the prelude's uniforms.
# The browser's planes are the picture itself: no decoder padding (HOOKED_size is the plane).
GLUE = {'Y': {'IMG': 'rst.img', 'HOOKED_size': 'rst.img', 'SIGMA': 'rst.sigma'},
        'C': {'IMG': 'rst.imgc', 'IMGY': 'rst.img', 'HOOKED_size': 'rst.imgc', 'SIGMA': 'rst.sigma'}}
# The prelude's functions and buffers each plane's passes may use: the player's glue functions for
# the plane (LOADPIX and STOREPIX for luma; LOADC, LOADY and STOREC for chroma) and the feature maps.
NAMES = {'Y': ('LOADPIX', 'STOREPIX', 'FA', 'FB'), 'C': ('LOADC', 'LOADY', 'STOREC', 'FA', 'FB')}
# The prelude's other names, which no pass may mention.
RESERVED = ('U', 'rst', 'srcY', 'srcC', 'dstY', 'dstC')
# The keys of the player's plan entries the translation knows (luxacris.rca.glsl.plan); any other
# (threads, block, weights in buffers, ...) changes the dispatch or the bindings: Restore stays off.
PLAN_KEYS = {'name', 'src', 'groups'}


def nets(gen):
    """[(plane, weights)] in the player's order: luma, then chroma."""
    return [('Y', gen.shader.load_weights(gen.shader.LUMA_NET)), ('C', gen.shader.load_weights(gen.shader.CHROMA_NET))]


def player_passes(gen):
    """[(plane, name, GLSL)]: the player's plain passes, as its shader file holds them (the
    size-independent text, luxacris.rca.shader.generate). Raises web_glsl.Untranslatable when a plan
    entry has a key the browser does not run (PLAN_KEYS) or a dispatch grid other than the
    browser's: ceil(ceil(plane size / r) / TW) workgroups of TW x TW threads (the player's
    default, luxacris.rca.shader.plane_hooks)."""
    w, h = gen.shader.BUCKETS[0]
    out = []
    for plane, d in nets(gen):
        pw, ph = (w, h) if plane == 'Y' else (-(-w // 2), -(-h // 2))
        plan, _, _ = gen.glsl.plan(d, pw, ph, dynamic=True)
        grid = tuple(-(-(-(-n // d['r'])) // gen.glsl.TW) for n in (pw, ph))
        for p in plan:
            if set(p) != PLAN_KEYS:
                raise web_glsl.Untranslatable(f'Restore {plane} {p.get("name")}: a plan entry with '
                                              f'{", ".join(sorted(set(p) ^ PLAN_KEYS))}')
            if tuple(p['groups']) != grid:
                raise web_glsl.Untranslatable(f'Restore {plane} {p["name"]}: {tuple(p["groups"])} workgroups '
                                              f'for {pw}x{ph}, the browser dispatches {grid}')
            out.append((plane, p['name'], p['src']))
    return out


def translate(src, plane):
    """One pass of the player's Restore GLSL for plane 'Y' or 'C' as a WGSL module (with PRELUDE);
    raises web_glsl.Untranslatable."""
    return PRELUDE + web_glsl.translate(src, GLUE[plane], NAMES[plane], RESERVED)


def passes(gen):
    """[(name, plane, WGSL module)] in order; raises web_glsl.Untranslatable."""
    out = []
    for plane, name, src in player_passes(gen):
        try:
            out.append((f'{plane} {name}', plane, translate(src, plane)))
        except web_glsl.Untranslatable as e:
            raise web_glsl.Untranslatable(f'Restore {plane} {name}: {e}') from None
    return out


def presets(gen):
    """preset -> the strength the browser runs it at (the player's SDR rca_sigma)."""
    return {p: float(v['sdr']) for p, v in gen.shader.PRESETS.items()}


def layout(gen):
    """plane -> [cell size r, channels C] of its net (the dispatch and the feature maps)."""
    return {plane: [d['r'], d['C']] for plane, d in nets(gen)}


HOST = r'''
globalThis.LuxAcrisRestore = (() => {
  const PASSES = @PASSES@;
  const PRESETS = @PRESETS@;
  const NETS = @NETS@, TW = @TW@, UNTRANSLATED = @UNTRANSLATED@;
  const compiled = new WeakMap();
  function pipelines(device) {
    let p = compiled.get(device);
    if (p) return p;
    const entry = (binding, type) => ({binding, visibility: GPUShaderStage.COMPUTE, buffer: {type}});
    const layout = device.createBindGroupLayout({entries: [entry(0, 'uniform'), entry(1, 'storage'),
      entry(2, 'storage'), entry(3, 'read-only-storage'), entry(4, 'read-only-storage'), entry(5, 'storage'),
      entry(6, 'storage')]});
    const pipelineLayout = device.createPipelineLayout({bindGroupLayouts: [layout]});
    const ready = Promise.all(PASSES.map(([name, plane, code]) => device.createComputePipelineAsync({
      layout: pipelineLayout, compute: {module: device.createShaderModule({code, label: name}), entryPoint: 'main'}})));
    p = {layout, ready};
    compiled.set(device, p);
    return p;
  }
  // The bytes of each of Restore's two feature maps on these planes.
  function featureBytes(planes) {
    return Math.max(...planes.map(p => {
      const [r, c] = NETS[p.components === 1 ? 'Y' : 'C'];
      return Math.ceil(p.width / r) * Math.ceil(p.height / r) * c * 2;
    }));
  }
  // Why Restore cannot run on this video here, or null: its feature maps must fit the device's storage
  // buffer binding (WebGPU's smallest when no device is given); frame time and memory are the gate's.
  function available(gpu, video) {
    if (UNTRANSLATED) return 'not-translated';
    const limit = gpu?.device?.limits?.maxStorageBufferBindingSize ?? 134217728;
    return featureBytes(video.planes) > limit ? 'too-large' : null;
  }
  // `form` 'luma': Restore luma only (Fit to this GPU's lighter step), the luma net alone; the chroma stays as read.
  async function create(device, planes, preset, bits, gpu, form = null) {
    if (!Object.hasOwn(PRESETS, preset)) throw Object.assign(new Error('unsupported'), {reason: 'unsupported'});
    const shared = pipelines(device);
    const pipes = await shared.ready;
    const luma = planes.find(p => p.components === 1), chroma = planes.find(p => p.components === 2);
    const size = {Y: [luma.width, luma.height], C: [chroma.width, chroma.height]};
    const storage = GPUBufferUsage.STORAGE;
    const features = featureBytes(planes);
    const fa = device.createBuffer({size: features, usage: storage});
    const fb = device.createBuffer({size: features, usage: storage});
    const ub = new ArrayBuffer(32), ui = new Int32Array(ub), uf = new Float32Array(ub);
    ui.set([...size.Y, ...size.C]);
    uf[4] = 2 ** (bits - 8);
    uf[5] = PRESETS[preset];
    const uniform = device.createBuffer({size: 32, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
    device.queue.writeBuffer(uniform, 0, ub);
    const groups = Object.fromEntries(Object.entries(NETS).map(([plane, [r]]) =>
      [plane, size[plane].map(n => Math.ceil(Math.ceil(n / r) / TW))]));
    const bind = new Map();
    function group(inputs, outputs) {
      const [iy, ic] = [inputs[luma.index], inputs[chroma.index]];
      const [oy, oc] = [outputs[luma.index], outputs[chroma.index]];
      const key = [iy, ic, oy, oc].map(b => b.label).join('>');
      let g = bind.get(key);
      if (!g) {
        g = device.createBindGroup({layout: shared.layout, entries: [uniform, fa, fb, iy, ic, oy, oc]
          .map((buffer, binding) => ({binding, resource: {buffer}}))});
        bind.set(key, g);
      }
      return g;
    }
    const lumaOnly = form === 'luma';
    const run = PASSES.map(([, plane], k) => [plane, pipes[k]]).filter(([plane]) => !lumaOnly || plane === 'Y');
    return {
      lumaOnly,
      encode(pass, inputs, outputs) {
        pass.setBindGroup(0, group(inputs, outputs));
        for (const [plane, pipe] of run) {
          pass.setPipeline(pipe);
          pass.dispatchWorkgroups(...groups[plane]);
        }
      },
      destroy() { [fa, fb, uniform].forEach(b => b.destroy()); bind.clear(); },
    };
  }
  return {create, available, presets: Object.keys(PRESETS), warm: device => pipelines(device).ready};
})();
'''


def untranslated(gen):
    """Why the player's passes cannot be translated (Restore is then off in the browser), or None."""
    try:
        passes(gen)
    except web_glsl.Untranslatable as e:
        return str(e)
    return None


def script(gen):
    """The text of edge-extension/processing/restore.js."""
    try:
        ps, why = [[name, plane, module] for name, plane, module in passes(gen)], None
    except web_glsl.Untranslatable as e:
        ps, why = [], str(e)
    host =(HOST.replace('@PASSES@', json.dumps(ps, separators=(',', ':')))
            .replace('@PRESETS@', json.dumps(presets(gen))).replace('@NETS@', json.dumps(layout(gen)))
            .replace('@TW@', str(gen.glsl.TW))
            .replace('@UNTRANSLATED@', json.dumps(why)))
    return HEADER + host
