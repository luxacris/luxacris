# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Deband for ReShade: the Direct3D compute shaders of the ReShade add-on (games/reshade).

The passes are the player's Deband (luxacris.pmp_deband), with its presets; they are written out
as HLSL here and compiled to DXBC (cs_5_0, Direct3D 11 and 12) by Windows' d3dcompiler_47. What
ships is the stripped bytecode only: the HLSL exists in memory while building, carries no
comments, and its identifiers are neutral tokens (`neutral`).

The picture size is read at run time (a constant buffer, `layout`), so one set of shaders serves
every swapchain size. Variants: the signal (`SIGNALS`), the preset (the player's) and the output
(`STORES`).
"""
from dataclasses import dataclass
import ctypes
import hashlib
import re
from pathlib import Path

from . import atomic_file, sharpen
from .pmp_deband import kernels, shader

VERSION = '0.1.0'                   # the add-on's version (games/reshade, scripts/build_reshade_addon.py)
SIGNALS = {'sdr': sharpen.UNITS['sdr'], 'pq': sharpen.UNITS['pq']}
PRESETS = tuple(shader.PRESETS)
# unorm: 8- and 10-bit swapchains; scrgb: FP16 scRGB swapchains; float and raw: for measurements
# against the player only, never shipped.
STORES = ('unorm', 'scrgb', 'float', 'raw')
NOISE = 128                         # the dither texture's side (luxacris/shaders/luxacris-bluenoise128.r16)
TOP = 1 << kernels.TOP
LEVELS = range(kernels.STOP, kernels.TOP + 1)

# The constant buffer: one int per name, in this order (packed four to a 16-byte register).
CONSTANTS = (('IW', 'IH', 'WP', 'HP')
             + tuple(f'GW{l}' for l in LEVELS) + tuple(f'GH{l}' for l in LEVELS)
             + tuple(f'OF{l}' for l in LEVELS)
             + ('NC', 'XA', 'XT', 'XC', 'XF', 'XR', 'LV', 'DI', 'FX', 'FY'))


def _ceil(a, b):
    return -(-a // b)


def layout(w, h, levels=255, dither=1, frame=0):
    """-> (constants, dispatches): the constant buffer's ints (CONSTANTS) and each pass's workgroup
    counts for a w x h picture. levels: the output's highest code (255, 1023); dither: 0 or 1;
    frame: the frame number."""
    g = kernels.geometry(w, h)
    grid, nc = g['grid'], 3
    xa, xt = g['wp'] // 32, g['wp'] // TOP
    xc, xf = _ceil(grid[kernels.LO][0], 16), _ceil(grid[kernels.STOP][0], 8)
    xr = _ceil(w, 32)
    fx, fy = (frame * 37) % NOISE, (frame * 71) % NOISE
    values = dict(IW=w, IH=h, WP=g['wp'], HP=g['hp'], NC=g['n0'], XA=xa, XT=xt, XC=xc, XF=xf, XR=xr,
                  LV=levels, DI=dither, FX=fx, FY=fy)
    for l in LEVELS:
        values[f'GW{l}'], values[f'GH{l}'], values[f'OF{l}'] = grid[l][0], grid[l][1], g['off'][l]
    dispatch = [(xa * nc, g['hp'] // 32), (xt * nc, g['hp'] // TOP),
                (xc * nc, _ceil(grid[kernels.LO][1], 16)), (xf * nc, _ceil(grid[kernels.STOP][1], 8)),
                (xr, _ceil(h, 32))]
    return [values[k] for k in CONSTANTS], dispatch


def buffer_sizes(w, h):
    """The sizes (in float4) of the add-on's two working buffers (u1, u2) for a w x h picture."""
    g = kernels.geometry(w, h)
    n3 = g['grid'][kernels.STOP][0] * g['grid'][kernels.STOP][1]
    return 3 * 3 * g['n0'], 3 * (g['n0'] + n3)


# ---------------------------------------------------------------- GLSL -> HLSL

def _strip_comments(src):
    src = re.sub(r'/\*.*?\*/', ' ', src, flags=re.S)
    return re.sub(r'//[^\n]*', '', src)


def _args(src, i):
    """src[i] is '(' -> (list of top-level argument strings, index after the closing ')')."""
    depth, start, out, j = 0, i + 1, [], i
    while True:
        c = src[j]
        if c in '([{':
            depth += 1
        elif c in ')]}':
            depth -= 1
            if depth == 0:
                out.append(src[start:j])
                return [a.strip() for a in out], j + 1
        elif c == ',' and depth == 1:
            out.append(src[start:j])
            start = j + 1
        j += 1


_CMP = {'lessThan': '<', 'lessThanEqual': '<=', 'greaterThan': '>', 'greaterThanEqual': '>=',
        'equal': '==', 'notEqual': '!='}
_RENAME = {'floatBitsToUint': 'asuint', 'uintBitsToFloat': 'asfloat', 'intBitsToFloat': 'asfloat',
           'floatBitsToInt': 'asint', 'fract': 'frac', 'inversesqrt': 'rsqrt', 'barrier': 'GroupMemoryBarrierWithGroupSync',
           'gl_WorkGroupID': 'gWG', 'gl_LocalInvocationID': 'gLID', 'gl_LocalInvocationIndex': 'gLIDX'}
_VEC = re.compile(r'\b([biu]?)vec([234])\b')
_SCALAR = {'': 'float', 'i': 'int', 'u': 'uint', 'b': 'bool'}


def _calls(src):
    """Rewrite the GLSL calls HLSL lacks, innermost first."""
    pat = re.compile(r'\b(lessThan|lessThanEqual|greaterThan|greaterThanEqual|equal|notEqual|mix|'
                     r'(?:float|int|uint|bool)[234]|[A-Za-z_]\w*\[\d+\])\s*\(')
    while True:
        changed = False
        for m in reversed(list(pat.finditer(src))):
            name = m.group(1)
            args, end = _args(src, m.end() - 1)
            if any(pat.search(a) and _needs(a) for a in args):
                continue                         # inner calls first (next round)
            if name in _CMP:
                new = f'(({args[0]}) {_CMP[name]} ({args[1]}))'
            elif name == 'mix':
                if not re.match(r'\(\(.*\) [<>=!]+ \(', args[2]) and not any(k in args[2] for k in _CMP):
                    new = f'lerp({args[0]}, {args[1]}, {args[2]})'
                else:
                    new = f'(({args[2]}) ? ({args[1]}) : ({args[0]}))'
            elif '[' in name:                    # Type[n](a, b, ...): an array initialiser
                new = '{' + ', '.join(args) + '}'
            elif len(args) == 1:                 # floatN(x): a splat or a conversion
                new = f'(({name})({args[0]}))'
            else:
                continue
            src = src[:m.start()] + new + src[end:]
            changed = True
            break
        if not changed:
            return src


def _needs(arg):
    """Whether arg still holds a call _calls rewrites (rather than a plain multi-argument one)."""
    pat = re.compile(r'\b(lessThan|lessThanEqual|greaterThan|greaterThanEqual|equal|notEqual|mix|'
                     r'[A-Za-z_]\w*\[\d+\])\s*\(')
    if pat.search(arg):
        return True
    for m in re.finditer(r'\b(?:float|int|uint|bool)[234]\s*\(', arg):
        a, _ = _args(arg, m.end() - 1)
        if len(a) == 1:
            return True
    return False


def _structs(src):
    """struct S { float a, b; }; -> also S mkS(float a0, float a1) { S r; r.a = a0; ... }; and S(...) calls -> mkS(...)."""
    out = src
    for m in re.finditer(r'struct\s+(\w+)\s*\{([^}]*)\};', src):
        name, body = m.group(1), m.group(2)
        fields = []
        for decl in body.split(';'):
            decl = decl.strip()
            if decl:
                typ, names = decl.split(None, 1)
                fields += [(typ, n.strip()) for n in names.split(',')]
        params = ', '.join(f'{t} a{i}' for i, (t, _) in enumerate(fields))
        sets = ' '.join(f'r.{n} = a{i};' for i, (_, n) in enumerate(fields))
        ctor = f'{name} mk{name}({params}) {{ {name} r; {sets} return r; }}\n'
        out = out.replace(m.group(0), m.group(0) + '\n' + ctor)
        out = re.sub(rf'(?<![\w.]){name}\s*\(', f'mk{name}(', out)
        out = out.replace(f'mk{name} mk{name}(', f'{name} mk{name}(')
    return out


def _globals(src):
    """Top-level variable declarations: shared -> groupshared, const -> static const, others static."""
    decl = re.compile(r'(^|;\s*)(?=[A-Za-z_]\w*\s+[A-Za-z_]\w*\s*(\[[^\]]*\]\s*)*(;|=|,))')
    lines, depth, out = src.split('\n'), 0, []
    for line in lines:
        s = line.strip()
        if depth == 0 and s and not s.startswith(('#', 'struct', 'return', 'static', 'groupshared', 'cbuffer')):
            if s.startswith(('shared ', 'const ')):
                line = re.sub(r'(^|;\s*)shared ', r'\1groupshared ', s)
                line = re.sub(r'(^|;\s*)const ', r'\1static const ', line)
            elif '(' not in s:
                line = decl.sub(r'\1static ', s)
        depth += line.count('{') - line.count('}')
        out.append(line)
    return '\n'.join(out)


def translate(glsl, threads):
    """The generator's GLSL compute pass (glue included) as an HLSL compute shader body."""
    src = _strip_comments(glsl)
    src = re.sub(r'layout\(local_size_x = \d+, local_size_y = \d+\) in;\n?', '', src)
    src = _VEC.sub(lambda m: _SCALAR[m.group(1)] + m.group(2), src)
    for a, b in _RENAME.items():
        src = re.sub(rf'\b{a}\b', b, src)
    tx, ty = threads
    src = re.sub(r'\bgl_GlobalInvocationID\b', f'(gWG * uint3({tx}, {ty}, 1) + gLID)', src)
    src = _calls(src)
    src = _structs(src)
    src = _globals(src)
    main = (f'[numthreads({tx}, {ty}, 1)]\nvoid main(uint3 gA : SV_GroupID, uint3 gB : SV_GroupThreadID, '
            'uint gC : SV_GroupIndex) {\n    gWG = gA; gLID = gB; gLIDX = gC;\n')
    src = src.replace('void main() {\n', main, 1)
    return 'static uint3 gWG; static uint3 gLID; static uint gLIDX;\n' + src


# ---------------------------------------------------------------- neutral names

_KEEP = set('''
float float2 float3 float4 int int2 int3 int4 uint uint2 uint3 uint4 bool bool2 bool3 bool4 void
if else for while do return continue break struct static const groupshared cbuffer register true false
in out inout define undef ifdef ifndef endif main numthreads
SV_GroupID SV_GroupThreadID SV_GroupIndex SV_DispatchThreadID
Texture2D RWTexture2D RWStructuredBuffer Load GetDimensions
min max abs clamp floor ceil sqrt rsqrt pow exp exp2 log log2 dot all any asuint asfloat asint lerp frac
saturate sign round trunc mad GroupMemoryBarrierWithGroupSync AllMemoryBarrierWithGroupSync
x y z w r g b a xy xyz rgb rg mul float3x3
'''.split()) | {f'{c}{i}' for c in 'tub' for i in range(8)}
_SWIZZLE = re.compile(r'[xyzw]{1,4}|[rgba]{1,4}')
_TOKEN = re.compile(r'(\d+\.\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?|\d+[eE][-+]?\d+|0[xX][0-9a-fA-F]+u?|\d+u?)'
                    r'|([A-Za-z_]\w*)|(\s+)|(.)', re.S)


def neutral(src, keep=()):
    """Comments removed, whitespace collapsed, every identifier not of HLSL (nor in keep) renamed
    to a short neutral token (k0, k1, ... in order of first use); swizzles kept."""
    src = _strip_comments(src)
    names, out, prev = {}, [], ''
    keep = _KEEP | set(keep)
    for m in _TOKEN.finditer(src):
        num, ident, space, other = m.groups()
        if ident is not None:
            if prev == '.' and _SWIZZLE.fullmatch(ident):
                tok = ident
            elif ident in keep:
                tok = ident
            else:
                tok = names.setdefault(ident, f'k{len(names)}')
            out.append(tok)
            prev = tok
        elif space is not None:
            out.append('\n' if '\n' in space else ' ')
        else:
            tok = num if num is not None else other
            out.append(tok)
            prev = tok
    text = ''.join(out)
    text = re.sub(r'[ \t]*\n[\s]*', '\n', text)
    return text.strip() + '\n'


# ---------------------------------------------------------------- the passes

# The names of the two working buffers in the generated passes.
_STORAGE = tuple(re.findall(r'vec4 (\w+)\[', '\n'.join(shader._buffers('X', 1, 1))))
_CBUFFER = 'cbuffer B0 : register(b0) { int ' + ', '.join(CONSTANTS) + '; };\n'
_BIND = ('Texture2D<float4> T0 : register(t0);\nTexture2D<float4> T1 : register(t1);\n'
         'Texture2D<float> T2 : register(t2);\nRWTexture2D<float4> U0 : register(u0);\n'
         + ''.join(f'RWStructuredBuffer<float4> {n} : register(u{i});\n' for i, n in enumerate(_STORAGE, 1)))
_F16 = ('#define F16(v) asfloat((asuint(v) + 0x1000u) & 0xFFFFE000u)\n'
        '#define F16V(v) float4(F16((v).x), F16((v).y), F16((v).z), F16((v).w))\n')
# Helpers of the scRGB output.
_HX = ('static const float K1 = 0.1593017578125, K2 = 78.84375, K3 = 0.8359375, K4 = 18.8515625, K5 = 18.6875;\n'
       'float3 H1(float3 e) { float3 p = pow(saturate(e), 1. / K2); '
       'return pow(max(p - K3, 0.) / (K4 - K5 * p), 1. / K1) * 125.; }\n'
       'float3 H2(float3 l) { float3 y = pow(max(l, 0.) / 125., K1); '
       'return pow((K3 + K4 * y) / (1. + K5 * y), K2); }\n'
       'static const float3x3 H3 = { 0.6274039, 0.3292830, 0.0433131, 0.0690973, 0.9195404, 0.0113623, '
       '0.0163914, 0.0880133, 0.8955953 };\n'
       'static const float3x3 H4 = { 1.6604910, -0.5876411, -0.0728499, -0.1245505, 1.1328999, -0.0083494, '
       '-0.0181508, -0.1005789, 1.1187297 };\n')


def _glue(store, f16in):
    load = 'T0.Load(int3(clamp(q, int2(0, 0), IMG - 1), 0))'
    if f16in:
        load = f'F16V({load})'
    out = [_F16,
           f'#define LOADPIX(q) ({load}[COMP_] * SCALE)\n',
           '#define LOADPIX3(q) ((F16V(T0.Load(int3(q, 0)))).rgb * SCALE)\n' if f16in else
           '#define LOADPIX3(q) (T0.Load(int3(q, 0)).rgb * SCALE)\n']
    if store in ('float', 'raw'):               # measurements only
        out.append('#define STOREOUT3(p, o) { float4 k_ = T0.Load(int3(p, 0)); k_.rgb = (o) / SCALE; '
                   + ('U0[p] = F16V(k_); }\n' if store == 'float' else 'U0[p] = k_; }\n'))
    elif store == 'unorm':
        out.append('#define STOREOUT3(p, o) { float4 k_ = T0.Load(int3(p, 0)); float L_ = float(LV); '
                   'float t_ = DI != 0 ? T2.Load(int3((p + int2(FX, FY)) & 127, 0)) : 0.5; '
                   'k_.rgb = floor(saturate((o) / SCALE) * L_ + t_) / L_; U0[p] = k_; }\n')
    else:                                       # scrgb
        out.append(_HX)
        out.append('#define STOREOUT3(p, o) { float4 k_ = T1.Load(int3(p, 0)); '
                   'float3 d_ = H1((o) / SCALE) - H1(T0.Load(int3(p, 0)).rgb); '
                   'k_.rgb += mul(H4, d_); U0[p] = F16V(k_); }\n')
    return ''.join(out)


@dataclass
class Pass:
    name: str               # the pass's name (kept out of the shipped bytecode)
    threads: tuple
    hlsl: str


def prepass():
    """The pass for scRGB output only (key 'pre')."""
    src = (_CBUFFER + _BIND + _HX +
           '[numthreads(8, 8, 1)]\nvoid main(uint3 i : SV_DispatchThreadID) {\n'
           '    int2 p = int2(i.xy);\n    if (p.x >= IW || p.y >= IH) return;\n'
           '    float4 c = T1.Load(int3(p, 0));\n    U0[p] = float4(H2(mul(H3, c.rgb)), c.a);\n}\n')
    return Pass('prepass', (8, 8), neutral(src, keep=('T1', 'U0', 'IW', 'IH')))


def passes(signal='sdr', preset='quality', store='unorm', f16in=False):
    """The passes (Pass) for a signal (SIGNALS), preset (PRESETS) and store (STORES)."""
    if signal not in SIGNALS or preset not in PRESETS or store not in STORES:
        raise ValueError((signal, preset, store))
    p = shader.resolve(shader.preset_params(preset), 8)
    # the sizes as the constant buffer's names (CONSTANTS), which the plan writes in place of numbers
    size = kernels._S
    plan, _ = kernels.plan(size('WP'), size('HP'), 3, 1.0 / SIGNALS[signal], p, img='ivec2(IW, IH)', g=kernels._k9())
    out = []
    for i, ps in enumerate(plan):
        last = i == len(plan) - 1
        glsl = (_glue(store, f16in) if last else _glue('float', f16in)) + ps['src']
        hlsl = _CBUFFER + _BIND + translate(glsl, ps['threads'])
        out.append(Pass(ps['name'], tuple(ps['threads']), neutral(hlsl)))
    return out


# ---------------------------------------------------------------- compiling

D3DCOMPILE_OPTIMIZATION_LEVEL3 = 1 << 15
STRIP = 0x1 | 0x2 | 0x4 | 0x8       # reflection, debug info, test blobs, private data


class CompileError(RuntimeError):
    pass


def _blob(ptr):
    vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    data = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)(vt[3])(ptr)
    size = ctypes.WINFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p)(vt[4])(ptr)
    out = ctypes.string_at(data, size)
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(ptr)
    return out


