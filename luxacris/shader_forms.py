# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""The forms of a plugin's shader file for another hook stage, each written once beside its source: before
the film grain (before_grain) and after a Dolby Vision full enhancement layer (after_layer)."""
from pathlib import Path
import re

from .hook_gate import plane_gate
from .shader_write import FIELD, GPL_ONLY, SPDX_TAG, hook_interface, licence_line, write_once


# A plane's stage and the one before the film grain (libplacebo-0018): the same plane, its size kept, before
# the grain a stream asks for (AV1, H.274) is added; the plain stage follows the grain.
BEFORE_GRAIN = {'RGB': 'RGB_PREGRAIN', 'LUMA': 'LUMA_PREGRAIN', 'CHROMA': 'CHROMA_PREGRAIN'}
_PLANE_WORD = re.compile(r'\b(RGB|LUMA|CHROMA)\b')
_PLANE_GLSL = re.compile(r'\b(RGB|LUMA|CHROMA)(?=_(?:raw|mul|size|pt|tex|texOff|pos|off|map|rot|gather)\b)')
# The moved file's name: the source's with this suffix. The source's name carries its text's hash, so this
# version carries before_grain's rules: change it with them (tests/test_shader_forms.py pins the result),
# or a player keeps the files an earlier rule wrote.
BEFORE_GRAIN_VERSION = 1
BEFORE_GRAIN_SUFFIX = f'-pregrain{BEFORE_GRAIN_VERSION}'
BEFORE_GRAIN_FIELDS = ('Hooks', 'Reads', 'Writes')


def before_grain(text):
    """A shader text made for the plane stages, moved before the film grain: each RGB, LUMA and CHROMA its
    directives and header name (hooked, bound, sized by) becomes the stage before the grain, and so do the
    GLSL names of those textures (LUMA_raw...). Its frames ahead (NEXT_LUMA...) keep their names: libplacebo
    binds them at the stage before the grain too. Other stages are left as they are, and so is every header
    field but BEFORE_GRAIN_FIELDS."""
    lines = text.split('\n')
    head = True
    for i, line in enumerate(lines):
        if line.startswith('//!'):
            head = False
        field = head and FIELD.match(line)
        if line.startswith('//!') or (field and field[1] in BEFORE_GRAIN_FIELDS):
            lines[i] = _PLANE_WORD.sub(lambda m: BEFORE_GRAIN[m[1]], line)
        elif not line.startswith('//'):
            lines[i] = _PLANE_GLSL.sub(lambda m: BEFORE_GRAIN[m[1]], line)
    return '\n'.join(lines)


def before_grain_path(path, on=True):
    """The file before_grain_file writes for the shader at `path`, without writing it; `path` where not `on`."""
    path = Path(path)
    return path.with_name(f'{path.stem}{BEFORE_GRAIN_SUFFIX}{path.suffix}') if on else path


def before_grain_file(path, on=True):
    """Write (once) and return the shader at `path` moved before the film grain (before_grain), beside it;
    `path` itself where not `on`. Its name is the source's (which carries the source text's hash) with
    BEFORE_GRAIN_SUFFIX."""
    if not on:
        return path
    out = before_grain_path(path)
    if not out.is_file():
        write_once(out, before_grain(Path(path).read_text(encoding='utf-8')))
    return out


# The stage after a Dolby Vision full enhancement layer (libplacebo-0019): the merged picture with the layer
# added, as BT.2020 Y'CbCr in limited range at the base layer's depth, at the luma's size. A plane shader runs
# there in its after-layer form (after_layer): its luma from the stage, its chroma reduced to the stream's
# 4:2:0 siting, its passes on those, its change added back. The form's file name: the source's with this
# suffix and the siting; the version carries after_layer's rules (tests/test_shader_forms.py pins a result).
AFTER_LAYER = 'DOVI_COMPOSED'
AFTER_LAYER_VERSION = 4
AFTER_LAYER_SUFFIX = f'-el{AFTER_LAYER_VERSION}'
# Where a 4:2:0 chroma sample sits in its 2x2 luma block (x, y, in luma pixels), by mpv's chroma-location
SITINGS = {'left': (0.0, 0.5), 'top-left': (0.0, 0.0), 'centre': (0.5, 0.5)}
_HOOKED_GLSL = re.compile(r'\bHOOKED(?=_(?:raw|mul|size|pt|tex|texOff|pos|off|map|rot|gather)\b)')
_HOOKED_SIZE = re.compile(r'\bHOOKED(?=\.[wh]\b)')
_EL = 'LUXACRIS_EL_'


def _taps(offset):
    """The reduction's taps along one axis, (luma pixel from the block's first, weight), for a chroma sample
    `offset` luma pixels into its block: cosited 1-2-1, centred 1-1."""
    return ((-1, 0.25), (0, 0.5), (1, 0.25)) if offset == 0.0 else ((0, 0.5), (1, 0.5))


def after_layer(text, width, height, siting):
    """A shader text made for the LUMA and CHROMA stages of a width x height 4:2:0 video, in its form after a
    Dolby Vision full enhancement layer (AFTER_LAYER): a pass saves the stage's luma, one its chroma reduced to
    the chroma's size at `siting` (SITINGS), each LUMA and CHROMA pass then hooks the stage and reads (and, where
    it wrote its plane, saves) these instead of its plane, and a last pass adds what they changed to the stage
    (the chroma's change interpolated back at the siting). Every //!WHEN is the luma's plane gate on the stage.
    The form's own passes and textures carry the first word of the shader's first pass name (its plugin's pass
    prefix: RCA, PMP; a //!PARAM's DESC is not a pass name), so the player counts them as its plugin's and two forms in one chain keep their own.
    ValueError for a pass at another stage, one that reads the next frame, a //!WHEN that is not its plane's
    gate, or an unknown siting. The header's Hooks, Reads and Writes follow the passes, and its licence line
    says GPL-3.0-only whatever the source's said (the form's added passes come from this module)."""
    if siting not in SITINGS:
        raise ValueError(f'chroma siting {siting!r}')
    cw, ch = -(-width // 2), -(-height // 2)
    sizes = {'LUMA': (width, height, 1, 'Y'), 'CHROMA': (cw, ch, 2, 'C')}
    gate = plane_gate(width, height)
    lines = text.split('\n')
    start = next((i for i, line in enumerate(lines) if line.startswith('//!')), len(lines))
    head, blocks = lines[:start], []
    for i, line in enumerate(lines[start:], start):
        if line.startswith('//!') and (i == start or not lines[i - 1].startswith('//!')):
            blocks.append([])
        blocks[-1].append(line)
    names_of = [line.split(None, 1)[1].split()[0] for block in blocks
                if any(line.startswith('//!HOOK ') for line in block)
                for line in block if line.startswith('//!DESC ') and line.split(None, 1)[1].split()]
    tag = re.sub(r'\W', '', names_of[0]).upper() if names_of else ''
    tag = tag or 'X'
    el = f'{_EL}{tag}_'
    current = {'LUMA': f'{el}Y0', 'CHROMA': f'{el}C0'}
    writes = {'LUMA': 0, 'CHROMA': 0}
    passes = []
    for block in blocks:
        hooks = [line.split(None, 1)[1].strip() for line in block if line.startswith('//!HOOK ')]
        if not hooks:
            passes.append(block)
            continue
        if len(hooks) > 1 or hooks[0] not in sizes:
            raise ValueError(f'a pass hooks {" ".join(hooks)}')
        plane = hooks[0]
        w, h, comps, letter = sizes[plane]
        source = current[plane]
        names = {'HOOKED': source, 'LUMA': current['LUMA'], 'CHROMA': current['CHROMA']}
        directives = [line for line in block if line.startswith('//!')]
        if any(line.startswith('//!BIND NEXT_') for line in directives):
            raise ValueError('a pass reads the next frame')
        words = {line.split(None, 1)[0][3:] for line in directives}
        out = []
        for line in block:
            if line.startswith('//!HOOK '):
                out.append(f'//!HOOK {AFTER_LAYER}')
            elif line.startswith('//!WHEN '):
                if line.strip() != plane_gate(w, h):
                    raise ValueError(f'a {plane} pass runs {line.strip()}')
                out.append(gate)
            elif line.startswith('//!BIND '):
                bound = line.split(None, 1)[1].strip()
                out.append(f'//!BIND {names.get(bound, bound)}')
            elif line.startswith('//!'):
                out.append(_HOOKED_SIZE.sub(source, line))
            else:
                line = _HOOKED_GLSL.sub(source, line)
                out.append(_PLANE_GLSL.sub(lambda m: names.get(m[1], m[1]), line))
        extra = []
        if 'WHEN' not in words:
            extra.append(gate)
        if 'SAVE' not in words:
            writes[plane] += 1
            current[plane] = f'{el}{letter}{writes[plane]}'
            extra.append(f'//!SAVE {current[plane]}')
            if 'COMPONENTS' not in words:
                extra.append(f'//!COMPONENTS {comps}')
        if 'WIDTH' not in words:
            extra += [f'//!WIDTH {w}', f'//!HEIGHT {h}']
        at = 1 + max(i for i, line in enumerate(out) if line.startswith('//!'))
        passes.append(out[:at] + extra + out[at:])
    if not any(writes.values()):
        raise ValueError('no pass writes LUMA or CHROMA')
    sx, sy = SITINGS[siting]
    taps = '\n'.join(f'    s += {wx * wy!r} * c(o + ivec2({dx}, {dy}));'
                     for dy, wy in _taps(sy) for dx, wx in _taps(sx))
    y0, c0 = f'{el}Y0', f'{el}C0'
    first = [[f'//!HOOK {AFTER_LAYER}', f'//!DESC {tag} after the layer 1', gate, '//!BIND HOOKED',
              f'//!SAVE {y0}', f'//!WIDTH {width}', f'//!HEIGHT {height}', '//!COMPONENTS 1', '//!COMPUTE 16 16', '',
              'void hook()', '{', '    ivec2 p = ivec2(gl_GlobalInvocationID.xy);',
              f'    if (any(greaterThanEqual(p, ivec2({width}, {height}))))', '        return;',
              '    imageStore(out_image, p, vec4(texelFetch(HOOKED_raw, p, 0).x * HOOKED_mul, 0.0, 0.0, 0.0));',
              '}', '']]
    if writes['CHROMA']:
        first.append([f'//!HOOK {AFTER_LAYER}', f'//!DESC {tag} after the layer 2', gate, '//!BIND HOOKED',
                      f'//!SAVE {c0}', f'//!WIDTH {cw}', f'//!HEIGHT {ch}', '//!COMPONENTS 2', '//!COMPUTE 16 16', '',
                      'vec2 c(ivec2 q)', '{',
                      f'    return texelFetch(HOOKED_raw, clamp(q, ivec2(0), ivec2({width - 1}, {height - 1})), 0).yz'
                      ' * HOOKED_mul;', '}', '',
                      'void hook()', '{', '    ivec2 k = ivec2(gl_GlobalInvocationID.xy);',
                      f'    if (any(greaterThanEqual(k, ivec2({cw}, {ch}))))', '        return;',
                      '    ivec2 o = 2 * k;', '    vec2 s = vec2(0.0);', taps,
                      '    imageStore(out_image, k, vec4(s, 0.0, 0.0));', '}', ''])
    ly, lc = current['LUMA'], current['CHROMA']
    binds = [f'//!BIND {name}'
             for name in ((y0, ly) if writes['LUMA'] else ()) + ((c0, lc) if writes['CHROMA'] else ())]
    body = ['void hook()', '{', '    ivec2 p = ivec2(gl_GlobalInvocationID.xy);',
            '    if (any(greaterThanEqual(p, ivec2(HOOKED_size))))', '        return;',
            '    vec4 o = texelFetch(HOOKED_raw, p, 0) * HOOKED_mul;']
    if writes['LUMA']:
        body += [f'    ivec2 q = min(p, ivec2({width - 1}, {height - 1}));',
                 f'    o.x += texelFetch({ly}_raw, q, 0).x * {ly}_mul - texelFetch({y0}_raw, q, 0).x * {y0}_mul;']
    if writes['CHROMA']:
        body += [f'    vec2 t = (vec2(p) - vec2({sx!r}, {sy!r})) * 0.5;', '    ivec2 k = ivec2(floor(t));',
                 '    vec2 f = t - vec2(k);',
                 '    o.yz += mix(mix(d(k), d(k + ivec2(1, 0)), f.x),'
                 ' mix(d(k + ivec2(0, 1)), d(k + ivec2(1, 1)), f.x), f.y);']
    body += ['    imageStore(out_image, p, o);', '}', '']
    change = (['vec2 d(ivec2 k)', '{', f'    k = clamp(k, ivec2(0), ivec2({cw - 1}, {ch - 1}));',
               f'    return texelFetch({lc}_raw, k, 0).xy * {lc}_mul - texelFetch({c0}_raw, k, 0).xy * {c0}_mul;',
               '}', '']
              if writes['CHROMA'] else [])
    last = [f'//!HOOK {AFTER_LAYER}', f'//!DESC {tag} after the layer 3', gate, '//!BIND HOOKED', *binds,
            '//!COMPUTE 16 16', '', *change, *body]
    at = next((i for i, block in enumerate(passes) if any(line.startswith('//!HOOK ') for line in block)), len(passes))
    passes[at:at] = first
    passes.append(last)
    new = '\n'.join(line for block in passes for line in block)
    face = hook_interface(new)
    for i, line in enumerate(head):
        field = FIELD.match(line)
        if field and field[1] in BEFORE_GRAIN_FIELDS:
            head[i] = f'// {field[1]}: {" ".join(face[field[1]])}'
        elif line.startswith(f'// {SPDX_TAG}'):
            head[i] = licence_line(GPL_ONLY)
    return '\n'.join(head + [new])


def after_layer_path(path, siting):
    """The file after_layer_file writes for the shader at `path` and `siting`, without writing it."""
    path = Path(path)
    return path.with_name(f'{path.stem}{AFTER_LAYER_SUFFIX}-{siting}{path.suffix}')


def after_layer_file(path, width, height, siting):
    """Write (once) and return the shader at `path` (made for a width x height 4:2:0 video) in its form after a
    Dolby Vision full enhancement layer (after_layer), beside it. Its name is the source's (which carries the
    source text's hash) with AFTER_LAYER_SUFFIX and the siting."""
    out = after_layer_path(path, siting)
    if not out.is_file():
        write_once(out, after_layer(Path(path).read_text(encoding='utf-8'), width, height, siting))
    return out
