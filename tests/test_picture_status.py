# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""What runs for this video (design 10, UX-B): picture_status with fakes, the
Post-processing values of both players and the Local Player's I overlay."""
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from luxacris import picture_status as ps
from luxacris.picture_status import INDENT, Scaling
from test_local_player import no_display_probe  # noqa: F401 (autouse: no monitor, no real file dialog)


def osd(w, h, ml=0, mr=0, mt=0, mb=0):
    return {'w': w, 'h': h, 'ml': ml, 'mr': mr, 'mt': mt, 'mb': mb, 'aspect': w / h, 'par': 1.0}


# ---------------------------------------------------------------- pure decisions

def test_rendered_and_source_rectangles():
    assert ps.video_rect(osd(1280, 360, ml=320, mr=320)) == (640, 360)          # pillarbox
    assert ps.video_rect(osd(640, 360, -320, -320, -180, -180)) == (1280, 720)   # zoomed past the window
    assert ps.video_rect(None) is None and ps.video_rect({'w': 0, 'h': 0}) is None
    params = {'w': 3840, 'h': 2160}
    assert ps.source_rect(params) == (3840, 2160)
    assert ps.source_rect(params, [3840, 1600]) == (3840, 1600)                  # video-crop
    assert ps.source_rect(params, [None, None]) == (3840, 2160)
    assert ps.source_rect({**params, 'rotate': 90}) == (2160, 3840)
    assert ps.source_rect({}) is None and ps.scaling(params, None, None) is None


def test_scaling_direction_and_the_downscale_range():
    up = Scaling((1920, 1080), (3840, 2160))
    assert up.up and not up.down and not up.none and up.text() == '1920×1080 → 3840×2160'
    same = Scaling((3840, 2160), (3840, 2160))
    assert same.none and not same.up and not same.down and same.text() == '3840×2160 shown 1:1'
    down = Scaling((3840, 2160), (2560, 1440))
    assert down.down and down.downscale_range
    assert not Scaling((640, 360), (480, 360)).downscale_range                     # one axis (a 4:3 override)
    assert not Scaling((3840, 2160), (480, 270)).downscale_range                   # below 1/7
    # One axis shrinks, the other grows: libplacebo's dscale does both (verified in mpv), so it counts
    # as downscaling only.
    mixed = Scaling((640, 360), (533, 400))
    assert mixed.down and not mixed.up and mixed.mixed and mixed.stretched and not mixed.downscale_range
    assert not Scaling((640, 360), (480, 360)).mixed and Scaling((640, 360), (480, 360)).stretched
    assert not down.stretched and not up.mixed


def test_upscaling_stage():
    up, same = Scaling((1920, 1080), (3840, 2160)), Scaling((3840, 2160), (3840, 2160))
    assert ps.upscaling(None, True) == (None, '', '')   # no video: no guess
    assert ps.upscaling(up, True) == (True, 'Double', '1920×1080 → 3840×2160 · Double 2×')
    # Upscale not loaded (None): Lanczos, mpv's scale with Rescale on
    small = Scaling((1920, 1080), (2560, 1440))
    assert ps.upscaling(small, True, upscale=None) == (True, 'Lanczos', '1920×1080 → 2560×1440 · Lanczos')
    assert ps.upscaling(small, True, upscale='') == (True, 'Upscale', '1920×1080 → 2560×1440 · Upscale')
    assert ps.upscaling(up, False) == (False, 'bilinear', '1920×1080 → 3840×2160 · bilinear')     # Rescale off
    assert ps.upscaling(same, True) == (False, 'Not needed (1:1)', '')
    assert ps.upscaling(Scaling((3840, 2160), (2560, 1440)), True).value == 'Not needed'
    # the enlarged axis of a mixed case is mpv's dscale, not the picked upscaler
    assert ps.upscaling(Scaling((640, 360), (533, 400)), True) == (False, 'Mitchell · stretched one way', '')


def test_downscaling_stage():
    down = Scaling((3840, 2160), (2560, 1440))
    assert ps.downscaling(None, True, True) == (None, '', '')
    assert ps.downscaling(down, True, True) == (True, 'Downscale', '3840×2160 → 2560×1440 · Downscale')
    # mpv's dscale runs instead, and the line (and the Rescale row) says why in the user's words
    assert ps.downscaling(down, True, False, failed=True) == (
        False, 'Mitchell', '3840×2160 → 2560×1440 · Mitchell · Downscale failed on this GPU')
    assert ps.rescale(down, True, downscaler=False, down_failed=True).value == 'On · Mitchell (Downscale failed on this GPU)'
    assert ps.rescale(Scaling((640, 360), (480, 360)), True).value == 'On · Mitchell (stretched one way)'
    assert ps.downscaling(Scaling((640, 360), (533, 400)), True, True) == (
        False, 'Mitchell', '640×360 → 533×400 · Mitchell · stretched one way')
    assert ps.rescale(Scaling((3840, 2160), (480, 270)), True).value == 'On · Mitchell (very small picture)'
    assert ps.downscaling(down, False, False) == (False, 'Mitchell', '3840×2160 → 2560×1440 · Mitchell')
    assert ps.downscaling(Scaling((3840, 2160), (3840, 2160)), True, True).value == 'Not needed (1:1)'
    assert ps.downscaling(Scaling((1920, 1080), (3840, 2160)), True, True).value == 'Not needed'


def test_a_reason_keeps_its_short_form_copied_and_pickled():
    import copy
    import pickle
    reason = ps.Reason('the whole reason', 'in short')
    for kept in (copy.copy(reason), copy.deepcopy(reason), pickle.loads(pickle.dumps(reason))):
        assert (type(kept), kept, kept.short) == (ps.Reason, 'the whole reason', 'in short')
    assert ps.Reason('short already').short == 'short already'