def compile_cs(hlsl, target='cs_5_0'):
    """HLSL -> stripped DXBC (bytes), with Windows' d3dcompiler_47."""
    dll = ctypes.WinDLL('d3dcompiler_47.dll')
    vp = ctypes.c_void_p
    fn = dll.D3DCompile
    fn.restype = ctypes.c_long
    fn.argtypes = [vp, ctypes.c_size_t, ctypes.c_char_p, vp, vp, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint,
                   ctypes.c_uint, ctypes.POINTER(vp), ctypes.POINTER(vp)]
    data = hlsl.encode()
    code, err = vp(), vp()
    hr = fn(data, len(data), b'k', None, None, b'main', target.encode(), D3DCOMPILE_OPTIMIZATION_LEVEL3, 0,
            ctypes.byref(code), ctypes.byref(err))
    msg = _blob(err).decode(errors='replace') if err.value else ''
    if hr < 0 or not code.value:
        raise CompileError(f'D3DCompile failed (0x{hr & 0xFFFFFFFF:08x}): {msg[:2000]}')
    raw = _blob(code)
    strip = dll.D3DStripShader
    strip.restype = ctypes.c_long
    strip.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.POINTER(vp)]
    out = vp()
    hr = strip(raw, len(raw), STRIP, ctypes.byref(out))
    if hr < 0:
        raise CompileError(f'D3DStripShader failed (0x{hr & 0xFFFFFFFF:08x})')
    return _blob(out)


