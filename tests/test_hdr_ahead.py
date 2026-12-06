# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Direct3D 11's first change of Windows HDR to on: the HDR output's programs of
what an SDR or HLG video runs are warmed ahead in the background (shader_warmup.AheadClass,
PlayerWindow._hdr_ahead), so the switch does not hold the picture while FXC translates them (a PQ video's hook
programs are the same on either output). The real warm-up and a player that
then loads them from the cache: test_hdr_ahead_serves_the_hdr_output (LUXACRIS_INTEGRATION=1, Direct3D 11)."""
import json
import os
from pathlib import Path
import re
import time
import types

import pytest
from PySide6.QtWidgets import QApplication

from luxacris import display_output, shader_warmup
from luxacris.display_output import DisplaySetup
from luxacris.display_probe import Calibration, DisplayInfo
from luxacris.rca import VideoFormat
from test_shader_warmup import SDR_TARGET, FakeMpv, FakeWarmup, descs, player, rca_running, warmup  # noqa: F401

HDR_AHEAD = True    # conftest.no_hdr_ahead_by_default: this module tests the HDR output's warm-up

# A TV with Windows HDR off: DXGI's own peak, the HDR Calibration app's MHC2 profile, DisplayConfig's
# SDR white with HDR off (80) and the one Windows keeps for HDR mode (160: the HDR state's, measured)
TEST_TV = DisplayInfo(name='TV', device='\\\\.\\DISPLAY1', hdr_enabled=False, hdr_supported=True,
                    advanced_color=False, max_nits=1200.0, min_nits=0.01, max_full_frame_nits=500.0,
                    primaries=(0.680, 0.320, 0.265, 0.690, 0.150, 0.060, 0.3127, 0.3290),
                    sdr_white_nits=80.0, bits_per_color=10, calibrated=True, profile_name='Display.icc',
                    calibration=Calibration(max_nits=1000.0, min_nits=0.0, max_full_frame_nits=1000.0),
                    stored_sdr_white_nits=160.0)
# What mpv reports there with Windows HDR on, on Vulkan and Direct3D 11 alike
HDR_TARGET = {'gamma': 'pq', 'primaries': 'bt.2020', 'light': 'auto', 'min-luma': 1e-06, 'max-luma': 1000.0,
              'max-cll': 1000.0, 'pixelformat': 'rgb10a2'}
JOB = (VideoFormat(1920, 1080, 10), (('fmt', 'p010'), ('colormatrix', 'bt.2020-ncl'), ('colorlevels', 'limited'),
                                     ('primaries', 'bt.2020'), ('gamma', 'pq')))


# ---------------------------------------------------------------- the target Windows HDR would give
def test_the_hdr_output_is_the_calibrated_one():
    args, params = display_output.hdr_ahead(DisplaySetup(), TEST_TV, source='sdr', transfer='bt.1886')
    assert params == {'gamma': 'pq', 'primaries': 'bt.2020', 'light': 'auto', 'min-luma': 1e-06, 'max-luma': 1000.0}
    assert args[-5:] == ['--target-colorspace-hint=yes', '--target-trc=pq', '--target-prim=bt.2020',
                         '--target-peak=1000', '--target-contrast=inf']
    # The rest is what the player sends with Windows HDR on: the SDR white Windows keeps for HDR mode
    # (DisplayConfig's 80 is HDR off's), no ICC profile, no filter
    assert '--hdr-reference-white=160' in args and not any(a.startswith(('--vf', '--icc')) for a in args)
    # Its target is what mpv reports there, in the fields a warm-up job is recorded for
    assert shader_warmup.target(params, 'd3d11') == shader_warmup.target(HDR_TARGET, 'd3d11')
    # A peak the user set is the output's; Brighter SDR's white is its own
    assert display_output.hdr_ahead(DisplaySetup(peak=800), TEST_TV, source='sdr')[1]['max-luma'] == 800.0
    args = display_output.hdr_ahead(DisplaySetup(sdr_mode='brighter', sdr_white=203), TEST_TV, source='sdr')[0]
    assert '--hdr-reference-white=203' in args
    # An HLG video's hooks follow the output, not the SDR white: warmed too, whatever white Windows keeps
    args, params = display_output.hdr_ahead(DisplaySetup(), TEST_TV, source='hdr', transfer='hlg')
    assert params['max-luma'] == 1000.0 and '--target-peak=1000' in args
    from dataclasses import replace
    assert display_output.hdr_ahead(DisplaySetup(), replace(TEST_TV, stored_sdr_white_nits=None), source='hdr',
                                    transfer='hlg')[1] == params


def test_the_hdr_outputs_black_is_forced():
    """On a TV: with target-contrast at auto the warm-up mpv on the SDR desktop took the monitor's
    black as DXGI gives it with Windows HDR off (0.01 nits), and the real switch (black 1e-06) translated 16 of
    an SDR video's 20 Restore and Deband programs again (an earlier mpv build; with build 20261114 the two
    blacks give the same 20). target-contrast=inf (black 0) gives the HDR output's programs; 0 and 1e-06 are
    one target in the record, 0.01 is another."""
    args, params = display_output.hdr_ahead(DisplaySetup(), TEST_TV, source='sdr', transfer='bt.1886')
    assert '--target-contrast=inf' in args and params['min-luma'] == shader_warmup.HDR_BLACK
    real = shader_warmup.target(HDR_TARGET, 'd3d11')
    assert shader_warmup.target({**HDR_TARGET, 'min-luma': 0.0}, 'd3d11') == real
    assert shader_warmup.target({**HDR_TARGET, 'min-luma': 0.01}, 'd3d11') != real
    assert shader_warmup.target({**HDR_TARGET, 'gamma': 'hlg', 'min-luma': 0.0}, 'd3d11') == \
        shader_warmup.target({**HDR_TARGET, 'gamma': 'hlg'}, 'd3d11')
    sdr = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'min-luma': 0.0, 'max-luma': 203.0}
    assert dict(shader_warmup.target(sdr))['min-luma'] == 0.0      # an SDR target's black stays its own


def test_the_switchs_first_frames_are_warmed_too():
    """On a TV: the switch's first frames (0.22 s, until the next swap-chain hint) have the black
    DXGI gives with Windows HDR off (DisplayInfo.min_nits, 0.01 on such a TV), and their 20 programs are other
    programs than the HDR output's; target-contrast = peak / that black gives them (key for key)."""
    from dataclasses import replace
    args, params = display_output.hdr_ahead(DisplaySetup(), TEST_TV, source='sdr', transfer='bt.1886', first_frames=True)
    assert args[-1] == '--target-contrast=100000' and '--target-peak=1000' in args
    assert shader_warmup.target(params, 'd3d11') == shader_warmup.target({**HDR_TARGET, 'min-luma': 0.01}, 'd3d11')
    # mpv computes the black in single precision: the record keeps 6 digits
    assert shader_warmup.target({**HDR_TARGET, 'min-luma': 0.009999999776482582}, 'd3d11') == \
        shader_warmup.target(params, 'd3d11')
    final = display_output.hdr_ahead(DisplaySetup(), TEST_TV, source='sdr', transfer='bt.1886')
    assert args[:-1] == final[0][:-1]       # the same options but the black
    # A user's peak: the same black
    args, params = display_output.hdr_ahead(DisplaySetup(peak=800), TEST_TV, source='sdr', first_frames=True)
    assert args[-1] == '--target-contrast=80000' and params['min-luma'] == 0.01
    # No black known, or the HDR output's already, or out of mpv's contrast range: none
    for black in (None, 0.0, 1e-06, 1e-05):
        assert display_output.hdr_ahead(DisplaySetup(), replace(TEST_TV, min_nits=black), source='sdr',
                                        first_frames=True) is None, black
    assert display_output.hdr_ahead(DisplaySetup(), replace(TEST_TV, hdr_enabled=True), source='sdr',
                                    first_frames=True) is None


