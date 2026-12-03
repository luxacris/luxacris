# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""The Sharpen WGSL for the browser (edge-extension/processing/sharpen.js).

The player's Sharpen pass (luxacris/sharpen.py: the shader its OUTPUT hook holds for an SDR output,
one per strength) translated to WGSL by luxacris.web_glsl, one compute module per strength. In the
page it runs where the player's runs: on the picture as shown (after the levels), at the size the
canvas has in device pixels, on its SDR signal (the browser processes no HDR video). Only the glue
differs, as it does between mpv and the browser: mpv's read of the hooked texture (`texelFetch` of
HOOKED_raw times HOOKED_mul) is a read of the chain's shown picture, its image store a store into
the chain's sharpened picture (both rgba16float textures), and HOOKED_size the picture's size, a
uniform. `script(gen)` returns the file's text; `gen` is the player's Sharpen module
(luxacris.sharpen), passed in by luxacris.browser_shaders. When the pass cannot be translated
(luxacris.web_glsl.Untranslatable), the script it returns keeps Sharpen off in the browser and says
why (its `available` gives the reason key 'not-translated', edge-extension/processing/logic.js OFF);
nothing else stands in for it.
"""
import json
import re

from . import web_glsl

HEADER = '// SPDX-' 'License-Identifier: Apache-2.0\n// Copyright 2026 The Lux Acris authors\n'
# The output signal the browser's pass is made for: the page's picture is SDR (HDR video stays off).
TRC = 'sdr'
PRELUDE = '''struct U { size: vec2i }
@group(0) @binding(0) var<uniform> shp: U;
@group(0) @binding(1) var pic: texture_2d<f32>;
@group(0) @binding(2) var dst: texture_storage_2d<rgba16float, write>;
fn LOADRAW(q: vec2i) -> vec4f { return textureLoad(pic, q, 0); }
fn STORE(p: vec2i, v: vec4f) { textureStore(dst, p, v); }
'''
# mpv's glue around the pass (the one bound texture, HOOKED; the one image, out_image), as the prelude's.
GLUE = {'HOOKED_size': 'vec2f(shp.size)', 'HOOKED_mul': '1.0', 'texelFetch(t, q, l)': 'LOADRAW(q)',
        'imageStore(i, p, v)': 'STORE(p, v)'}
NAMES = ('LOADRAW', 'STORE')
RESERVED = ('U', 'shp', 'pic', 'dst')
# The mpv directives the glue was written for; any other (WHEN, SAVE, WIDTH, HEIGHT, COMPONENTS, OFFSET,
# another HOOK) changes what the pass means in mpv, so the browser's could not follow.
DIRECTIVES = ('HOOK', 'BIND', 'DESC', 'COMPUTE')


def _calls(code, name):
    """The argument lists of each call of `name` in `code`, split at the call's own commas."""
    out = []
    for m in re.finditer(r'\b' + name + r'\s*\(', code):
        depth, i, args, start = 1, m.end(), [], m.end()
        while depth and i < len(code):
            c = code[i]
            if c in '([':
                depth += 1
            elif c in ')]':
                depth -= 1
            elif c == ',' and depth == 1:
                args.append(code[start:i].strip())
                start = i + 1
            i += 1
        args.append(code[start:i - 1].strip())
        out.append(args)
    return out


def player_pass(gen, strength):
    """The player's pass for `strength` on an SDR output: (its GLSL as a compute shader with a
    `layout` and `void main()`, its workgroup size). Raises web_glsl.Untranslatable where the
    browser's glue does not hold: a directive other than DIRECTIVES, a hook other than OUTPUT,
    another bound texture or image, a texelFetch of another level, a block of other than one
    thread per pixel, not exactly one `void hook()`."""
    src = gen.generate(trc=TRC, name=strength, **gen.preset(strength))
    # mpv reads a directive after the line's leading blanks too.
    directives = re.findall(r'^[ \t]*//!(\S+)[ \t]*(.*?)[ \t]*$', src, re.M)
    other = sorted({d for d, _ in directives} - set(DIRECTIVES))
    if other:
        raise web_glsl.Untranslatable(f'Sharpen {strength}: the directive {", ".join("//!" + d for d in other)}')
    hooks = [v for d, v in directives if d == 'HOOK']
    if hooks != ['OUTPUT']:
        raise web_glsl.Untranslatable(f'Sharpen {strength}: hooks {", ".join(hooks) or "nothing"}, not OUTPUT alone')
    binds = re.findall(r'^[ \t]*//!BIND\s+(\S+)', src, re.M)
    if binds != ['HOOKED']:
        raise web_glsl.Untranslatable(f'Sharpen {strength}: binds {", ".join(binds) or "nothing"}, not HOOKED alone')
    m = re.search(r'^[ \t]*//!COMPUTE\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$', src, re.M)
    if not m or (m[1], m[2]) != (m[3], m[4]):
        raise web_glsl.Untranslatable(f'Sharpen {strength}: a compute block other than one thread per pixel')
    # The checks below read the code as the translation does: its macros expanded (one could rename texelFetch).
    try:
        code = web_glsl._preprocess(src, {})
    except web_glsl.Untranslatable as e:
        raise web_glsl.Untranslatable(f'Sharpen {strength}: {e}') from None
    reads = set(re.findall(r'\btexelFetch\(\s*(\w+)', code)) | set(re.findall(r'\b(\w+)_(?:raw|tex|pos|pt)\b', code))
    if reads - {'HOOKED_raw', 'HOOKED'}:
        raise web_glsl.Untranslatable(f'Sharpen {strength}: reads {", ".join(sorted(reads))}')
    if any(len(a) != 3 or a[2] != '0' for a in _calls(code, 'texelFetch')):
        raise web_glsl.Untranslatable(f'Sharpen {strength}: a texelFetch of a level other than 0')
    if set(re.findall(r'\bimageStore\(\s*(\w+)', code)) != {'out_image'} or re.search(r'\bimage(?:Load|Size)\b', code):
        raise web_glsl.Untranslatable(f'Sharpen {strength}: an image access other than its store into out_image')
    if len(re.findall(r'\bvoid\s+hook\(\)', code)) != 1:
        raise web_glsl.Untranslatable(f'Sharpen {strength}: no single void hook()')
    size = (int(m[3]), int(m[4]))
    layout = f'layout(local_size_x = {size[0]}, local_size_y = {size[1]}) in;\n'
    return layout + re.sub(r'\bvoid\s+hook\(\)', 'void main()', src), size