def test_sharpening_says_its_strength_or_why_it_is_off():
    assert ps.sharpening(True, True, 'medium') == (True, 'Medium', 'Medium · at output size, SDR signal')
    assert ps.sharpening(True, True, 'medium', 'stream', auto=True, trc='pq') == (
        True, 'Auto · Medium', 'Medium · auto, stream · at output size, PQ signal')
    # A PQ source on a PQ output runs Sharpen's HDR amount, and the row and the line say so.
    assert ps.sharpening(True, True, 'medium', 'stream', auto=True, trc='pq', hdr=True) == (
        True, 'Auto · Medium · HDR amount', 'Medium · HDR amount · auto, stream · at output size, PQ signal')
    assert ps.sharpening(True, True, None, 'high-quality source, left as mastered', auto=True, hdr=True).value == (
        'Auto · off')
    assert ps.sharpening(True, True, None, 'high-quality source, left as mastered', auto=True) == (
        False, 'Auto · off', 'off · high-quality source, left as mastered')
    # a cause that is no choice of Auto's says itself, Auto chosen or not
    for auto in (False, True):
        assert ps.sharpening(True, True, None, 'linear-light output', auto=auto).value == 'Off · linear-light output'
        assert ps.sharpening(True, True, None, 'too slow on this GPU', auto=auto).value == 'Off · too slow on this GPU'
        assert ps.sharpening(True, True, None, 'shader could not be written: disk full', auto=auto) == (
            False, 'Off · shader could not be written', 'off · shader could not be written: disk full')
        assert ps.sharpening(True, True, None, 'shader failed on this GPU', auto=auto).value == 'Off · failed on this GPU'
    assert ps.sharpening(True, False).active is None and ps.sharpening(False, True).active is False


def test_pixel_layouts_and_chroma():
    assert ps.pixel_layout('yuv420p') == (8, '4:2:0') and ps.pixel_layout('yuv420p10le') == (10, '4:2:0')
    assert ps.pixel_layout('p010') == (10, '4:2:0') and ps.pixel_layout('nv12') == (8, '4:2:0')
    assert ps.pixel_layout('yuv422p10') == (10, '4:2:2') and ps.pixel_layout('yuv444p12') == (12, '4:4:4')
    assert ps.pixel_layout('gbrp10') == (10, None) and ps.pixel_layout('rgb24') == (8, None)
    assert ps.pixel_layout('d3d11') == (None, None) and ps.pixel_layout(None) == (None, None)
    assert ps.chroma_line('p010', 'ewa_lanczossharp') == '4:2:0 → 4:4:4 · Lanczos'
    assert ps.chroma_line('yuv422p', 'bilinear') == '4:2:2 → 4:4:4 · bilinear'
    assert ps.chroma_line('yuv444p', 'bilinear') == '' and ps.chroma_line('rgb24', 'bilinear') == ''


def test_input_output_and_refresh_text():
    params = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'd3d11', 'hw-pixelformat': 'p010'}
    track = {'demux-fps': 23.976023976}
    assert ps.input_line(params, track, 'HEVC Main 10', 'MKV', 'd3d11va') == (
        'Input: MKV · HEVC Main 10 · 3840×2160 · 23.976 fps · 10-bit 4:2:0 · hardware decoding')
    assert ps.input_line({'w': 720, 'h': 480, 'dw': 853, 'dh': 480, 'pixelformat': 'yuv420p'}, {}, hwdec='no') == (
        'Input: 720×480 (shown 853×480) · 8-bit 4:2:0 · software decoding')
    sdr = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0, 'colorlevels': 'full'}
    assert ps.output_line('SDR · tone-mapped', sdr, 'rgba8') == (
        'Output: SDR · tone-mapped · BT.1886 · BT.709 · 8-bit · full range (0–255)')
    pq = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1100.0, 'colorlevels': 'full'}
    assert ps.output_line('HDR10 · PQ BT.2020', pq, 'rgb10a2') == (
        'Output: HDR10 · PQ BT.2020 · 1100 nits · 10-bit · full range (0–255)')
    assert ps.output_line('No video', None) == 'Output: No video'
    assert ps.refresh_text(119.88) == '119.88 Hz' and ps.refresh_text(None) == ''
    assert ps.refresh_text(60, '23.976 Hz') == '23.976 Hz (matched)'
    assert [ps.swapchain_label(name) for name in ('rgba8', 'bgra8', 'rgb10a2', 'rgba16f', 'rgba16hf', 'fbo', '')] == [
        '8-bit', '8-bit', '10-bit', '16-bit float', '16-bit float', '', '']


def test_output_line_names_the_depth_the_display_gets():
    """An 8-bit desktop behind a 10-bit swapchain (both APIs pick rgb10a2 for SDR): the
    picture reaches the display at 8 bits (libplacebo and Dither quantise to them), so the
    line says so and names the swapchain. A deeper or unknown display, a float or unknown
    format keep the format's label."""
    sdr = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'full'}
    assert ps.output_line('SDR · BT.709', sdr, 'rgb10a2', 8) == (
        'Output: SDR · BT.1886 · BT.709 · 8-bit (10-bit swapchain) · full range (0–255)')
    assert [ps.depth_label(name, depth) for name, depth in (
        ('rgb10a2', 10), ('rgb10a2', None), ('rgba8', 8), ('rgba8', 6), ('rgba16hf', 8), ('fbo', 8), ('', 8),
        ('rgb10a2', True))] == [
        '10-bit', '10-bit', '8-bit', '6-bit (8-bit swapchain)', '16-bit float', '', '', '10-bit']


def test_long_lines_continue_indented():
    assert ps.fit('Short · line') == ['Short · line']
    line = INDENT + 'Display: HDMI TV · HDR on · 1000 nits peak · true black · calibrated · 23.976 Hz (matched)'
    parts = ps.fit(line)
    assert len(parts) == 2 and all(len(part) <= ps.WIDTH for part in parts)
    # continued two steps deeper than the line, so it does not read as a line of its own section
    assert parts[0].startswith(INDENT + 'Display: ') and parts[1].startswith(INDENT * 3) and parts[1][12] != ' '
    assert ' · '.join(part.strip() for part in parts) == line.strip()           # split at a separator, nothing lost
    words = ps.fit(' '.join(['word'] * 20), width=40)                             # no separator: at spaces
    assert all(len(part) <= 40 for part in words) and len(words) == 3
    assert ' '.join(part.strip() for part in words) == ' '.join(['word'] * 20)
    assert ps.fit('x' * 90) == ['x' * 90]                                        # one word: left whole


