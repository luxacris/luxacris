# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Downscale: shader generation, neutral names, player integration.
The GPU test (LUXACRIS_INTEGRATION=1) plays off-screen without activation."""
import ast
import cmath
import io
import os
from pathlib import Path
import re
import struct
import time
import tokenize

import pytest

from luxacris import downscale as od
from luxacris.config import picture_properties, with_debander, with_downscaler, with_sharpener
from luxacris.shader_write import SPDX_TAG, passes, read_header
from shader_words import GLSL_WORDS, MPV_WORDS, code_names
from luxacris.user_shaders import descriptions
from conftest import effects
# tests/golden_frames.py, imported while pytest has tests/ first on sys.path: a bare import inside a test, run
# after a test file that put scripts/ first, would load scripts/golden_frames.py under its name
import golden_frames


def response(f, step=1 / 64):
    """The share of a pattern at f cycles per output pixel that comes through (1: all of it)."""
    r = od.DESIGN['p3']
    xs = [k * step for k in range(-int(r / step), int(r / step) + 1)]
    ws = [od.t0(x) for x in xs]
    return abs(sum(w * cmath.exp(-2j * cmath.pi * f * x) for w, x in zip(ws, xs))) / sum(ws)


def test_coarse_detail_comes_through_and_finer_detail_does_not_alias():
    r = od.DESIGN['p3']
    assert od.t0(0) > 0 and od.t0(r) == 0 == od.t0(-r - 1)
    assert all(abs(od.t0(x) - od.t0(-x)) < 1e-12 for x in (0.3, 1.7, 3.9))
    # coarse detail comes through; detail finer than the output can show does not alias
    assert response(0.05) == pytest.approx(1.0, abs=0.01)
    assert max(response(f) for f in (0.65, 0.8, 1.0, 1.5)) < 0.03


# Every transfer name mpv reports in video-params/gamma, in the bundled build (mpv e470f8986e,
# video/csputils.c pl_csp_trc_names; 'auto' is a transfer not known; scrgb with libplacebo API 362 and later).
MPV_TRANSFERS = ('bt.1886', 'srgb', 'linear', 'gamma1.8', 'gamma2.0', 'gamma2.2', 'gamma2.4', 'gamma2.6', 'gamma2.8',
                 'prophoto', 'pq', 'hlg', 'v-log', 's-log1', 's-log2', 'st428', 'scrgb')
# sRGB, the gammas, linear, PQ and HLG: their shader text is pinned byte for byte.
PINNED = {'bt.1886': '94672dc19d452dd79fcb9bd687cd8de71a18214d6203a573d8df7b22d33dbdb7',
           'gamma1.8': '52741b656b76cad9af4f0c1aa3e129bd1dcbb88e72f7190e12835f0f68d94809',
           'gamma2.0': 'f42113c833046f8cf5605f8017954b37b5dfb8ced0ae63bcd3eae3add1b18ddf',
           'gamma2.2': '3486f66fbca74105e6eb341f14b907249661e8de322e0ab925ce4e34bb6b4062',
           'gamma2.4': '7f210ec24c7fb303299e87cf122efa164b9c534265a47884b737219634209794',
           'gamma2.6': '3fd2bc2ab8123c62007edb1b332749258dd1b04b4cc37a5a692bf2b70d04dd46',
           'gamma2.8': '2d768f50ac504badc844b233c43740b09f399f9f6cb83abbddc7c69e62378e3b',
           'hlg': '740188a41f09d78aa60d07e87c9a580f19a92b20b51e4ef0e646ea80613d6287',
           'linear': '73f39a48af40ecc07c8b61a74e11255aab7b866bca23c8a1a057372ff8ad0966',
           'pq': 'ffffb61f7fb0bc4dd9492ad50d6c6a933fe8e75c711d5fb68c06816876e8a693',
           'srgb': 'a313ddbdde70c3aeb7ab442c7673587a2d98d71e837ed161d4328b1f2ab42b55'}
CURVES = sorted(set(MPV_TRANSFERS) - set(PINNED))      # ProPhoto, ST 428, the log curves and scRGB


def test_transfer_follows_video_params():
    """The video's own transfer for every name mpv reports, BT.1886 with no video, else None (off,
    player_stages.downscale_off says why): never another transfer in the video's place."""
    from luxacris.player_stages import downscale_off
    assert od.transfer(None) == od.transfer({}) == 'bt.1886'
    assert sorted(od.TRANSFERS) == sorted(MPV_TRANSFERS)
    for name in MPV_TRANSFERS:
        assert od.transfer({'gamma': name}) == name and downscale_off({'gamma': name}) == ''
    for other in ('a-transfer-mpv-adds-later', 'log100'):
        assert od.transfer({'gamma': other}) is None
        assert downscale_off({'gamma': other}) == f'{other} not supported'
    for unknown in ({'w': 3840}, {'w': 3840, 'gamma': 'auto'}, {'w': 3840, 'gamma': ''}):
        assert od.transfer(unknown) is None and downscale_off(unknown) == "transfer not known"
    assert downscale_off(None) == ''