@pytest.mark.parametrize('why', ['hdr on', 'no hdr', 'unknown', 'forced mode', 'sdr mode', 'black', 'no peak',
                                 'pq', 'expand', 'white unknown', 'kind unknown'])
def test_nothing_is_warmed_ahead_where_it_cannot_match(why):
    """Windows HDR on already (the player's own target), a display without HDR or not known, an output mode
    that does not follow the display, a black level other than 0 (the only one measured), no peak; a PQ video
    (its hooks are the same programs on either output), Expand to HDR (not measured), the SDR white Windows
    would use not known, the video's kind not known."""
    from dataclasses import replace
    setup, info, source, transfer = DisplaySetup(), TEST_TV, 'sdr', 'bt.1886'
    if why == 'hdr on':
        info = replace(info, hdr_enabled=True)
    elif why == 'no hdr':
        info = replace(info, hdr_supported=False)
    elif why == 'unknown':
        info = None
    elif why == 'forced mode':
        setup = DisplaySetup(mode='hdr10')
    elif why == 'sdr mode':
        setup = DisplaySetup(mode='sdr')
    elif why == 'black':
        info = replace(info, calibration=None)        # DXGI's 0.01 nits
    elif why == 'no peak':
        info = replace(info, calibration=None, max_nits=None)
    elif why == 'pq':
        source, transfer = 'hdr', 'pq'
    elif why == 'expand':
        setup = DisplaySetup(sdr_mode='expand')
    elif why == 'white unknown':
        info = replace(info, stored_sdr_white_nits=None)
    else:
        source = None
    assert display_output.hdr_ahead(setup, info, source=source, transfer=transfer) is None


def test_the_sdr_white_windows_keeps(monkeypatch):
    """display_probe.stored_sdr_white: MonitorDataStore's SDRWhiteLevel for the monitor's EDID id (1000 = 80
    nits), only when its keys agree; read only."""
    from luxacris import display_probe
    winreg = pytest.importorskip('winreg')
    store = {'ABC12340000001_01_07E5_2A': {'SDRWhiteLevel': (2000, winreg.REG_DWORD)},
             'ABC12330000001_01_07E5_0F': {'SDRWhiteLevel': (2500, winreg.REG_DWORD)},
             'XYZ5678A000000_0E_07E5_52': {}}

    class Key:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def open_key(root, name, *rest):
        assert not rest                                     # default access: read
        return Key(name) if isinstance(root, Key) else Key(None)

    def enum_key(key, index):
        names = list(store)
        if index >= len(names):
            raise OSError
        return names[index]

    def query(key, value):
        try:
            return store[key.name][value]
        except KeyError:
            raise OSError from None
    monkeypatch.setattr(winreg, 'OpenKey', open_key)
    monkeypatch.setattr(winreg, 'EnumKey', enum_key)
    monkeypatch.setattr(winreg, 'QueryValueEx', query)
    path = r'\\?\DISPLAY#ABC1234#7&1a2b3c4&0&UID100#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}'
    assert display_probe.stored_sdr_white(path) == 160.0
    assert display_probe.stored_sdr_white(path.replace('ABC1234', 'XYZ5678')) is None     # no value
    assert display_probe.stored_sdr_white(path.replace('ABC1234', 'QRS9999')) is None     # no key
    assert display_probe.stored_sdr_white('') is None
    store['ABC1234_other'] = {'SDRWhiteLevel': (2500, winreg.REG_DWORD)}
    assert display_probe.stored_sdr_white(path) is None                                   # keys disagree


# ---------------------------------------------------------------- the warm-up
def ahead(job=JOB, arguments=('--target-trc=pq',)):
    return (shader_warmup.AheadClass(job[0], tuple(arguments), shader_warmup.target(HDR_TARGET, 'd3d11')), job[1])