def test_tone_line():
    hdr = {'gamma': 'pq', 'max-cll': 800.0, 'max-luma': 1000.0}
    sdr_target = {'gamma': 'bt.1886', 'max-luma': 203.0}
    assert ps.tone_line({'gamma': 'bt.1886'}, sdr_target, 'player', 'BT.2390') == ''
    assert ps.tone_line(hdr, sdr_target, 'player', 'BT.2390 · measured peak') == (
        'Tone mapping: player · BT.2390 · measured peak · source → 203 nits')   # per scene: not the static peak
    assert ps.tone_line({'gamma': 'pq', 'max-luma': 4000.0}, {'gamma': 'pq', 'max-luma': 1100.0}, 'player', 'Spline') == (
        'Tone mapping: player · Spline · 4000 nits → output')
    # A source that fits the display is not compressed (on is not active); the player maps static PQ from
    # its MaxCLL below the mastering peak (libplacebo-0006), the display is told the mastering peak.
    assert ps.tone_line(hdr, {'gamma': 'pq', 'max-luma': 1100.0}, 'player', 'Spline') == (
        'Tone mapping: not needed · 800 nits fit the output')
    assert ps.tone_line(hdr, {'gamma': 'pq', 'max-luma': 900.0}, 'player', 'Spline') == (
        'Tone mapping: not needed · 800 nits fit the output')
    # Before the passes are known a brighter source is mapped
    assert ps.tone_line(hdr, {'gamma': 'pq', 'max-luma': 400.0}, 'player', 'Spline') == (
        'Tone mapping: player · Spline · 800 nits → output')
    assert ps.tone_line(hdr, {'gamma': 'pq', 'max-luma': 1100.0}, 'player', 'Spline', dolby_vision=True) == (
        'Tone mapping: player · Spline · mapping pending')   # per scene: not known before the passes
    assert ps.tone_line(hdr, {'gamma': 'pq'}, 'display', 'Spline') == (
        'Tone mapping: display · HDR10 metadata · source 1000 nits')
    assert ps.tone_line({'gamma': 'hlg'}, None, 'display-dynamic', '').endswith('per-scene metadata · source 1000 nits')
    assert ps.tone_line({'gamma': 'pq'}, None, 'player', 'Auto') == 'Tone mapping: player · Auto'


SDR_PASSES = {'fresh': [{'desc': 'upload frame'}, {'desc': 'merging planes'},
                        {'desc': 'ortho (horiz) upscaling (lanczos), color decoding, peak detection'},
                        {'desc': 'spline tone map (9573 -> 203), gamut map (perceptual), color encoding'}],
              'redraw': []}


def test_tone_line_from_the_rendered_passes():
    names = ps.pass_names(SDR_PASSES)
    assert names[0] == 'upload frame' and ps.pass_names(None) is None and ps.pass_names({'fresh': None}) is None
    assert ps.pass_names({'fresh': [], 'redraw': SDR_PASSES['fresh']}) is None  # paused: nothing rendered, not 'no passes'
    assert ps.tone_pass(names) == ps.ToneMap('spline', 9573.0, 203.0, True)
    assert ps.tone_pass(['bt2390 tone map (10000 -> 203), color encoding']) == ps.ToneMap('bt2390', 10000, 203, False)
    assert ps.tone_pass(['color encoding']) is None and ps.tone_pass(None) is None
    hdr, sdr = {'gamma': 'pq', 'max-cll': 1000.0}, {'gamma': 'gamma2.2', 'max-luma': 203.0}
    # libplacebo's peaks win over the metadata's
    assert ps.tone_line(hdr, sdr, 'player', 'Auto · Spline', passes=names) == (
        'Tone mapping: player · Auto · Spline · 9573 → 203 nits')
    # an HDR output without a tone-map pass: nothing is compressed, and a signalled peak above the
    # output's is not said to fit
    assert ps.tone_line(hdr, {'gamma': 'pq', 'max-luma': 400.0}, 'player', 'Spline', passes=['color encoding']) == (
        'Tone mapping: not needed · nothing above the output peak')
    assert ps.tone_line(hdr, {'gamma': 'pq', 'max-luma': 1100.0}, 'player', 'Spline', passes=['color encoding']) == (
        'Tone mapping: not needed · 1000 nits fit the output')
    # Display mapping with a manual peak below the source's: libplacebo still maps first (verified in mpv)
    pq400 = {'gamma': 'pq', 'max-luma': 400.0}
    mapped = ['peak detection', 'spline tone map (9544 -> 400), color encoding']
    assert ps.tone_line(hdr, pq400, 'display', '', passes=mapped) == (
        'Tone mapping: display · HDR10 metadata · player also maps 9544 nits → output')
    assert ps.tone_line(hdr, pq400, 'display', '', passes=['color encoding']) == (
        'Tone mapping: display · HDR10 metadata · source 1000 nits')
    assert ps.tone_line({'gamma': 'pq'}, {'gamma': 'pq', 'max-luma': 10000.0}, 'player', 'x',
                        passes=['color encoding']) == 'Tone mapping: not needed · the source fits the output'
    # an empty list shows no colour stage: no tone map in it proves nothing
    assert ps.tone_line({'gamma': 'pq'}, {'gamma': 'pq', 'max-luma': 10000.0}, 'player', 'x', passes=[]) == (
        'Tone mapping: player · x · mapping unknown (passes not recognised)')
    # Dolby Vision without an L1 peak (no scene line): libplacebo's mapping peak here
    assert ps.tone_line(hdr, sdr, 'player', 'Spline', dolby_vision=True, passes=names).endswith(
        'Spline · maps 9573 → 203 nits')
    # A pass that keeps the peak only moves the black point to the target's (a real display's
    # min-luma on Vulkan): not "10000 → 10000", and not "not needed" either.
    black = ['bt2390 tone map (10000 -> 10000), gamut map (perceptual), color encoding']
    pq_black = {'gamma': 'pq', 'max-luma': 10000.0, 'min-luma': 0.01}
    assert ps.tone_line({'gamma': 'pq'}, pq_black, 'player', 'BT.2390', passes=black) == (
        'Tone mapping: player · black level only (0.01 nits) · 10000 nits fit the output')
    assert ps.tone_line({'gamma': 'pq'}, pq_black, 'display', '', passes=black) == (
        'Tone mapping: display · HDR10 metadata · player adapts the black level only (0.01 nits)')
    assert ps.tone_line({'gamma': 'pq'}, {'gamma': 'pq', 'max-luma': 10000.0}, 'player', 'x', passes=black) == (
        'Tone mapping: player · black level only · 10000 nits fit the output')
    # a pass that compresses even a little is still a mapping
    assert ps.tone_line(hdr, pq_black, 'player', 'Spline', passes=['spline tone map (1000 -> 998)']) == (
        'Tone mapping: player · Spline · 1000 → 998 nits')


