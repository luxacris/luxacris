# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Upscale and Downscale for the browser (edge-extension/processing/upscale.js, downscale.js).

Each script holds the player's own shader (luxacris.upscale as the player makes it for Vulkan,
luxacris.downscale for the page's sRGB signal) with every pass translated to WGSL by
luxacris.web_glsl, and runs the passes as the player's renderer runs a user shader: a pass runs when
its condition (WHEN) holds, at the size its WIDTH and HEIGHT give, both read in single precision as
the renderer reads them; it reads the picture (HOOKED), what an earlier pass saved (SAVE) and the
shader's tables (TEXTURE), and a pass that saves nothing gives the picture the next pass reads. Only
the glue differs, as it does between mpv and the browser: mpv's reads of a bound texture are reads
of a texture of the script's, its image store a store into one (rgba16float, as the renderer's), a
pass without COMPUTE runs as a compute pass of one thread per pixel. `script(gen)` returns the
file's text; `gen` is the player's module, passed in by luxacris.browser_shaders. When a pass cannot
be translated (luxacris.web_glsl.Untranslatable: a construct, directive, size expression or texture
the glue does not hold), the script it returns keeps the scaler off in the browser and says why
(its `available` gives the reason key 'not-translated', edge-extension/processing/logic.js OFF);
nothing else stands in for it.
"""
import json
import re

from . import web_glsl

HEADER = '// SPDX-' 'License-Identifier: GPL-3.0-only\n// Copyright 2026 The Lux Acris authors\n'
# The player's shader the page runs: Upscale as made for Vulkan, Downscale for an sRGB signal.
API = 'vulkan'
TRC = 'srgb'
# What a pass may say (mpv's other directives change what it means in ways the script does not follow).
DIRECTIVES = ('HOOK', 'BIND', 'SAVE', 'DESC', 'WIDTH', 'HEIGHT', 'WHEN', 'COMPUTE', 'COMPONENTS')
TEXTURE_DIRECTIVES = ('TEXTURE', 'SIZE', 'FORMAT', 'FILTER', 'BORDER')
# The values of these directives the page holds as mpv means them (its pass outputs have four components, its
# tables are read texel by texel); another value is refused.
VALUES = {'COMPONENTS': ('4',), 'FILTER': ('NEAREST',), 'BORDER': ('CLAMP',)}
# A table's format -> (WebGPU's, bytes per texel).
FORMATS = {'r32f': ('r32float', 4), 'rgba32f': ('rgba32float', 16)}
# The operators of a size or condition (reverse Polish) -> how many values each takes.
OPERATORS = {'!': 1, '+': 2, '-': 2, '*': 2, '/': 2, '%': 2, '<': 2, '>': 2, '=': 2}
# mpv's glue for every pass: the target's size (a uniform), the store into the pass's output.
GLUE = {'target_size': 'pgu', 'texelFetch(t, q, l)': 'textureLoad(t, q, l)',
        'textureGather(t, p, c)': 'pgg(t, p, c)', 'imageStore(i, p, v)': 'textureStore(pgo, p, v)',
        'imageSize(i)': 'vec2i(textureDimensions(pgo))'}
# mpv's names for a texture `b` a pass binds (not a table) -> the page's, `t` its binding.
BOUND = {'{b}_raw': '{t}', '{b}_size': 'vec2f(textureDimensions({t}))',
         '{b}_pt': '(1.0 / vec2f(textureDimensions({t})))', '{b}_mul': '1.0'}
# A pass without COMPUTE: one thread per output pixel in blocks of FRAGMENT_BLOCK, HOOKED_pos at the pixel's centre.
FRAGMENT_BLOCK = (8, 8)
FRAGMENT = '''
layout(local_size_x = @X@, local_size_y = @Y@) in;
void main()
{
    ivec2 pgq = ivec2(gl_GlobalInvocationID.xy);
    if (all(lessThan(pgq, imageSize(out_image))))
        imageStore(out_image, pgq, hook((vec2(pgq) + 0.5) / vec2(imageSize(out_image))));
}
'''
GATHER = ('fn pgg(t: texture_2d<f32>, p: vec2f, c: i32) -> vec4f {\n'
          '  if (c == 1) { return textureGather(1, t, pgs, p); }\n'
          '  if (c == 2) { return textureGather(2, t, pgs, p); }\n'
          '  if (c == 3) { return textureGather(3, t, pgs, p); }\n'
          '  return textureGather(0, t, pgs, p);\n}\n')


def _upscale(gen):
    return gen.__name__.endswith('.upscale')


def player_text(gen):
    """The player's shader the page runs."""
    return gen.generate(api=API) if _upscale(gen) else gen.generate(TRC)