def test_an_ahead_job_is_recorded_as_the_jobs_own_for_the_hdr_output(warmup, tmp_path):
    w = warmup(arguments=lambda: ['--players-own'])
    sdr = shader_warmup.target(SDR_TARGET, 'd3d11')
    w.target = sdr
    w.request(JOB, prewarm=())
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    w._poll()
    mpv.rendered(descs(JOB[0], tmp_path), context='d3d11')
    QApplication.processEvents()
    assert w.is_warm(JOB) and not w.busy
    job = ahead()
    assert not w.ready(job)
    w.request(prewarm=(job,), behind=True)
    mpv = FakeMpv.instances[-1]
    # Its own output options, not the player's; a clip of its own; the clip conversion stays last
    assert '--target-trc=pq' in mpv.args and '--players-own' not in mpv.args
    assert mpv.args[-1].startswith('--vf=format=fmt=p010:')
    mpv.ready.emit()
    assert Path(mpv.commands[0][1]).name.endswith('.ahead.y4m')
    assert mpv.props['glsl-shaders'][-1].endswith('.glsl')
    w._poll()
    mpv.rendered(descs(JOB[0], tmp_path), target=HDR_TARGET, context='d3d11')
    QApplication.processEvents()
    assert w.results[-1] == (job, True) and w.ready(job) and w.is_warm(job)
    # The player's own job: warm for the HDR output once the player has it, not before
    assert w.is_warm(JOB)
    w.target = shader_warmup.target(HDR_TARGET, 'd3d11')
    assert w.is_warm(JOB)
    w.target = shader_warmup.target(HDR_TARGET, 'vulkan')
    assert not w.is_warm(JOB)
    # The record's target stays the player's last one (a new session asks with it before mpv reports one)
    state = json.loads(w.state_file.read_text(encoding='utf-8'))
    assert shader_warmup.target(SDR_TARGET, 'd3d11') == tuple(tuple(p) for p in state['target'])
    again = warmup()
    assert again.last_target == sdr and again.is_warm(JOB) and again.is_warm(job)
    again.request(prewarm=(job,), behind=True)
    assert not again.busy                                   # cached: not warmed again


@pytest.mark.parametrize('got', ['sdr', 'sdr black'])
def test_an_ahead_job_rendered_for_another_target_is_not_its_own(warmup, tmp_path, got):
    """The warm-up mpv says what it rendered for: a job that did not get the HDR target fails (OTHER_TARGET,
    with what differs in `failure`), nothing is recorded, and the player's job is not warm for the HDR output.
    'sdr black': what the TV's warm-up mpv reported (Windows HDR off, contrast left at auto): the
    monitor's SDR black, 0.01 nits, where Windows HDR gives 1e-06; with an earlier mpv build the real switch
    translated 16 programs again."""
    w = warmup()
    w.why = []
    w.done.connect(lambda job, ok, why: w.why.append(why))
    job = ahead()
    w.request(prewarm=(job,))
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    w._poll()
    target = SDR_TARGET if got == 'sdr' else {**HDR_TARGET, 'min-luma': 0.01}
    mpv.rendered(descs(JOB[0], tmp_path), target=target, context='d3d11')
    QApplication.processEvents()
    assert w.results[-1] == (job, False) and w.why[-1] == shader_warmup.OTHER_TARGET, (w.results, w.why)
    if got == 'sdr black':
        assert w.failure == 'its mpv rendered for a black of 0.01 nits, not 1e-06'
    else:
        assert w.failure.startswith('its mpv rendered for transfer bt.1886, not pq; primaries bt.709, not bt.2020')
    assert not w.is_warm(job) and not w.warm
    w.target = shader_warmup.target(HDR_TARGET, 'd3d11')
    assert not w.is_warm(JOB)


def test_a_target_difference_is_said_in_words():
    hdr = shader_warmup.target(HDR_TARGET, 'd3d11')
    assert shader_warmup.target_difference(hdr, hdr) == ''
    got = shader_warmup.target({**HDR_TARGET, 'min-luma': 0.01, 'max-luma': 1100.0}, 'vulkan')
    assert shader_warmup.target_difference(got, hdr) == \
        'a black of 0.01 nits, not 1e-06; a peak of 1100 nits, not 1000; GPU API vulkan, not d3d11'
    white = shader_warmup.with_white(hdr, SDR_JOB[1], 160)
    assert shader_warmup.target_difference(hdr, white) == 'no SDR white, not 160'
    assert shader_warmup.target_difference(white, hdr) == 'an SDR white of 160 nits, not none'


def test_an_ahead_job_for_another_target_is_in_the_playback_log(d3d11, monkeypatch):
    """The plugin's bare name and what differed, no brand (docs/dev/names.md)."""
    window = d3d11
    said = []
    monkeypatch.setattr(window, '_diagnostic', lambda text, *a, **k: said.append(text))
    job = window._hdr_ahead_jobs()[0]
    window.rca_warmup.failure = 'its mpv rendered for a black of 0.01 nits, not 1e-06'
    window._rca_warmed(job, False, shader_warmup.OTHER_TARGET)
    assert said == ['Player: Shader warm-up: Restore not prepared for the HDR output: '
                    'its mpv rendered for a black of 0.01 nits, not 1e-06']


SDR_JOB = (VideoFormat(1920, 1080, 8), (('fmt', 'nv12'),) + shader_warmup.SDR)


def test_an_sdr_jobs_target_on_a_pq_output_carries_the_white():
    """libplacebo compiles the SDR white into an SDR video's hooks on a PQ output (80 and 160 nits gave other
    programs), and video-target-params does not say it: with_white adds it there, and only there."""
    hdr, sdr = shader_warmup.target(HDR_TARGET, 'd3d11'), shader_warmup.target(SDR_TARGET, 'd3d11')
    assert shader_warmup.with_white(hdr, SDR_JOB[1], 160) == hdr[:-1] + (('white', 160.0), ('api', 'd3d11'))
    assert shader_warmup.with_white(hdr, JOB[1], 160) == hdr                        # a PQ video's
    hlg = tuple((k, 'hlg' if k == 'gamma' else v) for k, v in JOB[1])
    assert shader_warmup.with_white(hdr, hlg, 160) == hdr                           # an HLG video's
    assert shader_warmup.with_white(sdr, SDR_JOB[1], 160) == sdr                    # an SDR output's
    assert shader_warmup.with_white(shader_warmup.with_white(hdr, SDR_JOB[1], 160), SDR_JOB[1], 203) == \
        hdr[:-1] + (('white', 203.0), ('api', 'd3d11'))
    assert shader_warmup.with_white(shader_warmup.with_white(hdr, SDR_JOB[1], 160), None, None) == hdr
    assert shader_warmup.with_white(None, SDR_JOB[1], 160) is None
    assert shader_warmup.white_of(['--target-trc=pq', '--hdr-reference-white=203']) == 203.0
    assert shader_warmup.white_of(['--hdr-reference-white=auto']) is None and shader_warmup.white_of([]) is None


