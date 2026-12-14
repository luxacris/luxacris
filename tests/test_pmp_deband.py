# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
from pathlib import Path
import re

import pytest

from luxacris import pmp_deband as P
from luxacris.pmp_deband import kernels as K, shader as S
from luxacris.shader_write import SPDX_TAG, passes, read_header
from luxacris.user_shaders import evaluate_rpn
from shader_words import GLSL_WORDS, MPV_WORDS, code_names
from luxacris.pmp_deband.__main__ import main as cli

# the planes of a 4:2:0 video of w x h as mpv hands them to a hook
PLANES = {'LUMA': lambda w, h: (w, h), 'CHROMA': lambda w, h: (-(-w // 2), -(-h // 2))}


def passes_at(text, w=None, h=None):
    """The names of the passes of `text` that run on a w x h 4:2:0 video (each pass's //!WHEN, if
    it has one, evaluated as libplacebo does); every pass's name without a size."""
    run = []
    for block in text.split('//!HOOK ')[1:]:
        hook = block.split()[0]
        when = re.search(r'^//!WHEN (.*)$', block, re.M)
        if w is None or hook in PLANES and (not when or evaluate_rpn(when.group(1), {'HOOKED': PLANES[hook](w, h)})):
            run.append(re.search(r'^//!DESC (.*)$', block, re.M).group(1).strip())
    return run


def test_the_passes_are_pinned():
    # The digests of the generated passes (shader_write.passes): a deliberate change updates them.
    import hashlib
    texts = {'plane': P.generate(1920, 1080, 10),
             'exact': P.generate(641, 359, 8, sub=(2, 1), preset='compressed', exact=True)}
    assert {k: hashlib.sha256(passes(t).encode()).hexdigest()[:16] for k, t in texts.items()} == {
        'plane': '313f3f38fe60d299', 'exact': 'eb94196477b1c99d'}


def test_shader_runs_on_its_video_padding_included_and_on_no_other():
    # Vulkan Video hands the hooks H.264's coded planes (1920x1088, 960x544): the shader still runs on
    # them (luxacris.hook_gate)
    text = P.generate(1920, 1080, 10, readable=True)
    every = passes_at(text)
    assert every and passes_at(text, 1920, 1080) == every == passes_at(text, 1920, 1088)
    assert passes_at(text, 1280, 720) == [] and passes_at(text, 3840, 2160) == []
    exact = P.generate(1920, 1080, 10, exact=True, readable=True)
    assert passes_at(exact, 1920, 1080) == passes_at(exact) and passes_at(exact, 1920, 1088) == []


def hook_blocks(text):
    """[(directives, body)] of a shader text's passes, in order (a body without the blank lines after it)."""
    out = []
    for block in text.split('//!HOOK ')[1:]:
        lines = ('//!HOOK ' + block).split('\n')
        n = next(i for i, line in enumerate(lines) if not line.startswith('//!'))
        out.append((lines[:n], '\n'.join(lines[n:]).rstrip('\n')))
    return out


def programs(text):
    """What of a shader text reaches its GPU programs: each pass's body, thread counts, bound and saved names
    and components, and its //!VAR declarations. libplacebo evaluates //!WHEN, //!WIDTH and //!HEIGHT
    itself and hands a //!PARAM's value in as a uniform: none of them is in a program."""
    kept = ('//!COMPUTE', '//!BIND', '//!SAVE', '//!COMPONENTS')
    return (re.findall(r'^//!VAR .*$', text, re.M),
            [([line for line in directives if line.startswith(kept)], body) for directives, body in hook_blocks(text)])


def test_every_size_of_a_compile_class_runs_the_same_programs():
    """A video's file carries its size as two parameters (pmp_w, pmp_h: uniforms that hold that one value) and
    runs on that video only, but its programs are those of every size up to 4096x2304 with the same bit depth,
    chroma layout and preset: one compile serves them all (compile_class: 1920x1080 stands for the class). A
    larger video is a class of its own."""
    ref = P.generate(1920, 1080, 10)
    assert len(programs(ref)[0]) == 2 and len(programs(ref)[1]) == 10
    for w, h in ((1280, 720), (3840, 2160), (3840, 1600), (4096, 2304), (2304, 4096), (641, 359), (16, 16)):
        text = P.generate(w, h, 10)
        assert programs(text) == programs(ref), (w, h)
        assert P.compile_class(P.VideoFormat(w, h, 10, (2, 2))) == P.VideoFormat(1920, 1080, 10, (2, 2)), (w, h)
        assert read_header(text)['Param'] == [f'pmp_w int {w}..{w} dynamic', f'pmp_h int {h}..{h} dynamic']
        assert passes_at(text, w, h) == passes_at(text) and passes_at(text, w + 128, h) == []
    # the layer's form keeps what the class is of; another bit depth, chroma layout or preset is other programs
    assert P.compile_class(P.VideoFormat(1280, 720, 8, (2, 1), after='left')) == P.VideoFormat(1920, 1080, 8, (2, 1))
    for other in (P.generate(1920, 1080, 8), P.generate(1920, 1080, 10, sub=(2, 1)),
                  P.generate(1920, 1080, 10, preset='compressed')):
        assert programs(other)[1] != programs(ref)[1]
    for w, h in ((4097, 2304), (4096, 2305), (7680, 4320)):
        assert P.compile_class(P.VideoFormat(w, h, 10, (2, 2))) == P.VideoFormat(w, h, 10, (2, 2)), (w, h)
        own = programs(P.generate(w, h, 10))
        assert own[0] != programs(ref)[0] and own[1] == programs(ref)[1], (w, h)
    # the class is the chroma layout's own: 4:2:2's chroma is a taller plane, which this size has no room for
    assert P.compile_class(P.VideoFormat(3200, 2800, 10, (2, 2))) == P.VideoFormat(1920, 1080, 10, (2, 2))
    assert P.compile_class(P.VideoFormat(3200, 2800, 10, (2, 1))) == P.VideoFormat(3200, 2800, 10, (2, 1))
    assert P.compile_class(P.video_format({'w': 64, 'h': 64, 'pixelformat': 'gbrp'})) is None
    # the bundles' form is made for its sizes, without parameters
    assert read_header(P.generate(1920, 1080, 10, exact=True))['Param'] == []


def plane_sizes(w, h):
    """The sizes a pass uses for a w x h plane, by the names its text gives them."""
    g = K.geometry(w, h)
    sizes = {'IW': w, 'IH': h, 'WP': g['wp'], 'HP': g['hp'], 'NC': g['n0']}
    for level, (gw, gh) in g['grid'].items():
        sizes[f'GW{level}'], sizes[f'GH{level}'], sizes[f'OF{level}'] = gw, gh, g['off'][level]
    return sizes


def defined(lines, values):
    """{name: value} of #define lines that hold integer expressions of `values` and of each other, in order
    (GLSL's integer division of what is never negative is Python's //)."""
    values = dict(values)
    out = {}
    for line in lines:
        _, name, expression = line.split(None, 2)
        assert re.fullmatch(r'[\w\s()+*/>-]+', expression), line
        expression = re.sub(r'[A-Za-z_]\w*', lambda m: str(values[m[0]]), expression).replace('/', '//')
        out[name] = values[name] = eval(expression, {'__builtins__': {}})
    return out


# The two lines by which a pass takes its plane and its group from the dispatch: 0 as a shader made for one size
# writes them, with a division by a size; 1 and 2 as a file that reads its sizes writes them, for a pass over one
# plane (and the last pass) and for a pass over two.
STEP = {form: K._k8(0, form).split('\n')[1:3] for form in (0, 1, 2)}


def step(form, x, y, q):
    """(plane, group) that STEP[form]'s lines give the dispatch group (x, y) of a pass whose planes are q groups
    wide, read as Python (an integer division of what is never negative is //)."""
    def value(line, **names):
        text = line.split(None, 2)[2]
        for glsl, python in (('int(gl_WorkGroupID.x)', 'x'), ('int(gl_WorkGroupID.y)', 'y'),
                             ('gl_WorkGroupID.xy', 'x, y'), ('ivec2', 'pair'), ('/', '//')):
            text = text.replace(glsl, python)
        return eval(text, {'__builtins__': {}, 'int': int, 'pair': lambda *v: v, 'x': x, 'y': y, 'Q30': q, **names})
    plane = value(STEP[form][0])
    return plane, value(STEP[form][1], COMP_=plane)


def with_the_fixed_step(body, form):
    """`body` with its two lines of STEP[form] replaced by the fixed form's."""
    for ours, theirs in zip(STEP[form], STEP[0]):
        assert body.count(ours + '\n') == 1, ours
        body = body.replace(ours + '\n', theirs + '\n')
    return body


def test_a_pass_takes_its_plane_and_group_without_dividing_by_a_size():
    """A file that reads its sizes at run time does not divide by one to find a pass's plane and group (a first
    form did and cost more GPU time: docs/plugins/deband.md, Cost, note d). For every group a pass is dispatched
    for, its lines give what the fixed form's division gives: a pass over one plane has its planes' width in
    groups (q) at most, a pass over two planes twice that. Three planes are the
    add-on's, which takes the fixed step: the run-time step has no form for them and refuses."""
    assert len({tuple(lines) for lines in STEP.values()}) == 3 and all(len(lines) == 2 for lines in STEP.values())
    for q in (1, 2, 5, 60, 128, 256, 512):          # 16384 pixels wide: 512 groups, 256 on a chroma plane
        for y in (0, 7):
            for x in range(2 * q):
                assert step(2, x, y, q) == step(0, x, y, q) == (x // q, (x % q, y))
                if x < q:
                    assert step(1, x, y, q) == step(0, x, y, q) == (0, (x, y))
    # the last pass runs over the plane the decoder hands over, which the file's gate lets be wider than the
    # picture by more than a group: there the run-time form's group keeps its own place, beyond the picture
    assert step(1, 60, 0, 60) == (0, (60, 0)) and step(0, 60, 0, 60) == (1, (0, 0))
    assert len(K.plan(64, 64, 3, S.code_scale(8))[0]) == len(K.plan(64, 64, 2, S.code_scale(8), u=True)[0]) == 5
    with pytest.raises(AssertionError):
        K.plan(64, 64, 3, S.code_scale(8), u=True)


def with_integers_done(text):
    """`text` with every bracketed sum, product and quotient of two integers replaced by its value."""
    def value(m):
        a, b = int(m[1]), int(m[3])
        return str({'*': a * b, '+': a + b, '/': a // b}[m[2]])
    while True:
        done = re.sub(r'\((\d+) ([*+/]) (\d+)\)', value, text)
        if done == text:
            return text
        text = done


@pytest.mark.parametrize('w,h,bits,sub', [
    (1920, 1080, 10, (2, 2)), (3840, 1600, 8, (2, 2)), (641, 359, 8, (2, 2)), (641, 359, 8, (2, 1)),
    (640, 359, 12, (2, 1)), (16, 16, 8, (2, 2)), (257, 255, 10, (2, 2)), (4096, 2304, 10, (2, 2)),
    (5000, 3000, 8, (2, 2)), (16384, 16, 8, (2, 2))])
def test_the_passes_are_those_made_for_the_size_once_the_size_is_filled_in(w, h, bits, sub):
    """The passes read the picture's size at run time. With the file's size filled in and the integer
    arithmetic done, each pass is, character for character, the pass made for that size alone, on the luma and
    on the chroma plane (rounded up from an odd size), with the same directives, but for the step that takes its
    plane and group (STEP: of the form its dispatch allows); and the sizes a pass derives from the two parameters
    are the ones the generator computes for that plane."""
    scale, params = S.code_scale(bits), S.resolve(S.preset_params('compressed'), bits)
    planes = (('LUMA', 'Y', (w, h), 1), ('CHROMA', 'C', (-(-w // sub[0]), -(-h // sub[1])), 2))
    fixed = [(block, size, nc) for hook, tag, size, nc in planes
             for block in hook_blocks('\n'.join(S._h1(hook, tag, *size, nc, scale, params, True, 'PMP', 'PMP')))]
    made = hook_blocks(S.generate(w, h, bits, sub=sub, preset='compressed', readable=True))
    assert len(made) == len(fixed) == 10
    count = len(K._k10(0, 0).splitlines())
    for k, ((directives, body), ((fixed_directives, fixed_body), size, nc)) in enumerate(zip(made, fixed)):
        assert directives == fixed_directives
        lines = body.split('\n')
        start = next(i for i, line in enumerate(lines) if line.startswith('#define IW '))
        sizes = defined(lines[start:start + count], {'pmp_w': w, 'pmp_h': h})
        assert sizes == plane_sizes(*size), (directives[1], size)
        rest = '\n'.join(lines[:start] + lines[start + count:])
        filled = with_integers_done(re.sub(r'\b(?:' + '|'.join(sizes) + r')\b', lambda m: str(sizes[m[0]]), rest))
        last = k % 5 == 4
        assert with_the_fixed_step(filled, 2 if nc == 2 and not last else 1) == fixed_body, directives[1]
        # the step's form is the one this pass's dispatch allows: its planes' width in groups, times its planes
        wide = int(re.search(r'^#define Q30 (\d+)$', filled, re.M)[1])
        if last:
            assert next(d for d in directives if d.startswith('//!COMPUTE ')) == '//!COMPUTE 16 120 16 16'
            assert wide == -(-size[0] // 16)
        else:
            assert int(next(d for d in directives if d.startswith('//!WIDTH ')).split()[1]) == nc * wide


def test_a_class_declares_enough_for_every_size_in_it():
    """A class's //!VAR declarations are those of its largest size, 4096x2304; no size in it needs more
    (against what a shader made for that size alone declares), whatever its shape; a size that needs more
    than the class has is declared with its own. The declared lengths grow together, so a size is in the
    class by either."""
    import random
    lengths = lambda text: [int(n) for n in re.findall(r'^//!VAR vec4 \w+\[(\d+)\]$', text, re.M)]
    rng = random.Random(20261121)
    sizes = [(16, 16), (1920, 1080), (3840, 2160), (4096, 2304), (2304, 4096), (4097, 2304), (4096, 2305), (8192, 1024),
             (9000, 1024), (257, 32000), (3200, 2800)]
    sizes += [(rng.randrange(16, 6000), rng.randrange(16, 3600)) for _ in range(300)]
    inside = 0
    for sub in ((2, 2), (2, 1)):
        top = S._h8(4096, 2304, sub, True)
        assert list(top) == lengths(S.generate(4096, 2304, 8, sub=sub, exact=True)) == lengths(S.generate(64, 64, 8, sub=sub))
        for w, h in sizes:
            need, (c4, f4, stands) = S._h8(w, h, sub, True), S._h9(w, h, sub, True)
            assert S.class_size(w, h, sub) == stands
            assert (need[0] <= top[0]) == (need[1] <= top[1]), (w, h, sub)
            if need[0] <= top[0] and need[1] <= top[1]:
                inside += 1
                assert (c4, f4, stands) == (*top, (1920, 1080)), (w, h, sub)
            else:
                assert (c4, f4, stands) == (*need, (w, h)), (w, h, sub)
    assert 100 < inside < 2 * len(sizes) - 100         # both sides are met
    assert S.class_size(3200, 2800, (2, 2)) == (1920, 1080) and S.class_size(3200, 2800, (2, 1)) == (3200, 2800)
    for w, h in ((641, 359), (5000, 3000)):
        assert lengths(S.generate(w, h, 8)) == list(S._h9(w, h, (2, 2), True)[:2])
        assert lengths(S.generate(w, h, 8, exact=True)) == list(S._h8(w, h, (2, 2), True))


@pytest.mark.parametrize('w,h,sub,expected', [
    (513, 16, (2, 2), [16380, 9556]), (641, 359, (2, 2), [24570, 14334]), (17, 17, (2, 2), [8190, 4778]),
    (1921, 1081, (2, 1), [163800, 95560]), (16, 4097, (2, 2), [73710, 43002]),
    (8193, 4321, (2, 1), [2366910, 1380842]), (3840, 2160, (2, 2), [552825, 322515])])
def test_a_size_alone_declares_what_it_always_did(w, h, sub, expected):
    """The //!VAR declarations of a shader made for one size alone, at odd sizes too, where the chroma plane
    rounds up: the lengths that decide a size's class are held to these numbers, not to their own rule."""
    text = S.generate(w, h, 8, sub=sub, exact=True)
    assert [int(n) for n in re.findall(r'^//!VAR vec4 \w+\[(\d+)\]$', text, re.M)] == expected
    assert list(S._h8(w, h, sub, True)) == expected


@pytest.mark.parametrize('params,expected', [
    ({'w': 3840, 'h': 2160, 'pixelformat': 'yuv420p10'}, (10, (2, 2))),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p'}, (8, (2, 2))),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'yuvj420p'}, (8, (2, 2))),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'yuv422p10le'}, (10, (2, 1))),
    ({'w': 3840, 'h': 2160, 'pixelformat': 'd3d11', 'hw-pixelformat': 'p010'}, (10, (2, 2))),
    ({'w': 3840, 'h': 2160, 'pixelformat': 'nv12'}, (8, (2, 2))),
    ({'w': 3840, 'h': 2160, 'pixelformat': 'yuv420p12'}, (12, (2, 2))),
    ({'w': 3836, 'h': 2072, 'pixelformat': 'yuv420p10'}, (10, (2, 2))),
])
def test_video_format_from_mpv_properties(params, expected):
    fmt = P.video_format(params)
    assert fmt.supported and (fmt.bits, fmt.sub) == expected
    assert (fmt.width, fmt.height) == (params['w'], params['h'])


@pytest.mark.parametrize('params,why', [
    ({'w': 1920, 'h': 1080, 'pixelformat': 'yuv444p'}, 'yuv444p'),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'gbrp'}, 'gbrp'),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p16'}, 'yuv420p16'),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'd3d11'}, 'unknown'),
    ({}, 'no video'),
    (None, 'no video'),
])
def test_unsupported_video_bypasses_with_a_reason(params, why):
    fmt = P.video_format(params)
    assert not fmt.supported and why in fmt.reason and why in fmt.describe()


def test_shader_file_is_written_once_and_named_by_content(tmp_path):
    fmt = P.video_format({'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p10'})
    path = P.shader_file(fmt, 'compressed', tmp_path)
    assert path.read_text(encoding='utf-8') == P.generate(1920, 1080, 10, preset='compressed')
    assert path.name.startswith('pmp-1920x1080-10bit-22-compressed-')
    stamp = path.stat().st_mtime_ns
    assert P.shader_file(fmt, 'compressed', tmp_path) == path and path.stat().st_mtime_ns == stamp
    assert P.shader_file(fmt, 'quality', tmp_path) != path
    assert not list(tmp_path.glob('*.tmp'))
    with pytest.raises(ValueError):
        P.shader_file(P.video_format({'w': 8, 'h': 8, 'pixelformat': 'gbrp'}), 'quality', tmp_path)


def test_bundle_runs_on_each_of_its_sizes_and_its_names_never_collide():
    sizes = [(3840, 2160), (1920, 1080), (1280, 720)]
    text = P.bundle(sizes, bits=10, preset='quality', readable=True)
    for w, h in sizes:
        ran = passes_at(text, w, h)
        assert ran and len(ran) == len(passes_at(P.generate(w, h, 10, readable=True))), (w, h)
        assert all(name.startswith(f'PMP{w}x{h} ') for name in ran), (w, h, ran)
    assert passes_at(text, 1920, 800) == []
    # saved pass textures never collide between sizes
    saves = re.findall(r'//!SAVE (\S+)', text)
    assert saves and len(saves) == len(set(saves))


def _video(codec, bps=None, dv=None, **extra):
    return {'type': 'video', 'selected': True, 'codec': codec, 'dolby-vision-profile': dv,
            'metadata': {'BPS': str(bps)} if bps else {}, **extra}


# Typical sources (mpv track-list, BPS tags): disc remuxes, disc encodes, streaming encodes
@pytest.mark.parametrize('w,h,pixfmt,track,fps,expected', [
    (3840, 2160, 'yuv420p10', _video('hevc', 44000000, dv=8), 23.976, None),       # UHD BD remux, DV P8 hybrid
    (3840, 2160, 'yuv420p10', _video('hevc', 65000000, dv=7), 23.976, None),       # UHD BD remux, DV P7 FEL
    (3840, 2160, 'yuv420p10', _video('hevc', 9000000, dv=7), 23.976, None),        # P7 is off whatever the rate
    (3840, 1920, 'yuv420p10', _video('hevc', 18000000, dv=8), 23.976, 'compressed'),  # streaming encode, 4K
    (1440, 1080, 'yuv420p', _video('h264', 6700000), 24, 'compressed'),             # streaming encode, 1080p
    (3840, 2160, 'yuv420p10', _video('hevc', 24500000, dv=8), 23.976, 'quality'),   # high-rate streaming encode
    (1920, 1080, 'yuv420p10', _video('hevc', 11000000), 23.976, 'quality'),        # BD encode, 10-bit
    (1920, 1080, 'yuv420p', _video('h264', 37000000), 23.976, 'quality'),          # 8-bit BD remux
    (1920, 1080, 'yuv420p', _video('vp9', 2500000), 30, 'compressed'),              # web video
])
def test_auto_choice_on_typical_sources(w, h, pixfmt, track, fps, expected):
    fmt = P.video_format({'w': w, 'h': h, 'pixelformat': pixfmt})
    choice = P.choose(fmt, P.source([track, {'type': 'audio', 'selected': True}], fps=fps))
    assert choice.preset == expected and choice.reason


def test_auto_choice_without_a_bitrate_and_for_unsupported_video():
    fmt = P.video_format({'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p'})
    assert P.choose(fmt, P.source([_video('h264')], fps=24)).preset == 'quality'
    assert P.choose(fmt, P.source([_video('h264')], fps=24, streamed=True)).preset == 'compressed'
    assert P.choose(fmt, P.Source()).preset == 'quality'
    rgb = P.video_format({'w': 1920, 'h': 1080, 'pixelformat': 'gbrp'})
    choice = P.choose(rgb, P.source([_video('hevc', 40e6)], fps=24))
    assert choice.preset is None and 'gbrp' in choice.reason


def test_auto_names_the_input_it_lacks_and_the_source_that_decides():
    """Without a rate Auto says which input is missing, and why it picks compressed: a stream, or a local
    Dolby Vision profile 5 file (not 'streamed')."""
    fmt = P.video_format({'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p'})
    local5 = P.choose(fmt, P.source([_video('hevc', dv=5)], fps=24))
    assert local5 == P.Choice('compressed', 'Dolby Vision profile 5, bitrate unknown')
    no_fps = P.choose(fmt, P.Source(codec='h264', bitrate=8e6))
    assert no_fps == P.Choice('quality', 'frame rate unknown')
    streamed = P.choose(fmt, P.Source(codec='vp9', bitrate=3e6, streamed=True))
    assert streamed == P.Choice('compressed', 'streamed video, frame rate unknown')
    assert P.choose(fmt, P.source([_video('h264')], fps=24, streamed=True)).reason == 'streamed video, bitrate unknown'


def test_source_bitrate_from_tags_file_size_and_stream_formats():
    audio = {'type': 'audio', 'selected': True, 'metadata': {'BPS': '1000000'}}
    other = {'type': 'audio', 'selected': False, 'metadata': {'BPS': '5000000'}}
    assert P.source([_video('h264', 20e6), audio]).bitrate == 20e6
    # no tag: file size over duration, minus every other track that says its rate (selected or not)
    assert P.source([_video('h264'), audio, other], file_size=30e6 * 100 / 8, duration=100).bitrate == 24e6
    subs = {'type': 'sub', 'selected': False, 'demux-bitrate': 1e5}
    assert P.source([_video('h264'), audio, other, subs], file_size=30e6 * 100 / 8, duration=100).bitrate == 23.9e6
    # a track from another file (an external audio or subtitle file) is not in this file's size
    dub = {'type': 'audio', 'selected': True, 'external': True, 'metadata': {'BPS': '3000000'}}
    assert P.source([_video('h264'), audio, other, subs, dub], file_size=30e6 * 100 / 8,
                    duration=100).bitrate == 23.9e6
    # a broken duration gives an implausible rate, treated as unknown
    assert P.source([_video('h264')], file_size=40e9, duration=4).bitrate == 0
    assert P.source([_video('h264')], stream_bitrate=3e6).bitrate == 3e6
    # a tag above the file's own rate was copied from a source by a re-encode
    stale = P.source([_video('hevc', 60e6), audio], file_size=8e6 * 7200 / 8, duration=7200)
    assert stale.bitrate == 7e6
    assert P.source([_video('hevc', 7.5e6)], file_size=8e6 * 7200 / 8, duration=7200).bitrate == 7.5e6
    assert P.source([_video('hevc', dv=5)]).dolby_vision_profile == 5
    assert P.source([{'type': 'video', 'selected': True, 'image': True}]).codec == ''
    assert P.source(None) == P.Source()


def test_cli_single_size_and_release(tmp_path, capsys):
    out = tmp_path / 'one.glsl'
    cli(['1920', '1080', '--bits', '10', '--preset', 'compressed', '-o', str(out)])
    assert out.read_text(encoding='utf-8') == P.generate(1920, 1080, 10, preset='compressed')
    cli(['--release', str(tmp_path / 'rel')])
    names = sorted(p.name for p in (tmp_path / 'rel').iterdir())
    assert names == sorted([f'luxacris-deband-{b}bit-{p}.glsl' for b in (8, 10, 12) for p in P.PRESETS]
                           + ['mpv-luxacris-deband.conf'])
    header = '\n'.join([S.TITLE, S.LICENCE]) + '\n'      # released shaders carry their title and licence
    assert all(p.read_text(encoding='utf-8').startswith(header) for p in (tmp_path / 'rel').glob('*.glsl'))
    conf = (tmp_path / 'rel' / 'mpv-luxacris-deband.conf').read_text(encoding='utf-8')
    assert conf.count('profile-cond=') == 3 and 'deband=' not in conf     # mpv's own deband as set
    with pytest.raises(SystemExit):
        cli([])


@pytest.mark.parametrize('size', [['-5', '100'], ['0', '1080'], ['1920', '15'], ['20000', '1080'], ['1920.5', '1080']])
def test_cli_refuses_a_size_it_cannot_make_and_writes_nothing(tmp_path, size, capsys):
    out = tmp_path / 'x.glsl'
    with pytest.raises(SystemExit):
        cli([*size, '-o', str(out)])
    assert not list(tmp_path.iterdir()) and 'not a' in capsys.readouterr().err


def test_cli_leaves_no_partial_file_when_the_write_fails(tmp_path, monkeypatch):
    out = tmp_path / 'one.glsl'

    def fail(self, *args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(Path, 'replace', fail)
    with pytest.raises(OSError):
        cli(['1920', '1080', '-o', str(out)])
    assert not list(tmp_path.iterdir())


def test_the_shader_pack_page_names_every_bundle_size():
    """docs/user-guide/shader-pack.md says exactly which sizes get Deband: BUNDLE_SIZES, in order."""
    page = (Path(__file__).resolve().parents[1] / 'docs' / 'user-guide' / 'shader-pack.md').read_text(encoding='utf-8')
    [row] = [line for line in page.splitlines() if line.startswith('| Deband |')]
    assert re.findall(r'\d+x\d+', row) == [f'{w}x{h}' for w, h in P.BUNDLE_SIZES]


# Deband's names say nothing: every name in the generated shader
# is a neutral token (n<k>), a texture or buffer name of the PMP family, or a
# word of GLSL, of mpv's directives or of the title and licence; the only comments are those and the
# interface header (test_hook_interface.py).
_NUMBER = re.compile(r'\b0[xX][0-9A-Fa-f]+[uU]?\b|\b\d+\.?\d*(?:[eE][-+]?\d+)?[uUfF]?')
_TOKEN = re.compile(r'n\d+|[xyzwrgba]{1,4}|gl_\w+|HOOKED_(?:raw|mul|size)|pmp_[wh]'
                    r'|PMP(?:\d+x\d+)?(?:_B\d|_(?:Y|C|RGB)_\d)?')
_MPV_WORDS = MPV_WORDS | set('Y C w h'.split())      # mpv's vocabulary (shader_words) and short names
_HEADER_WORDS = set('Lux Acris Deband SPDX License Identifier GPL or later Copyright The Lux Acris authors Source code see its LuxAcris SOURCE OFFER txt only'.split())


@pytest.mark.parametrize('text', [
    lambda: P.generate(1920, 1080, 10), lambda: P.generate(641, 359, 8, sub=(2, 1), preset='compressed', exact=True),
    lambda: P.bundle(((1920, 1080), (1280, 720)), bits=12)], ids=['plane', 'exact', 'bundle'])
def test_shader_names_are_neutral_tokens(text):
    text = text()
    lines = text.splitlines()
    head = [ln for ln in text[:text.index('//!')].splitlines() if ln]
    assert head[:4] == [S.TITLE, *S.LICENCE.splitlines()] and read_header(text)['Plugin-Version'] == str(S.VERSION)
    assert [ln for ln in lines if ln.lstrip().startswith('//') and not ln.startswith('//!')] == head
    assert '/*' not in text
    names = code_names(_NUMBER.sub(' ', '\n'.join(head[:2]) + '\n' + passes(text)))
    words = GLSL_WORDS | _MPV_WORDS | _HEADER_WORDS
    assert sorted(n for n in names if not _TOKEN.fullmatch(n) and n not in words) == []


# The generator's own Python names: its interface, Python and library names, and plain words.
_GENERATOR_WORDS = set('''
    made made_for signal version with_header
    __add__ __floordiv__ __format__ __init__ __mul__ __neg__ __radd__ __rmul__ zip
    BUCKETS BUNDLE_SIZES DEFAULTS LICENCE PASS_PREFIX PRESETS STOP class_size
    TITLE TOP VERSION _ _buffers add append bits body bool buffers bundle chroma code_scale common dict enumerate
    exact exact_gate float generate geometry glsl glue grid groups hook hooks img index int join
    kernels last len lines load lower max name neutral_names off out
    padded params parts passes plain plan plane_gate pop prefix preset preset_params prev range
    readable replace resolve rindex scale side signal sizes split src store str sub tag threads trc
    tuple when
'''.split())


def test_generator_names_and_comments_say_nothing():
    import ast
    import io
    import tokenize
    for module in ('glsl', 'kernels', 'shader'):
        source = (Path(P.__file__).parent / f'{module}.py').read_text(encoding='utf-8')
        names = set()
        for node in ast.walk(ast.parse(source)):
            # no docstring and no bare string anywhere, whatever its quotes
            assert not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                        and isinstance(node.value.value, str)), (module, node.lineno)
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.arg):
                names.add(node.arg)
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.keyword) and node.arg:
                names.add(node.arg)
            elif isinstance(node, ast.alias):
                names.add(node.asname or node.name)
        token = re.compile(r'[A-Za-z]{1,2}\d*(_\d+)?|[A-Za-z]{1,3}\d+(_\d+)?|_[A-Za-z]{1,2}\d*')
        assert sorted(n for n in names if not token.fullmatch(n) and n not in _GENERATOR_WORDS) == [], module
        comments = [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline)
                    if t.type == tokenize.COMMENT]
        assert comments == [f'# {SPDX_TAG} GPL-3.0-only',
                            '# Copyright 2026 The Lux Acris authors'], module
        assert '"""' not in source, module
    for text in (P.generate(1920, 1080, 10, readable=True),):
        lines = text.splitlines()
        head = [ln for ln in text[:text.index('//!')].splitlines() if ln]     # title, licence, interface header
        assert [ln for ln in lines if '//' in ln and not ln.startswith('//!')] == head