def blocks(text):
    """The shader's blocks as mpv reads them: [(directives [(name, value)], body)], a block's
    directives the `//!` lines before its body (mpv reads a directive after leading blanks too)."""
    out, body = [], True
    for line in text.split('\n'):
        m = re.fullmatch(r'[ \t]*//!(\S+)[ \t]*(.*?)[ \t]*', line)
        if m:
            if body:
                out.append(([], []))
            body = False
            out[-1][0].append((m[1], m[2]))
        elif out:
            body = True
            out[-1][1].append(line)
        elif line.strip() and not line.strip().startswith('//'):
            raise web_glsl.Untranslatable(f'code before the first pass: {line.strip()[:120]}')
    return [(d, '\n'.join(b)) for d, b in out]


def expression(text, what):
    """A size or condition (mpv's reverse Polish) as its tokens; raises Untranslatable on a size other
    than HOOKED's or OUTPUT's (NAME.w, NAME.h), another token, or a stack that does not end with one
    value."""
    out, depth = [], 0
    for t in text.split():
        if re.fullmatch(r'(?:HOOKED|OUTPUT)\.[wh]|\d+(?:\.\d+)?', t):
            out.append(t)
            depth += 1
        elif t in OPERATORS and depth >= OPERATORS[t]:
            out.append(t)
            depth -= OPERATORS[t] - 1
        else:
            raise web_glsl.Untranslatable(f'{what} {text}: {t}')
    if depth != 1:
        raise web_glsl.Untranslatable(f'{what} {text}')
    return out


def refuse_values(directives, what):
    """Raises Untranslatable on a directive of VALUES with another value."""
    for name, value in directives:
        if name in VALUES and value not in VALUES[name]:
            raise web_glsl.Untranslatable(f'{what}//!{name} {value}')


def table(directives, data):
    """A TEXTURE block as {name: {size, format, data (hex)}}; one-dimensional, of FORMATS."""
    d = dict(directives)
    other = sorted({k for k, _ in directives} - set(TEXTURE_DIRECTIVES))
    if other or len(d) != len(directives):
        raise web_glsl.Untranslatable(f'texture {d.get("TEXTURE")}: the directive //!{(other or ["SIZE"])[0]}')
    refuse_values(directives, f'texture {d["TEXTURE"]}: ')
    if not re.fullmatch(r'\d+', d.get('SIZE', '')) or d.get('FORMAT') not in FORMATS:
        raise web_glsl.Untranslatable(f'texture {d["TEXTURE"]}: size {d.get("SIZE")}, format {d.get("FORMAT")}')
    data = re.sub(r'\s', '', data)
    if not re.fullmatch(r'[0-9a-f]*', data) or len(data) != int(d['SIZE']) * FORMATS[d['FORMAT']][1] * 2:
        raise web_glsl.Untranslatable(f'texture {d["TEXTURE"]}: data of another size')
    return {d['TEXTURE']: {'size': int(d['SIZE']), 'format': FORMATS[d['FORMAT']][0], 'data': data}}


def prelude(binds, tables):
    """The WGSL a pass's translation reads: the target's size, its output, a sampler for gathers,
    and its bound textures in BIND's order."""
    lines = ['@group(0) @binding(0) var<uniform> pgu: vec2f;',
             '@group(0) @binding(1) var pgo: texture_storage_2d<rgba16float, write>;',
             '@group(0) @binding(2) var pgs: sampler;']
    lines += [f'@group(0) @binding({3 + k}) var pgk{k}: texture_{"1d" if b in tables else "2d"}<f32>;'
              for k, b in enumerate(binds)]
    return '\n'.join(lines) + '\n' + GATHER