def test_an_sdr_jobs_record_on_the_hdr_output_carries_its_white(warmup, tmp_path):
    """Windows HDR on, an SDR video: its job is recorded with the white its mpv was given; after Brighter
    SDR's white changes it is not warm (nor tried) for the new one, and a record of an earlier build,
    without the white, never counts for one. The record's own target stays the output's."""
    hdr = shader_warmup.target(HDR_TARGET, 'd3d11')
    w = warmup(arguments=lambda: ['--target-trc=auto', '--hdr-reference-white=160'])
    w.target, w.white = hdr, 160.0
    w.request(SDR_JOB, prewarm=())
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    w._poll()
    mpv.rendered(descs(SDR_JOB[0], tmp_path), target=HDR_TARGET, context='d3d11')
    QApplication.processEvents()
    assert w.results[-1] == (SDR_JOB, True) and w.is_warm(SDR_JOB) and w.ready(SDR_JOB)
    assert [r for r in w.warm if 'white=160' in r]
    state = json.loads(w.state_file.read_text(encoding='utf-8'))
    assert tuple(tuple(p) for p in state['target']) == hdr and w.last_target == hdr
    w.white = 250.0                                  # Brighter SDR at 250 nits
    assert not w.is_warm(SDR_JOB) and not w.ready(SDR_JOB)
    w.white = 160.0
    assert w.is_warm(SDR_JOB)
    # An earlier build's record (no white): not warm for 160, warmed again once
    w.warm = {w._record(SDR_JOB, hdr)}
    w.finished.clear()
    assert not w.is_warm(SDR_JOB) and not w.ready(SDR_JOB)
    # An HDR video's job carries no white: the same record as before
    w.warm = {w._record(JOB, hdr)}
    assert w.is_warm(JOB)


def test_brighter_sdrs_white_makes_auto_restore_prepare_again(player, monkeypatch):
    """With Windows HDR on, an SDR video's white is part of what RCA's programs are compiled for
    (DisplayIntegration.rca_target): a new white lets Auto Restore step aside and wait for its programs,
    and the warm-up is told the white sent. An HDR video's white (its subtitles') is not."""
    from dataclasses import replace
    from luxacris.display_integration import DisplayIntegration
    from test_auto_choices import change
    props = {'hdr-reference-white': 160, 'target-peak': 1000, 'sub-hdr-peak': 203}
    assert DisplayIntegration.rca_target(props, 'sdr') == {'hdr-reference-white': 160, 'target-peak': 1000}
    assert DisplayIntegration.rca_target(props, 'hdr') == {'target-peak': 1000}
    window = player
    window.rca_warmup = Warmup()
    rca_running(window)
    window.loaded = True
    window.display.info = replace(TEST_TV, hdr_enabled=True, advanced_color=True, sdr_white_nits=160.0)
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda self: True), raising=False)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    change(window, 'video-params', {**window.video_params, 'gamma': 'bt.1886', 'primaries': 'bt.709'})
    window.display.apply()
    assert window.rca_warmup.white == 160.0
    held = []
    monkeypatch.setattr(window, 'rca_job_changing', lambda target=True: held.append(target))
    window.set_display_setup(osd=False, sdr_mode='brighter', sdr_white=250)
    assert held == [True] and window.rca_warmup.white == 250.0
    held.clear()
    change(window, 'video-params', {**window.video_params, 'gamma': 'pq', 'primaries': 'bt.2020'})
    window.set_display_setup(osd=False, sdr_white=300)       # an HDR video: only its subtitles' white
    assert held == []


def test_compare_off_finds_brighter_sdrs_programs(player, monkeypatch):
    """Compare (B) shows SDR video As SDR, so mpv gets the Windows white meanwhile; the plugins are off and
    their programs are Brighter SDR's. Compare off: Auto Restore is decided before the display sends
    Brighter's white again, so the warm-up's white is the plugins' own throughout and nothing is warmed
    again (a stale white asked for a needless job)."""
    from dataclasses import replace
    from test_auto_choices import change

    class WhiteWarmup(Warmup):
        def ready(self, job):
            return self.white == 250.0          # only Brighter SDR's programs are cached

        def request(self, job=None, prewarm=None, behind=False):
            self.requested.append(job)
    window = player
    window.rca_warmup = WhiteWarmup()
    window.rca_warmup.white = 250.0
    window.display.setup = replace(window.display.setup, sdr_mode='brighter', sdr_white=250)
    rca_running(window)
    window.loaded = True
    window.display.info = replace(TEST_TV, hdr_enabled=True, advanced_color=True, sdr_white_nits=160.0)
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda self: True), raising=False)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    change(window, 'video-params', {**window.video_params, 'gamma': 'bt.1886', 'primaries': 'bt.709'})
    window.display.apply()
    assert 'rca' in window.active_shaders and window.props['hdr-reference-white'] == 250
    window.compare.click()
    assert window.compare.isChecked() and window.props['hdr-reference-white'] == 160    # the original, As SDR
    window.rca_warmup.requested.clear()
    window.compare.click()
    assert window.props['hdr-reference-white'] == 250
    assert 'rca' in window.active_shaders and window.rca_warmup.requested == [], (
        window.artifact_status, window._rca_hold, window.rca_warmup.requested, window.rca_warmup.white)
    assert window.rca_warmup.white == 250.0


def test_a_job_the_player_waits_for_goes_before_an_ahead_job(warmup, tmp_path):
    w = warmup()
    job = ahead()
    w.request(prewarm=(job,))
    assert w.current == job
    other = (VideoFormat(1920, 1080, 8), (('fmt', 'nv12'),) + shader_warmup.SDR)
    w.request(other, prewarm=())
    assert w.current == other and w.queue[0] == job        # back in the queue, after it


def test_an_ahead_job_runs_at_idle_priority(warmup, monkeypatch):
    """On the CPU and the GPU: below normal, an ahead job idle."""
    calls, gpu = [], []
    kernel = types.SimpleNamespace(OpenProcess=lambda *a: 7, SetPriorityClass=lambda h, c: calls.append(c),
                                   CloseHandle=lambda h: None)
    gdi = types.SimpleNamespace(D3DKMTSetProcessSchedulingPriorityClass=lambda h, c: gpu.append((h.value, c)) or 0)
    monkeypatch.setattr(shader_warmup, 'ctypes', types.SimpleNamespace(
        windll=types.SimpleNamespace(kernel32=kernel, gdi32=gdi), c_void_p=shader_warmup.ctypes.c_void_p))
    monkeypatch.setattr(shader_warmup.os, 'name', 'nt')
    w = warmup()
    w.request(JOB, prewarm=())
    w._lower_priority()
    w._lower_gpu_priority()
    w.stop()
    w = warmup()
    w.request(prewarm=(ahead(),))
    w._lower_priority()
    w._lower_gpu_priority()
    assert calls == [shader_warmup.BELOW_NORMAL_PRIORITY_CLASS, shader_warmup.IDLE_PRIORITY_CLASS]
    assert gpu == [(7, shader_warmup.GPU_BELOW_NORMAL), (7, shader_warmup.GPU_IDLE)]