# ---------------------------------------------------------------- the YouTube player's Post-processing

@pytest.fixture
def youtube(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    from luxacris import display_probe
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: None)   # not the real monitor
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    window.props = props
    yield window
    window.settings_menu.hide()
    window.close()


def change(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


UHD = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'bt.1886'}


def test_values_without_a_video_show_settings_not_guesses(youtube):
    values = youtube.picture_values()
    assert values == {'denoise': 'Off', 'deband': 'Auto', 'artifacts': 'Auto', 'rescale': 'On',
                      'sharpen': 'Auto', 'motion': 'Auto', 'dither': 'Auto', 'chroma': 'Chroma',
                      'deinterlace': 'Auto', 'gpuFit': 'Auto', 'shaders': 'None'}
    assert youtube.picture_summary() == 'Restore · Deband · Rescale · Sharpen'   # the switches
    state = youtube.picture_state()
    assert state['active'] == [] and state['scaling'] == '' and state['rescale'] is True


def test_scaling_follows_the_window_and_is_coalesced(youtube):
    change(youtube, 'video-params', UHD)
    assert youtube.scale_state is None and youtube._scaling_timer.isActive()
    for width in (1000, 1500, 1920):        # a resize drag: values are stored, evaluated once
        change(youtube, 'osd-dimensions', osd(width, width * 9 // 16))
    assert youtube.osd_dimensions['w'] == 1920 and youtube.scale_state is None
    youtube._scaling_timer.timeout.emit()
    assert youtube.scale_state == Scaling((3840, 2160), (1920, 1080), (3840, 2160))
    values = youtube.picture_values()
    assert values['rescale'] == 'On · Downscale'
    # Auto Deband picks detail-preserving while the bitrate is unknown; Auto RCA has not decided.
    assert youtube.picture_summary() == 'Deband · Downscale'


def test_values_say_what_runs(youtube):
    change(youtube, 'video-params', UHD)
    youtube._event({'event': 'property-change', 'name': 'track-list',
                    'data': [{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True}]})
    change(youtube, 'osd-dimensions', osd(3840, 2160))
    youtube._scaling_changed()
    values = youtube.picture_values()
    assert values['rescale'] == 'On · Not needed (1:1)'
    assert values['deband'].startswith('Auto · Deband') and youtube.deband_active
    assert values['artifacts'] in ('Auto · …', 'Auto · off')
    assert youtube.picture_state()['scaling'] == 'Picture 3840×2160 shown 1:1'
    assert 'Upscal' not in youtube.picture_summary() and 'Downscale' not in youtube.picture_summary()
    assert youtube.rescale.toolTip().endswith('\nNow: On · Not needed (1:1)\nNot needed · 3840×2160 shown 1:1')
    # 1080p in the same window: the enhanced upscaler runs, the downscaler does not.
    change(youtube, 'video-params', {**UHD, 'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080})
    youtube._scaling_changed()
    assert youtube.picture_values()['rescale'] == 'On · Double'
    assert youtube._scale_status('upscaling') == 'Active · 1920×1080 → 3840×2160 · Double Movie 2×'
    assert 'Double' in youtube.picture_summary() and 'Downscale' not in youtube.picture_summary()
    # Auto sharpening leaves a local file of unknown quality as mastered; a chosen strength runs, after the scalers.
    assert youtube.picture_values()['sharpen'] == 'Auto · off'
    assert 'Sharpen' not in youtube.picture_summary() and not any('sharpen' in s for s in youtube.props['glsl-shaders'])
    assert youtube.picture_state()['sharpenStatus'].startswith('Sharpening off · auto · source quality not known')
    youtube.set_picture({'sharpen': True, 'sharpener': 'Medium'})
    assert youtube.picture_values()['sharpen'] == 'Medium' and youtube.picture_summary().endswith('Sharpen')
    assert 'sharpen-medium-sdr-' in youtube.props['glsl-shaders'][-1]
    # Explicit choices that cannot run say so; Compare shows the settings only.
    youtube.set_picture({'debander': 'mpv built-in'})
    assert youtube.picture_values()['deband'] == 'mpv built-in'
    youtube.compare.click()
    assert youtube.picture_summary() == 'Original · comparison' and youtube.active_stages() == []
    assert youtube.picture_values()['rescale'] == 'On'


def test_auto_dither_shows_its_pick(youtube):
    change(youtube, 'video-params', UHD)
    assert youtube.picture_values()['dither'] == 'Auto · …'                  # output depth not reported yet
    change(youtube, 'video-target-params/pixelformat', 'rgba8')
    assert youtube.picture_values()['dither'] == 'Auto · error diffusion'
    change(youtube, 'video-target-params/pixelformat', 'rgb10a2')
    assert youtube.picture_values()['dither'] == 'Auto · blue noise'
    youtube.set_picture({'dither': 'Error diffusion'})
    change(youtube, 'video-target-params/pixelformat', 'rgba16f')
    assert youtube.picture_values()['dither'] == "Blue noise · error diffusion cannot run here"   # float output


def test_auto_artifact_removal_values(youtube):
    from luxacris.rca import auto as rca_auto
    change(youtube, 'video-params', {**UHD, 'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p'})
    youtube._event({'event': 'property-change', 'name': 'track-list',
                    'data': [{'type': 'video', 'id': 1, 'codec': 'h264', 'selected': True}]})
    youtube.rca_choice = rca_auto.Choice(None, '')
    assert youtube.picture_values()['artifacts'] == 'Auto · …'
    youtube.rca_choice = rca_auto.Choice(None, 'Blu-ray remux')
    assert youtube.picture_values()['artifacts'] == 'Auto · off'
    youtube.rca_choice = rca_auto.Choice('compressed', 'camera release')
    youtube.active_shaders = {'rca'}
    assert youtube.picture_values()['artifacts'] == 'Auto · Restore compressed'
    assert 'Restore' in youtube.picture_summary()


def test_post_page_rows_and_live_refresh(youtube):
    menu = youtube.settings_menu
    change(youtube, 'video-params', UHD)
    change(youtube, 'osd-dimensions', osd(3840, 2160))
    youtube._scaling_changed()
    menu.open_page('post')
    names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
    assert 'Rescale on Not needed (1:1)' in names, names
    assert not any(name.startswith(('Upscaling', 'Downscaling', 'Chroma upscaling')) for name in names)
    texts = [label.text() for label in menu.body.findChildren(QLabel)]
    assert 'Picture 3840×2160 shown 1:1' in texts
    focus = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Rescale')
    focus.setFocus()
    # The window shrinks: the open page follows, deferred, with the same row focused.
    change(youtube, 'osd-dimensions', osd(1920, 1080))
    youtube._scaling_changed()
    QApplication.processEvents()
    names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
    assert 'Rescale on Downscale' in names, names
    # A value that repeats the switch's word is not said twice; one that differs is said whole.
    assert menu.toggle_row('Probe', 'Off · not needed', False, lambda: None).accessibleName() == 'Probe off not needed'
    assert menu.toggle_row('Probe', 'Off · too slow', True, lambda: None).accessibleName() == 'Probe on Off · too slow'
    assert menu.toggle_row('Probe', 'Off', False, lambda: None).accessibleName() == 'Probe off'
    assert menu.focusWidget().property('title') == 'Rescale'
    body = menu.body
    youtube._update_stats()          # nothing changed: the page is left alone
    youtube._scaling_timer.timeout.emit()
    QApplication.processEvents()
    assert menu.body is body
    menu.open_page('deband')
    auto = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Auto')
    assert auto.accessibleName().startswith('Auto Deband')
    # a 4:3 override in a tall window: one axis shrinks, one grows; both are mpv's standard scaler
    change(youtube, 'video-params', {**UHD, 'w': 1280, 'h': 720, 'dw': 960, 'dh': 720})
    change(youtube, 'osd-dimensions', osd(1200, 900))
    youtube._scaling_timer.timeout.emit()
    assert youtube.picture_values()['rescale'] == 'On · Mitchell (stretched one way)'
    assert youtube._scale_status('upscaling') == 'Mitchell · stretched one way · 1280×720 → 1200×900'
    assert youtube._scale_status('downscaling') == 'Now 1280×720 → 1200×900 · Mitchell · stretched one way'


# ---------------------------------------------------------------- the Local Player's I overlay

def test_info_overlay_is_the_signal_path(tmp_path, monkeypatch, media):
    from test_local_player import load, make_window
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=[
            {'type': 'video', 'id': 1, 'codec': 'hevc', 'codec-profile': 'Main 10', 'demux-fps': 23.976,
             'selected': True},
            {'type': 'audio', 'id': 1, 'lang': 'jpn', 'codec': 'truehd', 'demux-channel-count': 8, 'selected': True}])
        for name, data in (
                ('video-params', {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'd3d11',
                                  'hw-pixelformat': 'p010', 'gamma': 'pq', 'primaries': 'bt.2020',
                                  'colorlevels': 'limited', 'max-cll': 1000.0}),
                ('hwdec-current', 'd3d11va'), ('display-fps', 120.0),
                ('video-target-params', {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0,
                                         'colorlevels': 'full'}),
                ('video-target-params/pixelformat', 'rgba8'), ('osd-dimensions', osd(2560, 1440)),
                ('current-ao', 'wasapi'), ('audio-codec-name', 'truehd'),
                ('audio-params', {'format': 'float', 'samplerate': 48000, 'channel-count': 8}),
                ('audio-out-params', {'format': 'float', 'samplerate': 48000, 'channel-count': 8,
                                      'hr-channels': '7.1'})):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        window._scaling_changed()
        lines = window.info_lines()
        assert lines[:5] == [
            'Ep 1.mkv',
            'Input: MKV · HEVC Main 10 · 3840×2160 · 23.976 fps · 10-bit 4:2:0',
            INDENT * 2 + 'hardware decoding',         # 83 characters: continued, indented
            INDENT + 'HDR10 · PQ · BT.2020 · limited · MaxCLL 1000 nits',
            'Processing:']
        stages = [line[len(INDENT):] for line in lines[5:] if line.startswith(INDENT) and ':' in line]
        names = [line.split(':')[0] for line in stages]
        # signal order; one line per stage that runs
        assert names[:5] == ['Debanding', 'Chroma upscaling', 'Downscaling', 'Tone mapping', 'Gamut']
        assert stages[1] == 'Chroma upscaling: 4:2:0 → 4:4:4 · Chroma'           # the default
        # no light note while Downscale runs, HDR included
        assert stages[2] == 'Downscaling: 3840×2160 → 2560×1440 · Downscale'
        # before vo-passes answers, the curve Auto uses is named as the Tone curve row names it
        assert stages[3] == 'Tone mapping: player · Auto · BT.2390 · measured peak · source → 203 nits'
        # BT.2020 into the BT.709 output, in the same libplacebo pass (measured)
        assert stages[4] == 'Gamut: BT.2020 → BT.709'
        assert stages[5].startswith('Dithering: Error diffusion')
        output = lines.index('Output: SDR · tone-mapped · BT.1886 · BT.709 · 8-bit · full range (0–255)')
        assert lines[output + 1] == INDENT + 'Display: unknown · 120 Hz'
        audio = next(line for line in lines if line.startswith('Audio: '))
        assert audio.startswith('Audio: Japanese · Decoding TrueHD') and audio.endswith('→ default device')
        assert len(lines) <= 18
        # While the overlay shows, the rendered passes are fetched (not observed): libplacebo's
        # tone-map pass names the curve Auto picked and the peaks it maps between.
        fake.calls.clear()
        window._passes_after = 0.0      # frames were rendered since the file and its settings changed
        window.toggle_info()
        assert fake.queries('vo-passes') and fake.calls[-1][0] == 'show-text'
        fake.reply(window, 'vo-passes', SDR_PASSES)
        assert (INDENT + 'Tone mapping: player · Auto · Spline · measured peak · 9573 → 203 nits'
                in fake.calls[-1][1].split('\n'))
        assert INDENT + 'Gamut: BT.2020 → BT.709 · perceptual mapping' in fake.calls[-1][1].split('\n')
        # The next file: the previous film's passes are dropped, and so is a reply to a request sent
        # before it started.
        window._show_info()
        stale = fake.queries('vo-passes')
        window._event({'event': 'start-file'})
        assert window.display.passes is None
        window._event({'request_id': stale[-1], 'error': 'success', 'data': SDR_PASSES})
        assert window.display.passes is None
        assert not any('9573' in line for line in window.info_lines())
        window.toggle_info()
    finally:
        window.close()


def test_local_main_page_follows_a_late_scaling(tmp_path, monkeypatch, media):
    """F pressed with the Local Player's main page open: the scaling arrives after the
    page rendered, and its Post-processing row follows (through refresh_status)."""
    from test_local_player import load, make_window
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=[
            {'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True}])
        window._event({'event': 'property-change', 'name': 'video-params', 'data': UHD})
        window._event({'event': 'property-change', 'name': 'osd-dimensions', 'data': osd(3840, 2160)})
        window._scaling_timer.timeout.emit()
        menu = window.settings_menu
        menu.main()
        menu.show()

        def post():
            return next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Post-processing')
        assert 'Downscale' not in post().accessibleName()
        window._event({'event': 'property-change', 'name': 'osd-dimensions', 'data': osd(1920, 1080)})
        window._scaling_timer.timeout.emit()
        QApplication.processEvents()
        assert 'Downscale' in post().accessibleName()
    finally:
        window.settings_menu.hide()
        window.close()


def test_busy_overlay_lines_fit_a_tv(tmp_path, monkeypatch, media):
    """UHD Dolby Vision profile 7 with TrueHD Atmos on a calibrated HDR TV: every
    overlay line fits about 80 characters (osd-font-size=28 fits about 85)."""
    from test_local_player import load, make_window
    from luxacris import display_probe
    from luxacris.display_probe import Calibration, DisplayInfo
    info = DisplayInfo(name='HDMI TV (HDMI 2)', device=r'\\.\DISPLAY1', hdr_enabled=True, hdr_supported=True,
                       advanced_color=True, max_nits=1100.0, min_nits=0.0, calibrated=True,
                       calibration=Calibration(max_nits=1000.0, min_nits=0.0, max_full_frame_nits=1000.0))
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: info)
    folder, files = media
    long_name = folder / 'An Invented Title - Part Nine of the Saga (2031) Long Cut UHD Remux DV P7.mkv'
    long_name.write_bytes(b'x' * 100)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(window, '_device_label', lambda: 'HDMI TV (HDMI Audio) · 7.1')
        load(window, fake, long_name, tracks=[
            {'type': 'video', 'id': 1, 'codec': 'hevc', 'codec-profile': 'Main 10', 'demux-fps': 23.976,
             'selected': True, 'dolby-vision-profile': 7, 'dolby-vision-level': 6},
            {'type': 'audio', 'id': 1, 'lang': 'eng', 'codec': 'truehd', 'demux-channel-count': 8,
             'title': 'Dolby TrueHD Atmos 7.1', 'selected': True}])
        for name, data in (
                ('video-params', {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'd3d11',
                                  'hw-pixelformat': 'p010', 'gamma': 'pq', 'primaries': 'bt.2020',
                                  'colorlevels': 'limited', 'max-cll': 4000.0, 'max-fall': 1200.0,
                                  'max-luma': 4000.0, 'min-luma': 0.005}),
                ('hwdec-current', 'd3d11va-copy'), ('display-fps', 23.976),
                ('video-target-params', {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0,
                                         'colorlevels': 'full'}),
                ('video-target-params/pixelformat', 'rgba16hf'), ('osd-dimensions', osd(1920, 1080)),
                ('current-ao', 'wasapi'), ('audio-codec-name', 'truehd'),
                ('audio-params', {'format': 'float', 'samplerate': 48000, 'channel-count': 8}),
                ('audio-out-params', {'format': 'float', 'samplerate': 48000, 'channel-count': 8,
                                      'hr-channels': '7.1'}),
                ('chapter-list', [{'title': 'Chapter 12: A Very Long Chapter Title for the Overlay to Wrap', 'time': 0.0}]),
                ('chapter', 0)):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        window._scaling_changed()
        window.toggle_info()
        fake.reply(window, 'vo-passes', {'fresh': [{'desc': 'peak detection'}, {
            'desc': 'st2094-40 tone map (3982 -> 1000), gamut map (perceptual), color encoding'}]})
        lines = window.info_lines()
        assert any(line.strip().startswith('Tone mapping:') for line in lines)
        too_long = [line for line in lines if len(line) > ps.WIDTH]
        assert too_long == []
        assert all(len(line) <= ps.WIDTH for line in fake.calls[-1][1].split('\n'))
        window.toggle_info()
    finally:
        window.close()


@pytest.fixture
def media(tmp_path):
    folder = tmp_path / 'Show'
    folder.mkdir()
    files = {}
    for name in ('Ep 1.mkv', 'Ep 2.mkv'):
        (folder / name).write_bytes(b'x' * 100)
        files[name] = folder / name
    return folder, files


def test_open_pages_and_the_status_bar_follow_the_coalesced_scaling(youtube):
    """Scaling arrives after the page opened (F, a late osd-dimensions): the main page's
    Post-processing row and the status bar follow, through the coalescing timer."""
    menu = youtube.settings_menu
    youtube.loaded = True
    change(youtube, 'video-params', UHD)
    change(youtube, 'osd-dimensions', osd(3840, 2160))
    youtube._scaling_timer.timeout.emit()
    youtube.apply_picture()
    assert youtube.status.text().startswith('Picture: Deband · Space')
    menu.main()
    menu.show()
    post = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Post-processing')
    assert post.accessibleName() == 'Post-processing Deband'
    change(youtube, 'osd-dimensions', osd(1920, 1080))     # F: full screen on a 1080p monitor
    assert youtube._scaling_timer.isActive()
    youtube._scaling_timer.timeout.emit()
    QApplication.processEvents()
    post = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Post-processing')
    assert post.accessibleName() == 'Post-processing Deband · Downscale'
    assert youtube.status.text().startswith('Picture: Deband · Downscale · Space')


def test_pages_rerender_only_for_what_they_show_and_keep_their_scroll(youtube):
    menu = youtube.settings_menu
    youtube.video.setFixedHeight(244)           # the menu fits 160 px: the post page scrolls
    change(youtube, 'video-params', UHD)
    change(youtube, 'osd-dimensions', osd(3840, 2160))
    youtube._scaling_timer.timeout.emit()
    menu.open_page('post')
    QApplication.processEvents()
    bar = menu.scroll.verticalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(bar.maximum())
    end, body = bar.value(), menu.body
    # A bitrate sample changes the debanding status text, which the post page does not show.
    youtube.deband_status += ' · 41 Mb/s'
    youtube._update_stats()
    youtube._scaling_timer.timeout.emit()
    QApplication.processEvents()
    assert menu.body is body
    # What it shows changes: re-rendered, at the same scroll position once laid out.
    change(youtube, 'osd-dimensions', osd(1920, 1080))
    youtube._scaling_timer.timeout.emit()
    for _ in range(5):
        QApplication.processEvents()
    assert menu.body is not body and bar.value() == end
    # The debanding page shows the status: there the same sample re-renders it.
    menu.open_page('deband')
    body = menu.body
    youtube.deband_status += ' · 42 Mb/s'
    youtube._update_stats()
    youtube._scaling_timer.timeout.emit()
    QApplication.processEvents()
    assert menu.body is not body


def test_auto_artifact_removal_is_preparing_only_while_compiling(youtube):
    from luxacris.rca import auto as rca_auto

    class Warmup:
        ready_jobs = set()
        requests = []

        def ready(self, job):
            return job in self.ready_jobs

        def request(self, job):
            self.requests.append(job)

        def stop(self):
            pass

    change(youtube, 'video-params', {**UHD, 'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p'})
    youtube._event({'event': 'property-change', 'name': 'track-list',
                    'data': [{'type': 'video', 'id': 1, 'codec': 'h264', 'selected': True}]})
    youtube.rca_choice = rca_auto.Choice('compressed', 'camera release')
    youtube.active_shaders = set()
    warmup = youtube.rca_warmup = Warmup()
    job = youtube._rca_job()
    assert job is not None and youtube.picture_values()['artifacts'] == 'Auto · preparing…'
    assert warmup.requests == []            # asking for the value has no side effects
    warmup.ready_jobs.add(job)               # compiled: the warm-up object lives on, the value moves on
    assert youtube.picture_values()['artifacts'] != 'Auto · preparing…'


def test_nothing_needed_summary(youtube):
    youtube.set_picture({'deband': False, 'artifacts': False})
    change(youtube, 'video-params', UHD)
    change(youtube, 'osd-dimensions', osd(3840, 2160))
    youtube._scaling_timer.timeout.emit()
    assert youtube.picture_summary() == 'Nothing needed for this video'


# video-params and vo-passes in the form the bundled mpv/libplacebo report them (made-up values): Dolby
# Vision 8.1, Dolby Vision 8.1 + HDR10+ with percentiles, the same with the RPU stripped (HDR10+ only),
# and HDR10.
DV_PARAMS = {'gamma': 'pq', 'colormatrix': 'dolbyvision', 'max-luma': 4000.0, 'max-cll': 600.0,
             'max-pq-y': 0.68, 'avg-pq-y': 0.25}
HDR10PLUS_PARAMS = {'gamma': 'pq', 'max-luma': 1000.0, 'max-cll': 350.0, 'scene-max-r': 110.0,
                    'scene-max-g': 110.0, 'scene-max-b': 100.0, 'scene-avg': 20.0,
                    'max-pq-y': 0.52, 'avg-pq-y': 0.35}
HDR10_PARAMS = {'gamma': 'pq', 'max-luma': 4000.0, 'max-cll': 1000.0}
DV_PASSES = ['ortho (horiz) upscaling (lanczos), color decoding, reshaping',
             'spline tone map (497 -> 400), gamut map (perceptual), color encoding, dithering (10 bits)']
MEASURED_PASSES = ['ortho (horiz) downscaling (hermite), peak detection',
                   'spline tone map (421 -> 400), gamut map (perceptual), color encoding, dithering (10 bits)']
STATIC_PASSES = ['spline tone map (1000 -> 100), color encoding']


def test_source_peak_follows_libplacebo_order():
    # pl_color_space_nominal_luma_ex: the mastering peak first, MaxCLL only without it
    assert ps.source_peak(HDR10_PARAMS) == 4000.0
    assert ps.source_peak({'gamma': 'pq', 'max-cll': 1000.0}) == 1000.0
    assert ps.source_peak({'gamma': 'hlg'}) == 1000.0 and ps.source_peak({'gamma': 'pq'}) == 0.0
    # the tone map's own start: MaxCLL below the mastering peak (libplacebo-0006), static PQ only
    assert ps.tone_peak(HDR10_PARAMS) == 1000.0
    assert ps.tone_peak(dict(HDR10_PARAMS, **{'max-fall': 1200.0})) == 4000.0
    assert ps.tone_peak({'gamma': 'hlg', 'max-luma': 4000.0, 'max-cll': 1000.0}) == 4000.0


def test_tone_metadata_names_what_drives_the_curve():
    tm = ps.tone_metadata
    assert tm({'gamma': 'bt.1886'}, []) == ''                                    # SDR: nothing to fit
    # Dolby Vision with the RPU applied: its L1, no measurement (a "reshaping" pass shows the RPU)
    assert tm(DV_PARAMS, DV_PASSES, 'spline', dolby_vision=True) == 'dynamic: Dolby Vision (L1)'
    assert tm(DV_PARAMS, DV_PASSES, 'spline') == 'dynamic: Dolby Vision (L1)'
    assert tm(DV_PARAMS, None, 'spline', dolby_vision=True) == 'dynamic: Dolby Vision (L1)'
    # RPU off: video-params still lists the L1, but libplacebo measures (verified)
    assert tm(DV_PARAMS, MEASURED_PASSES, 'spline') == 'measured peak'
    assert tm(DV_PARAMS, None, 'spline') == 'measured peak'
    # HDR10+ with its percentiles: libplacebo's CIE Y from them, no measurement
    assert tm(HDR10PLUS_PARAMS, STATIC_PASSES, 'spline') == 'dynamic: HDR10+ (ST 2094-40)'
    assert tm(HDR10PLUS_PARAMS, None, 'spline') == 'dynamic: HDR10+ (ST 2094-40)'
    assert tm(HDR10PLUS_PARAMS, None, 'st2094-40') == 'dynamic: HDR10+ scene data and curve'
    # Dolby Vision with HDR10+ (8.1 on an HDR10+ base), the RPU applied: the L1 still drives the curve
    dv_hdr10plus = {**DV_PARAMS, 'scene-max-r': 900.0, 'scene-max-g': 900.0, 'scene-max-b': 900.0}
    assert tm(dv_hdr10plus, DV_PASSES, 'st2094-40', dolby_vision=True) == 'dynamic: Dolby Vision (L1) + HDR10+ curve'
    assert tm(dv_hdr10plus, None, 'st2094-40', dolby_vision=True) == 'dynamic: Dolby Vision (L1) + HDR10+ curve'
    assert tm(DV_PARAMS, DV_PASSES, 'st2094-40', dolby_vision=True) == \
        'dynamic: Dolby Vision (L1) · no HDR10+ in this file'
    # HDR10+ without percentiles and peak detection on: the measured peak wins
    no_percentiles = {k: v for k, v in HDR10PLUS_PARAMS.items() if k not in ('max-pq-y', 'avg-pq-y')}
    assert tm(no_percentiles, MEASURED_PASSES, 'spline') == 'measured peak · HDR10+ scene data not used'
    assert tm(no_percentiles, None, 'spline') == 'measured peak · HDR10+ scene data not used'
    assert tm(no_percentiles, None, 'spline', peak_detect=False) == 'dynamic: HDR10+ (ST 2094-40)'
    # ...but not for ST 2094-40, whose HDR10+ curve makes libplacebo skip the measurement
    assert tm(no_percentiles, None, 'st2094-40') == 'dynamic: HDR10+ scene data and curve'
    # HDR10: measured, or the static metadata with peak detection off
    assert tm(HDR10_PARAMS, MEASURED_PASSES, 'bt.2390') == 'measured peak'
    # the player's libplacebo maps static PQ from a MaxCLL below the mastering peak (libplacebo-0006)
    assert tm(HDR10_PARAMS, STATIC_PASSES, 'bt2390') == 'static HDR10 · MaxCLL 1000 nits (mastering 4000)'
    assert tm(HDR10_PARAMS, None, 'hable', peak_detect=False) == 'static HDR10 · MaxCLL 1000 nits (mastering 4000)'
    # ...but not a MaxCLL below MaxFALL, nor one at or above the mastering peak
    assert tm(dict(HDR10_PARAMS, **{'max-fall': 1200.0}), [], 'hable') == 'static HDR10 · mastering 4000 nits'
    assert tm({'gamma': 'pq', 'max-luma': 1000.0, 'max-cll': 1000.0}, [], 'hable') == \
        'static HDR10 · mastering 1000 nits'
    assert tm({'gamma': 'pq', 'max-cll': 800.0}, [], 'hable') == 'static HDR10 · MaxCLL 800 nits'
    assert tm({'gamma': 'pq', 'max-luma': 10000.0}, [], 'hable') == 'no HDR metadata · assumes 10000 nits'
    assert tm({'gamma': 'hlg'}, [], 'hable') == 'static · HLG nominal 1000 nits'
    # ST 2094-40 without HDR10+ says its curve cannot apply; Clip ignores every kind of metadata
    assert tm(HDR10_PARAMS, MEASURED_PASSES, 'st2094-40') == 'measured peak · no HDR10+ in this file'
    assert tm(DV_PARAMS, DV_PASSES, 'st2094-40') == 'dynamic: Dolby Vision (L1) · no HDR10+ in this file'
    assert tm(HDR10PLUS_PARAMS, DV_PASSES, 'clip') == 'Clip ignores the metadata'


def test_auto_dither_follows_the_display_depth_not_only_the_swapchain(youtube):
    """An 8-bit desktop behind a 10-bit swapchain (both APIs pick rgb10a2 for SDR):
    Auto dithering is planned for 8 bits (error diffusion at film rates) and says
    so, as libplacebo's own dither-depth=auto would; a 10-bit display keeps 10."""
    bits = [8]
    youtube.display_bits = lambda: bits[0]
    change(youtube, 'container-fps', 23.976)
    change(youtube, 'video-target-params/pixelformat', 'rgb10a2')
    assert youtube.output_depth == 8 and youtube.swapchain_format == 'rgb10a2'
    assert youtube.dither_status == 'Error diffusion · 8-bit output · 23.976 fps video'   # the rate it used
    # The Output line names the same depth (and the swapchain behind it).
    youtube.loaded = True
    change(youtube, 'video-params', {**UHD, 'pixelformat': 'yuv420p'})
    change(youtube, 'video-target-params', {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'full'})
    assert ' · 8-bit (10-bit swapchain) · ' in youtube.signal_lines()[0]
    bits[0] = 10
    youtube._swapchain('rgb10a2')
    assert youtube.output_depth == 10
    # an mpv without the player's 32-bit output stages (the backend's mpv_path: none here)
    assert youtube.dither_status == "libplacebo temporal blue noise · 10-bit output · this mpv's build lacks 32-bit output stages"
    assert ' · 10-bit · ' in youtube.signal_lines()[0]