def translate(directives, body, tables, saved):
    """One pass as {code (a WGSL module), when, width, height (tokens), block (pixels per workgroup),
    bind, save}; saved: the names earlier passes save."""
    other = sorted({k for k, _ in directives} - set(DIRECTIVES))
    if other:
        raise web_glsl.Untranslatable(f'the directive //!{other[0]}')
    refuse_values(directives, '')
    values = lambda name: [v for k, v in directives if k == name]  # noqa: E731
    if values('HOOK') != ['MAIN']:
        raise web_glsl.Untranslatable(f'hooks {", ".join(values("HOOK"))}, not MAIN alone')
    binds = values('BIND')
    for b in binds:
        if b != 'HOOKED' and b not in tables and b not in saved:
            raise web_glsl.Untranslatable(f'binds {b}, neither the picture, a table nor what a pass before saves')
    for name in ('SAVE', 'WIDTH', 'HEIGHT', 'WHEN', 'COMPUTE'):
        if len(values(name)) > 1:
            raise web_glsl.Untranslatable(f'two //!{name}')
    save = (values('SAVE') or [None])[0]
    if save in tables or save == 'HOOKED':
        raise web_glsl.Untranslatable(f'saves {save}')
    glue = dict(GLUE)
    for k, b in enumerate(binds):
        t = f'pgk{k}'
        if b in tables:
            glue[b] = t
        else:
            glue |= {k.format(b=b): v.format(t=t) for k, v in BOUND.items()}
    # WGSL has no `precise`: the compiler orders those few operations as it does every other.
    code = re.sub(r'\bprecise\s+', '', body)
    compute = values('COMPUTE')
    if compute:
        m = re.fullmatch(r'(\d+) (\d+)(?: (\d+) (\d+))?', ' '.join(compute[0].split()))
        if not m:
            raise web_glsl.Untranslatable(f'//!COMPUTE {compute[0]}')
        block, threads = (int(m[1]), int(m[2])), (int(m[3] or m[1]), int(m[4] or m[2]))
        if len(re.findall(r'\bvoid\s+hook\(\)', code)) != 1:
            raise web_glsl.Untranslatable('no single void hook()')
        src = (f'layout(local_size_x = {threads[0]}, local_size_y = {threads[1]}) in;\n' +
               re.sub(r'\bvoid\s+hook\(\)', 'void main()', code))
    else:
        block = FRAGMENT_BLOCK
        if len(re.findall(r'\bvec4\s+hook\(\)', code)) != 1:
            raise web_glsl.Untranslatable('no single vec4 hook()')
        src = ('#define HOOKED_pos pgp\n' + re.sub(r'\bvec4\s+hook\(\)', 'vec4 hook(vec2 pgp)', code) +
               FRAGMENT.replace('@X@', str(block[0])).replace('@Y@', str(block[1])))
    return {'code': prelude(binds, tables) + web_glsl.translate(src, glue),
            'when': expression((values('WHEN') or ['1'])[0], 'WHEN'),
            'width': expression((values('WIDTH') or ['HOOKED.w'])[0], 'WIDTH'),
            'height': expression((values('HEIGHT') or ['HOOKED.h'])[0], 'HEIGHT'),
            'block': list(block), 'bind': binds, 'save': save}


def passes(gen):
    """The player's shader as ([pass], {table}) for the script; raises web_glsl.Untranslatable."""
    name = 'Upscale' if _upscale(gen) else 'Downscale'
    tables = {}
    try:
        found = blocks(player_text(gen))
        for directives, body in found:
            if directives[0][0] == 'TEXTURE':
                tables |= table(directives, body)
    except web_glsl.Untranslatable as e:
        raise web_glsl.Untranslatable(f'{name}: {e}') from None
    out, saved = [], set()
    for directives, body in found:
        if directives[0][0] == 'TEXTURE':
            continue
        try:
            if directives[0][0] != 'HOOK':
                raise web_glsl.Untranslatable(f'the block //!{directives[0][0]}')
            out.append(translate(directives, body, tables, saved))
        except web_glsl.Untranslatable as e:
            raise web_glsl.Untranslatable(f'{name} pass {len(out) + 1}: {e}') from None
        if out[-1]['save']:
            saved.add(out[-1]['save'])
    if not out:
        raise web_glsl.Untranslatable(f'{name}: no pass')
    return out, tables