def variants():
    """Every shipped shader: {key: Pass}. Keys: 'pre' (scRGB output only), '<signal>-<preset>-<k>'
    (k 0-3) and '<signal>-<preset>-<store>' for the stores each signal uses (sdr: unorm; pq: unorm
    for HDR10, scrgb)."""
    out = {'pre': prepass()}
    for signal in SIGNALS:
        for preset in PRESETS:
            ps = passes(signal, preset, 'unorm')
            for k in range(4):
                out[f'{signal}-{preset}-{k}'] = ps[k]
            out[f'{signal}-{preset}-unorm'] = ps[4]
            if signal == 'pq':
                out[f'{signal}-{preset}-scrgb'] = passes(signal, preset, 'scrgb')[4]
    return out


def cached_cs(hlsl, cache, target='cs_5_0'):
    """compile_cs through a cache folder (the build and the test program share it). The key is the
    source, the target and the compile and strip flags; a file is written through a temporary file
    of this writer's own, so parallel builds never share or half-read one."""
    cache = Path(cache)
    flags = f'{target}/{D3DCOMPILE_OPTIMIZATION_LEVEL3:x}/{STRIP:x}/'.encode()
    f = cache / (hashlib.sha256(flags + hlsl.encode()).hexdigest()[:24] + '.dxbc')
    if f.is_file():
        return f.read_bytes()
    code = compile_cs(hlsl, target)
    cache.mkdir(parents=True, exist_ok=True)
    try:
        atomic_file.write_bytes(f, code)
    except OSError:
        if not f.is_file():
            raise
    return code


def digest(blobs):
    """A short digest of a {key: bytes} set (the add-on's build identity)."""
    h = hashlib.sha256()
    for k in sorted(blobs):
        h.update(k.encode() + b'\0' + blobs[k])
    return h.hexdigest()[:12]
