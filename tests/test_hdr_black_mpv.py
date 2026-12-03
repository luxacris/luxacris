# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The source's black on a PQ output, in a real mpv (vo=gpu-next). Run with LUXACRIS_INTEGRATION=1 on Windows.

The player's mpv build carries libplacebo-0002 (installer/mpv-patches, docs/dev/third-party.md): from a PQ
source to a PQ target whose black is at or below the source's, no black point compensation runs, so a scene
below the target's peak is left as it is by every tone curve. A target black above the source's, and every
non-PQ target, are compensated as upstream does. A stock mpv (.tools\\mpv) compensates on every target: there
the tests check that behaviour instead.

The clip is HDR10 with a mastering black of 0.005 nits (master-display L(10000000,50)) and a 300-nit peak:
a 0-nit column, a 0.005-nit column, then a ramp. mpv renders into test_display_output_mpv's off-screen,
non-activating widget; the window screenshots are 16-bit PNGs in the target's colour space, read here.
"""
import json
import os
from pathlib import Path

import pytest

from luxacris import mpv_build
from test_display_output_mpv import make_hdr10, player  # noqa: F401 (the fixture)
from test_local_display_options_mpv import SHOT, pq_nits, read_png, shot

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')

PATCH = 'libplacebo-0002-'
# libplacebo-0002's trace message, in its DLL (luxacris/mpv_build.py MARKS)
MARK = next(mark.text for mark in mpv_build.MARKS if mark.patch.startswith(PATCH)).encode('ascii')
WIDTH, HEIGHT = 320, 180
BLACK, SOURCE_BLACK = 20, 60                    # the columns' centres (x): 0 nits and the mastering black
PQ_TARGET = {'target-colorspace-hint': 'no', 'target-trc': 'pq', 'target-prim': 'bt.2020',
             'target-gamut': 'bt.2020', 'target-peak': 1000, 'target-contrast': 'inf',
             'hdr-compute-peak': 'auto', 'hdr-contrast-recovery': 0}
CURVES = ('spline', 'bt.2390', 'bt.2446a', 'st2094-10', 'hable', 'mobius', 'clip')


def keeps_source_black(folder=None):
    """Whether the mpv the tests run carries libplacebo-0002 (its DLL holds the patch's trace message); a stock
    mpv (.tools\\mpv) and the player's builds before 20261025 do not. A build whose luxacris-install.json lists
    the patch must carry it: one that lost it fails here."""
    if folder is None:
        from luxacris.config import executable
        folder = Path(executable('mpv')).parent
    marked = any(MARK in dll.read_bytes() for dll in Path(folder).glob('libplacebo-*.dll'))
    record = Path(folder) / 'luxacris-install.json'
    if record.is_file():
        listed = [name for name in json.loads(record.read_text(encoding='utf-8')).get('patches', {})
                  if name.startswith(PATCH)]
        assert marked or not listed, f'{folder}: luxacris-install.json lists {listed}, its libplacebo DLL lacks the patch'
    return marked


def test_a_build_that_lists_the_black_patch_must_carry_it(tmp_path):
    dll = tmp_path / 'libplacebo-372.dll'
    dll.write_bytes(b'... frame_px_active ...')
    assert not keeps_source_black(tmp_path)               # a stock build, or 20261024
    (tmp_path / 'luxacris-install.json').write_text(json.dumps({'patches': {
        'libplacebo-0001-shaders-colorspace-weight-frame-average-by-pixels.patch': 'a',
        'libplacebo-0002-shaders-colorspace-keep-source-black-on-pq-target.patch': 'b'}}), encoding='utf-8')
    with pytest.raises(AssertionError, match='lacks the patch'):
        keeps_source_black(tmp_path)
    dll.write_bytes(b'... frame_px_active ... ' + MARK + b': no black point compensation')
    assert keeps_source_black(tmp_path)


def test_the_patch_is_the_one_the_build_commits():
    """The patch file acts only on a PQ source and target and only lowers the curve's source black to the
    target's: the rule the tests below measure."""
    patch = (Path(__file__).resolve().parents[1] / 'installer' / 'mpv-patches'
             / 'libplacebo-0002-shaders-colorspace-keep-source-black-on-pq-target.patch').read_text(encoding='utf-8')
    added = [line[1:].strip() for line in patch.splitlines() if line.startswith('+') and not line.startswith('+++')]
    assert 'if (src.transfer == PL_COLOR_TRC_PQ && dst.transfer == PL_COLOR_TRC_PQ &&' in added
    assert 'tone.output_min < tone.input_min)' in added
    assert 'tone.input_min = tone.output_min;' in added
    assert not [line for line in patch.splitlines() if line.startswith('-') and not line.startswith('---')]


def pq_code(nits):
    from test_local_display_options_mpv import C1, C2, C3, M1, M2
    y = (nits / 10000) ** M1
    return ((C1 + C2 * y) / (1 + C3 * y)) ** M2


def write_source(path):
    """A 10-bit limited-range Y4M (neutral chroma): 0 nits, the 0.005-nit mastering black, a ramp of 0.1 to 300
    nits in PQ."""
    def code(x):
        if x < 40:
            return 64
        nits = 0.005 if x < 80 else 0.1 * (3000 ** ((x - 80) / (WIDTH - 81)))
        return 64 + round(876 * pq_code(nits))
    row = b''.join(code(x).to_bytes(2, 'little') for x in range(WIDTH))
    frame = row * HEIGHT + (512).to_bytes(2, 'little') * (WIDTH * HEIGHT // 2)
    with path.open('wb') as out:
        out.write(f'YUV4MPEG2 W{WIDTH} H{HEIGHT} F24:1 Ip A1:1 C420p10 XYSCSS=420P10\n'.encode())
        for _ in range(48):
            out.write(b'FRAME\n' + frame)


@pytest.fixture
def hdr10_clip(tmp_path):
    source = tmp_path / 'black.y4m'
    write_source(source)
    clip = make_hdr10(source, tmp_path / 'black.mkv')
    if clip is None:
        pytest.skip('this mpv cannot encode HEVC (libx265)')
    return clip


def tone_passes(player):
    player.settle(0.8)
    return [p.get('desc', '') for p in (player.query('vo-passes') or {}).get('fresh', []) if 'tone map' in p.get('desc', '')]


def render(player, path, **props):
    for key, value in {**PQ_TARGET, **props}.items():
        assert player.reply('set_property', key, str(value)).get('error') == 'success', (key, value)
    passes = tone_passes(player)
    width, height, pixel = read_png(shot(player, path))
    sx = width / WIDTH

    def at(x):          # the column's signal (green channel, neutral grey) in the middle row
        return pixel(int(x * sx), height // 2)[1]
    return passes, at, [at(x) for x in range(85, WIDTH - 5, 10)]


@pytest.mark.integration
def test_a_pq_output_leaves_a_scene_below_its_peak_as_it_is(player, hdr10_clip, tmp_path):
    """PQ target 1000 nits, infinite contrast (the black an HDR display gives), peak detection on: with the
    patch every curve skips the tone map (no tone-map pass), and the picture is the coded signal (the
    reference: no tone mapping at 10000 nits) within one 10-bit code, the 0.005-nit black as coded. A target
    black of 0.0005 nits (below the source's, not 0) does the same. Without the patch the curve runs and the
    0.005-nit black is pulled down to the target's 0 (and Clip lifts true black to 0.005 nits)."""
    patched = keeps_source_black()
    player.start(hdr10_clip, ['--pause', '--hwdec=no', '--dither=no', '--deband=no', *SHOT])
    _, ref_at, ref = render(player, tmp_path / 'ref.png', **{'tone-mapping': 'clip', 'target-peak': 10000,
                                                            'hdr-compute-peak': 'no'})
    assert pq_nits(ref_at(SOURCE_BLACK)) == pytest.approx(0.005, rel=0.1)
    for contrast in ('inf', 2_000_000):
        for curve in CURVES:
            passes, at, got = render(player, tmp_path / f'{curve}-{contrast}.png',
                                     **{'tone-mapping': curve, 'target-contrast': contrast})
            worst = max(abs(a - b) for a, b in zip(got, ref)) * 1023
            black = pq_nits(at(SOURCE_BLACK))
            if patched:
                assert not passes, (curve, contrast, passes)
                assert worst <= 1, (curve, contrast, worst)
                assert black == pytest.approx(0.005, rel=0.1), (curve, contrast, black)
            else:
                assert passes, (curve, contrast)         # the compensation runs every curve
                if curve not in ('mobius', 'clip'):      # these two keep the black below their knee
                    assert black < 0.003, (curve, contrast, black)
            # true black stays black; without the patch Clip's clamp lifts it to the source's black
            if patched or curve != 'clip':
                assert pq_nits(at(BLACK)) < 1e-3, (curve, contrast)
            else:
                assert pq_nits(at(BLACK)) == pytest.approx(0.005, rel=0.1), (curve, contrast)


@pytest.mark.integration
def test_a_target_black_above_the_sources_is_compensated_as_before(player, hdr10_clip, tmp_path):
    """A PQ target black of 1 nit (1000:1 at 1000 nits, a display that cannot reach the source's 0.005): the
    curve runs, and the source's black is lifted to the target's, with and without the patch."""
    player.start(hdr10_clip, ['--pause', '--hwdec=no', '--dither=no', '--deband=no', *SHOT])
    for curve in ('spline', 'bt.2390'):
        passes, at, _ = render(player, tmp_path / f'{curve}.png', **{'tone-mapping': curve, 'target-contrast': 1000})
        assert passes, curve
        assert pq_nits(at(BLACK)) == pytest.approx(1.0, rel=0.1), curve
        assert pq_nits(at(SOURCE_BLACK)) == pytest.approx(1.0, rel=0.1), curve


@pytest.mark.integration
def test_an_sdr_output_still_compensates_the_sources_black(player, hdr10_clip, tmp_path):
    """An SDR target (BT.1886, infinite contrast, as the player sends on an SDR desktop): the patch acts on PQ
    targets only, so the curve maps the source's 0.005-nit black to the target's black, as the 0-nit column
    (as coded it would read about 3 8-bit codes)."""
    player.start(hdr10_clip, ['--pause', '--hwdec=no', '--dither=no', '--deband=no', *SHOT])
    sdr = {'target-trc': 'bt.1886', 'target-prim': 'bt.709', 'target-gamut': 'bt.709', 'target-peak': 'auto'}
    for curve in ('spline', 'bt.2390', 'hable', 'clip'):
        passes, at, _ = render(player, tmp_path / f'sdr-{curve}.png', **sdr, **{'tone-mapping': curve})
        assert passes, curve
        assert abs(at(SOURCE_BLACK) - at(BLACK)) * 255 < 1, (curve, at(SOURCE_BLACK), at(BLACK))