def test_a_refused_gpu_class_is_tried_again_at_each_poll_until_taken(warmup, monkeypatch):
    answers, gpu = [-1073741811, 0], []        # STATUS_INVALID_PARAMETER, then taken
    kernel = types.SimpleNamespace(OpenProcess=lambda *a: 7, SetPriorityClass=lambda h, c: None,
                                   CloseHandle=lambda h: None)
    gdi = types.SimpleNamespace(D3DKMTSetProcessSchedulingPriorityClass=lambda h, c: gpu.append(c) or answers.pop(0))
    monkeypatch.setattr(shader_warmup, 'ctypes', types.SimpleNamespace(
        windll=types.SimpleNamespace(kernel32=kernel, gdi32=gdi), c_void_p=shader_warmup.ctypes.c_void_p))
    monkeypatch.setattr(shader_warmup.os, 'name', 'nt')
    w = warmup()
    w.request(JOB, prewarm=())
    w._lower_gpu_priority()
    assert w.gpu_class_status
    w.started = time.monotonic()      # loaded: the poll is within its job's time
    w.backend.connected = True
    w._poll()
    w._poll()
    assert w.gpu_class_status == 0 and gpu == [shader_warmup.GPU_BELOW_NORMAL] * 2


# ---------------------------------------------------------------- when the player asks for it
class Warmup(FakeWarmup):
    def __init__(self):
        super().__init__()
        self.busy, self.queue, self.asked = False, [], []

    def request(self, job=None, prewarm=None, behind=False):
        super().request(job, prewarm, behind)
        if any(isinstance(cls, shader_warmup.AheadClass) for cls, _ in prewarm or ()):
            self.asked.append((job, prewarm, behind))       # the HDR output's (the player asks for others too)


@pytest.fixture
def d3d11(player, monkeypatch):
    """A player on Direct3D 11 with Auto Restore running for an SDR video on a TV with Windows HDR off."""
    from test_auto_choices import change
    window = player
    window.rca_warmup = Warmup()
    rca_running(window)
    window.loaded = True
    change(window, 'video-params', {**window.video_params, 'gamma': 'bt.1886', 'primaries': 'bt.709'})
    assert window.display.kind() == 'sdr' and {'rca', 'pmp'} <= window.active_shaders
    window.display.info = TEST_TV
    monkeypatch.setattr(type(window), 'render_api', lambda self: 'd3d11')
    monkeypatch.setattr(type(window), 'gpu_fit_auto', lambda self: False)
    window.rca_warmup.warm = False          # nothing cached for the HDR output
    return window


def test_the_hdr_output_of_what_runs_is_asked_for_behind_the_rest(d3d11):
    window, warm = d3d11, d3d11.rca_warmup
    jobs = window._hdr_ahead_jobs()
    # Each plugin that runs: Restore, Deband after it, Double, Chroma (with Double's variant)
    assert {'rca', 'pmp', 'double', 'chroma'} <= window.active_shaders
    each = [window._rca_job(), window._deband_auto_job(), window._doubler_job(window.doubler_model),
            *window._chroma_warm_jobs]
    assert [(cls.job, src) for cls, src in jobs] == each * 2
    # The HDR output's target with the SDR white the video's hooks get there (the Windows one, 160), then
    # its first frames' (the monitor's black of Windows HDR off, 0.01 nits)
    hdr = shader_warmup.target(HDR_TARGET, 'd3d11')
    first = shader_warmup.target({**HDR_TARGET, 'min-luma': 0.01}, 'd3d11')
    assert all(isinstance(cls, shader_warmup.AheadClass)
               and cls.target == shader_warmup.with_white(hdr if i < len(each) else first, src, 160)
               and ('white', 160.0) in cls.target
               and '--target-trc=pq' in cls.arguments and '--hdr-reference-white=160' in cls.arguments
               and cls.arguments[-1] == ('--target-contrast=inf' if i < len(each) else '--target-contrast=100000')
               for i, (cls, src) in enumerate(jobs))
    window._hdr_ahead()
    assert warm.asked[-1] == (None, jobs, True)
    # Cached already: nothing asked
    warm.asked.clear()
    warm.warm = True
    window._hdr_ahead()
    assert warm.asked == []


def test_the_hdr_outputs_jobs_have_the_players_hook_formats(d3d11, monkeypatch):
    """The hook formats are part of each program: the ahead jobs get them, and the peak detection on the GPU,
    as the player's own warm-ups do (with_hook_formats_arguments), else they compile programs the player's mpv
    never loads (each differing in an image's format, measured). No hook formats while a shader of the user's
    runs, as for the player's."""
    from luxacris.config import COMPACT_HOOKS_OPTION, PEAK_ON_GPU_OPTION
    window = d3d11
    monkeypatch.setattr(type(window), '_hook_formats_carried', lambda self: True)
    monkeypatch.setattr(type(window), '_peak_on_gpu_carried', lambda self: True)

    def opts(args):
        found = [arg for arg in args if arg.startswith('--libplacebo-opts=')]
        assert len(found) <= 1, found               # one value: a second would replace the first
        return found[0].split('=', 1)[1].split(',') if found else []

    for yours in (False, True):
        monkeypatch.setattr(window.your_shaders, 'kinds', lambda: {'custom'} if yours else set())
        jobs, own = window._hdr_ahead_jobs(), opts(window.warmup_job_arguments())
        assert (COMPACT_HOOKS_OPTION in own) is not yours and PEAK_ON_GPU_OPTION in own, (yours, own)
        assert jobs and all(opts(cls.arguments) == own and '--target-trc=pq' in cls.arguments
                            for cls, _ in jobs), (yours, jobs)


