# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Settings that used to be fixed and silent (design 11.8): chroma upscaling (Rescale's, Chroma · detail
by default; its choice belongs to the Rescale pipeline editor) and deinterlacing (a row) are named where they
run; Mitchell is named where it runs; the I overlay
says how the scalers treat light; the YouTube player says what it outputs and how
it tone-maps an HDR video."""
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QPushButton

from luxacris import picture_status as ps
from luxacris.browser_protocol import validate
from luxacris.config import CHROMA_SCALERS, DEINTERLACERS, picture_properties
from luxacris.picture_status import Scaling
from test_picture_status import UHD, change, osd, youtube  # noqa: F401

HD = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
HDR = {**UHD, 'gamma': 'pq', 'primaries': 'bt.2020', 'max-cll': 1000.0}


def titles(menu):
    return [b.property('title') for b in menu.body.findChildren(QPushButton)]


def test_properties_send_chroma_deinterlacing_and_the_scaling_light():
    props = picture_properties()
    assert props['scale'] == 'ewa_lanczossharp' and props['cscale'] == 'spline36'     # Rescale's default
    assert picture_properties(chroma='bilinear')['cscale'] == 'bilinear'
    assert picture_properties(scaler=None)['cscale'] == 'bilinear'                    # Rescale off: plain
    assert picture_properties(scaler=None, chroma='ewa_lanczossharp')['cscale'] == 'bilinear'
    assert picture_properties(bypass=True, chroma='spline36')['cscale'] == 'bilinear'   # Compare
    assert props['deinterlace'] == 'auto' and picture_properties(deinterlace='no')['deinterlace'] == 'no'
    assert picture_properties(bypass=True)['deinterlace'] == 'auto'           # Compare keeps it
    assert props['linear-downscaling'] is True and props['sigmoid-upscaling'] is True
    assert list(CHROMA_SCALERS) == ['chroma', 'spline36', 'bilinear'] and DEINTERLACERS == {'Auto': 'auto', 'Off': 'no'}
    # Chroma is a shader over Spline36, which scales the chroma wherever the shader is off (said)
    assert picture_properties(chroma='chroma')['cscale'] == 'spline36'
    assert picture_properties(scaler=None, chroma='chroma')['cscale'] == 'bilinear'


def test_pure_chroma_value_and_scaling_light():
    assert ps.chroma_value('yuv420p10', 'auto', 'ewa_lanczossharp') == 'As upscaling · Lanczos'
    assert ps.chroma_value('p010', 'spline36', 'spline36') == 'Spline36'
    assert ps.chroma_value('yuv444p', 'auto', 'bilinear') == 'Not needed (4:4:4)'
    assert ps.chroma_value('rgb24', 'auto', 'bilinear') == 'Not needed (RGB)'
    assert ps.chroma_value(None, 'auto', 'bilinear') == ''
    up, down = Scaling((1920, 1080), (3840, 2160)), Scaling((3840, 2160), (1920, 1080))
    assert ps.scaling_light(up, hdr=False) == 'sigmoid' and ps.scaling_light(up, hdr=True) == ''
    assert ps.scaling_light(down, hdr=False) == ps.scaling_light(down, hdr=True) == 'linear light'
    assert ps.scaling_light(Scaling((640, 360), (533, 400)), hdr=True) == 'linear light'   # mixed: dscale
    assert ps.scaling_light(Scaling((1920, 1080), (1920, 1080)), hdr=False) == ''
    assert ps.scaling_light(None, hdr=False) == ''
    assert ps.STANDARD == 'Mitchell'


def test_chroma_follows_rescale_and_has_no_row(youtube):
    """The gear menu's scaling is the one Rescale row: no Upscaling, Downscaling or
    Chroma upscaling rows. Chroma is Rescale's (Chroma · detail, mpv's Spline36 under
    it), plain with Rescale off; a choice saved or sent (the browser's protocol keeps the key) still
    applies."""
    menu = youtube.settings_menu
    menu.options('post')
    names = titles(menu)
    assert names.index('Deinterlacing') < names.index('Artifact removal')     # first in the pipeline
    assert names.index('Debanding') < names.index('Rescale') < names.index('Sharpening')
    assert not {'Chroma upscaling', 'Upscaling', 'Downscaling'} & set(names)
    assert youtube.picture_values()['chroma'] == 'Chroma'                       # no video: the setting
    change(youtube, 'video-params', HD)
    assert youtube.picture_values()['chroma'] == 'Chroma' and youtube.props['cscale'] == 'spline36'
    assert youtube.picture_state()['chromaStatus'] == 'Now 4:2:0 → 4:4:4 · Chroma'
    youtube.set_picture({'chroma': 'spline36'})
    assert youtube.picture_values()['chroma'] == 'Spline36' and youtube.props['cscale'] == 'spline36'
    assert youtube.picture_state()['chromaStatus'] == 'Now 4:2:0 → 4:4:4 · Spline36'
    youtube.rescale.setChecked(False)
    assert youtube.picture_values()['chroma'] == 'bilinear' and youtube.props['cscale'] == 'bilinear'
    youtube.rescale.setChecked(True)
    youtube.set_picture({'chroma': 'bilinear'})
    assert youtube.picture_values()['chroma'] == 'bilinear' and youtube.props['cscale'] == 'bilinear'
    youtube.set_picture({'chroma': 'auto'})        # not a chroma choice (the browser refuses it): nothing changes
    assert youtube.picture_values()['chroma'] == 'bilinear'
    youtube.set_picture({'chroma': 'bilinear'})
    youtube.set_picture({'chroma': 'spline36'})
    assert youtube.props['cscale'] == 'spline36' and youtube.picture_values()['chroma'] == 'Spline36'
    youtube.compare.setChecked(True)
    youtube.apply_picture()
    assert youtube.props['cscale'] == 'bilinear'
    youtube.compare.setChecked(False)
    change(youtube, 'video-params', {**HD, 'pixelformat': 'yuv444p'})
    assert youtube.picture_values()['chroma'] == 'Not needed (4:4:4)'
    assert youtube.picture_state()['chromaStatus'] == "Not needed (4:4:4) · this video's colour is full resolution"


def test_deinterlacing_is_sent_once_and_says_what_runs(youtube, monkeypatch):
    sent = []
    monkeypatch.setattr(youtube.backend, 'set', lambda key, value: sent.append((key, value)))
    youtube._ready()
    assert ('deinterlace', 'auto') in sent
    sent.clear()
    youtube.apply_picture()
    assert not any(key == 'deinterlace' for key, _ in sent)    # unchanged: mpv's filters are not rebuilt
    change(youtube, 'video-params', HD)
    assert youtube.picture_values()['deinterlace'] == 'Auto'   # no frame yet: no guess
    change(youtube, 'deinterlace-active', True)
    assert youtube.picture_values()['deinterlace'] == 'Auto · active'
    assert youtube.processing_lines()[0] == 'Deinterlacing: Auto · frames marked interlaced'
    assert youtube.active_stages()[0] == 'Deinterlace'
    change(youtube, 'deinterlace-active', False)
    assert youtube.picture_values()['deinterlace'] == 'Auto · not interlaced'
    assert youtube.picture_state()['deinterlaceStatus'] == 'Not needed · this video is progressive'
    assert not any(line.startswith('Deinterlacing') for line in youtube.processing_lines())
    youtube.set_picture({'deinterlace': 'Off'})
    assert ('deinterlace', 'no') in sent and youtube.picture_values()['deinterlace'] == 'Off'
    assert youtube.picture_state()['deinterlaceStatus'].startswith('Deinterlacing off')
    youtube._event({'event': 'start-file'})
    assert youtube.deinterlace_active is None


def test_scaling_lines_say_how_light_is_treated(youtube):
    change(youtube, 'video-params', HD)
    change(youtube, 'osd-dimensions', osd(3840, 2160))
    youtube._scaling_changed()
    assert 'Upscaling: 1920×1080 → 3840×2160 · Double Movie 2×' in youtube.processing_lines()     # the default
    change(youtube, 'osd-dimensions', osd(2560, 1440))
    youtube._scaling_changed()
    assert 'Upscaling: 1920×1080 → 2560×1440 · Upscale' in youtube.processing_lines()     # no light note
    youtube.upscale_failed = True
    youtube.apply_picture()
    youtube._scaling_changed()
    assert ('Upscaling: 1920×1080 → 2560×1440 · Lanczos · Upscale failed on this GPU · sigmoid'
            in youtube.processing_lines())
    change(youtube, 'video-params', {**HD, 'gamma': 'pq'})
    youtube._scaling_changed()
    assert ('Upscaling: 1920×1080 → 2560×1440 · Lanczos · Upscale failed on this GPU'
            in youtube.processing_lines())
    change(youtube, 'video-params', UHD)
    change(youtube, 'osd-dimensions', osd(1920, 1080))
    youtube._scaling_changed()
    youtube.rescale.setChecked(False)
    assert 'Downscaling: 3840×2160 → 1920×1080 · Mitchell · linear light' in youtube.processing_lines()


def test_settings_persist(tmp_path, youtube):
    import json
    youtube.set_picture({'chroma': 'bilinear', 'deinterlace': 'Off', 'rescale': False})
    youtube.close()
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    assert json.loads(settings.value('rescalePolicy'))['chroma'] == 'bilinear'
    # saved by its key (config.STORED_CHOICES), never its label
    assert settings.value('deinterlace') == 'no' and settings.value('rescale', None, bool) is False


def test_browser_accepts_only_known_choices():
    assert validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': {'chroma': 'bilinear'}})
    assert validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': {'deinterlace': 'Off'}})
    for change_ in ({'chroma': 'file:///x'}, {'deinterlace': 'yes'}):
        try:
            validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': change_})
        except ValueError:
            continue
        raise AssertionError(change_)


def test_youtube_player_shows_output_and_tone_mapping(youtube):
    """The output and tone-mapping lines are the Local Player's (display_integration); the
    YouTube player also shows them on its Post-processing page, in the Advanced stats and the
    status keys 'output'/'tone', and reads libplacebo's passes for them with the I overlay closed."""
    assert youtube.signal_lines() == ('', '')                       # no video
    youtube.loaded = True
    change(youtube, 'video-params', HDR)
    change(youtube, 'video-target-params/pixelformat', 'rgba8')
    change(youtube, 'video-target-params', {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0,
                                            'colorlevels': 'full'})
    output, tone = youtube.signal_lines()
    assert output == 'Output: SDR · tone-mapped · BT.1886 · BT.709 · 8-bit · full range (0–255)'
    assert tone == 'Tone mapping: player · Auto · BT.2390 · measured peak · source → 203 nits'
    # libplacebo's passes, read a second after the change with the I overlay closed, name the
    # source peak it measured; the stats follow at once.
    assert youtube._passes_timer.isActive() and not youtube.info_visible
    asked = []
    youtube.query = lambda prop, callback: asked.append((prop, callback))
    youtube._passes_after = 0.0
    youtube._query_signal_passes()
    assert [prop for prop, _ in asked] == ['vo-passes']
    asked[0][1]({'fresh': [{'desc': 'peak detection'}, {'desc': 'spline tone map (1000 -> 203)'}]})
    state = youtube.picture_state()
    assert state['tone'] == 'Tone mapping: player · Auto · Spline · measured peak · 1000 → 203 nits'
    assert state['output'] == output
    assert output in youtube.stats.text() and state['tone'] in youtube.stats.text()
    info = youtube.info_lines()
    assert output in info and any('Tone mapping: player · Auto · Spline' in line for line in info)
    menu = youtube.settings_menu
    menu.options('post')
    sections = [label.text() for label in menu.body.findChildren(type(youtube.stats)) if label.text() in (
        state['tone'], output)]
    assert sections == [state['tone'], output]                       # tone after scaling, output last
    # An HDR output that fits: no tone-map pass means nothing is mapped.
    change(youtube, 'video-target-params', {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0})
    youtube._info_passes({'fresh': [{'desc': 'color decoding, peak detection'},
                                    {'desc': 'gamut map (perceptual), color encoding'}]})
    assert youtube.signal_lines()[1] == 'Tone mapping: not needed · 1000 nits fit the output'
    # SDR video: the output line only.
    change(youtube, 'video-params', HD)
    assert youtube.signal_lines()[1] == ''
