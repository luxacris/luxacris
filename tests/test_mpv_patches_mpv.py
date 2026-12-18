# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player's mpv build's patches of mpv, libplacebo and FFmpeg (installer/mpv-patches, docs/dev/third-party.md), each in
a real mpv where it shows, and each patch's mark (tests/mpv_marks.py). Run the GPU tests with
LUXACRIS_INTEGRATION=1 on Windows; each checks the patched behaviour on a build that carries the patch and
upstream's on one that does not (a stock mpv, .tools\\mpv, or an earlier build), so it tells them apart.

- mpv 0002: vo-passes lists up to 128 passes a frame (upstream 64);
- mpv 0003: the glsl-shaders-disabled property names the shaders libplacebo disabled;
- libplacebo 0003: a user shader's pass text does not follow the output target unless it calls the
  linearize/delinearize helpers (on Direct3D 11 every target was another program for FXC);
- libplacebo 0004: a Direct3D 11 timer reading that ends before it starts is skipped (seen once as a pass of
  about 2^56 ns; not reproducible on demand, so its test is the patch's text and its mark);
- libplacebo 0005: the Dolby Vision enhancement layer's codes on the NLQ offset's scale (a profile 7 FEL span of
  your own, tests/media.py);
- libplacebo 0006: with static HDR10 metadata only, a PQ video's MaxCLL below its mastering peak is the tone
  curve's peak;
- libplacebo 0007: the option compact_hook_fbos (hook outputs at their declared components; the player sets it,
  config.with_hook_formats) exists, and on Direct3D 11 and Vulkan the picture is the same with it;
- libplacebo 0008: with output_fbos_float32 the PRE_OUTPUT and OUTPUT stages keep 32-bit float, and Dither's error
  diffusion at 10 bits reads the exact picture on them;
- mpv 0004 and libplacebo 0009: hooks get the frame's parameters (frame_paused, frame_duration, ...) and its
  signature (frame_signature);
- libplacebo 0010: with peak_gpu_smoothing the HDR peak detection's smoothing stays on the GPU and the picture is
  the same within a 10-bit code, also where mpv's scaler enlarges the video (measured before its pass);
- libplacebo 0011: Direct3D 11 has a buffer poll, so that with 0010's option mpv's read of the peak waits for no
  frame (fewer dropped frames than the read-back, which it drops as many as without the poll);
- libplacebo 0012: a `//!PERSIST` pass binds its own output for the frame before; a screenshot at another size
  leaves the kept outputs alone, and (with mpv 0004's count of resets) a new file's first frame does not pass
  for the frame after the last file's;
- libplacebo 0013 and mpv 0005: a hook at a plane's stage binds the same plane of the next frame;
- libplacebo 0015 and mpv 0008: such a hook binds the same plane of the frames 2 and 3 after the image too, also
  from hardware decoding (four frames mapped at once);
- libplacebo 0016: a hook at the output stage binds the frames after the image rendered up to that stage;
- libplacebo 0014 and mpv 0006: with overlays_sdr_blend, subtitles on a PQ output blend as on an SDR output (mpv
  0006: the screenshot's target can be copied, which the option needs); with libplacebo 0020, whose Vulkan
  swapchain images can be copied, the window's own picture on Vulkan too;
- mpv 0007: a Dolby Vision profile 7 video's split-off enhancement layer has the base layer's file positions, so a
  subtitle or audio track picked during play gets its packets (tests/test_dv_track_switch_mpv.py);
- FFmpeg 0001: on a flush, H.264's Direct3D 11 and Vulkan hardware decoders start afresh, so the pictures after a
  seek are software decoding's (tests/test_hw_seek_mpv.py);
- FFmpeg 0002 and mpv 0009: a PGS stream's palettes are converted with the matrix of the video they go with
  (BT.2020 over a UHD Blu-ray's HDR video), not by their height;
- mpv 0010: with image-subs-scale, image subtitles enlarged with a libplacebo scaler (steeper edges than
  bilinear, no halo with image-subs-scale-antiring), scaled again when they change, and drawn as before where
  they are not enlarged;
- libplacebo 0017: a hook at CONVERTED runs once per video frame where one at OUTPUT runs at every refresh
  (display sync), and Sharpen there gives the picture it gives at OUTPUT.
- libplacebo 0021 and 0022, mpv 0011: the frames after the image a hook at the output stage binds are rendered
  through the stages before it (hooks included, a `//!PERSIST` pass's kept outputs and the plane stages' own
  frames ahead too): the picture mpv renders for that frame.
- libplacebo 0028: with surround_power and surround_peak, Room's correction in the image's colour mapping gives
  the picture of Room's shader after it, also where the image needs no other mapping, and leaves subtitles, an
  SDR output and power 0 as they are.
- mpv 0020: the renderer takes its options only at the update the core sends after a command (and the core waits
  for it), never at a draw: a command's options reach it together, and a value one command sets and then changes
  never reaches it. set-options sets the renderer options of a map all or nothing (a refused pair leaves every one as
  it was, and the answer names it); the player's picture changes go to mpv as one, each value as it was set
  (backend.MpvBackend.picture).
- libplacebo 0029: with `levels` and its values, Brightness, Contrast and Saturation in the renderer's conversion
  to the output give the picture of their shader at CONVERTED (on an SDR output's signal, on a PQ one in the
  mapping before Room's part, also where the image needs no other mapping), with no pass of their own; off at
  `levels=no`; subtitles as they are.
- mpv 0023: a screenshot with options of its own renders the picture the window renders with them, through the
  window's colour profile and the window's loaded shaders as they are, and the window keeps its own; an option it
  cannot take is refused, and where its render is not made (or the video output renders none with options) no
  screenshot is taken from elsewhere: the command's answer says why. `each-frame` toggles whatever the options.
- libplacebo 0030 (asked for by mpv 0023 for every screenshot): a render that needs no peak detection, such as an
  HDR picture at the video's own signal, leaves the window's detected peak as it is.
mpv renders off-screen and muted (luxacris.mpv_probe)."""
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from luxacris.display_output import PEAK_PERCENTILE
from mpv_log import log_through
from mpv_marks import PATCHES, carries, mark_of, marks
from test_display_output_mpv import player  # noqa: F401 (the player in a window off every display)

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')


def patch_text(prefix):
    path = next(PATCHES.glob(f'{prefix}*.patch'))
    text = path.read_text(encoding='utf-8')
    added = [line[1:] for line in text.splitlines() if line.startswith('+') and not line.startswith('+++')]
    removed = [line[1:] for line in text.splitlines() if line.startswith('-') and not line.startswith('---')]
    return added, removed


# routine: the marks and what each patch says


def test_every_patch_has_one_mark_in_the_build_and_every_mark_a_patch():
    names = sorted(p.name for p in PATCHES.glob('*.patch'))
    listed = [m[2] for m in marks()]
    assert sorted(listed) == names and len(set(listed)) == len(listed)
    assert all(file in ('mpv.exe', 'libplacebo', 'avcodec') and text for file, text, _ in marks())


def test_a_build_that_lists_a_patch_must_carry_its_mark(tmp_path):
    file, text, patch = mark_of('libplacebo-0006-')
    dll = tmp_path / 'libplacebo-372.dll'
    dll.write_bytes(b'... frame_px_active ...')
    (tmp_path / 'mpv.exe').write_bytes(b'MZ')
    assert not carries('libplacebo-0006-', tmp_path)          # a stock build, or one before the patch
    (tmp_path / 'luxacris-install.json').write_text(json.dumps({'patches': {patch: 'x'}}), encoding='utf-8')
    with pytest.raises(AssertionError, match='lacks the mark'):
        carries('libplacebo-0006-', tmp_path)
    dll.write_bytes(b'... ' + text.encode() + b' ...')
    assert carries('libplacebo-0006-', tmp_path)


def test_the_patches_say_what_the_tests_below_measure():
    added, removed = patch_text('0002-')
    assert removed == ['#define VO_PASS_PERF_MAX 64'] + removed[1:] and '#define VO_PASS_PERF_MAX 128' in added
    added, _ = patch_text('0003-')
    assert '    {"glsl-shaders-disabled", mp_property_glsl_shaders_disabled},' in added
    # the list is brought up to date when it is read, not only after a frame's drawing (a screenshot renders too)
    at = added.index('    case VOCTRL_GET_DISABLED_SHADERS: {')
    assert '        check_disabled_hooks(vo);' in added[at:at + 4]
    added, _ = patch_text('libplacebo-0003-')
    assert sum('pl_str_find(hook->pass_body, pl_str0(' in line for line in added) == 3
    added, _ = patch_text('libplacebo-0004-')
    assert '        if (end < start) {' in added and '            continue;' in added
    added, _ = patch_text('libplacebo-0005-')
    assert '    el_repr.levels = PL_COLOR_LEVELS_FULL;' in added
    added, removed = patch_text('libplacebo-0006-')
    assert not removed
    assert '    if (src.transfer == PL_COLOR_TRC_PQ && src.hdr.max_cll > 0 &&' in added
    assert '        !(src.hdr.max_fall > src.hdr.max_cll) &&' in added      # a MaxCLL below MaxFALL: not used
    assert '            tone.input_max = max_cll;' in added       # the tone curve's source only
    added, _ = patch_text('libplacebo-0011-')
    assert '    .buf_poll               = pl_d3d11_buf_poll,' in added
    assert '        ID3D11DeviceContext_End(p->imm, (ID3D11Asynchronous *) buf_p->read_query);' in added
    # the CONVERTED stage: after the colour conversion, in the frame mixer's cached render and without it
    added, _ = patch_text('libplacebo-0017-')
    assert '            pass_hook(&inter_pass, &inter_pass.img, PL_HOOK_CONVERTED);' in added
    assert '    pass_hook(&pass, &pass.img, PL_HOOK_CONVERTED);' in added
    # the draw no longer reads the options; the core's update, the screenshot and the start do; set-options is a
    # command of the core's
    added, removed = patch_text('0020-')
    assert removed.count('    update_options(vo);') == 2 and '        update_options(vo);' in removed
    assert '    update_options(vo, false);' in added and '        update_options(vo, false);' in added
    assert '    update_options(vo, true);' in added
    assert '    { "set-options", cmd_set_options,' in added


def test_mpv_0007_gives_the_enhancement_layer_the_base_layers_positions():
    """The split-off enhancement layer's packets take the base layer packet's file position (the staging packet
    has none), so the demuxer's refresh seek runs for a track selected later; its run:
    tests/test_dv_track_switch_mpv.py."""
    added, removed = patch_text('0007-')
    assert '        dp->pos = bl_dp->pos;' in added
    assert not any('dp->pos' in line or 'dp->dts' in line for line in removed)


# the GPU tier


def probe(args, log=None, shot=None, passes=(), size=(320, 180), clip=None, **kw):
    from luxacris import mpv_probe
    from luxacris.config import executable
    return mpv_probe.run(executable('mpv'), clip, args=['--vo=gpu-next', '--hwdec=no', *args], size=size,
                         passes=passes, log_file=log, shot=shot, timeout=90, **kw)


@pytest.fixture
def sdr_clip(tmp_path):
    """A small SDR Y4M (a ramp), written here: no encoder needed."""
    w, h = 320, 180
    path = tmp_path / 'sdr.y4m'
    row = bytes(16 + (219 * x) // (w - 1) for x in range(w))
    frame = row * h + bytes([128]) * (w * h // 2)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(24):
            out.write(b'FRAME\n' + frame)
    return path


def hook_file(tmp_path, name, body, passes=1, hook='MAIN'):
    text = ''.join(f'//!HOOK {hook}\n//!BIND HOOKED\n//!DESC {name} {i}\nvec4 hook() {{ {body} }}\n\n'
                   for i in range(passes))
    path = tmp_path / f'{name}.glsl'
    path.write_text(text, encoding='utf-8')
    return path


def listed_passes(result):
    return [p.get('desc') or '' for p in (result.get('vo-passes') or {}).get('fresh') or []]


@pytest.mark.integration
def test_vo_passes_lists_up_to_128_passes(sdr_clip, tmp_path):
    """70 one-pass MAIN hooks: the build lists all of them and the frame's output pass; upstream stops at 64."""
    hooks = hook_file(tmp_path, 'n pass', 'return HOOKED_tex(HOOKED_pos);', passes=70)
    result = probe([f'--glsl-shaders={hooks}'], clip=sdr_clip, passes=('n pass 0',))
    names = listed_passes(result)
    if carries('0002-'):
        assert len(names) > 70 and all(f'n pass {i}' in names for i in range(70)), names
    else:
        assert len(names) == 64 and 'n pass 69' not in names, names


@pytest.mark.integration
def test_a_shader_libplacebo_disabled_is_named(sdr_clip, tmp_path):
    """A hook that does not compile: libplacebo disables it; the build lists its file in glsl-shaders-disabled
    (a good one beside it is not listed). Upstream has no such property."""
    bad = hook_file(tmp_path, 'n bad', 'return no_such_thing(HOOKED_pos);')
    good = hook_file(tmp_path, 'n good', 'return HOOKED_tex(HOOKED_pos);')
    from luxacris import mpv_probe
    props = (*mpv_probe.PROPERTIES, 'glsl-shaders-disabled')
    result = probe([f'--glsl-shaders={good}{os.pathsep}{bad}'],
                   clip=sdr_clip, passes=('n good',), properties=props)
    listed = result.get('glsl-shaders-disabled')
    if carries('0003-'):
        assert [Path(p).name for p in listed or []] == [bad.name], (listed, result.get('output'))
    else:
        assert listed is None


def hook_source(log_text, marker):
    """The GLSL of the pass whose source holds `marker`, from libplacebo's trace log ("[ n] line")."""
    blocks, cur = [], None
    for line in log_text.splitlines():
        body = line.split('libplacebo]', 1)[-1].strip() if 'libplacebo]' in line else None
        if body is not None and re.match(r'(compute|fragment|vertex) shader source:', body):
            cur = []
            blocks.append(cur)
        elif cur is not None and body is not None and re.match(r'\[\s*\d+\]', body):
            cur.append(re.sub(r'^\[\s*\d+\]\s?', '', body))
        else:
            cur = None
    return [b for b in ('\n'.join(b) for b in blocks) if marker in b]


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_user_shader_does_not_follow_the_output_target(sdr_clip, tmp_path, api):
    """A LUMA hook that never calls linearize/delinearize, on two SDR targets that differ only in contrast: with
    the patch its pass text is the same on both (and holds no helper); without it, on Direct3D 11 the helpers'
    constants differ (on Vulkan they are specialization constants, the same text either way)."""
    hook = hook_file(tmp_path, 'n trc', 'return HOOKED_texOff(0) * 1.0001;', hook='LUMA')
    texts = []
    for contrast in (1000, 3000):
        log = tmp_path / f'{api}-{contrast}.log'
        probe([f'--gpu-api={api}', f'--glsl-shaders={hook}', '--msg-level=all=warn,vo/gpu-next/libplacebo=trace',
               '--target-trc=bt.1886', '--target-prim=bt.709', '--target-peak=203', f'--target-contrast={contrast}'],
              clip=sdr_clip, log=log, passes=('n trc',))
        found = hook_source(log.read_text(encoding='utf-8', errors='replace'), '1.0001')
        assert found, f'no pass source in {log}'
        texts.append(found[0])
    if carries('libplacebo-0003-'):
        assert texts[0] == texts[1]
        assert '#define linearize' not in texts[0] and '#define delinearize' not in texts[0]
    else:
        assert '#define linearize' in texts[0]
        if api == 'd3d11':
            assert texts[0] != texts[1]


def write_ramp(path, width=320, height=180):
    """A 10-bit PQ ramp of 0.1 to 300 nits (neutral chroma), Y4M."""
    from test_hdr_black_mpv import pq_code
    row = b''.join((64 + round(876 * pq_code(0.1 * 3000 ** (x / (width - 1))))).to_bytes(2, 'little')
                   for x in range(width))
    frame = row * height + (512).to_bytes(2, 'little') * (width * height // 2)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420p10 XYSCSS=420P10\n'.encode())
        for _ in range(48):
            out.write(b'FRAME\n' + frame)
    return path


def hdr10(source, path, max_cll, max_fall=100):
    """10-bit HEVC with HDR10 metadata: a 4000-nit mastering display (black 0.005), MaxCLL `max_cll` and
    MaxFALL `max_fall`."""
    from luxacris.config import executable
    params = ('colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited:hdr10=1:'
              'master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(40000000,50):'
              f'max-cll={max_cll},{max_fall}:log-level=error')
    result = subprocess.run([executable('mpv'), '--no-config', '--really-quiet', str(source), '--length=2',
                             '--vf=format=yuv420p10', '--ovc=libx265',
                             f'--ovcopts=preset=ultrafast,x265-params=%{len(params)}%{params}', f'--o={path}'],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    if result.returncode or not path.is_file():
        pytest.skip('this mpv cannot encode HEVC (libx265)')
    return path


@pytest.mark.integration
def test_maxcll_below_the_mastering_peak_is_the_static_peak(tmp_path):
    """Content up to 300 nits mastered on a 4000-nit display, MaxCLL 300, a 1000-nit PQ target, peak detection
    off: with the patch the picture fits (no tone map) and 300 nits shows as 300; without it the curve maps
    4000 -> 1000 and 300 nits shows darker (about 165 with Spline). MaxCLL 0 (unknown), and a MaxCLL below
    MaxFALL (wrong metadata: 300 under 400), keep the mastering peak on every build, and what the display is told
    (video-target-params) is the same either way."""
    from luxacris import mpv_probe
    from test_local_display_options_mpv import SHOT, pq_nits, read_png
    ramp = write_ramp(tmp_path / 'ramp.y4m')
    target = ['--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020', '--target-gamut=bt.2020',
              '--target-peak=1000', '--target-contrast=inf', '--hdr-compute-peak=no', '--tone-mapping=spline',
              '--dither=no', '--deband=no', '--hdr-contrast-recovery=0', *SHOT]
    patched = carries('libplacebo-0006-')
    seen = {}
    for cll, fall in ((300, 100), (0, 100), (300, 400)):
        clip = hdr10(ramp, tmp_path / f'cll{cll}-{fall}.mkv', cll, fall)
        shot = tmp_path / f'cll{cll}-{fall}.png'
        result = probe(target, clip=clip, shot=shot)
        tone = [d for _, d, *_ in mpv_probe.pass_times(result.get('vo-passes')) if 'tone map' in d]
        width, height, pixel = read_png(shot)
        top = pq_nits(pixel(width - 3, height // 2)[1])         # near the ramp's 300-nit end
        seen[cll, fall] = (tone, top, result.get('video-target-params'))
        if (cll, fall) == (300, 100) and patched:
            assert not tone, tone
            assert top == pytest.approx(0.1 * 3000 ** ((width - 3) / (width - 1)), rel=0.03), top
        else:
            assert any('(4000 -> 1000)' in n for n in tone), tone
            assert top < 230, top
    assert seen[300, 100][2] == seen[0, 100][2]


FEL_ARGS = ['--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020', '--target-gamut=bt.2020',
            '--target-peak=10000', '--target-contrast=inf', '--tone-mapping=clip', '--hdr-compute-peak=no',
            '--dither=no', '--deband=no']


@pytest.mark.integration
def test_the_enhancement_layer_adds_about_nothing_to_the_letterbox_bars(tmp_path):
    """A profile 7 FEL clip's letterbox bars carry about no residual, so with the layer composed they stay about
    as the base layer alone leaves them. With the layer's codes normalised as limited range (upstream), every
    residual is shifted by about half a step and the bars move by 46 to 62 PNG16 codes summed over R, G and B
    (four frames of the clip, a PQ output with no tone map); on the NLQ offset's scale (the patch) by 6 to 26."""
    import media
    from test_local_display_options_mpv import SHOT, read_png
    path, at = media.span('dolby-vision-7-fel')
    pictures = {}
    for layer in (True, False):
        shot = tmp_path / f'{"el" if layer else "bl"}.png'
        args = [*FEL_ARGS, *SHOT, f'--start={at + 1.0:.3f}'] + ([] if layer else ['--vf=format=enhancement-layer=no'])
        result = probe(args, clip=path, shot=shot, size=(1920, 1080), passes=('enhancement layer',) if layer else ())
        assert shot.is_file(), result.get('output')
        if layer and not result.get('passes-seen'):
            pytest.skip('this mpv adds no enhancement layer (no such pass)')
        pictures[layer] = read_png(shot)
    width, height, el = pictures[True]
    bl = pictures[False][2]
    row_max = [max(max(bl(x, y)) for x in range(0, width, 64)) for y in range(height)]
    floor = min(row_max)            # the bars' level
    if floor > 512 / 65535:
        # an mpv that lifts the video's black (no libplacebo-0002-): there the same residual moves the bars' PQ
        # codes about 1/20 as far (1 against 20 to 30 PNG16 codes, upstream normalisation), too little to tell
        pytest.skip('this mpv lifts the letterbox bars above black')
    bars = [y for y in range(height) if row_max[y] <= floor + 64 / 65535]
    rows = [y for y in bars if 16 <= y < height // 4 or 3 * height // 4 <= y < height - 16][::8]
    assert len(rows) > 10, f'no letterbox bars in {path} at {at + 1.0:.3f} s'
    shift = [sum(el(x, y)[c] - bl(x, y)[c] for y in rows for x in range(0, width, 16)) * 65535
             / (len(rows) * len(range(0, width, 16))) for c in range(3)]
    moved = sum(abs(s) for s in shift)
    if carries('libplacebo-0005-'):
        assert moved < 35, shift
    else:
        assert moved > 35, shift


@pytest.mark.integration
def test_a_hook_after_the_full_enhancement_layer_sees_the_whole_frame_and_an_identity_one_changes_nothing(tmp_path):
    """The stage after a Dolby Vision full enhancement layer (libplacebo-0019-, DOVI_COMPOSED): an identity hook
    there leaves the picture with the layer as it is, and a hook there sees the whole 3840x2160 frame also under a
    crop (which applies after it), so Restore's and Deband's forms, made for the video's size, run there."""
    import media
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('libplacebo-0019-'):
        pytest.skip('this mpv has no hook stage after the enhancement layer')
    path, at = media.span('dolby-vision-7-fel')
    hooks = {'identity': 'vec4 hook() { return HOOKED_tex(HOOKED_pos); }',
             'whole': ('vec4 hook() { bool whole = HOOKED_size.x > 3839.5 && HOOKED_size.y > 2159.5;\n'
                       '              return vec4(whole ? 0.5 : 0.1, 0.5, 0.5, 1.0); }')}
    pictures = {}
    for name, hook, crop in (('none', None, ''), ('identity', 'identity', ''),
                             ('whole', 'whole', ''), ('whole-crop', 'whole', '--video-crop=2880x1620+500+300')):
        shot = tmp_path / f'{name}.png'
        args = [*FEL_ARGS, *SHOT, f'--start={at + 1.0:.3f}', *([crop] if crop else [])]
        if hook:
            glsl = tmp_path / f'{name}.glsl'
            glsl.write_text(f'//!HOOK DOVI_COMPOSED\n//!BIND HOOKED\n//!DESC probe\n{hooks[hook]}\n', encoding='utf-8')
            args.append(f'--glsl-shaders={glsl}')
        result = probe(args, clip=path, shot=shot, size=(1920, 1080))
        assert shot.is_file(), result.get('output')
        pictures[name] = read_png(shot)
    width, height, plain = pictures['none']
    same = pictures['identity'][2]
    assert all(plain(x, y) == same(x, y) for y in range(0, height, 5) for x in range(0, width, 5))
    for name in ('whole', 'whole-crop'):
        w, h, px = pictures[name]
        assert px(w // 2, h // 2)[1] > 0.4, (name, px(w // 2, h // 2))      # about 0.51; 0.1 Y' gives under 0.1


@pytest.mark.integration
@pytest.mark.parametrize('crop, scale, size', [('1920x1080+960+540', 'spline36', (1920, 1080)),
                                              ('3840x1606+0+277', 'spline36', (3840, 1606)),
                                              ('960x540+1400+800', 'bilinear', (1920, 1080))])
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_crop_with_a_hook_after_the_full_enhancement_layer_shows_the_crop(tmp_path, crop, scale, size, api):
    """Under a crop the stage after a Dolby Vision full enhancement layer works on the whole frame and the crop is
    cut out by the main scaler, also where the crop is shown at 1:1 (no scaling) or with bilinear (sampled in
    place), and after a MAIN hook (Denoise's form after the layer hooks there, leaving a texture): the picture
    with identity hooks there is the cropped picture without it within two 10-bit codes
    (the crop is cut out of the stage's 32-bit float picture: a third of the pixels move by one code)."""
    import media
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('libplacebo-0019-'):
        pytest.skip('this mpv has no hook stage after the enhancement layer')
    path, at = media.span('dolby-vision-7-fel')
    glsl = tmp_path / 'identity.glsl'
    glsl.write_text('//!HOOK DOVI_COMPOSED\n//!BIND HOOKED\n//!DESC probe\n'
                    'vec4 hook() { return HOOKED_tex(HOOKED_pos); }\n\n'
                    '//!HOOK MAIN\n//!BIND HOOKED\n//!DESC probe main\n'
                    'vec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    pictures = {}
    for name in ('none', 'identity'):
        shot = tmp_path / f'{name}.png'
        args = [*FEL_ARGS, *SHOT, f'--start={at + 1.0:.3f}', f'--video-crop={crop}', f'--scale={scale}', f'--gpu-api={api}',
                *([f'--glsl-shaders={glsl}'] if name == 'identity' else [])]
        result = probe(args, clip=path, shot=shot, size=size)
        assert shot.is_file(), (result.get('reason'), result.get('output'))
        pictures[name] = read_png(shot)
    width, height, plain = pictures['none']
    same = pictures['identity'][2]
    off = [max(abs(a - b) for a, b in zip(plain(x, y), same(x, y))) * 65535
           for y in range(8, height - 8, 4) for x in range(8, width - 8, 4)]
    assert max(off) <= 130 and sum(v > 70 for v in off) < 0.001 * len(off), (max(off), sum(v > 70 for v in off))


COMPACT_HOOKS = """//!HOOK LUMA
//!BIND HOOKED
//!SAVE NHALF
//!COMPONENTS 1
//!DESC n half
vec4 hook() { return vec4(HOOKED_texOff(0).x * 0.5, 0.25, 0.5, 0.75); }

//!HOOK LUMA
//!BIND HOOKED
//!BIND NHALF
//!COMPONENTS 1
//!DESC n sum
vec4 hook() { return vec4(HOOKED_texOff(0).x * 0.5 + NHALF_texOff(0).x, 0.0, 0.0, 0.0); }

//!HOOK CHROMA
//!BIND HOOKED
//!COMPONENTS 2
//!DESC n chroma
vec4 hook() { return vec4(HOOKED_texOff(0).xy, 0.0, 0.0); }
"""


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_hook_outputs_at_their_components_leave_the_picture_as_it_is(sdr_clip, tmp_path, api):
    """Hooks declaring one and two components, one reading another's saved output: the window's picture is the
    same with compact_hook_fbos on as off, and the option is in effect: libplacebo makes hook outputs with
    fewer than four components (its texture log), which it never does without it. Without the patch
    libplacebo does not know the option and says so (an error in the log)."""
    hooks = tmp_path / 'compact.glsl'
    hooks.write_text(COMPACT_HOOKS, encoding='utf-8')
    shots, logs = {}, {}
    for opts in ('', 'compact_hook_fbos=yes'):
        shot, log = tmp_path / f'shot{len(shots)}.png', tmp_path / f'log{len(shots)}.txt'
        probe([f'--gpu-api={api}', f'--glsl-shaders={hooks}', f'--libplacebo-opts={opts}', '--dither=no',
               '--screenshot-high-bit-depth=yes', '--msg-level=all=warn,vo/gpu-next/libplacebo=debug'],
              clip=sdr_clip, shot=shot, log=log, passes=('n sum',))
        shots[opts] = shot.read_bytes()
        logs[opts] = log.read_text(encoding='utf-8', errors='replace')
    unknown = "option 'compact_hook_fbos'" in logs['compact_hook_fbos=yes']
    def narrow(log_text):
        """The texture formats of fewer than four components libplacebo made (r16f, rg8, ...)."""
        made = re.findall(r'creating \d+x\d+x\d+ texture with format (\w+)', log_text)
        assert made, 'no texture log'
        return {f for f in made if len(re.match(r'[rgba]*', f)[0]) in (1, 2, 3)}
    if carries('libplacebo-0007-'):
        assert not unknown
        assert shots[''] == shots['compact_hook_fbos=yes']
        assert narrow(logs['compact_hook_fbos=yes']) - narrow(logs['']), 'the option is not in effect'
    else:
        assert unknown


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_dithers_calibration_is_stored_as_the_picture_it_corrects(sdr_clip, tmp_path, api):
    """With compact_hook_fbos on, as the player sets it, Error diffusion's calibration (is fp16
    conversion truncating?) is stored in a texture of four components, as the picture it corrects is; declared
    with one component it gets a one-component texture."""
    if not carries('libplacebo-0007-'):
        pytest.skip('the build has no compact_hook_fbos (libplacebo-0007)')
    from luxacris import dither
    shader = dither.shader_file(8, tmp_path)
    log = tmp_path / 'log.txt'
    probe([f'--gpu-api={api}', f'--glsl-shaders={shader}', '--libplacebo-opts=compact_hook_fbos=yes', '--dither=no',
           '--dither-depth=8', '--msg-level=all=warn,vo/gpu-next/libplacebo=debug'],
          clip=sdr_clip, shot=tmp_path / 'shot.png', log=log, passes=('luxacris dither',))
    text = log.read_text(encoding='utf-8', errors='replace')
    made = re.findall(r'creating (\d+)x(\d+)x\d+ texture with format (\w+)', text)
    calibration = {f for w, h, f in made if (w, h) == ('1', '1')}
    assert calibration, 'no 1x1 texture in the log'
    assert all(len(re.match(r'[rgba]*', f)[0]) == 4 for f in calibration), calibration


FINE_OUTPUT_HOOKS = """//!HOOK OUTPUT
//!BIND HOOKED
//!DESC n fine
vec4 hook() { return vec4(vec3(0.5 + 1.0 / 8192.0), 1.0); }

//!HOOK OUTPUT
//!BIND HOOKED
//!DESC n magnify
vec4 hook() { return vec4(clamp((HOOKED_tex(HOOKED_pos).rgb - 0.5) * 2048.0, 0.0, 1.0), 1.0); }
"""


def made_formats(log_text):
    """The texture formats libplacebo made (its debug log)."""
    return set(re.findall(r'creating \d+x\d+x\d+ texture with format (\w+)', log_text))


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_output_stages_in_32_bit_float_keep_what_a_hook_wrote(sdr_clip, tmp_path, api):
    """An OUTPUT hook writes 0.5 + 1/8192 and the next one magnifies its difference from 0.5 by 2048. With
    output_fbos_float32 the second sees what the first wrote (0.25 out) and the stage's textures are 32-bit float
    (the texture log); in 16-bit float, whose step at 0.5 is 1/2048, it sees 0.5 (0 out), as it does with the
    option off on every build. Without the patch libplacebo does not know the option."""
    from test_local_display_options_mpv import SHOT, read_png
    hooks = tmp_path / 'fine.glsl'
    hooks.write_text(FINE_OUTPUT_HOOKS, encoding='utf-8')
    seen, logs = {}, {}
    for opts in ('', 'output_fbos_float32=yes'):
        shot, log = tmp_path / f'shot{len(seen)}.png', tmp_path / f'log{len(seen)}.txt'
        probe([f'--gpu-api={api}', f'--glsl-shaders={hooks}', f'--libplacebo-opts={opts}', '--dither=no', *SHOT,
               '--msg-level=all=warn,vo/gpu-next/libplacebo=debug'], clip=sdr_clip, shot=shot, log=log,
              passes=('n magnify',))
        width, height, pixel = read_png(shot)
        seen[opts] = pixel(width // 2, height // 2)
        logs[opts] = log.read_text(encoding='utf-8', errors='replace')
    assert all(v < 1 / 255 for v in seen['']), seen
    assert 'rgba32f' not in made_formats(logs[''])
    if carries('libplacebo-0008-'):
        assert all(v == pytest.approx(0.25, abs=1 / 255) for v in seen['output_fbos_float32=yes']), seen
        assert 'rgba32f' in made_formats(logs['output_fbos_float32=yes'])
    else:
        assert "option 'output_fbos_float32'" in logs['output_fbos_float32=yes']
        assert all(v < 1 / 255 for v in seen['output_fbos_float32=yes']), seen


FLAT_CODE = 1802 / 2048 * 1023 + 0.12       # 10-bit codes: 0.12 above a 16-bit float step (half a code wide here)


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_dither_at_10_bits_reads_the_exact_picture_on_32_bit_output_stages(sdr_clip, tmp_path, api):
    """A flat picture at FLAT_CODE written by an OUTPUT hook before Error diffusion at 10 bits, as the player runs it
    (dither=no, dither-depth=10). Error diffusion keeps the picture's mean, so the mean of the 10-bit codes is what
    Dither read. With output_fbos_float32 that is the hook's value (within 0.04 of a code) and Dither's calibration
    is stored in 32-bit float (libplacebo's texture log); in 16-bit float it reads the value rounded to the step
    below (truncated, then its interval's midpoint) or to the nearest step, at least 0.08 of a code off, and the
    calibration is 16-bit. Without the patch libplacebo does not know the option."""
    from luxacris import dither
    from test_local_display_options_mpv import SHOT, read_png
    hooks = tmp_path / 'flat.glsl'
    hooks.write_text(f'//!HOOK OUTPUT\n//!BIND HOOKED\n//!DESC n flat\n'
                     f'vec4 hook() {{ return vec4(vec3({FLAT_CODE / 1023!r}), 1.0); }}\n', encoding='utf-8')
    shader = dither.shader_file(10, tmp_path, phase=6)
    means, logs = {}, {}
    for opts in ('', 'output_fbos_float32=yes'):
        shot, log = tmp_path / f'shot{len(means)}.png', tmp_path / f'log{len(means)}.txt'
        probe([f'--gpu-api={api}', f'--glsl-shaders={hooks}{os.pathsep}{shader}', f'--libplacebo-opts={opts}',
               '--dither=no', '--dither-depth=10', *SHOT, '--msg-level=all=warn,vo/gpu-next/libplacebo=debug'],
              clip=sdr_clip, shot=shot, log=log, passes=('luxacris dither',))
        width, height, pixel = read_png(shot)
        codes = [round(pixel(x, y)[1] * 1023) for y in range(8, height - 8, 2) for x in range(8, width - 8, 2)]
        means[opts] = sum(codes) / len(codes)
        logs[opts] = log.read_text(encoding='utf-8', errors='replace')

    def calibration(log_text):
        made = re.findall(r'creating (\d+)x(\d+)x\d+ texture with format (\w+)', log_text)
        return {f for w, h, f in made if (w, h) == ('1', '1')}
    assert abs(means[''] - FLAT_CODE) >= 0.08, means
    assert calibration(logs['']) and 'rgba32f' not in calibration(logs['']), calibration(logs[''])
    if carries('libplacebo-0008-'):
        assert abs(means['output_fbos_float32=yes'] - FLAT_CODE) < 0.04, means
        assert calibration(logs['output_fbos_float32=yes']) == {'rgba32f'}
        assert 'Found no 32-bit float format' not in logs['output_fbos_float32=yes']
    else:
        assert "option 'output_fbos_float32'" in logs['output_fbos_float32=yes']


FRAME_PARAMS = """//!PARAM frame_paused
//!TYPE DYNAMIC int
7

//!PARAM frame_duration
//!TYPE DYNAMIC float
7.0

//!PARAM frame_vsyncs
//!TYPE DYNAMIC int
7

//!HOOK OUTPUT
//!BIND HOOKED
//!DESC n frame params
vec4 hook() { return vec4(float(frame_paused) / 8.0, frame_duration * 4.0, float(frame_vsyncs) / 8.0, 1.0); }
"""

FRAME_SIGNATURE = """//!HOOK OUTPUT
//!BIND HOOKED
//!DESC n signature
vec4 hook() { return vec4(float(frame_signature & 255u) / 255.0, float((frame_signature >> 8) & 255u) / 255.0,
                          0.5, 1.0); }
"""


@pytest.mark.integration
def test_hooks_get_the_frame_parameters(sdr_clip, tmp_path):
    """mpv 0004: a hook's DYNAMIC parameters frame_paused, frame_duration and frame_vsyncs are filled in (paused:
    1; 1/24 s, on the first frame from the container's rate; no display sync: 0); upstream leaves them at their
    declared 7. libplacebo 0009: a hook reads the
    frame's signature (frame_signature), which differs between two frames of the clip; upstream has no such
    variable and libplacebo disables the shader: it does not run (on a build with mpv 0003,
    glsl-shaders-disabled names it)."""
    from luxacris import mpv_probe
    from test_local_display_options_mpv import SHOT, read_png
    params = tmp_path / 'params.glsl'
    params.write_text(FRAME_PARAMS, encoding='utf-8')
    shot = tmp_path / 'params.png'
    probe([f'--glsl-shaders={params}', '--dither=no', *SHOT], clip=sdr_clip, shot=shot, passes=('n frame params',))
    width, height, pixel = read_png(shot)
    r, g, b = pixel(width // 2, height // 2)[:3]
    if carries('0004-'):
        assert (r, g, b) == (pytest.approx(1 / 8, abs=1 / 255), pytest.approx(4 / 24, abs=1 / 255),
                             pytest.approx(0, abs=1 / 255)), (r, g, b)
    else:
        assert (r, g, b) == (pytest.approx(7 / 8, abs=1 / 255), 1.0, pytest.approx(7 / 8, abs=1 / 255)), (r, g, b)

    signature = tmp_path / 'signature.glsl'
    signature.write_text(FRAME_SIGNATURE, encoding='utf-8')
    props = (*mpv_probe.PROPERTIES, 'glsl-shaders-disabled')
    if not carries('libplacebo-0009-'):
        # The shader never runs: its pass is not in vo-passes and the picture is the plain one, where the same
        # shader with a constant for the signature runs (its pass listed, its colour everywhere). Each run waits
        # for a pass-through hook that always runs, so vo-passes holds a frame drawn with the shader asked for.
        # With mpv 0003 glsl-shaders-disabled names it (not the constant one); upstream mpv has no such property.
        constant = tmp_path / 'constant.glsl'
        constant.write_text(FRAME_SIGNATURE.replace('frame_signature', '0x1234u'), encoding='utf-8')
        always = hook_file(tmp_path, 'n always', 'return HOOKED_tex(HOOKED_pos);', hook='OUTPUT')
        seen = {}
        for name, shader in (('plain', None), ('signature', signature), ('constant', constant)):
            shot = tmp_path / f'{name}.png'
            shaders = os.pathsep.join(str(s) for s in (always, shader) if s)
            result = probe([f'--glsl-shaders={shaders}', '--dither=no', *SHOT], clip=sdr_clip, shot=shot,
                           passes=('n always 0', *(('n signature',) if shader == constant else ())),
                           properties=props)
            descs = [d for _, d, *_ in mpv_probe.pass_times(result.get('vo-passes'))]
            assert result.get('passes-seen') and any('n always 0' in d for d in descs), (name, result)
            ran = any('n signature' in d for d in descs)
            width, height, pixel = read_png(shot)
            colours = [c for x in (2, width // 2, width - 3) for c in pixel(x, height // 2)[:3]]
            seen[name] = ran, colours, result.get('glsl-shaders-disabled')
        assert seen['constant'][:2] == (True, pytest.approx([0x34 / 255, 0x12 / 255, 0.5] * 3, abs=1 / 255)), seen
        assert seen['signature'][:2] == (False, pytest.approx(seen['plain'][1], abs=1 / 255)), seen
        if carries('0003-'):
            assert [Path(p).name for p in seen['signature'][2] or []] == [signature.name], seen
            assert not seen['constant'][2], seen
        else:
            assert seen['signature'][2] is None, seen
        return
    values = []
    for steps in (0, 2):
        shot = tmp_path / f'signature{steps}.png'
        result = probe([f'--glsl-shaders={signature}', '--dither=no', *SHOT], clip=sdr_clip, shot=shot,
                       passes=('n signature',), properties=props, steps=steps)
        assert not result.get('glsl-shaders-disabled'), result.get('glsl-shaders-disabled')
        width, height, pixel = read_png(shot)
        values.append(tuple(round(v * 255) for v in pixel(width // 2, height // 2)[:3]))
    assert values[0][:2] != values[1][:2] and all(v[2] in (127, 128) for v in values), values


PERSIST_COUNT = """//!HOOK OUTPUT
//!BIND HOOKED
//!BIND OUTPUT_PREV
//!PERSIST
//!DESC n persist
vec4 hook() {
    float before = OUTPUT_PREV_valid != 0 ? OUTPUT_PREV_tex(OUTPUT_PREV_pos).b : 0.0;
    return vec4(0.25, 0.5, before + 1.0 / 32.0, 1.0);
}
"""


@pytest.mark.integration
def test_a_persist_pass_reads_its_output_for_the_frame_before(sdr_clip, tmp_path):
    """libplacebo 0012: a `//!PERSIST` pass binds its own output for the previous frame (`OUTPUT_PREV`,
    with `OUTPUT_PREV_valid`): a pass that adds 1/32 to it counts the frames shown in a row, 1 on the
    first frame and 4 after three frame steps. The screenshot renders the frame again on its own, with the
    signature it was shown with (mpv 0004 through libplacebo 0009's pl_render_image_signed), so it neither
    counts nor breaks the count. Upstream does not know the directive and rejects the shader."""
    from test_local_display_options_mpv import SHOT, read_png
    shader = tmp_path / 'persist.glsl'
    shader.write_text(PERSIST_COUNT, encoding='utf-8')
    if not carries('libplacebo-0012-'):
        log = tmp_path / 'persist.log'
        probe([f'--glsl-shaders={shader}'], clip=sdr_clip, log=log)
        assert "Unrecognized command 'PERSIST'" in log.read_text(encoding='utf-8', errors='replace')
        return
    counts = []
    for steps in (0, 3):
        shot = tmp_path / f'persist{steps}.png'
        probe([f'--glsl-shaders={shader}', '--dither=no', *SHOT], clip=sdr_clip, shot=shot,
              passes=('n persist',), steps=steps)
        width, height, pixel = read_png(shot)
        r, g, b = pixel(width // 2, height // 2)[:3]
        assert (r, g) == (pytest.approx(0.25, abs=1 / 255), pytest.approx(0.5, abs=1 / 255)), (r, g)
        counts.append(b * 32)
    assert counts == [pytest.approx(1, abs=0.1), pytest.approx(4, abs=0.1)], counts


# A paused mpv that runs `actions` in turn ({'cmd': [...], 'wait': 'frame' | 'restart' | 'none'}), each after the
# one before has shown its frame (and `settle` seconds), then saves the window's picture: the probe's window and
# process, with this script instead of the probe's.
SEQUENCE = r"""local utils = require 'mp.utils'
local unpack = table.unpack or unpack
local cfg = utils.parse_json([==[@CONFIG@]==])
local done, started, restarts, frames = false, false, 0, {}

local function finish(reason)
  if done then return end
  done = true
  local r = {reason = reason, frames = frames}
  if cfg.shot ~= '' and reason == 'done' then
    local ok = mp.commandv('screenshot-to-file', cfg.shot, 'window')
    r.shot = ok and true or false
  end
  local f = io.open(cfg.out, 'w')
  if f then
    f:write(utils.format_json(r))
    f:close()
  end
  mp.command('quit')
end

local function run(k)
  frames[#frames + 1] = mp.get_property_number('estimated-frame-number', -1)
  if k > #cfg.actions then
    finish('done')
    return
  end
  local a = cfg.actions[k]
  local frame, restarted = mp.get_property_number('estimated-frame-number', -1), restarts
  mp.commandv(unpack(a.cmd))
  local timer
  timer = mp.add_periodic_timer(0.02, function()
    if a.wait == 'none' or (a.wait == 'restart' and restarts > restarted)
        or (a.wait == 'frame' and mp.get_property_number('estimated-frame-number', -1) ~= frame) then
      timer:kill()
      mp.add_timeout(cfg.settle, function() run(k + 1) end)
    end
  end)
end

mp.add_timeout(cfg.timeout, function() finish('timeout') end)
mp.register_event('end-file', function(e)
  if e.reason == 'error' then finish('error') end
end)
mp.register_event('playback-restart', function()
  restarts = restarts + 1
  if started then return end
  started = true
  mp.add_timeout(cfg.first, function() run(1) end)   -- the first frame compiles the shaders
end)
"""


def sequence(args, clip, actions, shot, size=(320, 180), settle=0.5, first=2.0, timeout=60):
    from luxacris import mpv_probe
    from luxacris.config import executable
    config = {'out': '', 'shot': str(shot), 'actions': actions, 'settle': settle, 'first': first,
              'timeout': timeout, 'paused': True}
    original = mpv_probe.SCRIPT
    mpv_probe.SCRIPT = SEQUENCE
    try:
        return mpv_probe._run(executable('mpv'), clip, ['--vo=gpu-next', '--hwdec=no', *args], size, config,
                              timeout, None)
    finally:
        mpv_probe.SCRIPT = original


STEP = {'cmd': ['frame-step'], 'wait': 'frame'}

PERSIST_SIZE = """//!HOOK OUTPUT
//!BIND HOOKED
//!BIND OUTPUT_PREV
//!PERSIST
//!DESC n persist size
vec4 hook() {
    vec4 before = OUTPUT_PREV_valid != 0 ? OUTPUT_PREV_tex(OUTPUT_PREV_pos) : vec4(0.0);
    bool other = OUTPUT_PREV_valid != 0 && any(notEqual(OUTPUT_PREV_size, HOOKED_size));
    return vec4(other || before.r > 0.5 ? 1.0 : 0.25, 0.5, before.b + 1.0 / 32.0, 1.0);
}
"""


@pytest.mark.integration
def test_a_screenshot_at_another_size_leaves_a_persist_pass_s_outputs_alone(sdr_clip, tmp_path):
    """libplacebo 0012: a screenshot at the video's size (320 x 180) of a frame shown in a 640 x 360 window
    renders the `//!PERSIST` pass again at that size, into a texture of its own: the outputs kept for the next
    frame stay the window's. A pass that marks (red 1) a previous output of another size than its own, and keeps
    the mark, counts 4 frames unmarked after a screenshot on frames 0 and 1 and three steps. Without it (the
    first build with the patch) the screenshot's output was kept: marked from frame 1 on."""
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('libplacebo-0012-'):
        pytest.skip('this build has no PERSIST passes (the test above checks that upstream rejects them)')
    shader = tmp_path / 'persist.glsl'
    shader.write_text(PERSIST_SIZE, encoding='utf-8')
    shot = tmp_path / 'persist.png'
    video = {'cmd': ['screenshot-to-file', str(tmp_path / 'video.png'), 'video'], 'wait': 'none'}
    result = sequence([f'--glsl-shaders={shader}', '--dither=no', *SHOT], sdr_clip,
                      [video, STEP, video, STEP, STEP], shot, size=(640, 360))
    assert result.get('reason') == 'done' and result.get('shot'), result
    assert (tmp_path / 'video.png').is_file(), result
    width, height, pixel = read_png(shot)
    assert (width, height) == (640, 360)
    r, g, b = pixel(width // 2, height // 2)[:3]
    assert (r, g, b * 32) == (pytest.approx(0.25, abs=1 / 255), pytest.approx(0.5, abs=1 / 255),
                              pytest.approx(4, abs=0.1)), (r, g, b * 32, result.get('frames'))


PERSIST_RESET = """//!HOOK MAIN
//!BIND HOOKED
//!BIND MAIN_PREV
//!PERSIST
//!DESC n persist reset
vec4 hook() {
    bool other = MAIN_PREV_valid != 0 && any(notEqual(MAIN_PREV_size, HOOKED_size));
    bool same = MAIN_PREV_valid != 0 && !other;
    return vec4(other ? 1.0 : 0.0, same ? 1.0 : 0.0, 0.0, 1.0);
}
"""


@pytest.mark.integration
def test_a_persist_pass_does_not_take_a_frame_before_a_new_file_for_the_one_before(sdr_clip, tmp_path):
    """libplacebo 0012 and mpv 0004: the frame queue numbers its frames from 0 again after a seek or a new file,
    and mpv counts the resets into a frame's signature, so a pass's output for a file's first frame is never
    taken for one of the next file's. A `//!PERSIST` pass at MAIN marks (red) a previous output that is valid but
    of another size than its own, and shows green for a valid one of its size: after the first frame of a
    320 x 180 clip, a 640 x 360 clip and a step, it shows green. Without the count, the second clip's first frame
    passes for a redraw of the first clip's (its output, at another size, goes to a texture of its own), and the
    step reads the first clip's output as valid: red."""
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('libplacebo-0012-'):
        pytest.skip('this build has no PERSIST passes (a test above checks that upstream rejects them)')
    big = tmp_path / 'big.y4m'
    w, h = 640, 360
    row = bytes(16 + (219 * x) // (w - 1) for x in range(w))
    with big.open('wb') as out:
        out.write(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(24):
            out.write(b'FRAME\n' + row * h + bytes([128]) * (w * h // 2))
    shader = tmp_path / 'reset.glsl'
    shader.write_text(PERSIST_RESET, encoding='utf-8')
    shot = tmp_path / 'reset.png'
    load = {'cmd': ['loadfile', str(big), 'replace'], 'wait': 'restart'}
    result = sequence([f'--glsl-shaders={shader}', '--dither=no', '--deband=no', *SHOT], sdr_clip, [load, STEP],
                      shot, size=(640, 360))
    assert result.get('reason') == 'done' and result.get('shot'), result
    width, height, pixel = read_png(shot)
    r, g = pixel(width // 2, height // 2)[:2]
    assert (round(r), round(g)) == (0, 1), (r, g, result.get('frames'))


def write_highlights(path, width=320, height=180):
    """A 10-bit PQ Y4M of 48 frames: 24 of a ramp to 300 nits, then 24 with a 4000-nit square in it."""
    from test_hdr_black_mpv import pq_code
    def code(nits):
        return (64 + round(876 * pq_code(nits))).to_bytes(2, 'little')
    chroma = (512).to_bytes(2, 'little') * (width * height // 2)
    ramp = [code(0.1 * 3000 ** (x / (width - 1))) for x in range(width)]
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420p10 XYSCSS=420P10\n'.encode())
        for square in (False, True):
            rows = (b''.join(code(4000) if square and 70 <= x < 110 and 70 <= y < 110 else ramp[x]
                             for x in range(width)) for y in range(height))
            frame = b''.join(rows) + chroma
            for _ in range(24):
                out.write(b'FRAME\n' + frame)
    return path


PQ_TAG = '--vf=format=colormatrix=bt.2020-ncl:colorlevels=limited:primaries=bt.2020:gamma=pq'


@pytest.mark.integration
@pytest.mark.parametrize('percentile', [100, PEAK_PERCENTILE])
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_peak_smoothing_on_the_gpu_gives_the_same_picture(tmp_path, api, percentile):
    """HDR peak detection with its smoothing kept on the GPU (peak_gpu_smoothing) against libplacebo's own (read
    back on the CPU), a 1000-nit PQ output with Spline: 10 frames into a scene that fits the output and 6 frames
    after a 4000-nit highlight appears, the pictures are the same within one 10-bit code (the tone curve is
    blended from a grid of curves; on Vulkan they differ by at most 4 PNG16 codes, measured). The GPU path runs
    its own pass ("peak smoothing"), names the curve from the values it has read back, and says when the scene
    needs none ("tone map off"), where libplacebo's path has no tone-mapping pass. Without the patch
    libplacebo does not know the option. At the brightest pixel (100) and at the player's percentile
    (display_output.PEAK_PERCENTILE, which adds the histogram to both paths)."""
    from luxacris import mpv_probe
    from test_local_display_options_mpv import SHOT, read_png
    clip = write_highlights(tmp_path / 'highlights.y4m')
    args = [f'--gpu-api={api}', PQ_TAG, '--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020',
            '--target-gamut=bt.2020', '--target-peak=1000', '--target-contrast=inf', '--hdr-compute-peak=yes',
            '--tone-mapping=spline', f'--hdr-peak-percentile={percentile}', '--dither=no', '--deband=no', *SHOT,
            '--msg-level=all=warn,vo/gpu-next/libplacebo=debug']
    patched = carries('libplacebo-0010-')
    for steps in (10, 30):
        shots, tone = {}, {}
        for opts in ('', 'peak_gpu_smoothing=yes'):
            shot, log = tmp_path / f'{steps}{bool(opts)}.png', tmp_path / f'{steps}{bool(opts)}.txt'
            result = probe([*args, f'--libplacebo-opts={opts}'], clip=clip, shot=shot, log=log, steps=steps,
                           settle=0.05)
            text = log.read_text(encoding='utf-8', errors='replace')
            if opts and not patched:
                assert "option 'peak_gpu_smoothing'" in text
                return
            assert 'Failed smoothing the detected peak' not in text
            passes = [d for _, d, *_ in mpv_probe.pass_times(result.get('vo-passes'))]
            tone[opts] = [d for d in passes if 'tone map' in d or 'peak smoothing' in d]
            shots[opts] = read_png(shot)
        width, height, cpu = shots['']
        gpu = shots['peak_gpu_smoothing=yes'][2]
        worst = max(abs(cpu(x, y)[c] - gpu(x, y)[c]) for y in range(0, height, 2) for x in range(0, width, 2)
                    for c in range(3))
        assert worst <= (4 if api == 'vulkan' else 65) / 65535, (steps, worst * 65535)
        if steps == 10:
            assert tone[''] == [] and tone['peak_gpu_smoothing=yes'][0] == 'peak smoothing'
            assert 'spline tone map off' in tone['peak_gpu_smoothing=yes'][1], tone
        else:
            assert re.fullmatch(r'spline tone map \(\d+ -> 1000\)', tone[''][0]), tone
            # the read-back values (Direct3D 11: through the buffer poll), not the stream's nominal 10000
            found = re.fullmatch(r'spline tone map \((\d+) -> 1000\)', tone['peak_gpu_smoothing=yes'][1])
            assert found and 1000 < int(found[1]) < 4100, tone


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_percentile_lets_a_small_highlight_clip_on_both_peak_paths(tmp_path, api):
    """The test above's clip, 6 frames after its 4000-nit square (2.8 % of the pixels) appears: at the brightest
    pixel (100) both paths map the scene to the 1000-nit output; at the 97th percentile the peak is the ramp's, so
    the scene fits: libplacebo's path has no tone-mapping pass and the GPU path says "tone map off". The two paths'
    pictures are the same within the test above's bound. 97, not the player's 99.995
    (display_output.PEAK_PERCENTILE): the measured peak is smoothed (hdr-peak-decay-rate, 20 frames) and jumps only
    when the frame's average changes enough to count as a scene change; a highlight small enough for 0.005 % to
    clip barely moves the average, so 6 frames on its smoothed peak is still below 1000 at either percentile
    (measured 537-592 nits). At 97 the search stops in a ramp bin below the square's, so the bin walk and its
    interpolation run, the same code at any value."""
    from luxacris import mpv_probe
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('libplacebo-0010-'):
        pytest.skip('the GPU smoothing is the player build\'s (libplacebo-0010)')
    clip = write_highlights(tmp_path / 'highlights.y4m')
    for percentile in (100, 97):
        args = [f'--gpu-api={api}', PQ_TAG, '--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020',
                '--target-gamut=bt.2020', '--target-peak=1000', '--target-contrast=inf', '--hdr-compute-peak=yes',
                '--tone-mapping=spline', f'--hdr-peak-percentile={percentile}', '--dither=no', '--deband=no', *SHOT,
                '--msg-level=all=warn,vo/gpu-next/libplacebo=debug']
        shots, tone = {}, {}
        for opts in ('', 'peak_gpu_smoothing=yes'):
            shot, log = tmp_path / f'{percentile}{bool(opts)}.png', tmp_path / f'{percentile}{bool(opts)}.txt'
            result = probe([*args, f'--libplacebo-opts={opts}'], clip=clip, shot=shot, log=log, steps=30, settle=0.05)
            assert 'Failed smoothing the detected peak' not in log.read_text(encoding='utf-8', errors='replace')
            passes = [d for _, d, *_ in mpv_probe.pass_times(result.get('vo-passes'))]
            tone[opts] = [d for d in passes if 'tone map' in d or 'peak smoothing' in d]
            shots[opts] = read_png(shot)
        width, height, cpu = shots['']
        gpu = shots['peak_gpu_smoothing=yes'][2]
        worst = max(abs(cpu(x, y)[c] - gpu(x, y)[c]) for y in range(0, height, 2) for x in range(0, width, 2)
                    for c in range(3))
        assert worst <= (4 if api == 'vulkan' else 65) / 65535, (percentile, worst * 65535)
        if percentile == 100:
            assert re.fullmatch(r'spline tone map \(\d+ -> 1000\)', tone[''][0]), tone
            found = re.fullmatch(r'spline tone map \((\d+) -> 1000\)', tone['peak_gpu_smoothing=yes'][1])
            assert found and 1000 < int(found[1]) < 4100, tone
        else:
            assert tone[''] == [], tone
            assert 'spline tone map off' in tone['peak_gpu_smoothing=yes'][1], tone


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('scale', ['lanczos', 'bilinear'])
def test_on_enlarged_video_the_peak_smoothed_on_the_gpu_drives_the_mapping(tmp_path, api, scale):
    """Video smaller than the window, the peak detection as the player sets it (the peak kept on the GPU where the
    build carries 0010, config.with_peak_on_gpu_arguments): the curve maps from the measured peak as at the video's
    own size. The first test's clip in a window four times its size, 6 frames after its 4000-nit highlight appears:
    one tone pass, from the measured peak (with 0010 its pass "peak smoothing" runs), not the stream's nominal 10000
    nits. Lanczos enlarges in a pass of its own: libplacebo measures before it, and the mapping shares that pass (an
    intermediate between them would cost a full-size pass a frame); the picture is libplacebo's own path's (the peak
    read back to the CPU) within the first test's bound. Bilinear is sampled free, with no scaler pass: the
    detection hands over at the colour mapping. Build 20261224 smoothed only where the detection was still in the
    image's shader at the colour mapping, which Lanczos's never is: it mapped from 10000 nits there."""
    from luxacris import mpv_probe
    from luxacris.config import PEAK_ON_GPU_PATCH, with_peak_on_gpu_arguments
    from test_local_display_options_mpv import SHOT, read_png
    clip = write_highlights(tmp_path / 'highlights.y4m')
    args = [f'--gpu-api={api}', PQ_TAG, '--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020',
            '--target-gamut=bt.2020', '--target-peak=1000', '--target-contrast=inf', '--hdr-compute-peak=yes',
            '--tone-mapping=spline', f'--hdr-peak-percentile={PEAK_PERCENTILE}', '--dither=no', '--deband=no',
            f'--scale={scale}', *SHOT]
    gpu = carries(PEAK_ON_GPU_PATCH)
    shots, tone = {}, {}
    for path, path_args in (('player', with_peak_on_gpu_arguments(args, gpu)), ('read back', args)):
        shot = tmp_path / f'{path}.png'
        result = probe(path_args, clip=clip, shot=shot, size=(1280, 720), steps=30, settle=0.05)
        passes = [d for _, d, *_ in mpv_probe.pass_times(result.get('vo-passes'))]
        tone[path] = [d for d in passes if 'tone map' in d or 'peak smoothing' in d]
        shots[path] = read_png(shot)
    for path in tone:   # the GPU path names the peak of a frame a little behind
        maps = [d for d in tone[path] if 'tone map' in d]
        found = [re.search(r'spline tone map \((\d+) -> 1000\)$', d) for d in maps]
        assert len(found) == 1 and found[0] and 1000 < int(found[0][1]) < 4100, tone
        assert ('upscaling' in maps[0]) == (scale == 'lanczos'), tone     # the mapping in the scaler's pass
    assert ('peak smoothing' in tone['player']) == gpu, tone
    if scale == 'bilinear':
        return          # the hand-over at the colour mapping: the own-size tests' pictures
    width, height, player = shots['player']
    assert (width, height) == (1280, 720)
    back = shots['read back'][2]
    worst = max(abs(player(x, y)[c] - back(x, y)[c]) for y in range(0, height, 4) for x in range(0, width, 4)
                for c in range(3))
    assert round(worst * 65535) <= (4 if api == 'vulkan' else 65), worst * 65535     # in 16-bit codes


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_frames_ahead_at_the_output_stage_leave_the_peak_detection_as_it_is(tmp_path, api):
    """libplacebo 0016's frames ahead are rendered with the tone curve the renderer holds and neither detect nor
    reset its peak: on the clip of the test above, 6 frames after the 4000-nit highlight appears (the smoothed
    peak on its way up), an OUTPUT hook that binds the next three frames and shows the image as it is gives the
    tone curve of no hook (the peak of every tone-mapping pass), and the picture of the same hook binding no frame
    ahead (a hook at OUTPUT renders through a texture of its own, so no hook is not the same picture)."""
    from luxacris import mpv_probe
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('libplacebo-0016-'):
        pytest.skip('a build without the frames ahead at the output stage')
    clip = write_highlights(tmp_path / 'highlights.y4m')
    shaders = {}
    for name, ahead in (('plain', ''), ('ahead', ' + 0.0 * NEXT3_OUTPUT_tex(NEXT3_OUTPUT_pos)')):
        bind = '//!BIND NEXT3_OUTPUT\n' if ahead else ''
        shaders[name] = tmp_path / f'{name}.glsl'
        shaders[name].write_text(f'//!HOOK OUTPUT\n//!BIND HOOKED\n{bind}//!DESC n {name}\n'
                                 f'vec4 hook() {{\n    return HOOKED_tex(HOOKED_pos){ahead};\n}}\n', encoding='utf-8')
    args = [f'--gpu-api={api}', PQ_TAG, '--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020',
            '--target-gamut=bt.2020', '--target-peak=1000', '--target-contrast=inf', '--hdr-compute-peak=yes',
            '--tone-mapping=spline', '--dither=no', '--deband=no', *SHOT]
    shots, peaks = {}, {}
    for name in ('none', 'plain', 'ahead'):
        shot = tmp_path / f'{name}.png'
        hook = [f'--glsl-shaders={shaders[name]}'] if name in shaders else []
        result = probe([*args, *hook], clip=clip, shot=shot, steps=30, settle=0.05,
                       passes=(f'n {name}',) if hook else ())
        passes = [d for _, d, *_ in mpv_probe.pass_times(result.get('vo-passes'))]
        peaks[name] = {re.fullmatch(r'spline tone map \((\d+) -> 1000\)', d)[1] for d in passes
                       if d.startswith('spline tone map (')}
        shots[name] = read_png(shot)
    assert len(peaks['none']) == 1 and peaks['plain'] == peaks['ahead'] == peaks['none'], peaks
    width, height, plain = shots['plain']
    ahead = shots['ahead'][2]
    assert all(plain(x, y) == ahead(x, y) for y in range(0, height, 2) for x in range(0, width, 2))


def pq_4k_hevc(path, seconds):
    """A 4K HEVC 10-bit PQ clip of FFmpeg's moving test picture, `seconds` long."""
    from test_local_display_options_mpv import FFMPEG
    if not FFMPEG.is_file():
        pytest.skip('no FFmpeg to encode a 4K HEVC clip')
    result = subprocess.run([str(FFMPEG), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                             f'testsrc2=size=3840x2160:rate=24:duration={seconds}', '-vf', 'format=yuv420p10le',
                             '-c:v', 'libx265', '-preset', 'ultrafast', '-x265-params',
                             'log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:range=limited',
                             '-color_primaries', 'bt2020', '-color_trc', 'smpte2084', '-colorspace', 'bt2020nc',
                             str(path)], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=600)
    if result.returncode or not path.is_file():
        pytest.skip('this FFmpeg cannot encode HEVC (libx265)')
    return path


@pytest.mark.integration
@pytest.mark.serial
def test_on_direct3d_11_the_peak_kept_on_the_gpu_waits_for_no_frame(tmp_path):
    """libplacebo 0011 (with 0010): on Direct3D 11 the buffers the peak detection's results are copied to can be
    polled, so with peak_gpu_smoothing mpv's read of them waits for no frame. A 4K HEVC PQ clip decoded with
    d3d11va, a PQ output with dynamic peak detection and a heavy dither (error diffusion, so that the GPU is
    near the frame rate's budget), 6 s at 3.5x and at 4x of 24 fps, each with the read-back and with the
    option: over both speeds the option drops at least 12 frames fewer. How many each drops moves with the
    driver and the GPU's clock. On an RX 9070 XT (the read-back against the option at 3.5x, then at 4x): with
    one Direct3D 11 driver, 4-6 against 0 and 65 against 49-50; with a later one, 43-57
    against 31-47 and 117-128 against 104-120, 18-29 fewer over both speeds, where two runs of the read-back
    differ by 8 at most (runs on a GPU nothing else draws on). Without 0011 the option drops as many as the
    read-back (4 and 64-65 on the first driver), since a buffer that cannot be polled is read at once, waiting
    for the GPU. Upstream has no such option."""
    if not carries('libplacebo-0010-'):
        pytest.skip('this build has no peak_gpu_smoothing (the read-back is upstream\'s)')
    clip = pq_4k_hevc(tmp_path / 'pq4k.mkv', 26)
    args = ['--gpu-api=d3d11', '--hwdec=d3d11va', '--audio=no', '--video-sync=desync', '--framedrop=vo',
            '--target-colorspace-hint=yes', '--target-trc=pq', '--target-prim=bt.2020', '--target-peak=1000',
            '--hdr-compute-peak=yes', '--dither-depth=10', '--dither=error-diffusion']
    drops = {}
    for speed in (3.5, 4):
        for option in (False, True):
            result = probe([*args, f'--speed={speed}',
                            *(['--libplacebo-opts=peak_gpu_smoothing=yes'] if option else [])],
                           clip=clip, size=(3840, 2160), paused=False, play=6.0)
            if result.get('hwdec-current') in (None, '', 'no'):
                pytest.skip('d3d11va decoding is not available here')
            assert result.get('reason') == 'played', result
            drops[speed, option] = result.get('frame-drop-count') or 0
    print('drops by (speed, option):', drops)
    if not drops[4, False]:
        pytest.skip(f'this GPU drops nothing at 4x even with the read-back: {drops}')
    assert sum(drops[speed, False] - drops[speed, True] for speed in (3.5, 4)) >= 12, drops


NEXT_LUMA = """//!HOOK LUMA
//!BIND HOOKED
//!BIND NEXT_LUMA
//!DESC n next
vec4 hook() {
    float next = NEXT_LUMA_valid != 0 ? NEXT_LUMA_tex(NEXT_LUMA_pos).x : 0.0;
    return vec4(next, 0.0, 0.0, 0.0);
}
"""


def write_steps(path, width=320, height=180, frames=24):
    """An 8-bit Y4M whose frame i is a flat grey of luma 16 + 8 i (neutral chroma)."""
    chroma = bytes([128]) * (width * height // 2)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for i in range(frames):
            out.write(b'FRAME\n' + bytes([16 + 8 * i]) * (width * height) + chroma)
    return path


def flat_h264(source, path):
    from luxacris.config import executable
    result = subprocess.run([executable('mpv'), '--no-config', '--really-quiet', str(source), '--ovc=libx264',
                             '--ovcopts=qp=1,preset=ultrafast,profile=high', '--vf=format=yuv420p', f'--o={path}'],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    if result.returncode or not path.is_file():
        pytest.skip('this mpv cannot encode H.264 (libx264)')
    return path


@pytest.mark.integration
@pytest.mark.parametrize('api, hwdec', [('vulkan', 'no'), ('d3d11', 'no'), ('vulkan', 'vulkan'),
                                        ('d3d11', 'd3d11va')])
@pytest.mark.parametrize('stage', ['LUMA', 'LUMA_PREGRAIN'])
def test_a_plane_hook_reads_the_next_frame(tmp_path, api, hwdec, stage):
    """libplacebo 0013 and mpv 0005: a hook at a plane's stage binds the same plane of the next frame
    (`NEXT_LUMA`, with `NEXT_LUMA_valid`): a LUMA hook that returns the next frame's luma shows, on frame k of a
    clip of flat greys 16 + 8 i, the grey of frame k + 1, also from hardware decoding (both frames mapped at
    once). The screenshot renders it so too. Upstream has no such texture and skips the pass: frame k's own
    grey. Decoded in software the player steps to frame 3; decoded on the GPU it starts there (a frame step
    there waits for no new frame in this harness, with or without the patches). libplacebo 0018: the same at
    the stage before the film grain (LUMA_PREGRAIN)."""
    from test_local_display_options_mpv import SHOT, read_png
    if stage != 'LUMA' and not carries('libplacebo-0018-'):
        pytest.skip('this build has no stage before the film grain')
    clip = write_steps(tmp_path / 'steps.y4m')
    if hwdec != 'no':
        clip = flat_h264(clip, tmp_path / 'steps.mkv')
    shader = tmp_path / 'next.glsl'
    shader.write_text(NEXT_LUMA.replace('//!HOOK LUMA\n', f'//!HOOK {stage}\n'), encoding='utf-8')
    assert f'//!HOOK {stage}\n' in shader.read_text(encoding='utf-8')
    patched = carries('libplacebo-0013-')
    assert patched == carries('0005-')
    greys = []
    for steps in (0, 3):
        shot = tmp_path / f'next{steps}.png'
        start = ['--hr-seek=yes', f'--start={steps / 24 + 0.004}'] if hwdec != 'no' else []
        result = probe([f'--gpu-api={api}', f'--glsl-shaders={shader}', '--dither=no', '--deband=no',
                        f'--hwdec={hwdec}', *start, *SHOT], clip=clip, shot=shot,
                       steps=0 if start else steps, passes=('n next',) if patched else ())
        if hwdec != 'no' and result.get('hwdec-current') in (None, '', 'no'):
            pytest.skip(f'{hwdec} decoding is not available here')
        width, height, pixel = read_png(shot)
        greys.append(pixel(width // 2, height // 2)[0] * 219 / 8)
    shown = [1, 4] if patched else [0, 3]
    assert greys == [pytest.approx(k, abs=0.15) for k in shown], greys


def ahead_shader(stage, name):
    """A hook at `stage` that returns the frame ahead `name` binds (`NEXT3_LUMA`, `NEXT_OUTPUT`...), zeros
    where there is none."""
    take = f'{name}_tex({name}_pos)' + ('.x, 0.0, 0.0, 0.0' if stage == 'LUMA' else '')
    return (f'//!HOOK {stage}\n//!BIND HOOKED\n//!BIND {name}\n//!DESC n ahead\n'
            f'vec4 hook() {{\n    return {name}_valid != 0 ? vec4({take}) : vec4(0.0);\n}}\n')


@pytest.mark.integration
@pytest.mark.parametrize('stage, ahead', [('LUMA', 2), ('LUMA', 3), ('OUTPUT', 1), ('OUTPUT', 3)])
@pytest.mark.parametrize('api, hwdec', [('vulkan', 'no'), ('d3d11', 'no'), ('vulkan', 'vulkan'),
                                        ('d3d11', 'd3d11va')])
def test_a_hook_reads_the_frames_ahead(tmp_path, api, hwdec, stage, ahead):
    """libplacebo 0015 and mpv 0008: a hook at a plane's stage binds the same plane of the frame 2 or 3 after the
    image (`NEXT2_LUMA`, `NEXT3_LUMA`), also from hardware decoding (up to four frames mapped at once); libplacebo
    0016: a hook at the output stage binds the frames after the image rendered up to that stage (`NEXT_OUTPUT`,
    `NEXT3_OUTPUT`). On frame k of a clip of flat greys 16 + 8 i, such a hook shows the grey of frame k + ahead
    (rendered by the screenshot, pl_render_image's path), on the first frame after the start or a seek too (mpv 0008:
    upstream, that frame comes with the next one only). Without the patches the pass is skipped: frame k's own
    grey. Started as test_a_plane_hook_reads_the_next_frame starts."""
    from test_local_display_options_mpv import SHOT, read_png
    clip = write_steps(tmp_path / 'steps.y4m')
    if hwdec != 'no':
        clip = flat_h264(clip, tmp_path / 'steps.mkv')
    name = f"NEXT{ahead if ahead > 1 else ''}_{stage}"
    shader = tmp_path / 'ahead.glsl'
    shader.write_text(ahead_shader(stage, name), encoding='utf-8')
    patched = carries('libplacebo-0016-' if stage == 'OUTPUT' else 'libplacebo-0015-')
    assert carries('libplacebo-0015-') == carries('0008-')
    greys = []
    for steps in (0, 3):
        shot = tmp_path / f'ahead{steps}.png'
        start = ['--hr-seek=yes', f'--start={steps / 24 + 0.004}'] if hwdec != 'no' else []
        result = probe([f'--gpu-api={api}', f'--glsl-shaders={shader}', '--dither=no', '--deband=no',
                        f'--hwdec={hwdec}', *start, *SHOT], clip=clip, shot=shot,
                       steps=0 if start else steps, passes=('n ahead',) if patched else ())
        if hwdec != 'no' and result.get('hwdec-current') in (None, '', 'no'):
            pytest.skip(f'{hwdec} decoding is not available here')
        width, height, pixel = read_png(shot)
        greys.append(pixel(width // 2, height // 2)[0] * 219 / 8)
    shown = [ahead, 3 + ahead] if patched else [0, 3]
    assert greys == [pytest.approx(k, abs=0.15) for k in shown], greys


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_frames_ahead_read_at_the_output_stage_only_leave_the_plane_stages_as_they_are(tmp_path, api):
    """libplacebo 0016: a hook that reads frames ahead only at OUTPUT (`NEXT3_OUTPUT`) has them rendered for the
    output stage, and the plane stages prepare none of them. With deband on, the image's chroma planes are merged
    ("merging planes"); a LUMA hook reading `NEXT_LUMA` merges the next frame's too ("merging next frame's
    planes"), the OUTPUT hook does not."""
    from luxacris import mpv_probe
    from test_local_display_options_mpv import SHOT
    if not carries('libplacebo-0016-'):
        pytest.skip('a build without the frames ahead at the output stage')
    clip = write_steps(tmp_path / 'steps.y4m')
    merged = {}
    for stage, name in (('LUMA', 'NEXT_LUMA'), ('OUTPUT', 'NEXT3_OUTPUT')):
        shader = tmp_path / f'{stage}.glsl'
        shader.write_text(ahead_shader(stage, name), encoding='utf-8')
        result = probe([f'--gpu-api={api}', f'--glsl-shaders={shader}', '--dither=no', '--deband=yes', *SHOT],
                       clip=clip, shot=tmp_path / f'{stage}.png', steps=3, passes=('n ahead',))
        passes = [d for _, d, *_ in mpv_probe.pass_times(result.get('vo-passes'))]
        assert result.get('passes-seen') and any('n ahead' in d for d in passes), (stage, result)
        assert 'merging planes' in passes, (stage, passes)
        merged[stage] = "merging next frame's planes" in passes
    assert merged == {'LUMA': True, 'OUTPUT': False}, merged


@pytest.mark.integration
@pytest.mark.parametrize('stage', ['LUMA', 'OUTPUT'])
@pytest.mark.parametrize('api, hwdec', [('vulkan', 'no'), ('d3d11', 'no'), ('vulkan', 'vulkan'),
                                        ('d3d11', 'd3d11va')])
def test_the_window_shows_the_frames_ahead(player, tmp_path, api, hwdec, stage):
    """As test_a_hook_reads_the_frames_ahead, three frames ahead, read from the player's window itself
    (PrintWindow): mpv draws a paused frame through pl_render_image_mix, which keeps the frame for its redraws,
    acquires the plane stage's frames ahead for it and renders the output stage's once for the image (libplacebo
    0016). Frame 3 (stepped to; with hardware decoding started there) shows frame 6, and still does after
    redraws (an OSD message drawn over the paused frame)."""
    from test_motion_mpv import window_grey
    clip = write_steps(tmp_path / 'steps.y4m')
    if hwdec != 'no':
        clip = flat_h264(clip, tmp_path / 'steps.mkv')
    shader = tmp_path / 'ahead.glsl'
    shader.write_text(ahead_shader(stage, f'NEXT3_{stage}'), encoding='utf-8')
    patched = carries('libplacebo-0016-' if stage == 'OUTPUT' else 'libplacebo-0015-')
    start = ['--hr-seek=yes', f'--start={3 / 24 + 0.004}'] if hwdec != 'no' else []
    player.start(clip, ['--pause', f'--gpu-api={api}', f'--hwdec={hwdec}', f'--glsl-shaders={shader}',
                        '--dither-depth=no', '--deband=no', *start])
    if hwdec != 'no' and player.query('hwdec-current') in (None, '', 'no'):
        pytest.skip(f'{hwdec} decoding is not available here')
    for _ in range(0 if start else 3):
        before = player.query('estimated-frame-number')
        player.reply('frame-step')
        player.wait(lambda: player.query('estimated-frame-number') != before)
    player.settle(0.5)
    greys = [window_grey(player.hwnd)]
    for _ in range(3):
        player.reply('show-text', 'redraw', '400')
        player.settle(0.2)
        greys.append(window_grey(player.hwnd))
    shown = 6 if patched else 3
    assert [g * 219 / (8 * 255) for g in greys] == [pytest.approx(shown, abs=0.15)] * 4, greys



def write_ramps(path, width=320, height=180, frames=24):
    """An 8-bit Y4M whose frame i is a horizontal luma ramp raised by 4 i and a vertical chroma ramp, so stages
    that work on places, planes or sizes show in the picture."""
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for i in range(frames):
            luma = bytes(min(235, 16 + (120 * x) // (width - 1) + 4 * i) for x in range(width)) * height
            cb = b''.join(bytes([96 + (64 * y) // (height // 2 - 1)]) * (width // 2) for y in range(height // 2))
            cr = b''.join(bytes([160 - (64 * y) // (height // 2 - 1)]) * (width // 2) for y in range(height // 2))
            out.write(b'FRAME\n' + luma + cb + cr)
    return path


# The stages before the output stage, each a shader file (or mpv options), that the frames ahead read at the output
# stage are rendered through: planes changed, a plane at another size, the whole picture, a stage reading the next
# frame itself, a stage keeping its output across frames.
BEFORE_OUTPUT = {
    'planes': """//!HOOK LUMA
//!BIND HOOKED
//!DESC n before
vec4 hook() {
    float y = HOOKED_tex(HOOKED_pos).x;
    return vec4(y * y * 0.8 + 0.1, 0.0, 0.0, 0.0);
}

//!HOOK CHROMA
//!BIND HOOKED
//!DESC n before
vec4 hook() {
    return HOOKED_tex(HOOKED_pos) + vec4(0.05, -0.05, 0.0, 0.0);
}
""",
    'size': """//!HOOK LUMA
//!BIND HOOKED
//!WIDTH HOOKED.w 2 *
//!HEIGHT HOOKED.h 2 *
//!DESC n before
vec4 hook() {
    vec2 p = HOOKED_pos + vec2(6.37, 0.0) * HOOKED_pt;
    return vec4(1.0 - HOOKED_tex(p).x, 0.0, 0.0, 0.0);
}
""",
    'main': """//!HOOK MAIN
//!BIND HOOKED
//!DESC n before
vec4 hook() {
    return HOOKED_tex(HOOKED_pos) * vec4(0.9, 1.1, 0.8, 1.0);
}
""",
    'next': """//!HOOK LUMA
//!BIND HOOKED
//!BIND NEXT_LUMA
//!DESC n before
vec4 hook() {
    float y = HOOKED_tex(HOOKED_pos).x;
    float n = NEXT_LUMA_valid != 0 ? NEXT_LUMA_tex(NEXT_LUMA_pos).x : y;
    return vec4(y + 6.0 * (n - y), 0.0, 0.0, 0.0);
}
""",
    'persist': """//!HOOK LUMA
//!BIND HOOKED
//!BIND LUMA_PREV
//!PERSIST
//!DESC n before
vec4 hook() {
    float y = HOOKED_tex(HOOKED_pos).x;
    float before = LUMA_PREV_valid != 0 ? LUMA_PREV_tex(LUMA_PREV_pos).x : 0.0;
    return vec4(0.5 * y + 0.5 * before, 0.0, 0.0, 0.0);
}
""",
}
# the video or the output otherwise: mpv's options
OTHER_VIDEO = {
    'deband': ['--deband=yes', '--deband-grain=0'],
    'hdr': [PQ_TAG, '--target-colorspace-hint=no', '--target-trc=bt.1886', '--target-prim=bt.709',
            '--tone-mapping=bt.2390', '--hdr-compute-peak=no'],
    'hdr-output': [PQ_TAG, '--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020',
                   '--target-peak=1000', '--hdr-compute-peak=no'],
    'rotate': ['--video-rotate=180'],
    'crop': ['--video-crop=200x120+40+20'],
    'zoom': ['--video-zoom=0.4', '--video-pan-x=0.1'],
    'deinterlace': ['--vf=bwdif=mode=send_frame'],
    '444-10': ['--vf=format=yuv444p10'],
    'rgb': ['--vf=format=gbrp'],
}
NEXT_AS_RENDERED = """//!HOOK OUTPUT
//!BIND HOOKED
//!BIND NEXT_OUTPUT
//!DESC n ahead
vec4 hook() {
    return NEXT_OUTPUT_valid != 0 ? NEXT_OUTPUT_tex(NEXT_OUTPUT_pos) : vec4(1.0, 0.0, 1.0, 1.0);
}
"""


def png_pixels(path):
    from test_local_display_options_mpv import read_png
    width, height, pixel = read_png(path)
    return [pixel(x, y) for y in range(height) for x in range(width)]


@pytest.mark.integration
@pytest.mark.parametrize('case', [*BEFORE_OUTPUT, *OTHER_VIDEO])
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_the_frames_ahead_at_the_output_stage_are_rendered_as_the_chain_renders_them(tmp_path, api, case):
    """libplacebo 0021 and 0022, mpv 0011: a hook at the output stage that shows the next frame (`NEXT_OUTPUT`) shows,
    on frame 3, the picture mpv renders for frame 4 without it, pixel for pixel (within a code of 16 bits' 1/255):
    with stages before the output stage that change the planes, a plane's size, the whole picture, that read the
    next frame themselves (its frames ahead mapped beside the output stage's) or keep their output across frames
    (`//!PERSIST`), and for a debanded, HDR (on an SDR and on a PQ output), turned, cropped, zoomed, deinterlaced,
    4:4:4 10-bit or RGB video. mpv's own deband draws its random offsets anew for every picture it renders, the
    frame ahead too: there a pixel may differ by up to 4 codes, and on average by at most half of one (frame 3
    itself is over 4 codes off on every pixel), while the frame ahead differs from frame 4 without deband about as
    much as frame 4 does."""
    from test_local_display_options_mpv import SHOT
    if not carries('libplacebo-0021-'):
        pytest.skip('a build without the frames ahead rendered through the stages before the output stage')
    clip = write_ramps(tmp_path / 'ramps.y4m')
    args = [f'--gpu-api={api}', '--dither=no', *SHOT]
    shaders = []
    if case in BEFORE_OUTPUT:
        shaders.append(tmp_path / 'before.glsl')
        shaders[0].write_text(BEFORE_OUTPUT[case], encoding='utf-8')
    else:
        args += OTHER_VIDEO[case]
    if case != 'deband':
        args.append('--deband=no')
    ahead = tmp_path / 'ahead.glsl'
    ahead.write_text(NEXT_AS_RENDERED, encoding='utf-8')
    passes = ('n before',) if shaders else ()
    found = {}
    runs = [('chain', 4, shaders), ('ahead', 3, shaders + [ahead])] + \
        ([('plain', 4, [])] if shaders or case == 'deband' else [])
    for name, steps, files in runs:
        shot = tmp_path / f'{name}.png'
        run_args = [*args, '--deband=no'] if case == 'deband' and name == 'plain' else args
        result = probe([*run_args, f'--glsl-shaders={os.pathsep.join(map(str, files))}'] if files else run_args,
                       clip=clip, shot=shot, steps=steps,
                       passes=(passes if files else ()) + (('n ahead',) if name == 'ahead' else ()))
        assert result.get('passes-seen', True), (name, result)
        found[name] = png_pixels(shot)
    def largest(one, other):
        return max(abs(a - b) for p, q in zip(found[one], found[other]) for a, b in zip(p, q))
    worst = largest('chain', 'ahead')
    def mean_of(one, other):
        pairs = [(a, b) for p, q in zip(found[one], found[other]) for a, b in zip(p, q)]
        return sum(abs(a - b) for a, b in pairs) / len(pairs)
    mean = mean_of('chain', 'ahead')
    print(f'{api} {case}: the largest difference {worst * 255:.2f} codes of 255, the mean {mean * 255:.3f}' +
          (f'; without deband: frame 4 {mean_of("chain", "plain") * 255:.3f}, '
           f'ahead {mean_of("ahead", "plain") * 255:.3f}' if case == 'deband' else ''))
    assert len(found['chain']) == len(found['ahead'])
    if case == 'deband':
        assert worst <= 4 / 255 and mean <= 0.5 / 255, (case, worst * 255, mean * 255)
        assert mean_of('ahead', 'plain') > mean_of('chain', 'plain') / 2       # the frame ahead is debanded too
    else:
        assert worst <= 1 / 255, (case, worst * 255)
    if shaders:         # the stage shows in the picture
        assert largest('chain', 'plain') > 4 / 255


SEE_THROUGH_ASS = r"""[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Box,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,9:00:00.00,Box,,0,0,0,,{\pos(40,40)\1a&H80&\p1}m 0 0 l 100 0 100 60 0 60
Dialogue: 0,0:00:00.00,9:00:00.00,Box,,0,0,0,,{\pos(180,40)\p1}m 0 0 l 100 0 100 60 0 60
"""


def write_flat_pq(path, nits, width=320, height=180):
    """A 10-bit PQ Y4M of 24 frames, a flat grey of `nits`."""
    from test_hdr_black_mpv import pq_code
    luma = (64 + round(876 * pq_code(nits))).to_bytes(2, 'little')
    frame = luma * (width * height) + (512).to_bytes(2, 'little') * (width * height // 2)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420p10 XYSCSS=420P10\n'.encode())
        for _ in range(24):
            out.write(b'FRAME\n' + frame)
    return path


@pytest.mark.integration
def test_subtitles_on_a_pq_output_blend_as_on_an_sdr_one_with_the_option(tmp_path):
    """libplacebo 0014: with overlays_sdr_blend, a half see-through white box (a subtitle at a 203-nit white)
    over a 5-nit picture on a PQ output is blended as on an SDR output (gamma 2.2 relative to the subtitle
    white: about 64 nits) instead of in the PQ signal (about 37 nits, as without the option); the opaque box
    (203 nits) and the picture beside the boxes are the same either way. Upstream does not know the option."""
    from test_hdr_black_mpv import pq_code
    from test_local_display_options_mpv import SHOT, read_png, pq_nits
    clip, subs = write_flat_pq(tmp_path / 'flat.y4m', 5), tmp_path / 'boxes.ass'
    subs.write_text(SEE_THROUGH_ASS, encoding='utf-8')
    # an HDR10 swapchain, which off-screen only Direct3D 11 sets up (tests/conftest.py, hdr_swapchain)
    args = ['--gpu-api=d3d11', PQ_TAG, '--target-colorspace-hint=yes', '--target-trc=pq', '--target-prim=bt.2020',
            '--target-gamut=bt.2020', '--target-peak=1000', '--hdr-compute-peak=no', '--tone-mapping=clip',
            '--dither=no', '--deband=no', f'--sub-file={subs}', '--sub-visibility=yes', '--sub-hdr-peak=203',
            *SHOT, '--msg-level=all=warn']
    found = {}
    for opts in ('', 'overlays_sdr_blend=yes'):
        shot, log = tmp_path / f'subs{bool(opts)}.png', tmp_path / f'subs{bool(opts)}.txt'
        probe([*args, f'--libplacebo-opts={opts}'], clip=clip, shot=shot, log=log)
        text = log.read_text(encoding='utf-8', errors='replace')
        if opts and not carries('libplacebo-0014-'):
            assert "option 'overlays_sdr_blend'" in text
            return
        assert 'Overlays blended in the output' not in text, text
        width, height, pixel = read_png(shot)

        def nits(x, y):
            r, g, b = (pq_nits(c) for c in pixel(int(x * width / 320), int(y * height / 180)))
            return 0.2627 * r + 0.6780 * g + 0.0593 * b
        found[opts] = (nits(90, 70), nits(230, 70), nits(160, 150))
    print('see-through box, opaque box, picture (nits):', found)
    plain, sdr = found[''], found['overlays_sdr_blend=yes']
    alpha, white, under = 1 - 0x80 / 255, 203, plain[2]
    in_pq = pq_nits(alpha * pq_code(white) + (1 - alpha) * pq_code(under))
    in_gamma = white * (alpha + (1 - alpha) * (under / white) ** (1 / 2.2)) ** 2.2
    assert plain[0] == pytest.approx(in_pq, rel=0.03) and sdr[0] == pytest.approx(in_gamma, rel=0.03), found
    assert plain[1] == pytest.approx(white, rel=0.02) and sdr[1] == pytest.approx(plain[1], rel=0.005), found
    assert plain[2] == pytest.approx(5, rel=0.05) and sdr[2] == plain[2], found


def window_green(hwnd, x, y):
    """The green value of the window's pixel at (x, y) of a 320x180 frame scaled to the window, read with
    PrintWindow (what the window shows; no extra render, no screen grab)."""
    import ctypes
    from ctypes import wintypes
    from test_motion_mpv import BITMAPINFOHEADER, gdi32, user32
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    hdc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dib = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = gdi32.SelectObject(mem, dib)
    ok = user32.PrintWindow(hwnd, mem, 3)    # PW_CLIENTONLY | PW_RENDERFULLCONTENT
    at = (int(y * h / 180) * w + int(x * w / 320)) * 4 + 1
    value = ctypes.string_at(bits.value + at, 1)[0] if ok else None
    gdi32.SelectObject(mem, old)
    gdi32.DeleteObject(dib)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    assert value is not None
    return value


@pytest.mark.integration
def test_subtitles_blend_as_on_an_sdr_output_on_vulkans_own_output_too(player, tmp_path):
    """libplacebo 0020: the Vulkan swapchain's images can be copied, so with overlays_sdr_blend the window's own
    picture on a PQ output blends a half see-through subtitle box as on an SDR output (gamma 2.2 relative to its
    203-nit white: about 64 nits over a 5-nit picture, against about 37 nits in the PQ signal), as screenshots do
    (mpv 0006). Read from the window (PrintWindow); an off-screen window gets no HDR swapchain on Vulkan, so the
    PQ signal is shown in its 8-bit SDR one. Without 0020 the window keeps the PQ blend and libplacebo says the
    output cannot be copied."""
    from test_hdr_black_mpv import pq_code
    if not carries('libplacebo-0014-'):
        pytest.skip("this mpv's build lacks libplacebo 0014 (overlays_sdr_blend)")
    clip, subs, log = write_flat_pq(tmp_path / 'flat.y4m', 5), tmp_path / 'boxes.ass', tmp_path / 'vulkan.txt'
    subs.write_text(SEE_THROUGH_ASS, encoding='utf-8')
    player.start(clip, ['--pause', '--gpu-api=vulkan', PQ_TAG, '--target-colorspace-hint=no', '--target-trc=pq',
                        '--target-prim=bt.2020', '--target-peak=1000', '--hdr-compute-peak=no',
                        '--tone-mapping=clip', '--dither=no', '--deband=no', f'--sub-file={subs}',
                        '--sub-visibility=yes', '--sub-hdr-peak=203', f'--log-file={log}'])
    found = {}
    for opts in ('', 'overlays_sdr_blend=yes'):
        assert player.reply('set_property', 'libplacebo-opts', opts).get('error') == 'success'
        player.reply('show-text', '', '1')          # a redraw with the option as now set
        player.settle(0.6)
        found[opts] = [window_green(player.hwnd, *at) for at in ((90, 70), (230, 70), (160, 150))]
    player.reply('print-text', 'SUBTITLE samples read')
    text = log_through(log, 'SUBTITLE samples read', player.wait)
    alpha, white, under = 1 - 0x80 / 255, 203, 5
    in_pq = round(255 * (alpha * pq_code(white) + (1 - alpha) * pq_code(under)))
    in_gamma = round(255 * pq_code(white * (alpha + (1 - alpha) * (under / white) ** (1 / 2.2)) ** 2.2))
    plain, sdr = found[''], found['overlays_sdr_blend=yes']
    print('see-through box, opaque box, picture (8-bit PQ):', found, 'expected', in_pq, in_gamma)
    assert plain[0] == pytest.approx(in_pq, abs=2) and plain[1:] == sdr[1:], found
    if not carries('libplacebo-0020-'):
        assert 'the output cannot be copied' in text and sdr == plain, found
        return
    assert 'Overlays blended in the output' not in text, text
    assert sdr[0] == pytest.approx(in_gamma, abs=2), found


# BT.2020 RGB of the stripes, left to right, and the BT.2020 YCbCr (limited range) a UHD disc codes them as
PGS_STRIPES = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 1.0, 1.0))


def bt2020_ycrcb(rgb):
    """(Y, Cr, Cb), the order of a PGS palette entry."""
    r, g, b = rgb
    y = 0.2627 * r + 0.6780 * g + 0.0593 * b
    return (round(16 + 219 * y), round(128 + 224 * (r - y) / 1.4746), round(128 + 224 * (b - y) / 1.8814))


def write_pgs(path, width=1920, height=1080, stripe=120, tall=60, stripes=PGS_STRIPES, later=None):
    """A PGS stream (.sup) of one display set from 0 s: stripes, `stripe` x `tall` pixels each, centred, in
    the colours of `stripes`, its palette coded with BT.2020's matrix as a UHD Blu-ray's HDR video's; with
    `later`, a second display set from 0.5 s, the same stripes in those colours."""
    import struct

    def display_set(stripes, number, pts):
        def segment(kind, data):
            return b'PG' + struct.pack('>IIBH', pts, 0, kind, len(data)) + data

        w = stripe * len(stripes)
        x, y = (width - w) // 2, (height - tall) // 2
        pcs = (struct.pack('>HHBHBBBB', width, height, 0x10, number, 0x80, 0, 0, 1)
               + struct.pack('>HBBHH', 0, 0, 0, x, y))
        wds = struct.pack('>BBHHHH', 1, 0, x, y, w, tall)
        pds = bytes([0, 0]) + b''.join(bytes([i + 1, *bt2020_ycrcb(c), 255]) for i, c in enumerate(stripes))
        line = b''.join(bytes([0, 0xC0 | stripe >> 8, stripe & 0xFF, i + 1]) for i in range(len(stripes)))
        rle = (line + b'\0\0') * tall
        ods = (struct.pack('>HBB', 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, 'big') + struct.pack('>HH', w, tall)
               + rle)
        return (segment(0x16, pcs) + segment(0x17, wds) + segment(0x14, pds) + segment(0x15, ods)
                + segment(0x80, b''))

    path.write_bytes(display_set(stripes, 0, 0) + (display_set(later, 1, 45000) if later else b''))
    return path


def bt2020_with_pgs(path, tmp_path, size=(1920, 1080), matrix=('bt2020', 'bt2020nc'), **pgs):
    """A second of black video of `size` with BT.2020's primaries and matrix, or `matrix`'s (FFV1, tagged in the
    container; the transfer untagged: BT.1886) and write_pgs' subtitles at that size."""
    from test_local_display_options_mpv import FFMPEG
    if not FFMPEG.is_file():
        pytest.skip('no FFmpeg to mux a PGS track')
    sup = write_pgs(tmp_path / f'{path.stem}.sup', *size, **pgs)
    result = subprocess.run([str(FFMPEG), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                             f'color=c=black:size={size[0]}x{size[1]}:rate=24:duration=1', '-i', str(sup),
                             '-map', '0:v', '-map', '1:s', '-vf', 'format=yuv420p10le', '-c:v', 'ffv1',
                             '-c:s', 'copy', '-color_primaries', matrix[0], '-colorspace', matrix[1],
                             '-color_range', 'tv', str(path)],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    if result.returncode or not path.is_file():
        pytest.skip(f'this FFmpeg cannot mux the clip: {result.stderr[-300:]!r}')
    return path


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_pgs_palettes_over_bt2020_video_are_converted_with_its_matrix(tmp_path, api):
    """FFmpeg 0002 and mpv 0009: a PGS track's palette is coded with the matrix of the video it goes with (a UHD
    Blu-ray's HDR video: BT.2020; libbluray's overlay.h says so), which the stream does not say. Over BT.2020
    video, its matrix known from the container before the first subtitle is decoded, with an output of the
    video's primaries and transfer (nothing maps the subtitles' colours), red, green, blue and white stripes
    coded with BT.2020's matrix come out as those colours. Upstream FFmpeg converts with BT.709's above 576
    lines: red, for one, gets about 5 % green."""
    from test_local_display_options_mpv import SHOT, read_png
    clip = bt2020_with_pgs(tmp_path / 'pgs.mkv', tmp_path)
    shot = tmp_path / 'pgs.png'
    args = [f'--gpu-api={api}', '--sid=1', '--target-prim=bt.2020', '--target-trc=bt.1886',
            '--target-colorspace-hint=no', '--tone-mapping=clip', '--gamut-mapping-mode=clip', '--dither=no',
            '--deband=no', *SHOT]
    probe(args, clip=clip, shot=shot, size=(1920, 1080))
    width, height, pixel = read_png(shot)
    found = [pixel(width // 2 + int((i - 1.5) * width / 16), height // 2) for i in range(len(PGS_STRIPES))]
    patched = carries('ffmpeg-0002-')
    assert patched == carries('0009-')
    for want, got in zip(PGS_STRIPES, found):
        if patched:
            assert got == pytest.approx(want, abs=0.01), found
    if not patched:
        assert found[0][1] > 0.03, found


SCALED = ['--image-subs-scale=ewa_lanczossharp', '--image-subs-scale-antiring=1']
WHITE_RED = ((1.0, 1.0, 1.0), (1.0, 0.0, 0.0))


def subtitle_row(args, clip, shot, size, **kw):
    """The window's picture of `clip` with `args` (an output of BT.709's primaries and transfer: nothing maps the
    subtitles' colours): the middle row's RGB, the stripes' first and last lit columns."""
    from test_local_display_options_mpv import SHOT, read_png
    result = probe([*args, '--sid=1', '--target-prim=bt.709', '--target-trc=bt.1886', '--target-colorspace-hint=no',
                    '--dither=no', '--deband=no', *SHOT], clip=clip, shot=shot, size=size, **kw)
    assert shot.is_file(), result.get('output')
    width, height, pixel = read_png(shot)
    row = [pixel(x, height // 2) for x in range(width)]
    lit = [x for x, rgb in enumerate(row) if max(rgb) > 0.02]
    return row, lit[0], lit[-1]


def small_white_red(tmp_path, later=None):
    """A 960x540 PGS display set over 540p BT.709 video: a white stripe 41x21 beside a red one."""
    return bt2020_with_pgs(tmp_path / 'small.mkv', tmp_path, (960, 540), ('bt709', 'bt709'), stripe=41, tall=21,
                           stripes=WHITE_RED, later=later)


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_image_subtitles_enlarged_with_a_scaler_have_sharper_edges(tmp_path, api):
    """mpv 0010: a 960x540 PGS display set (a white stripe beside a red one, in a transparent margin) over 540p video
    in a 1920x1080 window is enlarged twice. Upstream (and with no image-subs-scale) mpv samples the bitmap once,
    bilinear, as it draws it, cut at the bitmap's edge. With ewa_lanczossharp and full anti-ringing the white's
    edge with the red is steeper, its two pixels stepping 0.80 to 0.25 in green (bilinear 0.76 to 0.29); the
    outer edge fades as the filter shapes it, over the transparent margin it reads and draws (0.21, then 0.79:
    one pixel more on each side); neither stripe dips or bumps beside an edge (anti-ringing). Measured: the same
    on Direct3D 11 and Vulkan. A filter name libplacebo does not have is refused when mpv starts."""
    clip = small_white_red(tmp_path)
    size = (1920, 1080)
    plain, first, last = subtitle_row([f'--gpu-api={api}'], clip, tmp_path / 'plain.png', size)
    green = [rgb[1] for rgb in plain]
    middle = (first + last) // 2
    assert last - first + 1 == pytest.approx(4 * 41, abs=3)
    assert green[first] == pytest.approx(0.75, abs=0.03), green[first - 2:first + 4]
    step = [i for i in range(middle - 4, middle + 4) if 0.1 < green[i] < 0.9]
    assert len(step) == 2, green[middle - 4:middle + 5]
    if not carries('0010-'):
        return
    sharp, s_first, s_last = subtitle_row([f'--gpu-api={api}', *SCALED], clip, tmp_path / 'sharp.png', size)
    s_green = [rgb[1] for rgb in sharp]
    assert (s_first, s_last) == (first - 1, last + 1)
    assert 0.1 < s_green[first - 1] < 0.3 and 0.7 < s_green[first] < 0.9, s_green[first - 2:first + 4]
    a, b = step
    assert s_green[a] - s_green[b] > green[a] - green[b] + 0.05, (s_green[a - 2:b + 3], green[a - 2:b + 3])
    white, red = sharp[first + 1:a], sharp[b + 1:last]
    assert all(min(rgb) > 0.99 for rgb in white), white
    # red: whole (red and blue in their places); a little green, a palette coded with BT.2020's matrix over
    # BT.709 video; flat
    assert all(rgb[0] > 0.95 and rgb[2] < 0.05 for rgb in red), red
    assert max(rgb[1] for rgb in red) - min(rgb[1] for rgb in red) < 0.005, red
    refused = probe([f'--gpu-api={api}', '--image-subs-scale=nosuch', '--sid=1'], clip=clip, size=(320, 180))
    assert refused.get('exit') not in (0, None), refused


@pytest.mark.integration
def test_new_image_subtitles_of_the_same_layout_are_scaled_again(tmp_path):
    """mpv 0010: the scaled parts are kept while the subtitles stay: a display set from 0.5 s with the same stripes
    in other colours (red, then white) is scaled again, not drawn from the first one's."""
    if not carries('0010-'):
        pytest.skip('this mpv has no image-subs-scale')
    clip = small_white_red(tmp_path, later=WHITE_RED[::-1])
    size = (1920, 1080)
    first_set, first, last = subtitle_row(SCALED, clip, tmp_path / 'first.png', size)
    second_set, s_first, s_last = subtitle_row(SCALED, clip, tmp_path / 'second.png', size, steps=18)
    assert (s_first, s_last) == (first, last)
    left, right = first + 20, last - 20
    assert min(first_set[left]) > 0.99 and first_set[right][2] < 0.05, (first_set[left], first_set[right])
    assert second_set[left][2] < 0.05 and min(second_set[right]) > 0.99, (second_set[left], second_set[right])


@pytest.mark.integration
def test_image_subtitles_drawn_smaller_are_drawn_as_before(tmp_path):
    """mpv 0010: a 1080p PGS display set over 1080p video in a 960x540 window is drawn smaller: image-subs-scale
    leaves it to mpv's one bilinear tap, the same picture as without the option."""
    if not carries('0010-'):
        pytest.skip('this mpv has no image-subs-scale')
    clip = bt2020_with_pgs(tmp_path / 'large.mkv', tmp_path, (1920, 1080), ('bt709', 'bt709'), stripe=41, tall=21,
                           stripes=WHITE_RED)
    size = (960, 540)
    assert subtitle_row(SCALED, clip, tmp_path / 'scaled.png', size) == subtitle_row([], clip, tmp_path / 'plain.png',
                                                                                      size)


def write_bars(path, width=320, height=180, frames=72):
    """An 8-bit Y4M of vertical bars (luma 60 and 180, 5 pixels wide) above a ramp: edges for a sharpener."""
    bars = bytes(60 if (x // 5) % 2 else 180 for x in range(width))
    ramp = bytes(16 + (219 * x) // (width - 1) for x in range(width))
    frame = bars * (height // 2) + ramp * (height - height // 2) + bytes([128]) * (width * height // 2)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(frames):
            out.write(b'FRAME\n' + frame)
    return path


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_converted_hook_runs_once_per_frame_where_an_output_hook_runs_at_every_refresh(tmp_path, api):
    """libplacebo 0017: 2 s of a 24 fps clip with a CONVERTED and an OUTPUT hook. Under display sync the frame
    mixer keeps the CONVERTED stage's picture with the frame: about 48 runs, where the OUTPUT hook runs at every
    refresh (measured: 50 against 242 at 120 Hz). With the audio clock both run once per frame. Upstream
    does not know the stage and drops that pass."""
    clip = write_bars(tmp_path / 'bars.y4m')
    hooks = tmp_path / 'hooks.glsl'
    hooks.write_text(''.join(f'//!HOOK {stage}\n//!BIND HOOKED\n//!DESC probe {stage}\n'
                             f'vec4 hook() {{ return HOOKED_tex(HOOKED_pos); }}\n\n'
                             for stage in ('CONVERTED', 'OUTPUT')), encoding='utf-8')
    patched = carries('libplacebo-0017-')
    for sync in ('audio', 'display-resample'):
        result = probe([f'--gpu-api={api}', f'--glsl-shaders={hooks}', f'--video-sync={sync}'], clip=clip,
                       paused=False, play=2.0, passes=('probe OUTPUT',), log=tmp_path / f'{sync}.txt')
        runs = {'CONVERTED': 0, 'OUTPUT': 0}
        for kind in ('fresh', 'redraw'):
            for p in (result.get('vo-passes') or {}).get(kind) or []:
                for stage in runs:
                    if (p.get('desc') or '') == f'probe {stage}':
                        runs[stage] += p.get('count') or 0
        assert runs['OUTPUT'] >= 30, (sync, runs, result.get('reason'))
        if not patched:
            assert runs['CONVERTED'] == 0, runs
            continue
        assert 30 <= runs['CONVERTED'] <= 60, (sync, runs)
        if sync == 'audio':
            assert abs(runs['OUTPUT'] - runs['CONVERTED']) <= 3, runs
        else:
            assert runs['OUTPUT'] >= 2 * runs['CONVERTED'], runs


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('trc', ['sdr', 'pq'])
def test_sharpen_at_converted_gives_the_picture_it_gives_at_output(tmp_path, api, trc):
    """libplacebo 0017: Sharpen (Medium) hooked at CONVERTED and at OUTPUT, bars enlarged 2x on an SDR and on a
    PQ output: the same picture, and not the picture without it. Upstream drops the CONVERTED pass: the picture
    without Sharpen."""
    from luxacris import sharpen
    from test_local_display_options_mpv import SHOT, read_png
    clip = write_bars(tmp_path / 'bars.y4m', frames=24)
    target = (['--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020', '--target-peak=1000']
              if trc == 'pq' else [])
    pictures = {}
    for stage in ('', *sharpen.STAGES):
        shaders = [f'--glsl-shaders={sharpen.shader_file("medium", trc, tmp_path, stage=stage)}'] if stage else []
        shot = tmp_path / f'{stage or "none"}.png'
        probe([f'--gpu-api={api}', '--dither=no', '--deband=no', *target, *shaders, *SHOT], clip=clip, shot=shot,
              size=(640, 360))
        width, height, pixel = read_png(shot)
        pictures[stage] = [pixel(x, y) for y in range(0, height, 3) for x in range(width)]
    assert pictures['OUTPUT'] != pictures['']
    if not carries('libplacebo-0017-'):
        assert pictures['CONVERTED'] == pictures['']
        return
    worst = max(abs(a - b) for p, q in zip(pictures['OUTPUT'], pictures['CONVERTED']) for a, b in zip(p, q))
    assert worst == 0, worst * 65535


def grain_clip(path, luma="128"):
    """A 1 s 320x180 AV1 clip whose stream asks for film grain (libaom's test grain 1), luma `luma` (an ffmpeg
    geq expression), neutral chroma; skipped where our FFmpeg cannot encode it."""
    from test_local_display_options_mpv import FFMPEG
    result = subprocess.run([str(FFMPEG), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                             f"nullsrc=s=320x180:r=24:d=1,format=yuv420p,geq=lum='{luma}':cb=128:cr=128",
                             '-c:v', 'libaom-av1', '-cpu-used', '8', '-threads', '2', '-aom-params', 'film-grain-test=1',
                             str(path)], capture_output=True, text=True,
                            creationflags=subprocess.CREATE_NO_WINDOW | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0),
                            timeout=300)
    if result.returncode or not path.is_file():
        pytest.skip(f'no AV1 clip with film grain: {result.stderr[-200:]}')
    return path


def shot_values(tmp_path, clip, name, args, api='d3d11', size=(320, 180)):
    """The picture of `clip`'s first frame with `args`, as (r, g, b) per pixel, 0..1, inside a 10-pixel border."""
    from test_local_display_options_mpv import SHOT, read_png
    shot = tmp_path / f'{name}.png'
    probe([f'--gpu-api={api}', '--dither=no', '--deband=no', *args, *SHOT], clip=clip, shot=shot, size=size)
    width, height, pixel = read_png(shot)
    return [[pixel(x, y) for x in range(10, width - 10)] for y in range(10, height - 10)]


def spread(values):
    import statistics
    return statistics.pstdev(values) * 255


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_the_film_grain_comes_after_a_hook_before_it_and_before_a_plane_hook(tmp_path, api):
    """libplacebo 0018: a flat AV1 clip whose stream asks for grain. Hooks that make both planes flat leave the
    grain where they run before it (LUMA_PREGRAIN, CHROMA_PREGRAIN) and remove it at LUMA and CHROMA, after it
    (measured: a spread of 4.0 codes with no hook, 4.05 before, 0 after). Upstream does not know the stages and
    drops their passes: the picture with no hook."""
    clip = grain_clip(tmp_path / 'grain.mkv')
    pictures = {}
    for stage in ('', 'PREGRAIN'):
        hooks = tmp_path / f'flat{stage}.glsl'
        hooks.write_text(''.join(f'//!HOOK {plane}{"_" + stage if stage else ""}\n//!BIND HOOKED\n'
                                 f'//!DESC probe flat\nvec4 hook() {{ return vec4(0.5); }}\n\n'
                                 for plane in ('LUMA', 'CHROMA')), encoding='utf-8')
        pictures[stage or 'INPUT'] = shot_values(tmp_path, clip, f'flat-{stage}', [f'--glsl-shaders={hooks}'], api)
    pictures['none'] = shot_values(tmp_path, clip, 'none', [], api)
    green = {k: spread([p[1] for row in v for p in row]) for k, v in pictures.items()}
    assert green['none'] > 2.5 and green['INPUT'] < 0.5, green
    if not carries('libplacebo-0018-'):
        assert pictures['PREGRAIN'] == pictures['none']
        return
    assert green['PREGRAIN'] > 2.5 and pictures['PREGRAIN'] != pictures['none'], green


@pytest.mark.integration
def test_av1_chroma_grain_follows_the_decoded_luma_beside_a_luma_hook_that_enlarges_it(tmp_path):
    """libplacebo 0018: AV1 scales the chroma grain by the decoded luma. A luma ramp (the chroma grain grows with
    it); a LUMA hook that doubles the luma. Our build reads the decoded luma: in the brightest quarter the chroma
    grain is about as strong as without the hook (measured 92 %; the 2x path smooths a little). Upstream reads
    the doubled texture at the chroma's coordinates, the dark half of the ramp: measured 53 %."""
    clip = grain_clip(tmp_path / 'ramp.mkv', '16+219*X/W')
    double = tmp_path / 'double.glsl'
    double.write_text('//!HOOK LUMA\n//!BIND HOOKED\n//!DESC probe double\n//!WIDTH HOOKED.w 2 *\n'
                      '//!HEIGHT HOOKED.h 2 *\nvec4 hook() { return HOOKED_tex(HOOKED_pos); }\n', encoding='utf-8')
    strength = {}
    for name, args in (('none', []), ('double', [f'--glsl-shaders={double}'])):
        rows = shot_values(tmp_path, clip, name, args)
        quarter = [p for row in rows for p in row[3 * len(row) // 4:]]
        strength[name] = spread([p[2] - p[1] for p in quarter])
    ratio = strength['double'] / strength['none']
    assert ratio > 0.8 if carries('libplacebo-0018-') else ratio < 0.7, strength


@pytest.mark.integration
def test_denoise_restore_and_deband_before_the_grain_give_their_picture_and_keep_the_grain(tmp_path):
    """libplacebo 0018 with the player's shaders moved before the grain (shader_forms.before_grain_file). On a clip
    without grain each gives the picture it gives at LUMA and CHROMA, exactly (temporal Denoise too;
    test_a_plane_hook_reads_the_next_frame shows a hook there reads the next frame), and not the
    picture without it. On a grain clip Denoise before the grain
    leaves the grain, after it removes part of it. Upstream drops the moved passes."""
    from luxacris import denoise as dnz, pmp_deband, rca, shader_forms
    bars = write_bars(tmp_path / 'bars.y4m', frames=24)
    files = {'denoise': dnz.shader_file(dnz.VideoFormat(320, 180, 8, (2, 2)), 'medium', tmp_path),
             'denoise temporal': dnz.shader_file(dnz.VideoFormat(320, 180, 8, (2, 2)),
                                                 next(s for s in dnz.STRENGTHS if s.endswith('temporal')), tmp_path),
             'deband': pmp_deband.shader_file(pmp_deband.VideoFormat(320, 180, 8, (2, 2)), 'quality', tmp_path),
             'restore': rca.shader_file(rca.VideoFormat(320, 180, 8, (2, 2)), 'detail', tmp_path)}
    patched = carries('libplacebo-0018-')
    none = shot_values(tmp_path, bars, 'bars', [], 'vulkan')
    for name, path in files.items():
        after = shot_values(tmp_path, bars, f'{name}-after', [f'--glsl-shaders={path}'], 'vulkan')
        before = shot_values(tmp_path, bars, f'{name}-before',
                             [f'--glsl-shaders={shader_forms.before_grain_file(path)}'], 'vulkan')
        assert after != none, name
        assert before == (after if patched else none), name
    grain = grain_clip(tmp_path / 'grain.mkv')
    denoise = dnz.shader_file(dnz.VideoFormat(320, 180, 8, (2, 2)), 'strong', tmp_path)
    green = {name: spread([p[1] for row in shot_values(tmp_path, grain, f'grain-{name}', args, 'vulkan') for p in row])
             for name, args in (('none', []), ('after', [f'--glsl-shaders={denoise}']),
                                ('before', [f'--glsl-shaders={shader_forms.before_grain_file(denoise)}']))}
    assert green['after'] < 0.9 * green['none'], green
    if patched:
        assert green['before'] > 0.95 * green['none'], green


# libplacebo 0028: Room in the image's colour mapping

SURROUND = 'surround_power={power!r},surround_peak={peak}'


def ramp_pictures(tmp_path, api, target, forms, name='ramp'):
    """{form: (pixels, the frame's pass names, mpv's log)} of the PQ ramp (0.1 to 300 nits) with Room bright at
    1000 nits in each form: 'off', 'shader' (Room's shader after the mapping) or 'mapped' (the surround)."""
    from luxacris import room
    from test_local_display_options_mpv import SHOT, read_png
    ramp = write_ramp(tmp_path / 'ramp.y4m')
    power, peak = room.exponent('bright'), 1000
    found = {}
    for form in forms:
        shot, log = tmp_path / f'{name}-{form}.png', tmp_path / f'{name}-{form}.txt'
        extra = {'off': [], 'shader': [f'--glsl-shaders={room.shader_file("bright", peak, tmp_path)}'],
                 'mapped': [f'--libplacebo-opts={SURROUND.format(power=power, peak=peak)}'],
                 'mapped-off': [f'--libplacebo-opts={SURROUND.format(power=0, peak=peak)}']}[form]
        result = probe([f'--gpu-api={api}', PQ_TAG, *target, '--hdr-compute-peak=no', '--tone-mapping=clip',
                        '--dither=no', '--deband=no', *extra, *SHOT, '--msg-level=all=warn'], clip=ramp, shot=shot,
                       log=log)
        passes = result.get('vo-passes') or {}
        names = [p.get('desc') or '' for kind in ('fresh', 'redraw') for p in passes.get(kind) or []]
        width, height, pixel = read_png(shot)
        found[form] = ([pixel(x, height // 2) for x in range(width)], names,
                       log.read_text(encoding='utf-8', errors='replace'))
    return found


def worst(a, b):
    """The largest difference of two pictures' values, in 10-bit codes."""
    return max(abs(x - y) for p, q in zip(a, b) for x, y in zip(p, q)) * 1023


PQ_OUT = ['--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020', '--target-peak=1000']
CODE = 1.5      # one code of a 10-bit picture: Direct3D 11's screenshots are 10-bit (measured 1.01 apart at most)


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_room_in_the_colour_mapping_gives_the_picture_of_its_shader_after_it(tmp_path, api):
    """libplacebo 0028: a PQ ramp of 0.1 to 300 nits on a 1000-nit PQ output with Room bright: the surround in the
    colour mapping gives the picture Room's shader gives after it, within one 10-bit code, and lifts the ramp
    (the control); the frame names the surround's pass, and Room's shader then runs no pass of its own. Upstream
    does not know the options and says so."""
    found = ramp_pictures(tmp_path, api, PQ_OUT, ('off', 'shader', 'mapped'))
    off, shader, mapped = (found[f] for f in ('off', 'shader', 'mapped'))
    if not carries('libplacebo-0028-'):
        assert "option 'surround_power'" in mapped[2]
        return
    assert worst(shader[0], off[0]) > 20
    assert worst(mapped[0], shader[0]) <= CODE, worst(mapped[0], shader[0])
    assert [n for n in mapped[1] if 'surround (power 0.892, 1000 nits)' in n]
    assert not [n for n in mapped[1] if 'luxacris room' in n]
    assert not [n for n in off[1] + shader[1] if 'surround' in n]


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_room_in_the_colour_mapping_holds_on_a_limited_range_pq_output(tmp_path, api):
    """libplacebo 0028 on a limited-range PQ output: the surround works on the light before the output's coding, so
    its picture is the one Room's shader gives before that coding too (at CONVERTED), within one 10-bit code, and
    lifts the ramp (the control): the player keeps Room in the mapping there (display_output.room_plan)."""
    from luxacris import room
    from test_local_display_options_mpv import SHOT, read_png
    ramp = write_ramp(tmp_path / 'ramp.y4m')
    power, peak = room.exponent('bright'), 1000
    forms = {'off': [], 'converted': [f'--glsl-shaders={room.shader_file("bright", peak, tmp_path, "CONVERTED")}'],
             'mapped': [f'--libplacebo-opts={SURROUND.format(power=power, peak=peak)}']}
    pictures = {}
    for form, extra in forms.items():
        shot, log = tmp_path / f'limited-{form}.png', tmp_path / f'limited-{form}.txt'
        result = probe([f'--gpu-api={api}', PQ_TAG, *PQ_OUT, '--video-output-levels=limited', '--hdr-compute-peak=no',
                        '--tone-mapping=clip', '--dither=no', '--deband=no', *extra, *SHOT, '--msg-level=all=warn'],
                       clip=ramp, shot=shot, log=log)
        if form == 'mapped' and not carries('libplacebo-0028-'):
            assert "option 'surround_power'" in log.read_text(encoding='utf-8', errors='replace')
            return
        assert (result.get('video-target-params') or {}).get('colorlevels') == 'limited', result
        width, height, pixel = read_png(shot)
        pictures[form] = [pixel(x, height // 2) for x in range(width)]
    assert worst(pictures['converted'], pictures['off']) > 20
    assert worst(pictures['mapped'], pictures['converted']) <= CODE, worst(pictures['mapped'], pictures['converted'])


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_room_in_the_colour_mapping_runs_where_the_picture_needs_no_other_mapping(tmp_path, api):
    """libplacebo 0028: a PQ BT.2020 output with no peak given, the video's own colour space, where libplacebo maps
    nothing (no tone or gamut map): the surround still runs, in the pass that decodes the video, and gives the
    picture of Room's shader."""
    source = ['--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020']
    found = ramp_pictures(tmp_path, api, source, ('off', 'shader', 'mapped'), name='source')
    off, shader, mapped = (found[f] for f in ('off', 'shader', 'mapped'))
    if not carries('libplacebo-0028-'):
        assert "option 'surround_power'" in mapped[2]
        return
    assert not [n for n in off[1] if 'tone map' in n or 'gamut map' in n], off[1]
    assert worst(shader[0], off[0]) > 20
    assert worst(mapped[0], shader[0]) <= CODE, worst(mapped[0], shader[0])
    assert [n for n in mapped[1] if 'surround' in n], mapped[1]


@pytest.mark.integration
def test_room_in_the_colour_mapping_is_off_at_power_0_and_on_an_sdr_output(tmp_path):
    """libplacebo 0028: power 0 (what the player sends for no Room) gives the picture without the options and no
    pass; on an SDR output the options change nothing either."""
    if not carries('libplacebo-0028-'):
        pytest.skip('a build without libplacebo 0028')
    found = ramp_pictures(tmp_path, 'vulkan', PQ_OUT, ('off', 'mapped-off'))
    assert found['mapped-off'][0] == found['off'][0]
    assert not [n for n in found['mapped-off'][1] if 'surround' in n]
    sdr = ramp_pictures(tmp_path, 'vulkan', ['--target-colorspace-hint=no', '--target-trc=srgb'],
                        ('off', 'mapped'), name='sdr')
    assert sdr['mapped'][0] == sdr['off'][0]
    assert not [n for n in sdr['mapped'][1] if 'surround' in n]


@pytest.mark.integration
def test_room_in_the_colour_mapping_leaves_subtitles_as_they_are(tmp_path):
    """libplacebo 0028: an opaque white subtitle box (203 nits) over a flat 5-nit picture on a 1000-nit PQ output:
    with the surround the picture is lifted (about 8.9 nits: 5 x (5/1000)^(0.892 - 1)) and the box keeps its
    white; subtitles are blended after the mapping, not through it."""
    from luxacris import room
    from test_local_display_options_mpv import SHOT, read_png, pq_nits
    if not carries('libplacebo-0028-'):
        pytest.skip('a build without libplacebo 0028')
    clip, subs = write_flat_pq(tmp_path / 'flat.y4m', 5), tmp_path / 'boxes.ass'
    subs.write_text(SEE_THROUGH_ASS, encoding='utf-8')
    args = ['--gpu-api=d3d11', PQ_TAG, '--target-colorspace-hint=yes', '--target-trc=pq', '--target-prim=bt.2020',
            '--target-gamut=bt.2020', '--target-peak=1000', '--hdr-compute-peak=no', '--tone-mapping=clip',
            '--dither=no', '--deband=no', f'--sub-file={subs}', '--sub-visibility=yes', '--sub-hdr-peak=203',
            *SHOT, '--msg-level=all=warn']
    found = {}
    surround = f'--libplacebo-opts={SURROUND.format(power=room.exponent("bright"), peak=1000)}'
    for form, opts in (('off', []), ('mapped', [surround])):
        shot = tmp_path / f'subs-{form}.png'
        probe([*args, *opts], clip=clip, shot=shot)
        width, height, pixel = read_png(shot)

        def nits(x, y):
            r, g, b = (pq_nits(c) for c in pixel(int(x * width / 320), int(y * height / 180)))
            return 0.2627 * r + 0.6780 * g + 0.0593 * b
        found[form] = (nits(230, 70), nits(160, 150))
    lifted = 5 * (5 / 1000) ** (room.exponent('bright') - 1)
    assert found['off'][1] == pytest.approx(5, rel=0.05), found
    assert found['mapped'][1] == pytest.approx(lifted, rel=0.05), found
    assert found['mapped'][0] == pytest.approx(found['off'][0], rel=0.005), found


# libplacebo 0029: the levels in the renderer's conversion to the output

LEVELS = (10, 120, 140)         # brightness, contrast, saturation: each moves the picture
SDR_709 = '--vf=format=colormatrix=bt.709:colorlevels=limited:primaries=bt.709:gamma=bt.1886'
SDR_601 = '--vf=format=colormatrix=bt.601:colorlevels=limited:primaries=bt.601-525:gamma=bt.1886'


def colour_ramp(path, bits=8, width=320, height=180):
    """A Y4M of 24 frames: a luma ramp over a coloured chroma (a reddish purple), 8-bit, or 10-bit with PQ_TAG's
    0.1 to 300 nits ramp (write_ramp)."""
    if bits == 8:
        row = bytes(16 + (219 * x) // (width - 1) for x in range(width))
        chroma, head = bytes([150]) * (width * height // 4) + bytes([170]) * (width * height // 4), 'C420jpeg'
    else:
        from test_hdr_black_mpv import pq_code
        row = b''.join((64 + round(876 * pq_code(0.1 * 3000 ** (x / (width - 1))))).to_bytes(2, 'little')
                       for x in range(width))
        chroma = ((560).to_bytes(2, 'little') * (width * height // 4)
                  + (620).to_bytes(2, 'little') * (width * height // 4))
        head = 'C420p10 XYSCSS=420P10'
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 {head}\n'.encode())
        for _ in range(24):
            out.write(b'FRAME\n' + row * height + chroma)
    return path


# case: (clip bits, mpv options, the levels' form, luma weights, transform into the working primaries, Room)
LEVEL_CASES = {
    'sdr': (8, [SDR_709, '--target-trc=bt.1886', '--target-prim=bt.709'], 'direct', 'bt.709', None, False),
    'sdr-other-primaries': (8, [SDR_601, '--target-trc=bt.1886', '--target-prim=bt.709'], 'sdr', 'bt.601',
                            ('bt.709', 'bt.601-525'), False),
    'pq': (10, [PQ_TAG, *PQ_OUT], 'pq', 'bt.2020-ncl', None, False),
    'pq-tone-mapped': (10, [PQ_TAG, *PQ_OUT[:3], '--target-peak=200'], 'pq', 'bt.2020-ncl', None, False),
    'pq-nothing-mapped': (10, [PQ_TAG, '--target-colorspace-hint=no', '--target-trc=pq', '--target-prim=bt.2020'],
                          'pq', 'bt.2020-ncl', None, False),
    'pq-room': (10, [PQ_TAG, *PQ_OUT], 'pq', 'bt.2020-ncl', None, True),
    'sdr-on-pq': (8, [SDR_709, *PQ_OUT, '--hdr-reference-white=100'], 'pq', 'bt.709', ('bt.2020', 'bt.709'), False),
    'hdr-to-sdr': (10, [PQ_TAG, '--target-trc=gamma2.2', '--target-prim=bt.709'], 'sdr', 'bt.2020-ncl',
                   ('bt.709', 'bt.2020'), False),
}
# The shaders' picture rounded to the 16-bit float stage after each of their passes: beside Room (two passes) and
# for SDR video on a PQ output, Direct3D 11's 10-bit screenshots were two codes apart (2.0; Vulkan's 16-bit ones
# within one), so those renders take 32-bit stages, where the arithmetic alone is compared
F32 = {'pq-room', 'sdr-on-pq'}
WHITES = {'sdr-on-pq': 100.0}   # the SDR white the video is shown at (mpv's hdr-reference-white); else HDR video's


def level_pictures(tmp_path, api, case, forms=('off', 'shader', 'mapped'), placebo=None, mapping=None):
    """{form: (the middle row's pixels, the frame's pass names, mpv's log)} of LEVEL_CASES[case] with LEVELS: 'off',
    'shader' (their shader at CONVERTED and its options; Room's shader after it) or 'mapped' (libplacebo-opts:
    `placebo`, else the levels' and Room's part of the mapping). `mapping`: mpv's peak detection and tone mapping
    options (else none and clip)."""
    from luxacris import levels, room
    from test_local_display_options_mpv import SHOT, read_png
    bits, args, form, matrix, transform, with_room = LEVEL_CASES[case]
    clip = colour_ramp(tmp_path / f'ramp{bits}.y4m', bits)
    weights = levels.MATRICES[matrix]
    into = levels.transform(*transform) if transform else levels.IDENTITY
    white = WHITES.get(case, levels.WHITE)
    opts = levels.shader_opts(*LEVELS, weights=weights, into=None if form == 'direct' else into,
                              white=white if form == 'pq' else None)
    room_power = [f"surround_power={room.exponent('bright')!r}", 'surround_peak=1000'] if with_room else []
    stages = ['output_fbos_float32=yes'] if case in F32 else []
    placebo = placebo or [*(f'{k}={v}' for k, v in levels.placebo_options(*LEVELS, weights=weights, into=into,
                                                                           white=white).items()),
                          *room_power, *stages]
    extra = {'off': [f'--libplacebo-opts={o}' for o in stages],
             'shader': [*(f'--libplacebo-opts={o}' for o in stages),
                        f'--glsl-shaders-append={levels.shader_file(form, tmp_path)}',
                        '--glsl-shader-opts=' + ','.join(f'{k}={v}' for k, v in opts.items()),
                        *([f'--glsl-shaders-append={room.shader_file("bright", 1000, tmp_path, "CONVERTED")}']
                          if with_room else [])],
             'mapped': ['--libplacebo-opts=' + ','.join(placebo)]}
    found = {}
    for name in forms:
        shot, log = tmp_path / f'{case}-{name}.png', tmp_path / f'{case}-{name}.txt'
        result = probe([f'--gpu-api={api}', *args, *(mapping or ['--hdr-compute-peak=no', '--tone-mapping=clip']),
                        '--dither=no', '--deband=no', *extra[name], *SHOT, '--msg-level=all=warn'],
                       clip=clip, shot=shot, log=log)
        passes = result.get('vo-passes') or {}
        names = [p.get('desc') or '' for kind in ('fresh', 'redraw') for p in passes.get(kind) or []]
        width, height, pixel = read_png(shot)
        found[name] = ([pixel(x, height // 2) for x in range(width)], names,
                       log.read_text(encoding='utf-8', errors='replace'))
    return found


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('case', LEVEL_CASES)
def test_the_levels_in_the_conversion_give_the_picture_of_their_shader(tmp_path, api, case):
    """libplacebo 0029: a coloured ramp with LEVELS on each output form (an SDR output in the video's own colours,
    in others, a PQ output, one below the ramp's peak, one where nothing else is mapped, beside Room, SDR video on it, HDR video mapped to SDR):
    the levels in the conversion give their shader's picture within one 10-bit code and move the ramp (the control);
    the frame names them and runs no shader of theirs. SDR video on a PQ output works relative to the white it is
    shown at. Upstream does not know the options and says so."""
    found = level_pictures(tmp_path, api, case)
    off, shader, mapped = (found[f] for f in ('off', 'shader', 'mapped'))
    if not carries('libplacebo-0029-'):
        assert "option 'levels'" in mapped[2]
        return
    assert worst(shader[0], off[0]) > 20
    assert worst(mapped[0], shader[0]) <= CODE, worst(mapped[0], shader[0])
    assert [n for n in mapped[1] if 'levels' in n and 'luxacris' not in n], mapped[1]
    assert not [n for n in mapped[1] if 'luxacris' in n], mapped[1]
    assert not [n for n in off[1] if 'levels' in n], off[1]


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
@pytest.mark.parametrize('curve', ['spline', 'bt.2390'])
def test_the_levels_in_the_conversion_give_their_shaders_picture_under_peak_detection_and_another_curve(
        tmp_path, api, curve):
    """libplacebo 0029: the PQ ramp on a 200-nit PQ output, peak detection on (the player's default), mapped with
    the spline and bt.2390 curves: the levels in the conversion give their shader's picture within one 10-bit code;
    the curve maps the ramp (the control: without the levels, the picture is not clip's), and the peak detection
    runs in both renders (the control: with it off, no such pass)."""
    if not carries('libplacebo-0029-'):
        pytest.skip('a build without libplacebo 0029')
    found = level_pictures(tmp_path, api, 'pq-tone-mapped',
                           mapping=['--hdr-compute-peak=yes', f'--tone-mapping={curve}'])
    off = tmp_path / 'undetected'
    off.mkdir()
    undetected = level_pictures(off, api, 'pq-tone-mapped', ('mapped',),
                                mapping=['--hdr-compute-peak=no', f'--tone-mapping={curve}'])['mapped'][1]
    assert not [n for n in undetected if 'peak detection' in n], undetected
    for form in ('shader', 'mapped'):
        assert [n for n in found[form][1] if 'peak detection' in n], (form, found[form][1])
    clipped = tmp_path / 'clip'
    clipped.mkdir()
    clip = level_pictures(clipped, api, 'pq-tone-mapped', ('off',),
                          mapping=['--hdr-compute-peak=yes', '--tone-mapping=clip'])
    assert worst(found['off'][0], clip['off'][0]) > 20
    assert worst(found['shader'][0], found['off'][0]) > 20
    assert worst(found['mapped'][0], found['shader'][0]) <= CODE, worst(found['mapped'][0], found['shader'][0])


@pytest.mark.integration
def test_the_levels_in_the_conversion_are_off_at_no(tmp_path):
    """libplacebo 0029: `levels=no` with values (what the player sends where they do not run) gives the picture
    without the options and no pass of theirs."""
    from luxacris import levels
    if not carries('libplacebo-0029-'):
        pytest.skip('a build without libplacebo 0029')
    placebo = [f'{k}={v}' for k, v in levels.placebo_options(*LEVELS, weights=levels.BT2020).items()]
    for case in ('sdr', 'pq'):
        found = level_pictures(tmp_path, 'vulkan', case, ('off', 'mapped'), ['levels=no', *placebo[1:]])
        assert found['mapped'][0] == found['off'][0], case
        assert not [n for n in found['mapped'][1] if 'levels' in n], found['mapped'][1]


@pytest.mark.integration
def test_the_levels_in_the_conversion_leave_subtitles_as_they_are(tmp_path):
    """libplacebo 0029: an opaque white subtitle box over the SDR ramp, Brightness -20: the picture beside it is
    darker, the box keeps its white (subtitles are blended after the conversion, not through it)."""
    from luxacris import levels
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('libplacebo-0029-'):
        pytest.skip('a build without libplacebo 0029')
    clip, subs = colour_ramp(tmp_path / 'ramp.y4m'), tmp_path / 'boxes.ass'
    subs.write_text(SEE_THROUGH_ASS, encoding='utf-8')
    placebo = ','.join(f'{k}={v}' for k, v in levels.placebo_options(-20, 100, 100).items())
    found = {}
    for form, opts in (('off', []), ('mapped', [f'--libplacebo-opts={placebo}'])):
        shot = tmp_path / f'subs-{form}.png'
        probe(['--gpu-api=vulkan', SDR_709, '--target-trc=bt.1886', '--target-prim=bt.709', '--dither=no',
               '--deband=no', f'--sub-file={subs}', '--sub-visibility=yes', *opts, *SHOT], clip=clip, shot=shot)
        width, height, pixel = read_png(shot)
        found[form] = (pixel(int(230 * width / 320), int(70 * height / 180)),
                       pixel(int(160 * width / 320), int(150 * height / 180)))
    assert found['mapped'][0] == found['off'][0], found
    assert sum(found['mapped'][1]) < sum(found['off'][1]) - 0.3, found


# mpv 0023: a screenshot with options of its own

INVERT = """//!HOOK OUTPUT
//!BIND HOOKED
//!DESC invert
vec4 hook() { vec4 c = HOOKED_texOff(0); return vec4(1.0 - c.rgb, c.a); }
"""
TINT = """//!HOOK OUTPUT
//!BIND HOOKED
//!DESC tint
vec4 hook() { vec4 c = HOOKED_texOff(0); return vec4(c.r, 0.5 * c.g, c.b, c.a); }
"""


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_screenshot_with_options_of_its_own_renders_with_them_and_the_window_keeps_its_own(tmp_path, api):
    """mpv 0023: a shot of the SDR ramp with a PQ target and a shader list of its own (the window's without its
    tint) is the picture the window renders with them as options (within one 10-bit code); the window's next shot is
    its own picture again, its tint included, the same as with no such shot before it. Upstream refuses the
    argument: no shot."""
    from test_local_display_options_mpv import SHOT, read_png
    clip = colour_ramp(tmp_path / 'ramp.y4m')
    shader, tint = tmp_path / 'invert.glsl', tmp_path / 'tint.glsl'
    shader.write_text(INVERT, encoding='utf-8')
    tint.write_text(TINT, encoding='utf-8')
    own = {'target-trc': 'pq', 'target-prim': 'bt.2020', 'target-peak': 1000, 'glsl-shaders': [str(shader)]}
    base = [f'--gpu-api={api}', SDR_709, '--target-trc=bt.1886', '--target-prim=bt.709', '--dither=no',
            '--deband=no', *SHOT]
    window = [*base, f'--glsl-shaders={tint}{os.pathsep}{shader}']

    def row(path):
        width, height, pixel = read_png(path)
        return [pixel(x, height // 2) for x in range(width)]
    shot, log = tmp_path / 'own.png', tmp_path / 'own.txt'
    result = probe(window, clip=clip, shot=shot, log=log, shots=2, shot_options=own)
    if not carries('0023-'):
        assert not result.get('shot')
        return
    assert result.get('shot') and result.get('shots-saved') == 2, result
    assert 'Screenshot with 4 options of its own' in log.read_text(encoding='utf-8', errors='replace')
    live = tmp_path / 'live.png'
    probe([*base, '--target-trc=pq', '--target-prim=bt.2020', '--target-peak=1000', f'--glsl-shaders={shader}'],
          clip=clip, shot=live)
    plain = tmp_path / 'plain.png'
    probe(window, clip=clip, shot=plain)
    assert worst(row(shot), row(plain)) > 100
    assert worst(row(shot), row(live)) <= CODE, worst(row(shot), row(live))
    assert worst(row(tmp_path / 'own-2.png'), row(plain)) <= CODE


@pytest.mark.integration
def test_a_screenshot_option_it_cannot_take_is_refused_and_no_shot_is_taken(tmp_path):
    """mpv 0023: an option that is not the renderer's (volume), those of the renderer the screenshot's render has
    no place for (the video equalizer's brightness; the colour profile, the image LUT and the shaders' options,
    which stay the window's), and a shader list naming one the window does not run (a shot selects among the
    window's shaders: test_a_screenshot_of_its_own_renders_the_windows_shaders_as_they_are takes one whose list the
    window runs), each refuse the shot, the log says which."""
    if not carries('0023-'):
        pytest.skip('a build without mpv 0023')
    clip = colour_ramp(tmp_path / 'ramp.y4m')
    own = "refused (not an option of the screenshot's render): no screenshot"
    only = hook_file(tmp_path, 'n only the shot', 'return HOOKED_tex(HOOKED_pos);', hook='OUTPUT')
    for options, said in (({'volume': 50}, 'volume refused (not an option of the renderer): no screenshot'),
                          ({'brightness': 10}, f'brightness {own}'),
                          ({'icc-profile-auto': True}, f'icc-profile-auto {own}'),
                          ({'image-lut': str(tmp_path / 'none.cube')}, f'image-lut {own}'),
                          ({'glsl-shader-opts': {'gain': '2'}}, f'glsl-shader-opts {own}'),
                          ({'glsl-shaders': [str(only)]},
                           'glsl-shaders refused (a shader the window does not run): no screenshot')):
        shot, log = tmp_path / 'refused.png', tmp_path / 'refused.txt'
        result = probe(['--gpu-api=vulkan'], clip=clip, shot=shot, log=log, shot_options=options)
        assert not result.get('shot') and not shot.is_file(), options
        assert said in log.read_text(encoding='utf-8', errors='replace'), options


@pytest.mark.integration
def test_a_screenshot_of_its_own_has_one_source_and_its_answer_says_why_none_was_taken(player, sdr_clip, tmp_path):
    """mpv 0023, sent as the player sends it (async): a shot with an option its render has no place for fails, the
    answer's data naming it and why; with the software capture chosen, which renders no options, a shot with
    options of its own is not taken from it, the answer saying why, where the same capture without options saves a
    picture (the control)."""
    if not carries('0023-'):
        pytest.skip('a build without mpv 0023')
    shots = tmp_path / 'shots'
    shots.mkdir()
    player.start(sdr_clip, ['--pause=yes', f'--screenshot-dir={shots}', '--screenshot-format=png'])
    player.backend.command = player.backend.command_async
    for refused, value in (('image-lut', str(tmp_path / 'none.cube')), ('icc-profile-auto', True)):
        reply = player.reply('screenshot', 'video', 'unused', {refused: value})
        assert reply.get('error') != 'success', reply
        assert reply.get('data') == {'refused': refused, 'reason': "not an option of the screenshot's render"}
    assert player.reply('set_property', 'screenshot-sw', True).get('error') == 'success'
    reply = player.reply('screenshot', 'video', 'unused', {'target-trc': 'pq'})
    assert reply.get('error') != 'success', reply
    assert reply.get('data') == {'reason': 'the video output renders no screenshot with options of its own'}
    assert not list(shots.iterdir())
    assert player.reply('screenshot', 'video').get('error') == 'success'
    player.wait(lambda: len(list(shots.iterdir())) == 1)


@pytest.mark.integration
def test_a_screenshot_of_its_own_is_taken_only_by_a_video_output_that_renders_it(tmp_path):
    """mpv 0023: under --vo=gpu, whose screenshot is the window's render, a shot with options of its own is not
    taken, the log saying why; the same shot without options is (the control)."""
    if not carries('0023-'):
        pytest.skip('a build without mpv 0023')
    clip = colour_ramp(tmp_path / 'ramp.y4m')
    logs = {}
    for options in ({'target-trc': 'pq'}, None):
        shot, log = tmp_path / f'gpu-{bool(options)}.png', tmp_path / f'gpu-{bool(options)}.txt'
        result = probe(['--vo=gpu', '--gpu-api=vulkan'], clip=clip, shot=shot, log=log, shot_options=options)
        assert shot.is_file() != bool(options), (options, result)
        logs[bool(options)] = log.read_text(encoding='utf-8', errors='replace')
    assert 'No screenshot: the video output renders no screenshot with options of its own' in logs[True]


FRAME_PTS = """//!PARAM frame_paused
//!TYPE DYNAMIC int
7

//!PARAM PTS
//!TYPE DYNAMIC float
7.25

//!HOOK OUTPUT
//!BIND HOOKED
//!DESC n frame pts
vec4 hook() { return vec4(float(frame_paused) / 8.0, fract(PTS), 0.0, 1.0); }
"""


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_screenshot_of_its_own_renders_the_windows_shaders_as_they_are(sdr_clip, tmp_path, api):
    """mpv 0023: a shot with options of its own, its shader list the window's, renders the window's loaded
    shader itself: a shader whose picture is two of its per-frame parameters (mpv 0004's paused, mpv's PTS: set
    at each picture the window draws), paused on the first frame, gives the window's own shot's picture (1/8
    red; PTS 0, no green), not their declared values (7/8; 0.25)."""
    from test_local_display_options_mpv import SHOT, read_png
    if not carries('0023-'):
        pytest.skip('a build without mpv 0023')
    shader = tmp_path / 'frame-pts.glsl'
    shader.write_text(FRAME_PTS, encoding='ascii')
    shot = tmp_path / 'own.png'
    result = probe([f'--gpu-api={api}', SDR_709, '--target-trc=bt.1886', '--target-prim=bt.709', '--dither=no',
                    f'--glsl-shaders={shader}', *SHOT], clip=sdr_clip, shot=shot, shots=2,
                   shot_options={'target-prim': 'bt.709', 'glsl-shaders': [str(shader)]}, passes=('n frame pts',))
    assert result.get('shots-saved') == 2, result

    def middle(path):
        width, height, pixel = read_png(path)
        return pixel(width // 2, height // 2)
    shown = middle(tmp_path / 'own-2.png')
    assert shown[:2] == (pytest.approx(1 / 8, abs=1 / 255), pytest.approx(0, abs=1 / 255)), shown
    assert middle(shot) == shown


@pytest.mark.integration
def test_the_each_frame_toggle_does_not_read_the_screenshot_options(player, sdr_clip, tmp_path):
    """mpv 0023: with shots of each frame running (with options of their own), a toggle whose options would be
    refused stops them: the toggle reads no options, only the shots do."""
    if not carries('0023-'):
        pytest.skip('a build without mpv 0023')
    shots = tmp_path / 'shots'
    shots.mkdir()
    player.start(sdr_clip, [f'--screenshot-dir={shots}', '--screenshot-format=png', '--screenshot-png-compression=0'])
    player.backend.command = player.backend.command_async
    count = lambda: len(list(shots.iterdir()))  # noqa: E731
    assert player.reply('screenshot', 'video+each-frame', 'unused', {'deband': False}).get('error') == 'success'
    player.wait(lambda: count() >= 3)
    player.reply('screenshot', 'video+each-frame', 'unused', {'volume': 50})
    player.settle(0.3)
    stopped = count()
    player.settle(1.0)
    assert count() == stopped


@pytest.mark.integration
def test_an_each_frame_toggle_with_options_refused_leaves_it_off(player, sdr_clip, tmp_path):
    """mpv 0023: a toggle turning shots of each frame on with an option refused (not the renderer's) fails and
    leaves them off: no shot follows, and the next toggle, its options taken, turns them on (one left on by the
    refused toggle would be turned off)."""
    if not carries('0023-'):
        pytest.skip('a build without mpv 0023')
    shots = tmp_path / 'shots'
    shots.mkdir()
    player.start(sdr_clip, [f'--screenshot-dir={shots}', '--screenshot-format=png', '--screenshot-png-compression=0'])
    player.backend.command = player.backend.command_async
    count = lambda: len(list(shots.iterdir()))  # noqa: E731
    assert player.reply('screenshot', 'video+each-frame', 'unused', {'volume': 50}).get('error') != 'success'
    player.settle(0.5)
    assert count() == 0
    assert player.reply('screenshot', 'video+each-frame', 'unused', {'deband': False}).get('error') == 'success'
    player.wait(lambda: count() >= 3)


def write_brightening(path, width=960, height=540, frames=32):
    """A 10-bit PQ Y4M: on 0.5-nit black, a 150-nit patch around (width / 4, height / 2) and a box brightening from
    200 to 2000 nits over the frames."""
    from test_hdr_black_mpv import pq_code

    def code(nits):
        return (64 + round(876 * pq_code(nits))).to_bytes(2, 'little')
    sixth, third = width // 6, height // 3
    black = code(0.5)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420p10 XYSCSS=420P10\n'.encode())
        for f in range(frames):
            box = code(200 * 10 ** (f / (frames - 1)))
            row = black * sixth + code(150) * sixth + black * 2 * sixth + box * sixth + black * (width - 5 * sixth)
            luma = black * width * third + row * third + black * width * (height - 2 * third)
            out.write(b'FRAME\n' + luma + (512).to_bytes(2, 'little') * (width * height // 2))
    return path


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_screenshot_needing_no_peak_detection_leaves_the_windows_peak_as_it_is(player, tmp_path, api):
    """libplacebo 0030, asked for by mpv 0023: an HDR picture of a PQ video at its own signal needs no peak
    detection and leaves the window's detected peak as it is. Paused and stepped on an SDR output with peak
    detection (libplacebo's smoothing, read back), a box brightening frame by frame beside a 150-nit patch: after
    such a picture at frame 20 the window's frame 21 is the one with no picture taken (within half a code). The
    controls: a picture of the window's own at frame 20 measures the frame once more, and its frame 21 is another;
    with detection off the patch is another again."""
    from test_local_display_options_mpv import read_png
    if not carries('libplacebo-0030-'):
        pytest.skip('a build without libplacebo 0030')
    clip = write_brightening(tmp_path / 'brightening.y4m')
    player.start(clip, [f'--gpu-api={api}', '--hwdec=no', '--pause=yes', '--osd-level=0', '--dither=no',
                        '--deband=no', PQ_TAG, '--target-trc=gamma2.2', '--target-prim=bt.709',
                        '--hdr-compute-peak=auto', f'--hdr-peak-percentile={PEAK_PERCENTILE}',
                        '--screenshot-format=png', '--screenshot-high-bit-depth=yes', '--screenshot-tag-colorspace=yes',
                        '--screenshot-png-compression=1', '--screenshot-png-filter=0'])

    def step_to(frame):
        while (n := player.query('estimated-frame-number')) < frame:
            player.backend.command('frame-step')
            player.wait(lambda: (player.query('estimated-frame-number') or 0) > n, timeout=10)
            player.settle(0.08)

    def patch(path, mode='window'):
        assert player.reply('screenshot-to-file', str(path), mode).get('error') == 'success'
        width, height, pixel = read_png(path)
        return pixel(width // 4, height // 2)[1]
    seen = {}
    for shot in ('none', 'window', 'video'):
        player.reply('seek', 0, 'absolute+exact')     # a seek starts the renderer's frames and its peak afresh
        player.wait(lambda: player.query('estimated-frame-number') == 0)
        player.settle(0.3)
        step_to(20)
        if shot != 'none':
            patch(tmp_path / f'{shot}-20.png', shot)
        step_to(21)
        seen[shot] = patch(tmp_path / f'{shot}-21.png')
    from test_hdr_black_mpv import pq_code
    assert abs(read_png(tmp_path / 'video-20.png')[2](0, 0)[1] - pq_code(0.5)) < 0.002   # the PQ signal
    player.reply('set_property', 'hdr-compute-peak', 'no')
    player.settle(0.3)
    assert abs(patch(tmp_path / 'undetected.png') - seen['none']) > 10 / 255, seen
    assert abs(seen['window'] - seen['none']) > 1 / 255, seen
    assert abs(seen['video'] - seen['none']) <= 0.5 / 255, seen


def profile_rows(tmp_path, api, profile, options=None):
    """The middle rows of the window's picture of the SDR ramp saved twice ('window': through the window's colour
    profile, `profile` its icc-profile-auto), the first with render options of its own where given."""
    from test_local_display_options_mpv import SHOT, read_png
    clip, shot = colour_ramp(tmp_path / 'ramp.y4m'), tmp_path / f'{profile}-{bool(options)}.png'
    result = probe([f'--gpu-api={api}', SDR_709, '--dither=no', '--deband=no', f'--icc-profile-auto={profile}',
                    *SHOT], clip=clip, shot=shot, shots=2, shot_options=options)
    assert result.get('shots-saved') == 2, (result.get('shot-error'), result.get('shots-errors'))
    rows = []
    for path in (shot, shot.with_name(f'{shot.stem}-2.png')):
        width, height, pixel = read_png(path)
        rows.append([pixel(x, height // 2) for x in range(width)])
    return rows


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_screenshot_of_its_own_renders_with_the_windows_colour_profile_and_leaves_it(tmp_path, api):
    """mpv 0023, Colour profile on Auto: a shot with one option of its own (the window's own target-prim) is the
    window's picture through the window's profile, and the window's next shot keeps the profile (each within one
    16-bit unit of the shots with no options of their own). The control: without the profile the pictures differ;
    a display with no profile has nothing to keep."""
    if not carries('0023-'):
        pytest.skip('a build without mpv 0023')
    plain = profile_rows(tmp_path, api, 'yes')
    own = profile_rows(tmp_path, api, 'yes', {'target-prim': 'bt.709'})
    none = profile_rows(tmp_path, api, 'no')
    unit = 1023 / 65535                 # one 16-bit unit, in 10-bit codes
    if worst(plain[1], none[1]) <= 64 * unit:
        pytest.skip('this display has no colour profile: nothing to keep')
    assert worst(own[0], plain[0]) <= unit, worst(own[0], plain[0])
    assert worst(own[1], plain[1]) <= unit, worst(own[1], plain[1])


REJECTED = """//!HOOK MAIN
//!BIND HOOKED
//!NOT_A_DIRECTIVE
vec4 hook() { return HOOKED_tex(HOOKED_pos); }
"""
FILLER = 20000          # options between the two values: a command that lasts several refreshes


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_a_draw_never_takes_a_value_its_command_changed_again(player, tmp_path, api):
    """mpv 0020: one load-config-file sets the shader list to a shader libplacebo rejects, then FILLER other options,
    then the shader list back to none, sent as a frame of a 2.5 frames a second clip starts under display sync: the
    renderer draws the frame again at every refresh (mpv's display sync takes frames up to half a second), also
    while the core is in the command. With the patch it takes the command's options at the core's update after it
    (its debug line) and never loads the rejected shader; without it a draw in the middle of the command takes the
    list as it stood then."""
    w, h = 320, 180
    clip = tmp_path / 'slow.y4m'
    with clip.open('wb') as out:
        out.write(f'YUV4MPEG2 W{w} H{h} F5:2 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(6):
            out.write(b'FRAME\n' + bytes([16]) * (w * h) + bytes([128]) * (w * h // 2))
    rejected = tmp_path / 'rejected.glsl'
    rejected.write_text(REJECTED, encoding='utf-8')
    conf = tmp_path / 'one command.conf'
    conf.write_text(f'glsl-shaders=%{len(str(rejected).encode())}%{rejected}\n' + 'brightness=0\n' * FILLER
                    + 'glsl-shaders=\n', encoding='utf-8')
    log = tmp_path / f'{api}.log'
    player.start(clip, [f'--gpu-api={api}', '--video-sync=display-resample', '--loop-file=inf',
                            f'--log-file={log}', '--msg-level=all=warn,vo/gpu-next=debug'])
    player.settle(1.0)
    assert player.query('video-sync') == 'display-resample' and player.query('display-fps') > 30
    frame = player.query('estimated-frame-number')
    player.wait(lambda: player.query('estimated-frame-number') != frame)
    assert player.reply('load-config-file', str(conf)).get('error') == 'success'
    player.settle(0.5)
    text = log.read_text(encoding='utf-8', errors='replace')
    if carries('0020-'):
        assert "Options taken together at the core's update." in text and 'NOT_A_DIRECTIVE' not in text
    else:
        assert 'NOT_A_DIRECTIVE' in text


@pytest.mark.integration
def test_the_players_one_command_keeps_every_value(player, sdr_clip, tmp_path):
    """mpv 0020's player side: a picture change's options go to mpv as one set-options (on another build one by one),
    and mpv reads back each value as it was set: shader paths with spaces, '#', an apostrophe, ';', '%' and non-ASCII
    letters, and libplacebo-opts' keys and values."""
    folder = tmp_path / "Grüße #1 'a';b %3%"
    folder.mkdir()
    shaders = [str(hook_file(folder, name, 'return HOOKED_texOff(0);')) for name in ('one two', 'three')]
    player.start(sdr_clip, ['--loop-file=inf'])
    sent = []
    player.backend.command = lambda *args, send=player.backend.command: sent.append(args) or send(*args)
    with player.backend.picture():
        player.backend.set('glsl-shaders', shaders)
        player.backend.set('libplacebo-opts', {'dither_temporal': 'yes', 'peak_gpu_smoothing': 'no'})
    assert [args[0] for args in sent] == (['set-options'] if carries('0020-') else ['set_property'] * 2)
    player.wait(lambda: player.query('glsl-shaders') == shaders)
    assert player.query('libplacebo-opts') == {'dither_temporal': 'yes', 'peak_gpu_smoothing': 'no'}


@pytest.mark.integration
@pytest.mark.parametrize('api', ['d3d11', 'vulkan'])
def test_set_options_sets_every_option_or_none(player, sdr_clip, tmp_path, api):
    """mpv 0020: set-options sets the renderer options of its map together; one it refuses (a value the option does
    not take, an option not of the renderer) leaves every option as it was, and the answer names it. A build without
    the patch has no such command: it sets nothing."""
    shader = str(hook_file(tmp_path, 'unchanged', 'return HOOKED_texOff(0);'))
    player.start(sdr_clip, [f'--gpu-api={api}', '--loop-file=inf', '--pause=yes', '--scale=bilinear',
                         '--dscale=mitchell'])
    reply = player.reply('set-options', {'glsl-shaders': [shader], 'dscale': 'bilinear'})
    if not carries('0020-'):
        assert reply.get('error') != 'success' and player.query('glsl-shaders') == []
        return
    assert reply.get('error') == 'success'
    assert (player.query('glsl-shaders'), player.query('dscale')) == ([shader], 'bilinear')
    for refused, value in (('dscale', 'no-such-scaler'), ('pause', False)):
        reply = player.reply('set-options', {'glsl-shaders': [], 'scale': 'lanczos', refused: value})
        assert reply.get('error') != 'success' and reply.get('data', {}).get('refused') == refused, reply
        assert (player.query('glsl-shaders'), player.query('scale'), player.query('dscale'),
                player.query('pause')) == ([shader], 'bilinear', 'bilinear', True)