def test_ahead_jobs_of_another_picture_leave_at_a_change(d3d11, monkeypatch):
    """Ahead jobs wait behind every other job: when the picture changes before they run (here a shader of the
    user's turned on, so the player's picture no longer has the hook formats they were asked with), the ones
    asked for leave unrecorded (RcaWarmup.drop_ahead) and this picture's are asked for later. Their record is
    keyed without the hook formats: run, they would count as warm for the HDR output. Jobs still this
    picture's stay, queued or running."""
    window, warm = d3d11, d3d11.rca_warmup
    monkeypatch.setattr(type(window), '_hook_formats_carried', lambda self: True)
    yours = []
    monkeypatch.setattr(window.your_shaders, 'kinds', lambda: set(yours))
    window.apply_picture()                  # what runs, as the picture has it
    jobs = window._hdr_ahead_jobs()
    assert len(jobs) > 1
    warm.current, warm.queue = jobs[0], list(jobs[1:])
    window.apply_picture()
    assert getattr(warm, 'dropped', 0) == 0
    yours.append('custom')
    window.apply_picture()
    assert warm.dropped == 1
    # Only queued, or only running: they leave too; nothing asked for, nothing to drop
    for current, queue in ((None, list(jobs)), (jobs[0], [])):
        dropped = warm.dropped
        warm.current, warm.queue, yours[:] = current, queue, []
        window.apply_picture()
        assert warm.dropped == dropped
        yours.append('custom')
        window.apply_picture()
        assert warm.dropped == dropped + 1, (current, queue)
    warm.current, warm.queue = None, []
    window.apply_picture()
    assert warm.dropped == 3
    # One plugin leaves (Deband off): its jobs are no longer this picture's, though the others' still are
    assert any(isinstance(cls.job, shader_warmup.DebandClass) for cls, _ in jobs)
    warm.current, warm.queue, yours[:] = None, list(jobs), []
    window.deband.setChecked(False)
    window.apply_picture()
    assert set(window._hdr_ahead_jobs()) & set(jobs) and warm.dropped > 3


def test_the_hdr_output_waits_for_the_other_warm_ups_and_fit(d3d11, monkeypatch):
    window, warm = d3d11, d3d11.rca_warmup
    window._hdr_ahead_later()
    assert window._hdr_ahead_timer.isActive() and window._hdr_ahead_timer.interval() == window.HDR_AHEAD_MS
    warm.busy = True
    window._hdr_ahead()
    assert warm.asked == [] and window._hdr_ahead_timer.interval() == window.HDR_AHEAD_RETRY_MS
    warm.busy, warm.queue = False, [object()]
    window._hdr_ahead()
    assert warm.asked == []
    warm.queue = []
    monkeypatch.setattr(type(window), 'gpu_fit_auto', lambda self: True)
    window.tier_cost = None                  # Fit to this GPU still measures this video's chain
    window._hdr_ahead()
    assert warm.asked == []
    window.tier_cost = object()
    window._hdr_ahead()
    assert warm.asked and warm.asked[-1][2] is True
    # A first reading that does not come holds it for HDR_AHEAD_FIT_MS only
    warm.asked.clear()
    window.tier_cost = None
    window._hdr_ahead_later(restart=True)    # a new video
    window._hdr_ahead()
    assert warm.asked == []
    window._hdr_ahead_fit_since -= window.HDR_AHEAD_FIT_MS / 1000
    window._hdr_ahead()
    assert warm.asked and warm.asked[-1][2] is True


@pytest.mark.parametrize('why', ['vulkan', 'hdr on', 'compare', 'not loaded', 'restore off', 'pq'])
def test_nothing_is_asked_where_it_would_not_help(d3d11, monkeypatch, why):
    from dataclasses import replace
    window = d3d11
    if why == 'vulkan':
        monkeypatch.setattr(type(window), 'render_api', lambda self: 'vulkan')
    elif why == 'hdr on':
        window.display.info = replace(TEST_TV, hdr_enabled=True)
    elif why == 'compare':
        window.compare.setChecked(True)
    elif why == 'not loaded':
        window.loaded = False
    elif why == 'pq':                       # its hooks are the same programs on the HDR output
        from test_auto_choices import change
        change(window, 'video-params', {**window.video_params, 'gamma': 'pq', 'primaries': 'bt.2020'})
        assert window.display.kind() == 'hdr'
    else:
        window.active_shaders = set()
    assert window._hdr_ahead_jobs() == ()
    window._hdr_ahead()
    assert window.rca_warmup.asked == []


def test_a_video_starts_the_wait_again(d3d11):
    """file-loaded starts HDR_AHEAD_MS afresh: the HDR output is never warmed while a film starts."""
    window = d3d11
    window._hdr_ahead_later()
    timer = window._hdr_ahead_timer
    timer.start(5)
    window._hdr_ahead_later()                # a picture change while a check is due: it stays due
    assert timer.isActive() and timer.interval() == 5
    window._event({'event': 'file-loaded'})
    assert timer.isActive() and timer.interval() == window.HDR_AHEAD_MS
    assert window.rca_warmup.dropped == 1    # the last video's ahead jobs never run while this one starts


def test_a_new_video_drops_the_ahead_jobs(warmup, tmp_path):
    """RcaWarmup.drop_ahead (file-loaded): the queued AheadClass jobs leave, a running one quits unrecorded
    (it is not tried, so a later request runs it), the player's own jobs stay."""
    w = warmup()
    job, other = ahead(), (VideoFormat(1920, 1080, 8), (('fmt', 'nv12'),) + shader_warmup.SDR)
    later = ahead(job=(VideoFormat(3840, 2160, 10), JOB[1]))
    w.request(prewarm=(job, other, later))
    assert w.current == job and w.queue == [other, later]
    w.drop_ahead()
    QApplication.processEvents()
    assert w.queue == [] and w.current == other         # the player's own job runs next
    assert not w.ready(job) and not w.ready(later) and w.results == []


def test_an_ahead_crash_ends_only_the_ahead_jobs(warmup, tmp_path):
    """An AheadClass job's mpv crashes: it and the queued ahead jobs fail (NO_MPV), the player's own jobs
    go on, and it does not count toward CRASHES (which would end the session's warm-ups)."""
    w = warmup()
    job, later = ahead(), ahead(job=(VideoFormat(3840, 2160, 10), JOB[1]))
    other = (VideoFormat(1920, 1080, 8), (('fmt', 'nv12'),) + shader_warmup.SDR)
    w.crashes = shader_warmup.CRASHES - 1          # one more of the player's own would end the session
    w.request(prewarm=(job, other, later))
    FakeMpv.instances[-1].ready.emit()
    w._mpv_failed('crashed')
    QApplication.processEvents()
    assert (job, False) in w.results and (later, False) in w.results
    # Not counted, and the session's own job runs
    assert w.crashes == shader_warmup.CRASHES - 1 and w.current == other and w.queue == []