HOST = r'''
globalThis.LuxAcris@NAME@ = (() => {
  const PASSES = @PASSES@, TABLES = @TABLES@, UNTRANSLATED = @UNTRANSLATED@;
  const f = Math.fround;
  function value(tokens, sizes) {
    const s = [];
    for (const t of tokens) {
      if (t in sizes) s.push(sizes[t]);
      else if (t === '!') s.push(s.pop() ? 0 : 1);
      else if (!'+-*/%<>='.includes(t)) s.push(f(Number(t)));
      else {
        const b = s.pop(), a = s.pop();
        s.push(t === '=' ? +(Math.abs(f(a - b)) <= 1e-6 * Math.max(a, b)) : t === '<' ? +(a < b) : t === '>' ? +(a > b)
          : f(t === '+' ? a + b : t === '-' ? a - b : t === '*' ? a * b : t === '/' ? a / b : a % b));
      }
    }
    return s[0];
  }
  function plan(w, h, x, y) {
    let main = [w, h];
    const steps = [], saved = new Set();
    PASSES.forEach((p, i) => {
      const at = {'HOOKED.w': f(main[0]), 'HOOKED.h': f(main[1]), 'OUTPUT.w': f(x), 'OUTPUT.h': f(y)};
      if (!value(p.when, at)) return;
      const missing = p.bind.find(b => b !== 'HOOKED' && !(b in TABLES) && !saved.has(b));
      if (missing) throw new Error(`pass ${i + 1} reads ${missing}, which no pass before it made`);
      const size = [Math.round(value(p.width, at)), Math.round(value(p.height, at))];
      steps.push({pass: i, size});
      if (p.save) saved.add(p.save); else main = size;
    });
    return {steps, size: main};
  }
  const compiled = new WeakMap();
  function pipelines(device) {
    let s = compiled.get(device);
    if (s) return s;
    const tables = {};
    for (const [name, t] of Object.entries(TABLES)) {
      const texture = device.createTexture({dimension: '1d', size: [t.size], format: t.format,
        usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST});
      const bytes = new Uint8Array(t.data.length / 2);
      for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(t.data.substr(2 * i, 2), 16);
      device.queue.writeTexture({texture}, bytes, {bytesPerRow: bytes.length}, [t.size]);
      tables[name] = texture.createView({dimension: '1d'});
    }
    const layouts = PASSES.map(p => device.createBindGroupLayout({entries: [
      {binding: 0, visibility: GPUShaderStage.COMPUTE, buffer: {type: 'uniform'}},
      {binding: 1, visibility: GPUShaderStage.COMPUTE, storageTexture: {access: 'write-only', format: 'rgba16float'}},
      {binding: 2, visibility: GPUShaderStage.COMPUTE, sampler: {}},
      ...p.bind.map((b, k) => ({binding: 3 + k, visibility: GPUShaderStage.COMPUTE,
        texture: b in TABLES ? {sampleType: 'unfilterable-float', viewDimension: '1d'} : {}}))]}));
    s = {tables, layouts, ready: Promise.all(PASSES.map((p, i) => device.createComputePipelineAsync({
      layout: device.createPipelineLayout({bindGroupLayouts: [layouts[i]]}),
      compute: {module: device.createShaderModule({code: p.code, label: `@LABEL@ ${i + 1}`}), entryPoint: 'main'}})))};
    compiled.set(device, s);
    return s;
  }
  function available() {
    return UNTRANSLATED ? 'not-translated' : null;
  }
  async function create(device) {
    if (UNTRANSLATED) throw Object.assign(new Error('not-translated'), {reason: 'not-translated'});
    const shared = pipelines(device);
    const pipes = await shared.ready;
    const target = device.createBuffer({size: 16, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST});
    const sampler = device.createSampler();
    let key = '', source = null, steps = [], result = null;
    const drop = () => steps.forEach(s => s.texture.destroy());
    function encode(pass, src, w, h, x, y) {
      const next = [w, h, x, y].join(',');
      if (next !== key) {
        const p = plan(w, h, x, y);
        if (p.size[0] !== x || p.size[1] !== y) throw new Error(`the passes end at ${p.size.join('x')}, not ${x}x${y}`);
        drop();
        steps = p.steps.map(s => ({...s, texture: device.createTexture({size: s.size, format: 'rgba16float',
          usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.STORAGE_BINDING})}));
        device.queue.writeBuffer(target, 0, new Float32Array([x, y]));
        key = next;
        source = null;
      }
      if (src !== source) {
        let main = src;
        const saved = {};
        for (const s of steps) {
          const p = PASSES[s.pass], view = s.texture.createView();
          const reads = p.bind.map(b => b === 'HOOKED' ? main : shared.tables[b] || saved[b]);
          s.group = device.createBindGroup({layout: shared.layouts[s.pass], entries: [{buffer: target}, view, sampler,
            ...reads].map((resource, binding) => ({binding, resource}))});
          s.groups = [Math.ceil(s.size[0] / p.block[0]), Math.ceil(s.size[1] / p.block[1])];
          if (p.save) saved[p.save] = view; else main = view;
        }
        result = main;
        source = src;
      }
      for (const s of steps) {
        pass.setPipeline(pipes[s.pass]);
        pass.setBindGroup(0, s.group);
        pass.dispatchWorkgroups(...s.groups);
      }
      return result;
    }
    return {resizes: true, encode, destroy() { target.destroy(); drop(); }};
  }
  return {create, available, plan@EXTRA@};
})();
'''


def untranslated(gen):
    """Why the player's shader cannot be translated (the scaler is then off in the browser), or None."""
    try:
        passes(gen)
    except web_glsl.Untranslatable as e:
        return str(e)
    return None


def script(gen):
    """The text of edge-extension/processing/upscale.js or downscale.js."""
    up = _upscale(gen)
    try:
        (found, tables), why = passes(gen), None
    except web_glsl.Untranslatable as e:
        (found, tables), why = ([], {}), str(e)
    compact = lambda v: json.dumps(v, separators=(',', ':'))  # noqa: E731
    return HEADER + (HOST.lstrip().replace('@NAME@', 'Upscale' if up else 'Downscale')
                     .replace('@LABEL@', 'upscale' if up else 'downscale')
                     .replace('@PASSES@', compact(found)).replace('@TABLES@', compact(tables))
                     .replace('@UNTRANSLATED@', json.dumps(why))
                     .replace('@EXTRA@', '' if up else f', minimum: {gen.R_MIN}'))
