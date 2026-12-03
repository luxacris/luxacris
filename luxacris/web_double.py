# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""The Double WGSL for the browser (edge-extension/processing/double.js).

The player's Double passes (the clean model's plain path, luxacris/doubler/glsl.py) translated to
WGSL by luxacris.web_glsl, one compute module per pass (shared with Restore, luxacris.web_restore). The
translation maps the small GLSL subset the player's generators emit and fails on anything else, so
a new construct in the generator stops the build instead of producing wrong code. `script(gen)`
returns the file's text; `gen` is the player's Double package (luxacris.doubler), passed in by
luxacris.browser_shaders.

The passes read the source luma (8-bit-equivalent codes = plane codes / 2^(bits-8)) and write the
doubled luma plane at twice the size, in the same units as the input.
"""
import json

from . import web_glsl

HEADER = '// SPDX-' 'License-Identifier: Apache-2.0\n// Copyright 2026 The Lux Acris authors\n'
MODEL = 'clean'
# The page shows Double above this enlargement. Not the player's ACTIVATE (1.6, its scaling policy):
# the policy gives 1.2-1.6x to Upscale, which the browser does not have; there
# the alternative is the browser's own scaling, so Double keeps its own gate (docs/dev/browser-processing.md).
ACTIVATE = 1.2

PRELUDE = '''struct U { img: vec2i, s8: f32, r0: f32 }
@group(0) @binding(0) var<uniform> dbl: U;
@group(0) @binding(1) var<storage, read_write> FA: array<vec4u>;
@group(0) @binding(2) var<storage, read_write> FB: array<vec4u>;
@group(0) @binding(3) var<storage, read> srcY: array<f32>;
@group(0) @binding(4) var<storage, read_write> dstY: array<f32>;
fn LOADPIX(q: vec2i) -> f32 { return srcY[q.y * dbl.img.x + q.x] / dbl.s8; }
fn STOREPIX(p: vec2i, v: f32) { dstY[p.y * 2 * dbl.img.x + p.x] = v * dbl.s8; }
'''
# The player's glue macro for the pass (luxacris.doubler.shader), as the prelude's uniform.
GLUE = {'IMG': 'dbl.img'}
# The prelude's functions and buffers the passes may use, and its other names, which they may not.
NAMES = ('LOADPIX', 'STOREPIX', 'FA', 'FB')
RESERVED = ('U', 'dbl', 'srcY', 'dstY')


def translate(src):
    """One pass of the player's Double GLSL as a WGSL module body (without PRELUDE);
    raises web_glsl.Untranslatable (a ValueError) on a construct it does not express."""
    return web_glsl.translate(src, GLUE, NAMES, RESERVED)



def passes(gen):
    """[(name, WGSL module)] of the clean model's plain path, in order."""
    d = gen.load_weights(gen.MODELS[MODEL])
    plan, _ = gen.shader.plan(d, 64, 64, mma=False)
    out = []
    for p in plan:
        if p.get('wbuf') or p.get('sbuf'):
            raise ValueError(f'{p["name"]}: weights in buffers are not ported')
        out.append((p['name'], PRELUDE + translate(p['src'])))
    return out


def channels(gen):
    """Stored channels of FA and FB per pixel."""
    d = gen.load_weights(gen.MODELS[MODEL])
    ch, fc = gen.glsl.buffer_channels(d)
    if fc:
        raise ValueError('the separable (FC) layout is not ported')
    return ch


HOST = r'''
globalThis.LuxAcrisDouble = (() => {
  const PASSES = @PASSES@;
  const CHANNELS = @CHANNELS@, TW = 8, ACTIVATE = @ACTIVATE@;
  const compiled = new WeakMap();
  function pipelines(device) {
    let p = compiled.get(device);
    if (p) return p;
    const entry = (binding, type) => ({binding, visibility: GPUShaderStage.COMPUTE, buffer: {type}});
    const layout = device.createBindGroupLayout({entries: [entry(0, 'uniform'), entry(1, 'storage'),
      entry(2, 'storage'), entry(3, 'read-only-storage'), entry(4, 'storage')]});
    const pipelineLayout = device.createPipelineLayout({bindGroupLayouts: [layout]});
    const ready = Promise.all(PASSES.map(([name, code]) => device.createComputePipelineAsync({layout: pipelineLayout,
      compute: {module: device.createShaderModule({code, label: name}), entryPoint: 'main'}})));
    p = {layout, ready};
    compiled.set(device, p);
    return p;
  }
  // Why Double cannot run for this video here, or null. Its feature maps must fit one storage
  // buffer binding of the device. video.shown: the size the page shows it at (device pixels);
  // Double runs only when that is more than ACTIVATE times the source on both axes.
  function available(gpu, video) {
    const bytes = video.width * video.height * CHANNELS * 2;
    const limit = gpu?.device?.limits?.maxStorageBufferBindingSize ?? 134217728;
    if (bytes > limit) return 'double-too-large';
    if (!video.shown || !(video.shown[0] > video.width * ACTIVATE && video.shown[1] > video.height * ACTIVATE))
      return 'not-enlarged';
    return null;
  }
  async function create(device, planes, preset, bits) {
    const shared = pipelines(device);
    const pipes = await shared.ready;
    const luma = planes.find(p => p.components === 1);
    const w = luma.width, h = luma.height;
    const storage = GPUBufferUsage.STORAGE;
    const fa = device.createBuffer({size: w * h * CHANNELS * 2, usage: storage});
    const fb = device.createBuffer({size: w * h * CHANNELS * 2, usage: storage});
    const doubled = device.createBuffer({size: 4 * w * h * 4, usage: storage | GPUBufferUsage.COPY_SRC, label: 'y2'});
    const ub = new ArrayBuffer(16), ui = new Int32Array(ub), uf = new Float32Array(ub);
    ui.set([w, h]);
    uf[2] = 2 ** (bits - 8);
    const uniform = device.createBuffer({size: 16, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
    device.queue.writeBuffer(uniform, 0, ub);
    const groups = [Math.ceil(w / TW), Math.ceil(h / TW)];
    const bind = new Map();
    function group(input) {
      let g = bind.get(input.label);
      if (!g) {
        g = device.createBindGroup({layout: shared.layout, entries: [uniform, fa, fb, input, doubled]
          .map((buffer, binding) => ({binding, resource: {buffer}}))});
        bind.set(input.label, g);
      }
      return g;
    }
    return {
      doubles: true,
      output: doubled,
      // Reads the luma of `inputs`; the doubled luma goes to `output`, the chroma stays where it was.
      encode(pass, inputs) {
        pass.setBindGroup(0, group(inputs[luma.index]));
        for (const pipe of pipes) { pass.setPipeline(pipe); pass.dispatchWorkgroups(...groups); }
      },
      destroy() { [fa, fb, doubled, uniform].forEach(b => b.destroy()); bind.clear(); },
    };
  }
  return {create, available, warm: device => pipelines(device).ready};
})();
'''


def script(gen):
    """The text of edge-extension/processing/double.js."""
    ps = [[name, module] for name, module in passes(gen)]
    host = (HOST.replace('@CHANNELS@', str(channels(gen))).replace('@ACTIVATE@', repr(float(ACTIVATE)))
            .replace('@PASSES@', json.dumps(ps, separators=(',', ':'))))
    return HEADER + host