# ---------------------------------------------------------------- the real GPU (Direct3D 11)
CODE = re.compile(r'libplacebo\] (\[\s*\d+\].*)$')    # a numbered line of a program's GLSL


def blocks(text):
    """[[label, translated, loaded, GLSL lines]] per program the log shows mpv's libplacebo creating: its GLSL
    ('... shader source:' then numbered lines, at debug level), then 'translating HLSL to DXBC' when FXC ran
    for it, or 'cache_load_obj' when its DXBC came from the cache. label: 'RCA' (Restore), 'PMP' (Deband) or
    ''. mpv's log interleaves its threads: another module's line inside a dump does not end it."""
    out, code = [], False
    for line in text.splitlines():
        if '[vo/gpu-next' not in line:
            continue
        if line.endswith('shader source:'):      # not an HLSL dump's ('... HLSL source:')
            out.append(['', False, False, []])
            code = True
            continue
        found = CODE.search(line) if code else None
        if found:
            out[-1][3].append(found.group(1))
            if not out[-1][0] and re.search(r'\bRCA_\w+', line):
                out[-1][0] = 'RCA'
            elif not out[-1][0] and re.search(r'\bPMP_\w+', line):
                out[-1][0] = 'PMP'
            continue
        code = False
        if out and 'translating HLSL to DXBC' in line:
            out[-1][1] = True
        elif out and 'cache_load_obj' in line:
            out[-1][2] = True
    return out


def programs(text):
    """[(label, translated, loaded)] per program (blocks)."""
    return [tuple(p[:3]) for p in blocks(text)]


def hook_texts(text):
    """The GLSL texts of the log's Restore and Deband programs."""
    return {'\n'.join(p[3]) for p in blocks(text) if p[0]}


def test_programs_reads_the_log():
    text = '\n'.join([
        '[  1.0][d][vo/gpu-next/libplacebo] compute shader source:',
        '[  1.0][d][vo/gpu-next/libplacebo] [ 66] #define RCA_FA _8 ',
        '[  1.4][v][vo/gpu-next/libplacebo] Spent 373.660 ms translating HLSL to DXBC (slow!)',
        '[  1.4][d][vo/gpu-next/libplacebo] compute shader HLSL source:',
        '[  1.4][d][vo/gpu-next/libplacebo] [  1] cbuffer _1 {',
        '[  1.4][d][vo/gpu-next] cache_save_obj: key(7ed8a78dd89fe4dd), size(21945), save time(1.091 ms)',
        '[  2.0][d][vo/gpu-next/libplacebo] compute shader source:',
        '[  2.0][d][vo/gpu-next/libplacebo] [  9] #define PMP_B0 _3 ',
        '[  2.0][d][vo/gpu-next] cache_load_obj: key(1177ec2bd4cab3d6), size(6077), load time(0.4 ms)',
        '[  3.0][d][vo/gpu-next/libplacebo] fragment shader source:',
        '[  3.0][d][vo/gpu-next/libplacebo] [  1] void main() {',
        '[  3.0][d][vo/gpu-next/libplacebo] Spent 1.2 ms translating HLSL to DXBC'])
    assert programs(text) == [('RCA', True, False), ('PMP', False, True), ('', True, False)]
    assert hook_texts(text) == {'[ 66] #define RCA_FA _8 ', '[  9] #define PMP_B0 _3 '}


def test_programs_reads_across_another_threads_line():
    """mpv's log interleaves its threads: a line of another module inside a shader dump does not end it."""
    text = '\n'.join([
        '[  1.0][d][vo/gpu-next/libplacebo] compute shader source:',
        '[  1.0][d][vo/gpu-next/libplacebo] [  1] #version 450',
        '[  1.0][v][cplayer] Set property: pause=no',
        '[  1.0][d][vo/gpu-next/libplacebo] [ 66] #define RCA_FA _8 ',
        '[  1.0][d][vo/gpu-next] cache_load_obj: key(1177ec2bd4cab3d6), size(6077), load time(0.4 ms)'])
    assert programs(text) == [('RCA', False, True)]
    assert hook_texts(text) == {'[  1] #version 450\n[ 66] #define RCA_FA _8 '}