def test_the_other_transfers_shader_text_is_pinned():
    import hashlib
    assert {t: hashlib.sha256(od.generate(t).encode()).hexdigest() for t in PINNED} == PINNED


def test_a_transfer_downscale_does_not_take_keeps_mitchell_and_says_why():
    """The Rescale row and the Downscaling line name Mitchell and the reason."""
    from luxacris import picture_status as ps
    from luxacris.player_stages import downscale_off
    scale = ps.scaling({'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160}, None, {'w': 1920, 'h': 1080})
    why = downscale_off({'gamma': 'a-transfer-mpv-adds-later'})
    assert ps.rescale(scale, True, downscaler=False, down_failed=why).value == f'On · Mitchell ({why})'
    assert ps.downscaling(scale, True, False, why).line.endswith(f'· Mitchell · {why}')
    assert ps.rescale(scale, True).value == 'On · Downscale'


@pytest.mark.parametrize('trc', sorted(od.TRANSFERS))
def test_generated_shader_header_names_and_table(trc):
    text = od.generate(trc)
    lines = text.splitlines()
    assert lines[:4] == [od.TITLE, *od.LICENCE.splitlines()] and read_header(text)['Plugin-Version'] == str(od.VERSION)
    descs = [ln[len('//!DESC '):] for ln in lines if ln.startswith('//!DESC ')]
    assert descs and all(d.startswith('luxacris downscale ') for d in descs)    # its passes carry its prefix
    assert '@' not in text                                          # every placeholder filled
    n = int(re.search(r'^//!SIZE (\d+)$', text, re.M)[1])
    values = struct.unpack(f'<{n}f', bytes.fromhex(lines[-1]))
    assert values[0] == pytest.approx(od.t0(0)) and values[-1] == 0.0


def test_one_shader_per_distinct_transfer():
    # the passes: each file's header names its own transfer (Made-For)
    assert len({passes(od.generate(t)) for t in od.TRANSFERS}) == len(set(od.TRANSFERS.values()))


# The log and photo curves as mpv's renderer defines them (the bundled build's libplacebo, src/colorspace.c
# pl_color_linearize, and its constants in src/colorspace.h): signal 0..1 to light.
def _vlog(x):
    return 10 ** ((x - 0.598206) / 0.241514) - 0.00873 if x >= 0.181 else (x - 0.125) / 5.6


def _slog2(x):
    return (10 ** ((x - 0.646596) / 0.432699) - 0.037584) / (155 / 219) if x >= 0.030001 else (x - 0.030001) / 3.538813


REFERENCE = {'prophoto': lambda x: x ** 1.8 if x > 0.03125 else x / 16,
             'st428': lambda x: 52.37 / 48 * x ** 2.6,
             'v-log': _vlog,
             's-log1': lambda x: 10 ** ((x - 0.646596) / 0.432699) - 0.037584,
             's-log2': _slog2,
             'scrgb': lambda x: x}


def _hlg(x):
    """The test's HLG reference values."""
    import math
    return x * x / 3 if x <= 0.5 else (math.exp((x - 0.55991073) / 0.17883277) + 0.28466892) / 12


def _one_transfer(body, text):
    """`body` with only the lines of the transfer `text` defines, where the body has the lines of several."""
    value = None
    keep, taken, out = True, False, []
    for line in body.splitlines():
        test = re.fullmatch(r'#(if|elif) (n\d+) == (\d+)', line.strip())
        if test:
            if value is None:
                value = re.search(rf'^#define {test[2]} +(\d+)$', text, re.M)[1]
            keep = not taken and test[3] == value
            taken |= keep
        elif line.strip() == '#else':
            keep = not taken
        elif line.strip() == '#endif':
            keep = True
        elif keep:
            out.append(line)
    return '\n'.join(out)


def curve_functions(trc):
    """The curve of `trc` in its generated shader, and its inverse, as Python functions of one channel:
    their GLSL read as Python, vec3 as a float."""
    import math

    def mix(a, b, pick):
        return b if pick else a

    def safe(f):
        def g(*a):
            try:
                return f(*a)
            except (ValueError, OverflowError, ZeroDivisionError):
                return float('nan')
        return g

    names = {'mix': mix, 'vec3': float, 'clamp': lambda v, lo, hi: min(max(v, lo), hi), 'max': max, 'min': min,
             'pow': safe(math.pow), 'exp': safe(math.exp), 'log': safe(math.log), 'sqrt': safe(math.sqrt),
             'greaterThan': lambda a, b: a > b, 'greaterThanEqual': lambda a, b: a >= b}
    text = od.generate(trc)
    found = re.findall(r'^vec3 (n\d+)\(vec3 (n\d+)\)\n\{\n(.*?)\n\}', text, re.M | re.S)
    out = []
    for _, arg, body in found[:2]:
        if trc in CURVES:
            assert '#' not in body                      # its own curve only, no other in the text
        body = _one_transfer(body, text)
        lines = ['    ' + ' '.join(s.split()) for s in re.split(r';\s*', body) if s.strip()]
        source = f'def f({arg}):\n' + '\n'.join(lines)
        scope = dict(names, **{k: float(v) for k, v in re.findall(r'^#define (n\d+) +([\d.]+)$', text, re.M)})
        exec(source, scope)
        out.append(scope['f'])
    assert len(out) == 2
    return out


@pytest.mark.parametrize('trc', CURVES)
def test_each_log_photo_and_scrgb_transfer_agrees_with_mpvs_reference(trc):
    decode, encode = curve_functions(trc)
    reference = REFERENCE[trc]
    # signal 0..1, below 0 (mpv takes it as 0, except scRGB's) and above 1.0 (super-white, up to 10-bit code
    # 1019: kept)
    for k in [*range(1001), -50, -1, 1001, 1025, 1050, 1090]:
        x = k / 1000
        signal = x if trc == 'scrgb' else max(x, 0.0)
        linear = decode(x)
        assert linear == pytest.approx(reference(signal), rel=2e-6, abs=2e-7), (trc, x)
        assert encode(linear) == pytest.approx(signal, abs=2e-6), (trc, x)
    # values in the transfer's range come back the same, the steps of the transfer included
    for linear in (decode(0.0), decode(0.0) / 2, 0.0, 1e-4, 0.0019, 0.0099, 0.01, 0.05, 0.18, 0.5, 1.0, decode(1.0)):
        assert decode(encode(linear)) == pytest.approx(linear, rel=1e-5, abs=1e-7), (trc, linear)


def test_the_log_photo_and_scrgb_transfers_land_where_mpv_puts_them():
    """Black, the steps of the curves and the top of their range, in light (1: the curve's 1.0 white)."""
    numbers = {trc: curve_functions(trc)[0] for trc in CURVES}
    assert numbers['v-log'](0.125) == 0 and numbers['v-log'](1.0) == pytest.approx(46.0855, rel=1e-4)
    assert numbers['v-log'](0.181) == pytest.approx(0.01, rel=1e-3)
    assert numbers['s-log2'](0.030001) == pytest.approx(0, abs=1e-6)
    assert numbers['s-log2'](1.0) == pytest.approx(9.212, rel=1e-3)
    assert numbers['s-log1'](1.0) == pytest.approx(6.52, rel=1e-3) and numbers['s-log1'](0.0) < 0
    assert numbers['prophoto'](1.0) == 1.0 and numbers['prophoto'](0.03125) == pytest.approx(0.03125 / 16)
    assert numbers['st428'](1.0) == pytest.approx(52.37 / 48)
    # signal above 1.0 is not cut off: brighter than the curve's 1.0, as in mpv
    for trc in CURVES:
        assert numbers[trc](1.05) > numbers[trc](1.0) * 1.01, trc
        assert numbers[trc](1.05) == pytest.approx(REFERENCE[trc](1.05), rel=2e-6), trc
    # scRGB is linear light past 1.0 and below 0: nothing is cut off
    decode, encode = curve_functions('scrgb')
    assert [decode(v) for v in (-0.25, 0.5, 7.5)] == [-0.25, 0.5, 7.5] == [encode(v) for v in (-0.25, 0.5, 7.5)]
    # below black, a log curve's own floor: light under its 0 signal is kept, not pushed up to black
    for trc in ('v-log', 's-log1', 's-log2'):
        decode, encode = curve_functions(trc)
        assert encode(decode(0.0)) == pytest.approx(0.0, abs=2e-6) and encode(decode(0.0) - 1) == pytest.approx(0.0, abs=2e-6)


def test_hlg_keeps_signal_above_white_as_mpv_does():
    """On HLG input, signal above 1.0 (super-white, up to 10-bit code 1019) stays brighter than 1.0, as in mpv;
    below 0 is black, as in mpv."""
    decode, encode = curve_functions('hlg')
    for k in [*range(1001), -50, -1, 1001, 1025, 1050, 1090]:
        x = k / 1000
        signal = max(x, 0.0)
        assert decode(x) == pytest.approx(_hlg(signal), rel=2e-6, abs=2e-7), x
        assert encode(decode(x)) == pytest.approx(signal, abs=2e-6), x
    assert decode(1.0) == pytest.approx(1.0, rel=1e-6) and decode(1.05) > decode(1.0) * 1.01


SDR = ('srgb', 'bt.1886', 'gamma1.8', 'gamma2.0', 'gamma2.2', 'gamma2.4', 'gamma2.6', 'gamma2.8', 'linear')


def _sdr(trc, x):
    """The test's SDR reference values."""
    if trc == 'srgb':
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    return x ** od.TRANSFERS[trc][1]


@pytest.mark.parametrize('trc', SDR)
def test_srgb_bt1886_gamma_and_linear_keep_signal_above_white_as_mpv_does(trc):
    """Signal above 1.0 (super-white, up to 10-bit code 1019) is kept, brighter than the curve's 1.0, as mpv keeps
    it; below 0 is black, as in mpv."""
    decode, encode = curve_functions(trc)
    for k in [*range(1001), -50, -1, 1001, 1025, 1050, 1090]:
        x = k / 1000
        signal = max(x, 0.0)
        assert decode(x) == pytest.approx(_sdr(trc, signal), rel=2e-6, abs=2e-7), x
        assert encode(decode(x)) == pytest.approx(signal, abs=2e-6), x
    assert decode(1.0) == pytest.approx(1.0, rel=1e-6) and decode(1.05) > decode(1.0) * 1.01
    assert decode(-0.05) == 0.0


# What names each curve in its shader text: its constants are in its file, and no other curve's.
MARKS = {'prophoto': '0.001953125', 'st428': '52.37', 'v-log': '0.598206', 's-log1': '0.646596',
         's-log2': '3.538813', 'pq': '78.84375', 'hlg': '0.17883277'}


@pytest.mark.parametrize('trc', CURVES)
def test_each_log_photo_and_scrgb_transfer_is_in_its_own_shader_only(trc):
    text = od.generate(trc)
    assert read_header(text)['Made-For'] == trc
    for other, mark in MARKS.items():
        if other == trc:
            assert mark in text
        elif not (trc == 's-log2' and other == 's-log1'):           # S-Log2 builds on S-Log1's curve
            assert mark not in text, (trc, other)
    assert '#if' not in text


# The generated pass names are neutral (docs/dev/names.md, Shader pass names): every name in the generated shader
# is a neutral token (n<k>), its texture LUXACRIS_X<n>, or a word of GLSL, of mpv's directives or of the
# title and licence; the only comments are those and the interface header (test_hook_interface.py).
_NUMBER = re.compile(r'\b0[xX][0-9A-Fa-f]+[uU]?\b|\b\d+\.?\d*(?:[eE][-+]?\d+)?[uUfF]?')
_TOKEN = re.compile(r'n\d+|[xyzwrgba]{1,4}|gl_\w+|HOOKED_(?:raw|mul|size|pt)|LUXACRIS_X\d+(?:_raw|_mul)?')
_MPV_WORDS = MPV_WORDS | set('w h luxacris downscale'.split())    # mpv's vocabulary (shader_words) and more
_HEADER_WORDS = set('Lux Acris Downscale SPDX License Identifier GPL or later Copyright The Lux Acris authors Source code see its LuxAcris SOURCE OFFER txt only'.split())


@pytest.mark.parametrize('trc', sorted(od.TRANSFERS))
def test_shader_names_are_neutral_tokens(trc):
    text = od.generate(trc)
    lines = text.splitlines()
    head = [ln for ln in text[:text.index('//!')].splitlines() if ln]
    assert [ln for ln in lines if ln.lstrip().startswith('//') and not ln.startswith('//!')] == head
    lines = head[:2] + passes(text).splitlines()                    # the interface header: test_hook_interface.py
    code = '\n'.join(lines[:-1])                                    # the last line is the table's data
    assert '/*' not in code
    names = code_names(_NUMBER.sub(' ', code))
    words = GLSL_WORDS | _MPV_WORDS | _HEADER_WORDS
    assert sorted(n for n in names if not _TOKEN.fullmatch(n) and n not in words) == []


# The generator's own Python names: its interface, Python and library names, and plain words.
_GENERATOR_WORDS = set('''
    made made_for signal version with_header
    DESIGN LICENCE Path R_MIN TITLE TRANSFERS TRC_ID VERSION __all__ _fill abs append axis ceil common cos digest
    directory encode enumerate exist_ok gamma generate get hashlib hex hexdigest is_file items join key kind len
    math mkdir name neutral_names pack parents parts path plain range ratio replace shader_file sin sqrt str struct
    template text transfer trc value values video_params write_once
'''.split())


def test_generator_names_and_comments_say_nothing():
    source = Path(od.__file__).read_text(encoding='utf-8')
    names = set()
    for node in ast.walk(ast.parse(source)):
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
    assert sorted(n for n in names if not token.fullmatch(n) and n not in _GENERATOR_WORDS) == []
    comments = [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type == tokenize.COMMENT]
    assert comments == [f'# {SPDX_TAG} GPL-3.0-only',
                        '# Copyright 2026 The Lux Acris authors']
    assert '"""' not in source and not re.search(r'(?m)^\s*//(?!!)', source)


def test_shader_file_is_content_hashed(tmp_path):
    a = od.shader_file('pq', tmp_path)
    assert a == od.shader_file('pq', tmp_path) and a.read_text(encoding='utf-8') == od.generate('pq')
    assert od.shader_file('srgb', tmp_path) != a
    assert not list(tmp_path.glob('*.tmp'))


def test_downscaler_runs_after_every_source_size_effect(tmp_path):
    props = with_debander(picture_properties(), tmp_path / 'pmp.glsl')
    props = with_downscaler(props, tmp_path / 'downscale.glsl')
    assert props['glsl-shaders'][0].endswith('pmp.glsl') and props['glsl-shaders'][-1].endswith('downscale.glsl')
    assert len(props['glsl-shaders']) == 2
    # the OUTPUT sharpener comes after it (it sharpens the output-sized picture)
    assert with_sharpener(props, 'sharpen.glsl')['glsl-shaders'][-1] == 'sharpen.glsl'
    assert with_downscaler(picture_properties(), None) == picture_properties()


@pytest.mark.integration
def test_downscaler_runs_on_the_gpu_only_while_downscaling(tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    app = QApplication.instance() or QApplication([])
    clip = tmp_path / 'ramp.y4m'
    w, h = 1920, 1080
    row = bytes(60 + x * 175 // w for x in range(w))              # 8-bit luma ramp, above black
    with clip.open('wb') as f:
        f.write(f'YUV4MPEG2 W{w} H{h} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(24):                                      # 1 s: playing past 0.3 s, then paused
            f.write(b'FRAME\n' + row * h + bytes([128]) * (w * h // 2))
    window = PlayerWindow(str(clip), settings=QSettings(str(tmp_path / 's.ini'), QSettings.Format.IniFormat))
    responses, errors = {}, []
    window.backend.error.connect(errors.append)
    window.backend.event.connect(lambda m: responses.update({m['request_id']: m}) if 'request_id' in m else None)
    window.show()

    def wait(cond, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if cond():
                return
            time.sleep(0.02)
        raise AssertionError(f'Timed out: {errors or window.backend.last_log}')

    def query(prop):
        request = window.backend.command('get_property', prop)
        wait(lambda: request in responses)
        return responses[request].get('data')

    def downscale_passes():
        return {p['desc'] for p in (query('vo-passes') or {}).get('fresh', []) if p['desc'].startswith('luxacris downscale')}

    try:
        wait(lambda: window.loaded and window.position > 0.3 or bool(errors))
        assert window.loaded, errors
        window.backend.set('pause', True)
        assert 'downscale-bt.1886' in effects(query('glsl-shaders'))[-1]  # the output dither (8-bit Auto) follows it
        scale = window.devicePixelRatioF()
        window.resize(round(2400 / scale), round(1600 / scale))       # device px: the video is upscaled
        wait(lambda: query('osd-dimensions')['w'] >= 2400 and bool(query('vo-passes')), 10)
        time.sleep(0.3)
        assert not downscale_passes()
        window.resize(round(900 / scale), round(600 / scale))         # downscaled (~0.47)
        loaded = next(s for s in effects(query('glsl-shaders')) if 'downscale-' in Path(s).name)
        wait(lambda: bool(downscale_passes()) and downscale_passes() <= set(descriptions(loaded)), 10)
        shot = tmp_path / 'shot.png'
        request = window.backend.command('screenshot-to-file', str(shot), 'window')
        wait(lambda: request in responses)
        image = QImage(str(shot))
        y = image.height() // 2
        xs = [x for x in range(image.width()) if image.pixelColor(x, y).value() > 0]
        luma = [image.pixelColor(x, y).red() for x in xs[4:-4]]
        assert len(luma) > 300 and luma[-1] - luma[0] > 150
        # A ramp stays a ramp (no banding or ripple). 8-px means: on an 8-bit
        # swapchain Auto's error diffusion adds per-pixel ±1 noise but keeps local means.
        means = [sum(luma[i:i + 8]) / 8 for i in range(0, len(luma) - 7, 8)]
        assert all(b >= a - 0.5 for a, b in zip(means, means[1:]))
        assert not errors
    finally:
        window.close()
        app.processEvents()


# The real-GPU tier renders two of the log, photo and scRGB transfers, one on each API; the others are release cases.
CURVE_TIER = {('d3d11', 'v-log'), ('vulkan', 's-log2')}
# The GPU pictures, 1280x720 shown at half size: 'bands', flat bands of 10-bit codes across the range,
# super-white (above 940) included; 'bands-above-black', the same with the black band at the next band's code;
# 'columns', 1-pixel columns of two codes (left half) beside a flat area at the reference code for them (right half).
BANDS = [64 + round(k * (900 - 64) / 13) for k in range(14)] + [940, 955, 970, 985, 1000, 1019]
COLUMNS = (200, 700)


def _signal(code):
    return (code - 64) / 876


def predicted_code(trc):
    """The 10-bit reference code for the two columns on a video of this transfer."""
    f = REFERENCE[trc]
    light = (f(_signal(COLUMNS[0])) + f(_signal(COLUMNS[1]))) / 2
    lo, hi = 0.0, 1.2
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < light else (lo, mid)
    return round(64 + 876 * lo)


def curve_picture(path, trc, kind):
    w, h = 1280, 720
    if kind == 'bands':
        row = [BANDS[x // 64] for x in range(w)]
    elif kind == 'bands-above-black':
        row = [BANDS[max(x // 64, 1)] for x in range(w)]
    else:
        row = [COLUMNS[x % 2] if x < w // 2 else predicted_code(trc) for x in range(w)]
    return golden_frames.write_y4m(path, [row] * h, bits=10, tint=0)


HALVE = '''//!HOOK MAIN
//!BIND HOOKED
//!DESC test halve

vec4 hook()
{
    vec4 c = HOOKED_tex(HOOKED_pos);
    return vec4(c.rgb * 0.5, c.a);
}
'''


def render_curve(api, trc, shader, folder, kind, halved=False):
    """The window's picture (640x360 QImage) of the `kind` picture tagged `trc`, with `shader` as Downscale (or
    None: mpv's own scaler), on mpv's SDR output with the player's output options (mpv's: peak detection on).
    `halved`: a test pass after the shaders halves the signal, so that signal above white lands below the
    output's white."""
    from PySide6.QtGui import QImage
    from luxacris import mpv_probe
    source = folder / f'{trc}-{kind}.y4m'
    if not source.is_file():
        curve_picture(source, trc, kind)
    args = ['--vo=gpu-next', f'--gpu-api={api}', '--hwdec=no', '--ytdl=no', '--start=0.04', *golden_frames.PLAIN,
            f'--vf=format=gamma={trc}:primaries=bt.2020:colormatrix=bt.2020-ncl']
    shaders = [shader] if shader else []
    if halved:
        shaders.append(folder / 'halve.glsl')
        shaders[-1].write_text(HALVE, encoding='ascii')
    shot = folder / f'{api}-{trc}-{kind}-{Path(shader).stem if shader else "none"}{"-halved" if halved else ""}.png'
    wanted = (('luxacris downscale',) if shader else ()) + (('test halve',) if halved else ())
    result = mpv_probe.run(golden_frames.mpv_exe(), source, [*args, *(f'--glsl-shaders-append={s}' for s in shaders)],
                           size=(640, 360), passes=wanted, shot=shot, paused=True, timeout=180)
    assert result.get('shot'), result
    if shader:
        assert result.get('reason') == 'passes' and result.get('passes-seen'), result
    image = QImage(str(shot)).convertToFormat(QImage.Format.Format_RGB888)
    assert (image.width(), image.height()) == (640, 360)
    return image


def _differ(a, b, x, y, x2=None):
    p, q = a.pixelColor(x, y), b.pixelColor(x if x2 is None else x2, y)
    return max(abs(p.red() - q.red()), abs(p.green() - q.green()), abs(p.blue() - q.blue()))


def columns_miss(image):
    """How far the columns' area lands from the flat area at the reference code (8-bit codes, the worst pixel)."""
    return max(_differ(image, image, x, y, x + 320) for y in range(40, 330, 20) for x in range(20, 300, 7))


def _inside(a, b):
    """How far picture `a` of the bands lands from `b`, inside the bands (8-bit codes, the worst pixel)."""
    return max(_differ(a, b, x, y) for y in range(20, 340, 20) for x in range(640) if 6 <= x % 32 < 26)


def bands_miss(api, trc, shader, folder, kind='bands'):
    """How far the `kind` bands picture with `shader` lands from mpv's own without it, inside the bands."""
    return _inside(render_curve(api, trc, shader, folder, kind), render_curve(api, trc, None, folder, kind))


@pytest.mark.integration
@pytest.mark.parametrize('api,trc', [key if key in CURVE_TIER else pytest.param(*key, marks=pytest.mark.release)
                                     for key in [(api, trc) for api in ('vulkan', 'd3d11') for trc in CURVES]])
def test_downscale_runs_on_each_log_photo_and_scrgb_transfer_on_the_gpu(api, trc, tmp_path):
    """A 10-bit picture tagged with the curve, shown at half size on mpv's SDR output with the player's output
    options: Downscale's passes run; inside wide flat bands across the signal range, super-white included,
    its picture is mpv's own without it within a code of rounding; and 1-pixel columns of two codes come out
    at the reference level for the transfer (the flat area at the reference code beside them, within 2
    codes), where mpv's own scaler here lands elsewhere. (On an 8-bit picture of a PQ output a band can differ
    by a few codes, BT.1886's too.)"""
    shader = od.shader_file(trc, tmp_path / 'shaders')
    inside = bands_miss(api, trc, shader, tmp_path)
    assert inside <= 1, (trc, api, inside)
    assert columns_miss(render_curve(api, trc, shader, tmp_path, 'columns')) <= 2, (trc, api)
    if trc != 'scrgb':      # scRGB's light is its signal: the plain scaler's mean is the same level
        assert columns_miss(render_curve(api, trc, None, tmp_path, 'columns')) > 2, (trc, api)


@pytest.mark.integration
def test_a_videos_transfer_decides_downscales_output_on_the_gpu(tmp_path):
    """Downscale's output follows the video's transfer: BT.1886's file on an S-Log2 picture lands many codes
    from the reference level."""
    image = render_curve('vulkan', 's-log2', od.shader_file('bt.1886', tmp_path / 'shaders'), tmp_path, 'columns')
    assert columns_miss(image) > 6, columns_miss(image)


def weights_frame_average_by_area():
    """Whether the mpv the tests run is the player's build with its libplacebo patch (libplacebo-0001: the HDR
    frame average weighted by picture area, docs/dev/third-party.md); a stock mpv (.tools\\mpv) is not. A build
    whose luxacris-install.json lists that patch must carry it: one that lost it fails here, not on another picture."""
    import json
    folder = Path(golden_frames.mpv_exe()).parent
    from luxacris import mpv_build
    mark = next(m.text for m in mpv_build.MARKS if m.patch.startswith('libplacebo-0001-')).encode('ascii')
    marked = any(mark in dll.read_bytes() for dll in folder.glob('libplacebo-*.dll'))
    record = folder / 'luxacris-install.json'
    if record.is_file():
        listed = [name for name in json.loads(record.read_text(encoding='utf-8')).get('patches', {})
                  if name.startswith('libplacebo-0001-')]
        assert marked or not listed, f'{folder}: luxacris-install.json lists {listed}, its libplacebo DLL lacks the patch'
    return marked


def test_a_build_that_lists_the_libplacebo_patch_must_carry_it(tmp_path, monkeypatch):
    import json
    folder = tmp_path / 'mpv'
    folder.mkdir()
    dll = folder / 'libplacebo-372.dll'
    dll.write_bytes(b'stock')
    monkeypatch.setattr(golden_frames, 'mpv_exe', lambda: str(folder / 'mpv.exe'))
    assert not weights_frame_average_by_area()          # a stock build: the picture without the black band
    (folder / 'luxacris-install.json').write_text(json.dumps({'patches': {
        '0001-vo_gpu_next-add-sub-ass-color-space.patch': 'a',
        'libplacebo-0001-shaders-colorspace-weight-frame-average-by-pixels.patch': 'b'}}), encoding='utf-8')
    with pytest.raises(AssertionError, match='lacks the patch'):
        weights_frame_average_by_area()
    dll.write_bytes(b'... frame_px_active ...')
    assert weights_frame_average_by_area()


@pytest.mark.integration
@pytest.mark.parametrize('api', ('vulkan', 'd3d11'))
def test_hlg_keeps_signal_above_white_as_mpv_does_on_the_gpu(api, tmp_path):
    """A 10-bit HLG picture of flat bands from black (code 64) up to code 1019 (super-white), shown at half size
    on mpv's SDR output with the player's output options (mpv's: peak detection on): Downscale's passes run, and
    inside the bands its picture is mpv's own without it within a code of rounding. A stock mpv's frame average
    is the plain mean of 16x16 blocks, so there the black band is left out (at the next band's code): with it the
    bands differ by up to 5 codes (docs/plugins/downscale.md, Limits and known gaps). A build that lists the patch
    but lacks it fails."""
    kind = 'bands' if weights_frame_average_by_area() else 'bands-above-black'
    inside = bands_miss(api, 'hlg', od.shader_file('hlg', tmp_path / 'shaders'), tmp_path, kind)
    assert inside <= 1, (api, kind, inside)


# The real-GPU tier renders two of the SDR transfers, one on each API; the others are release cases.
SDR_TIER = {('vulkan', 'srgb'), ('d3d11', 'bt.1886')}


@pytest.mark.integration
@pytest.mark.parametrize('api,trc', [key if key in SDR_TIER else pytest.param(*key, marks=pytest.mark.release)
                                     for key in [(api, trc) for api in ('vulkan', 'd3d11') for trc in SDR]])
def test_srgb_bt1886_gamma_and_linear_keep_signal_above_white_as_mpv_does_on_the_gpu(api, trc, tmp_path):
    """The 10-bit bands picture up to code 1019 (super-white), shown at half size on mpv's SDR output with the
    player's output options, with a test pass after the shaders that halves the signal: mpv's own picture rises
    above the 940 band's code at 1019, and Downscale's picture is mpv's own inside the bands within a code."""
    shader = od.shader_file(trc, tmp_path / 'shaders')
    mpvs = render_curve(api, trc, None, tmp_path, 'bands', halved=True)
    inside = _inside(render_curve(api, trc, shader, tmp_path, 'bands', halved=True), mpvs)
    assert inside <= 1, (trc, api, inside)
    white, top = (mpvs.pixelColor(BANDS.index(code) * 32 + 16, 180).red() for code in (940, 1019))
    assert top - white >= 5, (trc, api, white, top)


def test_player_switch_persists_and_failures_fall_back_in_order(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    window = PlayerWindow(settings=settings)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))

    def shaders():
        return [Path(s).name for s in effects(props['glsl-shaders'])]

    try:
        window.video_params = {'w': 3840, 'h': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'pq'}
        window._video_format_changed()
        assert window.rescale.isChecked() and shaders()[-1].startswith('downscale-pq-')
        # The summary lists what runs: downscaling once the window is known to shrink the picture.
        assert shaders()[0].startswith('pmp-') and 'Downscale' not in window.picture_summary()
        window.osd_dimensions = {'w': 2560, 'h': 1440, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        window._scaling_changed()
        assert 'Downscale' in window.picture_summary()
        assert window.picture_values()['rescale'] == 'On · Downscale'
        window.set_picture({'rescale': False})
        assert not any(s.startswith('downscale') for s in shaders())
        window.set_picture({'rescale': True})
        # A compile error is pinned on Deband first unless it names the downscaler.
        window._diagnostic('[vo/gpu-next/libplacebo] shader compilation failed')
        assert window.deband_failed and not window.downscale_failed
        assert shaders()[-1].startswith('downscale') and not any(s.startswith('pmp') for s in shaders())
        window._diagnostic('[vo/gpu-next/libplacebo] Failed compiling shader: luxacris downscale 4')
        assert window.downscale_failed and not any(s.startswith('downscale') for s in shaders())
        assert 'failed' in window.rescale.toolTip()
        assert window.picture_values()['rescale'] == 'On · Mitchell (Downscale failed on this GPU)'
        window.set_picture({'rescale': False})
    finally:
        window.close()
    restored = PlayerWindow(settings=settings)
    try:
        assert restored.rescale.isChecked() is False
    finally:
        restored.close()