def passes(gen):
    """{strength: WGSL module} for every strength (the player's STRENGTHS) and the workgroup size;
    raises web_glsl.Untranslatable."""
    out, size = {}, None
    for strength in gen.STRENGTHS:
        src, size = player_pass(gen, strength)
        try:
            out[strength] = PRELUDE + web_glsl.translate(src, GLUE, NAMES, RESERVED)
        except web_glsl.Untranslatable as e:
            raise web_glsl.Untranslatable(f'Sharpen {strength}: {e}') from None
    return out, size


HOST = r'''
globalThis.LuxAcrisSharpen = (() => {
  const PASSES = @PASSES@;
  const BLOCK = @BLOCK@, UNTRANSLATED = @UNTRANSLATED@;
  const compiled = new WeakMap();
  // The pipeline of one strength, made once per device.
  function pipeline(device, strength) {
    let p = compiled.get(device);
    if (!p) {
      const layout = device.createBindGroupLayout({entries: [
        {binding: 0, visibility: GPUShaderStage.COMPUTE, buffer: {type: 'uniform'}},
        {binding: 1, visibility: GPUShaderStage.COMPUTE, texture: {sampleType: 'unfilterable-float'}},
        {binding: 2, visibility: GPUShaderStage.COMPUTE, storageTexture: {access: 'write-only', format: 'rgba16float'}}]});
      p = {layout, pipelineLayout: device.createPipelineLayout({bindGroupLayouts: [layout]}), ready: {}};
      compiled.set(device, p);
    }
    p.ready[strength] ??= device.createComputePipelineAsync({layout: p.pipelineLayout,
      compute: {module: device.createShaderModule({code: PASSES[strength], label: `sharpen ${strength}`}), entryPoint: 'main'}});
    return p;
  }
  // Why Sharpen cannot run for this video here, or null.
  function available() {
    return UNTRANSLATED ? 'not-translated' : null;
  }
  // An output stage: it works on the picture as shown, after the levels, not on the planes.
  async function create(device, planes, strength) {
    if (!(strength in PASSES)) throw Object.assign(new Error('unsupported'), {reason: 'unsupported'});
    const shared = pipeline(device, strength);
    const pipe = await shared.ready[strength];
    const uniform = device.createBuffer({size: 16, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
    let last = '';
    return {
      shown: true,
      // Sharpens `input` (a texture view of the shown picture, w x h) into `output` (a storage view of the same size).
      encode(pass, input, output, w, h) {
        if (`${w}x${h}` !== last) { device.queue.writeBuffer(uniform, 0, new Int32Array([w, h, 0, 0])); last = `${w}x${h}`; }
        pass.setPipeline(pipe);
        pass.setBindGroup(0, device.createBindGroup({layout: shared.layout, entries: [
          {binding: 0, resource: {buffer: uniform}}, {binding: 1, resource: input}, {binding: 2, resource: output}]}));
        pass.dispatchWorkgroups(Math.ceil(w / BLOCK[0]), Math.ceil(h / BLOCK[1]));
      },
      destroy() { uniform.destroy(); },
    };
  }
  return {create, available, strengths: Object.keys(PASSES)};
})();
'''


def untranslated(gen):
    """Why the player's pass cannot be translated (Sharpen is then off in the browser), or None."""
    try:
        passes(gen)
    except web_glsl.Untranslatable as e:
        return str(e)
    return None


def script(gen):
    """The text of edge-extension/processing/sharpen.js."""
    try:
        (modules, size), why = passes(gen), None
    except web_glsl.Untranslatable as e:
        (modules, size), why = ({}, None), str(e)
    host = (HOST.replace('@PASSES@', json.dumps(modules, separators=(',', ':')))
            .replace('@BLOCK@', json.dumps(list(size or (16, 16))))
            .replace('@UNTRANSLATED@', json.dumps(why)))
    return HEADER + host