@pytest.mark.integration
@pytest.mark.serial                     # counts FXC translations
@pytest.mark.skipif(os.environ.get('LUXACRIS_GPU_API', '').lower() != 'd3d11', reason='Direct3D 11 only: LUXACRIS_GPU_API=d3d11')
def test_hdr_ahead_serves_the_hdr_output(tmp_path, monkeypatch):
    """The real warm-up, in a private shader cache, on a TV with Windows HDR off (its DisplayInfo): an SDR
    clip plays with Restore and Deband for compressed video; the player warms their programs for the HDR
    output ahead (its own timer, display_output.hdr_ahead). Then a player of the same clip on that display
    with Windows HDR on (its DisplayInfo; the output target it gives, as options) loads every Restore and
    Deband program from the cache (cache_load_obj), translates none of them HLSL to DXBC, and each is one an
    ahead job compiled, the same GLSL (libplacebo keys a cached program by its text; the warm-up mpvs log
    too). With build 20261114 they are also the SDR output's programs, so the cache alone does not show
    what the ahead jobs serve; the text does."""
    from dataclasses import replace
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    import luxacris.backend
    from luxacris import display_integration, display_probe
    from test_hdr_first_frames_mpv import encode
    from test_display_output_mpv import make_clip
    app = QApplication.instance() or QApplication([])
    cache = tmp_path / 'gpu'
    monkeypatch.setenv('LUXACRIS_TEST_GPU_CACHE', str(cache))
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', cache)
    for name in ('PREWARM', 'DEBAND_SIZES', 'DENOISE_SIZES'):
        monkeypatch.setattr(shader_warmup, name, ())
    monkeypatch.setattr(PlayerWindow, 'HDR_AHEAD_MS', 500)
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: TEST_TV)
    raw = tmp_path / 'ramp.y4m'
    make_clip(raw, seconds=4)
    clip = encode(raw, tmp_path / 'sdr.mkv', 'colorprim=bt709:transfer=bt709:colormatrix=bt709:log-level=error',
                  '--vf=format=fmt=yuv420p:colormatrix=bt.709:primaries=bt.709:gamma=bt.1886')

    def wait(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        return condition()

    settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
    for key, value in (('autoDefaults', True), ('restorer', 'Restore · compressed video'),
                       ('debander', 'Deband · compressed video'), ('artifacts', True), ('deband', True),
                       ('rescale', False)):
        settings.setValue(key, value)
    settings.sync()
    original = PlayerWindow.mpv_arguments
    level = '--msg-level=all=v,vo/gpu-next=debug,vo/gpu-next/libplacebo=debug'

    def player(log):
        monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*original(self), f'--log-file={log}', level])
        window = PlayerWindow(str(clip), settings=settings)
        window.show()
        assert wait(lambda: window.backend.connected, 20)
        window.backend.set('loop-file', 'inf')
        window.enable_rca_warmup(delay_ms=0)
        return window

    # Windows HDR off: the video's own programs, then the HDR output's, ahead; each mpv logs (the player's own
    # --log-file comes after this one)
    renderer, warm_logs = luxacris.backend.renderer_arguments, []

    def logged(*args, **kwargs):
        warm_logs.append(tmp_path / f'warm-{len(warm_logs) + 1}.log')
        return [*renderer(*args, **kwargs), f'--log-file={warm_logs[-1]}', level]
    monkeypatch.setattr(luxacris.backend, 'renderer_arguments', logged)
    window = player(tmp_path / 'sdr.log')
    results = []

    def ahead():
        return [r for r in results if isinstance(r[0][0], shader_warmup.AheadClass)]
    try:
        warm = window.rca_warmup
        warm.done.connect(lambda job, ok, why: results.append((job, ok, why, time.monotonic())))
        assert wait(lambda: {'rca', 'pmp'} <= window.active_shaders, 2 * shader_warmup.TIMEOUT), window.artifact_status
        start = time.monotonic()

        def state():
            return dict(results=results, busy=warm.busy, current=warm.current, queue=warm.queue,
                        fit=(window.gpu_fit_auto(), window.tier_cost, window._tier_tracked()),
                        jobs=window._hdr_ahead_jobs(), api=window.render_api(),
                        timer=window._hdr_ahead_timer and window._hdr_ahead_timer.isActive(),
                        kind=window.display.kind(), info=window.display.info)
        started = (lambda: ahead() or (warm.current is not None
                                       and isinstance(warm.current[0], shader_warmup.AheadClass)))
        if not wait(started, shader_warmup.TIMEOUT):
            pytest.fail(f'no ahead job started: {state()!r}')
        # Restore's and Deband's, for the HDR output and for its first frames (the monitor's black of HDR off)
        assert wait(lambda: len(ahead()) >= 4 and not warm.busy, 4 * shader_warmup.TIMEOUT), state()
        assert all(ok for _, ok, _, _ in ahead()), ahead()
        jobs = [(cls.job, src) for (cls, src), *_ in ahead()]
        assert window._rca_job() in jobs and window._deband_auto_job() in jobs
        cost = max(r[3] for r in ahead()) - start
    finally:
        window.close()
        app.processEvents()
        monkeypatch.setattr(luxacris.backend, 'renderer_arguments', renderer)
    # The ahead jobs' programs: those of the warm-up mpvs with the HDR output's transfer on their command line
    warmed = set()
    for log in warm_logs:
        text = log.read_text(encoding='utf-8', errors='replace') if log.is_file() else ''
        line = re.search(r'Command line options: (.*)$', text, re.M)
        if line and "'--target-trc=pq'" in line.group(1):
            warmed |= hook_texts(text)
    assert warmed, warm_logs
    # Windows HDR on: the target it gives (PQ, BT.2020, the calibration's peak) and the player's options for it
    on = replace(TEST_TV, hdr_enabled=True, advanced_color=True, sdr_white_nits=160.0)
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: on)
    forced = {'target-colorspace-hint': 'yes', 'target-trc': 'pq', 'target-prim': 'bt.2020', 'target-peak': 1000}

    def properties(*args, real=display_output.display_properties, **kwargs):
        return {**real(*args, **kwargs), **forced}
    monkeypatch.setattr(display_output, 'display_properties', properties)
    monkeypatch.setattr(display_integration, 'display_properties', properties)
    # The HDR output (off screen, target-contrast at auto: the black Windows HDR gives, 1e-06), then the
    # switch's first frames (the monitor's black of Windows HDR off, 0.01 nits on such a TV)
    for name, extra, expected in (('hdr', {}, HDR_TARGET),
                                  ('first', {'target-contrast': 100000}, {**HDR_TARGET, 'min-luma': 0.01})):
        forced.update(extra)
        log = tmp_path / f'{name}.log'
        window = player(log)
        try:
            assert wait(lambda: {'rca', 'pmp'} <= window.active_shaders, 60), window.artifact_status
            assert wait(lambda: shader_warmup.target(window.target_params, 'd3d11')
                        == shader_warmup.target(expected, 'd3d11'), 30), window.target_params
            end = time.monotonic() + 8
            wait(lambda: time.monotonic() > end, 10)
        finally:
            window.close()
            app.processEvents()
        text = log.read_text(encoding='utf-8', errors='replace')
        made, texts = programs(text), hook_texts(text)
        hooks = [p for p in made if p[0]]
        print(f'hdr ahead: warm-up {cost:.1f} s for {len(ahead())} jobs; {name} player: {len(hooks)} hook programs '
              f'({sum(p[2] for p in hooks)} from the cache, {sum(p[1] for p in hooks)} translated, '
              f'{len(texts & warmed)} of {len(texts)} distinct an ahead job\'s), '
              f'{sum(p[1] for p in made if not p[0])} of libplacebo\'s own translated')
        assert {p[0] for p in hooks} == {'RCA', 'PMP'}, (name, made)
        assert not any(p[1] for p in hooks) and all(p[2] for p in hooks), (name, hooks)
        assert texts <= warmed, (name, len(texts - warmed), len(texts))
