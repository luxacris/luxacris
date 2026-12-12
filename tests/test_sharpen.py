# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The adaptive sharpener (luxacris/sharpen.py) and its Sharpening setting.

These tests pin the generator, the Auto policy and the player wiring: off is
no shader at all, a choice that cannot run is off with its reason, and the hook
follows the output signal.
"""
import hashlib
from pathlib import Path
import re

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from luxacris import sharpen as S
from luxacris.shader_write import passes
from luxacris.browser_protocol import validate_picture
from luxacris.config import DEFAULT_SHARPENER, SHARPENERS


def test_transfer_follows_the_output_signal():
    assert S.transfer(None) == 'sdr' and S.transfer({}) == 'sdr'
    assert S.transfer({'gamma': 'bt.1886'}) == 'sdr' and S.transfer({'gamma': 'srgb'}) == 'sdr'
    assert S.transfer({'gamma': 'pq'}) == 'pq' and S.transfer({'gamma': 'hlg'}) == 'hlg'
    # never in linear light (scRGB output): off, not a guess
    assert S.transfer({'gamma': 'linear'}) is None


def test_auto_sharpens_streams_and_reads_a_local_files_class():
    assert S.choose('auto', 'sdr', True) == (S.AUTO_STREAM, 'stream')
    assert S.choose('auto', 'pq', False) == (None, 'source quality not known, left as mastered')
    assert S.choose('auto', 'sdr', False, S.Source('detail', 1.0)) == ('medium', 'compressed source')
    assert S.choose('high', 'sdr', False, S.Source('high', 2.0)) == ('high', '')
    assert S.choose('low', None, True) == (None, 'linear-light output')
    assert S.choose('auto', None, False, S.Source('detail')) == (None, 'linear-light output')
    assert set(SHARPENERS.values()) == set(S.STRENGTHS) | {'auto'} and SHARPENERS[DEFAULT_SHARPENER] == 'auto'


@pytest.mark.parametrize('source, strength', [
    # a high-quality master: off, except Low on an SDR picture enlarged about 2x by Upscale
    (S.Source('high', 1.0), None), (S.Source('high', 1.5), None), (S.Source('high', 1.75), 'low'),
    (S.Source('high', 2.0), 'low'), (S.Source('high', 2.49), 'low'), (S.Source('high', 3.0), None),
    (S.Source('high', 2.0, hdr=True), None), (S.Source('high', 2.0, doubled=True), None),
    (S.Source('high', 2.0, restored=True), 'low'),
    # quality not known yet: as a high-quality master
    (S.Source('unknown', 2.0), 'low'), (S.Source('unknown', 2.0, doubled=True), None), (S.Source(), None),
    # a compressed source (Restore's detail class): Medium, a stream's
    (S.Source('detail', 1.0), 'medium'), (S.Source('detail', 2.0, True, True, True), 'medium'),
    (S.Source('detail', 3.0), 'medium'),
    # heavily compressed (Restore's compressed class): Medium at 1:1; enlarged, Low on SDR by Upscale without
    # Restore, High at the HDR amount with Restore
    (S.Source('compressed', 1.0), 'medium'), (S.Source('compressed', 1.0, hdr=True, restored=True), 'medium'),
    (S.Source('compressed', 2.0), 'low'), (S.Source('compressed', 2.0, restored=True), 'medium'),
    (S.Source('compressed', 2.0, doubled=True), 'medium'), (S.Source('compressed', 2.0, hdr=True), 'medium'),
    (S.Source('compressed', 2.0, hdr=True, restored=True), 'high'),
    (S.Source('compressed', 2.0, doubled=True, restored=True, hdr=True), 'high'),
])
def test_auto_on_a_local_file_takes_the_strength_measured_for_its_class(source, strength):
    got, reason = S.auto_local(source)
    assert got == strength and reason


def test_autos_reason_names_what_decided():
    assert S.auto_local(S.Source('high', 2.0)) == ('low', 'high-quality source, enlarged about 2×')
    assert S.auto_local(S.Source('high', 2.0, doubled=True)) == (None, 'high-quality source, enlarged by Double')
    assert S.auto_local(S.Source('high', 1.0)) == (None, 'high-quality source, left as mastered')
    assert S.auto_local(S.Source('compressed', 2.0)) == ('low', 'heavily compressed source, without Restore')
    assert S.auto_local(S.Source('compressed', 2.0, hdr=True, restored=True)) == (
        'high', 'heavily compressed source, with Restore')
    assert S.auto_local(S.Source('compressed', 1.0)) == ('medium', 'heavily compressed source')


def test_presets_grow_in_strength_only():
    amounts = [S.preset(name)['amount'] for name in ('low', 'medium', 'high')]
    assert amounts == sorted(amounts) and len(set(amounts)) == 3
    others = [{k: v for k, v in S.preset(name).items() if k != 'amount'} for name in S.STRENGTHS]
    assert all(o == others[0] for o in others)
    assert S.preset('Medium') == S.PRESETS['medium']


@pytest.mark.parametrize('trc', ['sdr', 'pq', 'hlg'])
def test_generated_shader_is_one_output_compute_pass(trc):
    text = S.generate(trc=trc, name='medium', **S.preset('medium'))
    assert text.count('//!HOOK OUTPUT') == 1 and '//!HOOK MAIN' not in text
    assert '//!DESC luxacris sharpen (medium)' in text
    assert f'//!COMPUTE {S.BLOCK} {S.BLOCK} {S.BLOCK} {S.BLOCK}' in text
    assert 'imageStore(out_image' in text and 'F16(px.r)' in text
    assert '@' not in text and 'nan' not in text.lower() and 'inf ' not in text.lower()
    # thresholds in perceptual units of the output signal
    core2 = float(re.search(r'CORE2 = ([0-9.e-]+)', text).group(1))
    assert core2 == pytest.approx((S.preset('medium')['core'] * S.UNITS[trc]) ** 2)
    luma = re.search(r'const vec3 LUMA = vec3\(([^)]*)\)', text).group(1)
    assert sum(map(float, luma.split(','))) == pytest.approx(1.0)
    # the structure tensor weights texture and gates the line-core extension
    assert 'coh' in text and 'ext * coh' in text


def test_shader_file_is_written_once_and_named_by_content(tmp_path):
    a = S.shader_file('medium', 'pq', tmp_path)
    assert a.name.startswith('sharpen-medium-pq-') and a.suffix == '.glsl'
    stamp = a.stat().st_mtime_ns
    assert S.shader_file('Medium', 'pq', tmp_path) == a and a.stat().st_mtime_ns == stamp
    assert S.shader_file('medium', 'sdr', tmp_path) != a and S.shader_file('high', 'pq', tmp_path) != a
    assert not list(tmp_path.glob('*.tmp'))
    with pytest.raises(KeyError):
        S.shader_file('extreme', 'sdr', tmp_path)


def test_at_converted_only_the_hook_line_and_the_name_change(tmp_path):
    output = S.shader_file('medium', 'pq', tmp_path, hdr=True)
    converted = S.shader_file('medium', 'pq', tmp_path, hdr=True, stage='CONVERTED')
    assert converted.name.startswith('sharpen-medium-pq-hdr-converted-') and converted != output
    assert S.shader_file('medium', 'pq', tmp_path, hdr=True, stage='OUTPUT') == output
    a, b = (path.read_text(encoding='utf-8').splitlines() for path in (output, converted))
    assert [(x, y) for x, y in zip(a, b) if x != y] == [
        ('// Hooks: OUTPUT', '// Hooks: CONVERTED'), ('// Writes: OUTPUT', '// Writes: CONVERTED'),
        ('//!HOOK OUTPUT', '//!HOOK CONVERTED')] and len(a) == len(b)
    with pytest.raises(ValueError):
        S.shader_file('medium', 'sdr', tmp_path, stage='PREOUTPUT')


# Digests of the passes libplacebo reads. Regenerate after checking a deliberate change
# against the reference pictures, including PQ input with the HDR amount.
STANDARD = {('low', 'sdr'): 'ecd45f196370', ('low', 'pq'): '2da743db2143', ('low', 'hlg'): '88e45610b655',
            ('medium', 'sdr'): '7fdd80b489e7', ('medium', 'pq'): 'c72687242b1a', ('medium', 'hlg'): '25f08d5e36bb',
            ('high', 'sdr'): '8c6f7ad5be5d', ('high', 'pq'): '98420d1733ba', ('high', 'hlg'): 'c83de6023719'}
HDR = {'low': '5293a8b49054', 'medium': '0f427ff2f8b2', 'high': 'a6f59375d9b2'}


def test_the_hdr_amount_is_for_a_pq_source_on_a_pq_output_only():
    assert S.hdr_amount('pq', 'pq') and S.hdr_amount('pq', 'PQ')
    for trc, source in (('pq', 'bt.1886'), ('pq', 'srgb'), ('pq', None), ('pq', 'hlg'), ('sdr', 'pq'),
                        ('hlg', 'pq'), ('hlg', 'hlg'), (None, 'pq'), ('sdr', None)):
        assert not S.hdr_amount(trc, source), (trc, source)


@pytest.mark.parametrize('strength', S.STRENGTHS)
def test_every_other_signal_keeps_todays_shader_byte_for_byte(strength, tmp_path):
    for trc in ('sdr', 'pq', 'hlg'):
        path = S.shader_file(strength, trc, tmp_path)
        assert re.fullmatch(rf'sharpen-{strength}-{trc}-[0-9a-f]{{12}}\.glsl', path.name)
        assert hashlib.sha256(passes(path.read_text()).encode()).hexdigest()[:12] == STANDARD[strength, trc]
    assert S.preset(strength) == S.PRESETS[strength] and S.preset(strength, hdr=False) == S.PRESETS[strength]


def test_the_hdr_amount_scales_every_strength_and_nothing_else(tmp_path):
    assert 0 < S.HDR_SCALE < 1
    for strength in S.STRENGTHS:
        plain, hdr = S.preset(strength), S.preset(strength, hdr=True)
        assert hdr['amount'] == pytest.approx(plain['amount'] * S.HDR_SCALE)
        assert {k: v for k, v in hdr.items() if k != 'amount'} == {k: v for k, v in plain.items() if k != 'amount'}
        path = S.shader_file(strength, 'pq', tmp_path, hdr=True)
        assert path.name.startswith(f'sharpen-{strength}-pq-hdr-') and path != S.shader_file(strength, 'pq', tmp_path)
        text = path.read_text(encoding='utf-8')
        assert hashlib.sha256(passes(text).encode()).hexdigest()[:12] == HDR[strength]
        assert f'//!DESC luxacris sharpen ({strength} hdr)' in text
        assert float(re.search(r'AMOUNT = ([0-9.e-]+)', text).group(1)) == pytest.approx(hdr['amount'])
        core2 = float(re.search(r'CORE2 = ([0-9.e-]+)', text).group(1))
        assert core2 == pytest.approx((plain['core'] * S.UNITS['pq']) ** 2)   # the PQ unit is unchanged
    amounts = [S.preset(name, hdr=True)['amount'] for name in ('low', 'medium', 'high')]
    assert amounts == sorted(amounts) and len(set(amounts)) == 3
    for trc in ('sdr', 'hlg'):
        with pytest.raises(ValueError):
            S.shader_file('medium', trc, tmp_path, hdr=True)


def test_browser_accepts_strengths_and_the_old_switch():
    assert validate_picture({'sharpen': True}) == {'sharpen': True}
    assert validate_picture({'sharpen': True, 'sharpener': 'High'}) == {'sharpen': True, 'sharpener': 'High'}
    for bad in ({'sharpener': 'Extreme'}, {'sharpener': True}, {'sharpen': 'Medium'}):
        with pytest.raises(ValueError):
            validate_picture(bad)


@pytest.fixture
def player(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    window = PlayerWindow(settings=settings)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    window.props = props
    window.settings_file = settings
    yield window
    window.settings_menu.hide()
    window.close()


def sharpeners(window):
    return [s for s in window.props['glsl-shaders'] if 'sharpen-' in s]


def test_player_runs_the_chosen_strength_after_every_scaler(player):
    assert player.sharpen.isChecked() and player.sharpener.currentText() == 'Auto'   # the shipped default
    player.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    player.apply_picture()
    assert [S.AUTO_STREAM in s for s in sharpeners(player)] == [True]
    assert player.sharpen_status.startswith(S.AUTO_STREAM.capitalize() + ' · auto · stream')
    player.set_picture({'sharpener': 'High'})
    shaders = [s for s in player.props['glsl-shaders'] if 'dither-' not in s]
    assert 'sharpen-high-sdr-' in shaders[-1] and len(sharpeners(player)) == 1
    # Off and Compare: no shader at all (mpv's own picture, bit for bit).
    player.set_picture({'sharpen': False})
    assert sharpeners(player) == [] and player.sharpen_status == 'Sharpening off'
    assert not player.sharpener.isEnabled()
    player.set_picture({'sharpen': True})
    player.compare.click()
    assert sharpeners(player) == []
    player.compare.click()
    assert len(sharpeners(player)) == 1


def test_auto_on_a_local_file_reads_restores_class_and_says_so(player):
    from luxacris.rca import auto as rca_auto
    player.source = 'D:/x/film.mkv'
    player.apply_picture()
    assert sharpeners(player) == []
    assert player.sharpen_status == 'Sharpening off · auto · source quality not known, left as mastered'
    assert player.picture_state()['sharpenStatus'] == player.sharpen_status
    # Restore's Auto reads a compressed source (Restore itself is off): Sharpen's Auto runs Medium, and says why
    player.rca_choice = rca_auto.Choice('detail', '3 Mb/s H.264')
    player.apply_picture()
    assert len(sharpeners(player)) == 1 and 'sharpen-medium-' in sharpeners(player)[0]
    assert player.sharpen_status == 'Medium · auto · compressed source · SDR output'
    # the I overlay's line gives Auto's reason for a local file, as for a stream
    assert player._sharpen_reason() == 'compressed source'     # picture_status.sharpening: 'Medium · auto, compressed source · ...'
    player.rca_choice = rca_auto.Choice(None, '40 Mb/s HEVC: high quality source')
    player.apply_picture()
    assert sharpeners(player) == []
    assert player.sharpen_status == 'Sharpening off · auto · high-quality source, left as mastered'
    player.set_picture({'sharpener': 'Low'})
    assert len(sharpeners(player)) == 1 and 'sharpen-low-' in sharpeners(player)[0]
    assert player._sharpen_reason() == ''      # a strength chosen by hand: no reason


def test_upscale_in_place_of_double_sharpens_a_good_master_and_the_key_names_none(player, monkeypatch):
    """Fit's Upscale in place of Double: a high-quality SDR master at 2× gets Low on the chain that runs (Upscale);
    the chain without the step (Double) runs no Sharpen, so the cache key names none (_tier_wants)."""
    from luxacris import picture_status
    from luxacris.rca import auto as rca_auto
    player.source = 'D:/x/film.mkv'
    player.rca_choice = rca_auto.Choice(None, '40 Mb/s HEVC: high quality source')
    player.scale_state = picture_status.Scaling((1920, 1080), (3840, 2160))
    monkeypatch.setattr(player, '_doubles_now', lambda: True)
    player.doubler_model, player._tier_wants = None, {'double': 'double-movie.glsl'}   # the key names Double
    shader, strength, status = player._sharpen_setting()
    assert strength == 'low' and status == 'Low · auto · high-quality source, enlarged about 2× · SDR output'
    assert 'sharpen' not in player._tier_wants
    player.doubler_model = 'clean'      # Double runs: off, as without the step
    assert player._sharpen_setting() == (None, None, 'Sharpening off · auto · high-quality source, enlarged by Double')


def test_autos_source_follows_the_size_double_and_restore(player, monkeypatch):
    from luxacris import picture_status
    from luxacris.rca import auto as rca_auto
    player.source = 'D:/x/film.mkv'
    player.rca_choice = rca_auto.Choice(None, '40 Mb/s HEVC: high quality source')
    player.scale_state = picture_status.Scaling((1920, 1080), (3840, 2160))
    assert player._sharpen_source(False) == S.Source('high', 2.0, False, False, False)
    monkeypatch.setattr(player, '_doubles_now', lambda: True)
    player.doubler_model, player._tier_wants = 'clean', {'double': 'double-movie.glsl'}
    player.sharpen_restored = (True, True)
    assert player._sharpen_source(True) == S.Source('high', 2.0, True, True, True)
    player.doubler_model = None     # Fit's Upscale in place of Double: Upscale runs; the key names Double
    player.sharpen_restored = (False, True)     # and Fit's Restore off
    assert player._sharpen_source(False) == S.Source('high', 2.0, False, False, False)
    assert player._sharpen_source(False, True) == S.Source('high', 2.0, True, True, False)
    player._tier_wants = {}         # no Double in the key either (Rescale off, being prepared, not written)
    assert not player._sharpen_source(False, True).doubled
    # the size crossing a band of Auto's makes the picture again (_scaling_changed)
    player.sharpen_restored = (False, False)
    player.sharpen_chosen = (S.auto_local(S.Source('high', 2.0)), 'low')
    assert not player._sharpen_due()
    player.scale_state = picture_status.Scaling((1920, 1080), (1920, 1080))
    assert player._sharpen_due()
    player.set_picture({'sharpener': 'Medium'})
    assert not player._sharpen_due()            # a strength picked by hand does not follow the size


def test_hdr_output_gets_pq_thresholds_and_linear_output_is_off(player):
    player.set_picture({'sharpener': 'Medium'})
    player._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'pq'}})
    assert player.stage_trc() == 'pq' and 'sharpen-medium-pq-' in sharpeners(player)[0]
    assert player.sharpen_status.endswith('PQ output')
    player._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'linear'}})
    assert sharpeners(player) == [] and player.sharpen_status == 'Sharpening off · linear-light output'


def test_sharpen_runs_once_per_frame_where_the_build_can_and_motion_reads_no_rendered_frames(player, monkeypatch):
    from luxacris import mpv_build
    from luxacris.config import SHARPEN_CONVERTED_PATCH
    player.set_picture({'sharpener': 'Medium'})
    assert '-converted-' not in sharpeners(player)[0]       # this mpv has no CONVERTED stage: OUTPUT
    monkeypatch.setattr(mpv_build, 'carries', lambda mpv, prefix: prefix == SHARPEN_CONVERTED_PATCH)
    player.apply_picture()
    assert 'sharpen-medium-sdr-converted-' in sharpeners(player)[0]
    assert player.sharpen_status == 'Medium · SDR output'   # the same choice, said the same way
    # a limited-range output: OUTPUT reads the signal in its limited codes, so Sharpen stays there
    player._event({'event': 'property-change', 'name': 'video-target-params',
                   'data': {'gamma': 'bt.1886', 'colorlevels': 'limited'}})
    assert '-converted-' not in sharpeners(player)[0]
    player._event({'event': 'property-change', 'name': 'video-target-params',
                   'data': {'gamma': 'bt.1886', 'colorlevels': 'full'}})
    assert 'sharpen-medium-sdr-converted-' in sharpeners(player)[0]
    # beside Motion at film rates, at CONVERTED: before it, once a frame
    from luxacris import motion
    from luxacris.player_motion import MotionPlan
    runs = {'plan': MotionPlan('smooth')}
    def moving(bypass=False):
        player.motion_runs = runs['plan']
        return str(Path('motion-x.glsl')), 'On'
    monkeypatch.setattr(player, '_motion_setting', moving)
    player.apply_picture()
    assert 'sharpen-medium-sdr-converted-' in sharpeners(player)[0] and player.sharpen_at == 'CONVERTED'
    # fewer pictures a second (a stepped form) reads only the frame too
    from luxacris import motion_rate
    runs['plan'] = MotionPlan('smooth', step=motion_rate.Step(60.0, 2, 2.5))
    player.apply_picture()
    assert 'sharpen-medium-sdr-converted-' in sharpeners(player)[0]
    runs['plan'] = MotionPlan('smooth')
    # a limited-range output beside Motion: OUTPUT, after it
    player._event({'event': 'property-change', 'name': 'video-target-params',
                   'data': {'gamma': 'bt.1886', 'colorlevels': 'limited'}})
    assert '-converted-' not in sharpeners(player)[0] and player.sharpen_at == 'OUTPUT'
    player._event({'event': 'property-change', 'name': 'video-target-params',
                   'data': {'gamma': 'bt.1886', 'colorlevels': 'full'}})
    assert 'sharpen-medium-sdr-converted-' in sharpeners(player)[0]
    # beside its forms for frames faster than the refreshes (they read the frames rendered ahead), at OUTPUT after it
    for form in (motion.FULL, motion.LIGHTER, motion.OVER2, motion.OVER3):
        runs['plan'] = MotionPlan('smooth', faster=form)
        player.apply_picture()
        shaders = [s for s in player.props['glsl-shaders'] if 'dither-' not in s]
        assert shaders[-2:] == ['motion-x.glsl', sharpeners(player)[0]] and '-converted-' not in shaders[-1]
    monkeypatch.undo()
    player.apply_picture()
    assert '-converted-' not in sharpeners(player)[0]


def pq_video(window, gamma='pq'):
    window._event({'event': 'property-change', 'name': 'video-params',
                   'data': {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'yuv420p10',
                            'gamma': gamma, 'primaries': 'bt.2020'}})


def test_a_pq_source_on_a_pq_output_runs_the_hdr_amount_and_says_so(player):
    player.set_picture({'sharpener': 'Medium'})
    player._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'pq'}})
    pq_video(player)
    assert len(sharpeners(player)) == 1 and 'sharpen-medium-pq-hdr-' in sharpeners(player)[0]
    assert player.sharpen_hdr and player.sharpen_status == 'Medium · HDR amount · PQ output'
    assert player.picture_state()['sharpenStatus'] == player.sharpen_status
    assert player.picture_state()['values']['sharpen'] == 'Medium · HDR amount'   # the browser's row
    stage = player.picture_stages()['sharpen']      # the menu row and the I overlay's line
    assert stage.value == 'Medium · HDR amount'
    assert stage.line == 'Medium · HDR amount · at output size, PQ signal'
    # SDR video on the same PQ output keeps today's amount (no truth measured for it).
    pq_video(player, 'bt.1886')
    assert 'sharpen-medium-pq-' in sharpeners(player)[0] and '-hdr-' not in sharpeners(player)[0]
    assert not player.sharpen_hdr and player.sharpen_status == 'Medium · PQ output'
    # PQ video tone-mapped to an SDR output keeps it too.
    pq_video(player)
    assert '-hdr-' in sharpeners(player)[0]
    player._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'bt.1886'}})
    assert 'sharpen-medium-sdr-' in sharpeners(player)[0] and player.sharpen_status == 'Medium · SDR output'


def test_the_hdr_amount_is_off_when_sharpening_is_and_the_choice_is_saved_as_before(player):
    player.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    player._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'pq'}})
    pq_video(player)
    assert 'sharpen-medium-pq-hdr-' in sharpeners(player)[0]       # Auto: Medium for a stream
    assert player.sharpen_status == 'Medium · HDR amount · auto · stream · PQ output'
    # Off and Compare: no shader at all, and no HDR amount said.
    player.set_picture({'sharpen': False})
    assert sharpeners(player) == [] and player.sharpen_status == 'Sharpening off' and not player.sharpen_hdr
    player.set_picture({'sharpen': True})
    player.compare.click()
    assert sharpeners(player) == [] and not player.sharpen_hdr
    player.compare.click()
    assert '-hdr-' in sharpeners(player)[0]
    # A local PQ file of unknown quality under Auto stays off: the HDR amount never turns Sharpen on.
    player.source = 'D:/x/film.mkv'
    player.apply_picture()
    assert sharpeners(player) == [] and player.sharpen_status == (
        'Sharpening off · auto · source quality not known, left as mastered')
    # A failure turns it off with its reason, whatever the amount.
    player.set_picture({'sharpener': 'High'})
    player._diagnostic('[vo/gpu-next/libplacebo] Failed compiling compute shader: luxacris sharpen (high hdr)')
    assert player.sharpen_failed and sharpeners(player) == []
    assert player.sharpen_status == 'Sharpening off · shader failed on this GPU'
    # The saved setting is the chosen strength, as before: the amount is automatic, never saved.
    player.close()
    saved = {k: player.settings_file.value(k) for k in player.settings_file.allKeys() if 'sharpen' in k.lower()}
    assert saved == {'sharpener': 'high', 'sharpen': True}


def test_a_new_file_reads_its_own_transfer(player):
    player.set_picture({'sharpener': 'Low'})
    player._event({'event': 'property-change', 'name': 'video-target-params', 'data': {'gamma': 'pq'}})
    pq_video(player)
    assert '-hdr-' in sharpeners(player)[0]
    player._event({'event': 'start-file'})
    player.apply_picture()
    assert '-hdr-' not in sharpeners(player)[0]      # not known yet: today's amount
    pq_video(player)
    assert 'sharpen-low-pq-hdr-' in sharpeners(player)[0]


def test_a_shader_failure_turns_sharpening_off_with_its_reason(player):
    player.set_picture({'sharpener': 'Medium'})
    player._diagnostic('[vo/gpu-next/libplacebo] Failed compiling compute shader: luxacris sharpen (medium)')
    assert player.sharpen_failed and sharpeners(player) == []
    assert player.sharpen_status == 'Sharpening off · shader failed on this GPU'
    assert not player.deband_failed and not player.downscale_failed and not player.dither_failed
    player._event({'event': 'start-file'})      # the next file tries again
    assert not player.sharpen_failed and len(sharpeners(player)) == 1


def test_strength_is_saved_and_an_unknown_one_falls_back_to_auto(player, tmp_path):
    player.set_picture({'sharpener': 'Low', 'sharpen': False})
    player.close()
    assert player.settings_file.value('sharpener') == 'low' and player.settings_file.value('sharpen') in (False, 'false')
    from luxacris.app import PlayerWindow
    again = PlayerWindow(settings=player.settings_file)
    try:
        assert again.sharpener.currentText() == 'Low' and not again.sharpen.isChecked()
    finally:
        again.close()
    player.settings_file.setValue('sharpener', 'Gentle')
    third = PlayerWindow(settings=player.settings_file)
    try:
        assert third.sharpener.currentText() == 'Auto'
    finally:
        third.close()


def test_settings_menu_offers_the_strengths(player):
    from PySide6.QtWidgets import QLabel, QPushButton
    player.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    player._event({'event': 'property-change', 'name': 'video-params',
                   'data': {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}})
    player.apply_picture()
    menu = player.settings_menu
    menu.open_page('sharpen')
    buttons = {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
    assert [t for t in buttons if t in SHARPENERS] == list(SHARPENERS)
    assert buttons['Auto'].accessibleName().startswith('Auto ' + S.AUTO_STREAM.capitalize())
    assert any(label.text().startswith(S.AUTO_STREAM.capitalize() + ' · auto · stream')
               for label in menu.body.findChildren(QLabel))
    buttons['High'].click()
    assert player.sharpener.currentText() == 'High' and 'sharpen-high-' in sharpeners(player)[0]
