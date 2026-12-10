# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Design 10 (UX-A): the Local Player's menus show what Auto and the defaults
resolved to, from what mpv (video-params, video-target-params, audio-out-params,
the device list) and Windows report; Refresh rate is its own main-page row.
Fakes only: no mpv, no display or audio change."""
import pytest
from PySide6.QtWidgets import QPushButton

from luxacris import local_audio_extras, local_previews, local_refresh
from luxacris.display_probe import DisplayInfo
from luxacris.local_tone import AUTO_CURVE, curve_value, peak_detect_value
from luxacris.display_output import DisplaySetup
from luxacris.local_view import aspect_label
from luxacris.player_ui import subtitle_mode_value
from test_local_player import AUDIO, load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_refresh_rate import FakeModes, feature_of, pictures
from step_sliders import slider, slider_names

PQ_VIDEO = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'w': 3840, 'h': 2160,
            'dw': 3840, 'dh': 2160}
SDR_VIDEO = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'limited', 'w': 1920, 'h': 1080,
             'dw': 1920, 'dh': 1080}
PQ_TARGET = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'full', 'max-luma': 800.0}
SDR_TARGET = {'gamma': 'gamma2.2', 'primaries': 'bt.709', 'colorlevels': 'full', 'max-luma': 203.0}
HDR_DESKTOP = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, max_nits=1000.0)
DEVICES = [{'name': 'auto', 'description': 'Autoselect device'},
           {'name': 'wasapi/{tv}', 'description': 'HDMI TV (HDMI Audio)'},
           {'name': 'wasapi/{desk}', 'description': 'Speakers (Desk audio)'}]


def prop(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


def rows(window):
    """The main page's and the Video page's rows (design 11.1): name → value."""
    menu = window.settings_menu
    return {name: value for name, value, _, _ in [*menu.main_rows(), *menu.video_rows()]}


def names(menu):
    """The open page's rows, then its step sliders, as 'title value'."""
    return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()] + slider_names(menu)


@pytest.fixture
def window(tmp_path, monkeypatch, media):
    monkeypatch.setattr(local_audio_extras, 'default_output_device', lambda: 'wasapi/{tv}')
    win, fake = make_window(tmp_path, monkeypatch)
    win.fake, win.files = fake, media[1]
    yield win
    win.settings_menu.hide()
    win.close()


def test_hdr_output_auto_names_the_output(window, monkeypatch):
    from luxacris import display_probe
    menu = window.settings_menu
    assert rows(window)['HDR'] == 'Auto'                       # nothing known yet
    # Windows runs HDR: what the player reads (with Auto mpv's output turning SDR is read at once)
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: HDR_DESKTOP)
    window.display.info = HDR_DESKTOP
    assert rows(window)['HDR'] == 'Auto · HDR'                 # what Windows runs, without a file
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.display.info = HDR_DESKTOP                                 # a file load probes again
    assert rows(window)['HDR'] == 'Auto · …'                   # mpv has not rendered yet
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    assert rows(window)['HDR'] == 'Auto · HDR10'
    menu.open_page('display')
    assert 'Output format Auto · HDR10' in names(menu)
    menu.options('display_mode')
    assert 'Auto (follow the display) HDR10' in names(menu)
    prop(window, 'video-target-params', SDR_TARGET)
    assert rows(window)['HDR'] == 'Auto · SDR · tone-mapped'
    window.set_display_setup(mode='sdr')
    assert rows(window)['HDR'] == 'SDR · tone-mapped'          # a chosen mode: no Auto
    menu.options('display_mode')
    assert 'Auto (follow the display) HDR' in names(menu)             # what Auto would follow


def test_refresh_rate_is_its_own_row_on_the_video_page(window, monkeypatch):
    modes = FakeModes(rates=(50, 60))                                  # no 23.976 Hz mode
    monkeypatch.setattr(local_refresh, 'SYSTEM', modes)
    refresh = feature_of(window)
    menu = window.settings_menu
    # With Chapters and Picture size on the Video page, between Playlist and HDR in the block list (design 11.1).
    order = [row[0] for row in menu.main_rows()]
    assert order.index('Video') == order.index('Playlist') + 1 == order.index('HDR') - 1
    assert 'Refresh rate' not in order and rows(window)['Refresh rate'] == 'Off'
    refresh.set_policy('same')
    assert rows(window)['Refresh rate'] == 'On'                # nothing open
    load(window, window.fake, window.files['Ep 1.mkv'])
    pictures(window, window.fake, 23.976)                                           # the first frame: the rate settles
    assert rows(window)['Refresh rate'] == 'On · in full screen'
    refresh.window_state(True, False)
    assert modes.calls == [] and rows(window)['Refresh rate'] == '60 Hz · no 23.976 mode'
    assert refresh.status_line() == 'No 23.976 fps mode on this display'   # the long form on its page
    modes.available.append(local_refresh.Mode(3840, 2160, 32, 23))
    refresh.evaluate()
    assert rows(window)['Refresh rate'] == 'On · 23.976 Hz'
    assert 'Hz' not in rows(window)['HDR'] and 'Refresh rate' not in window.display_status()[1]
    refresh.window_state(False, False)
    menu.open_page('video')
    next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith('Refresh rate')).click()
    assert menu.page == 'refresh' and menu.PARENTS['refresh'] == 'video'
    menu.hide()


def test_peak_and_tone_rows(window):
    menu = window.settings_menu
    window.display.info = HDR_DESKTOP
    assert menu.peak_value() == 'Auto · 1000 nits'                   # reported by Windows
    assert menu.curve_value() == 'Auto · Spline' and AUTO_CURVE == 'spline'
    menu.open_page('display')         # Peak brightness: a slider, its Auto step's tip what Auto resolves to
    assert slider(menu, 'Peak brightness').steps[0]['tip'] == '1000 nits'
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.display.info = HDR_DESKTOP                                # a file load probes again
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    assert menu.peak_value() == 'Auto · 800 nits'                    # the target mpv renders for
    window.set_display_setup(peak=600)
    menu.open_page('display')
    assert slider(menu, 'Peak brightness').steps[0]['tip'] == '1000 nits'          # Auto's own pick
    assert 'Peak brightness 600 nits' in names(menu)
    window.set_display_setup(peak=None)
    prop(window, 'video-target-params', SDR_TARGET)
    assert menu.peak_value() == 'Not used · SDR output'
    window.set_display_setup(peak=600)
    assert menu.peak_value() == 'Not used · SDR output'
    window.set_display_setup(peak=None, mode='hdr10', tone_mapper='display')
    prop(window, 'video-target-params', PQ_TARGET)
    assert menu.peak_value() == 'Not used · display tone-maps'
    menu.open_page('display')
    assert slider(menu, 'Peak brightness').steps[0]['tip'] == 'Not used · display tone-maps'
    assert menu.curve_value() == 'Not used · display tone-maps' and menu.tone_mapper_value() == 'Display'
    window.set_display_setup(mode='sdr')
    prop(window, 'video-target-params', SDR_TARGET)
    assert menu.tone_mapper_value() == 'Player · SDR output'          # the player always does for SDR


def test_tone_values_follow_the_source():
    setup = DisplaySetup()
    assert curve_value(setup) == 'Auto · Spline'
    assert curve_value(setup, None, SDR_VIDEO) == 'Not used · SDR video'
    assert curve_value(DisplaySetup(tone_curve='hable'), None, PQ_VIDEO) == 'Hable'
    assert peak_detect_value(setup, None, PQ_VIDEO, loaded=True) == 'Measuring'
    assert peak_detect_value(setup, None, SDR_VIDEO, loaded=True) == 'Not used · SDR video'
    assert peak_detect_value(setup, None, PQ_VIDEO, loaded=False) == ''
    # ST 2094-40 with HDR10+ scene data but no percentiles: the HDR10+ curve, nothing measured.
    st2094 = DisplaySetup(tone_curve='st2094-40')
    assert peak_detect_value(st2094, None, dict(PQ_VIDEO, **{'scene-max-r': 900, 'scene-max-g': 950, 'scene-max-b': 800}),
                             loaded=True) == 'Not used · HDR10+ metadata'
    assert peak_detect_value(DisplaySetup(tone_peak_detect=False), None, PQ_VIDEO, loaded=True) == ''
    display = DisplaySetup(mode='hdr10', tone_mapper='display')
    assert peak_detect_value(display, None, PQ_VIDEO, loaded=True) == 'Not used · display tone-maps'
    # Dolby Vision with its RPU applied: libplacebo takes the brightness from the metadata.
    assert peak_detect_value(setup, None, PQ_VIDEO, loaded=True, dolby_vision=True) == 'Not used · Dolby Vision'
    # video-params keeps the Dolby Vision L1 with the RPU off: libplacebo then measures (verified)
    assert peak_detect_value(setup, None, {**PQ_VIDEO, 'avg-pq-y': 0.21}, loaded=True) == 'Measuring'
    # HDR10+ with its percentiles (avg-pq-y): libplacebo uses them and does not measure (verified)
    hdr10plus = {**PQ_VIDEO, 'scene-max-r': 113.7, 'scene-max-g': 111.5, 'scene-max-b': 102.2, 'scene-avg': 20.5}
    assert peak_detect_value(setup, None, {**hdr10plus, 'avg-pq-y': 0.35}, loaded=True) == 'Not used · HDR10+ metadata'
    assert peak_detect_value(setup, None, hdr10plus, loaded=True) == 'Measuring'      # no percentiles: measured


def test_ranges_and_dolby_vision(window):
    menu = window.settings_menu
    assert (menu.input_range_value(), menu.output_range_value()) == ('Auto', 'Auto')     # no file: no guess
    tracks = [{**AUDIO[0], 'dolby-vision-profile': 8, 'dolby-vision-level': 6}, *AUDIO[1:]]
    load(window, window.fake, window.files['Ep 1.mkv'], tracks=tracks)
    assert (menu.input_range_value(), menu.output_range_value()) == ('Auto · …', 'Auto · …')
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    assert (menu.input_range_value(), menu.output_range_value()) == ('Auto · Limited', 'Auto · Full')
    menu.open_page('input_range')
    assert 'Auto Limited' in names(menu)
    menu.open_page('output_range')
    assert 'Auto Full' in names(menu)
    window.set_display_setup(input_range='full', output_range='limited')
    assert (menu.input_range_value(), menu.output_range_value()) == ('Full · file Limited', 'Limited')
    # The frames carry no RPU (no colormatrix=dolbyvision): the base layer plays, and the row says so.
    assert menu.dolby_vision_value() == 'Not used · RPU not applied (profile 8)'
    prop(window, 'video-params', {**PQ_VIDEO, 'colormatrix': 'dolbyvision'})
    assert menu.dolby_vision_value() == 'Metadata · profile 8'
    load(window, window.fake, window.files['Ep 2.mkv'])
    assert menu.dolby_vision_value() == 'Not used · none in video'
    window.set_display_setup(dolby_vision=False)
    p5 = [{**AUDIO[0], 'dolby-vision-profile': 5}, *AUDIO[1:]]
    load(window, window.fake, window.files['Ep 10.mkv'], tracks=p5)
    assert menu.dolby_vision_value() == 'Metadata · profile 5'      # no base layer: the RPU stays


def test_audio_device_and_speaker_layout(window):
    menu = window.settings_menu
    prop(window, 'audio-device-list', DEVICES)
    assert menu.device_value() == 'Default · HDMI TV'           # the Windows default, by mpv's name
    menu.open_page('device')
    assert 'System default HDMI TV' in names(menu)
    window.set_audio_setup(device='wasapi/{desk}')
    assert menu.device_value() == 'Speakers'
    load(window, window.fake, window.files['Ep 1.mkv'])
    assert menu.channels_value() == 'Windows'                        # nothing reported yet
    prop(window, 'current-ao', 'wasapi')
    assert menu.channels_value() == 'Windows · …'
    prop(window, 'audio-out-params', {'format': 'floatp', 'channels': '5.1', 'channel-count': 6})
    assert menu.channels_value() == 'Windows · 5.1'
    menu.open_page('channels')
    assert 'Windows speaker setup 5.1' in names(menu)
    prop(window, 'audio-out-params', {'format': 'spdif-truehd', 'channels': '7.1', 'channel-count': 8})
    assert menu.channels_value() == 'TV or receiver decodes'
    menu.open_page('channels')
    assert 'Windows speaker setup TV or receiver decodes' in names(menu)
    window.set_audio_setup(channels='stereo')
    prop(window, 'audio-out-params', {'format': 'floatp', 'channels': 'stereo', 'channel-count': 2})
    assert menu.channels_value() == 'Stereo'


def test_release_and_previews_say_when_they_do_nothing(window, monkeypatch):
    menu = window.settings_menu
    window.audio_extras.set_receiver(release_after=30)
    assert menu.release_value() == 'Not used · shared mode'
    window.set_audio_setup(exclusive=True)
    assert menu.release_value() == 'After 30 s'
    previews = next(f for f in window.features if isinstance(f, local_previews.PreviewsFeature))
    monkeypatch.setattr(local_previews, 'ENABLED', True)
    load(window, window.fake, window.files['Ep 1.mkv'])
    assert previews.live_value() == ''                                # a plain local file
    previews.dead = True
    menu.open_page('previews')
    assert 'On hover Unavailable' in names(menu)


def test_subtitle_mode_and_aspect(window):
    menu = window.settings_menu
    assert subtitle_mode_value(window) == 'Auto'                       # no file
    german = [*AUDIO[:4], {'type': 'sub', 'id': 2, 'lang': 'ger', 'codec': 'subrip'}]
    load(window, window.fake, window.files['Ep 1.mkv'], tracks=german)
    assert subtitle_mode_value(window) == 'Auto · off for this video'   # English audio, no forced track
    load(window, window.fake, window.files['Ep 2.mkv'], tracks=AUDIO[:4])
    assert subtitle_mode_value(window) == 'Auto · no subtitles'
    view = next(f for f in window.features if hasattr(f, 'aspect_value'))
    assert view.aspect_value() == 'Auto · …'
    prop(window, 'video-params', {**PQ_VIDEO, 'h': 1606, 'dh': 1606})
    assert view.aspect_value() == 'Auto · 2.39:1'
    view.set_mode('crop-2.39', osd=False)
    assert rows(window)['Picture size'] == 'Not used · already wide'


def test_aspect_labels():
    assert aspect_label(None) == ''
    assert aspect_label({'dw': 3840, 'dh': 2160}) == '16:9'
    assert aspect_label({'dw': 1440, 'dh': 1080}) == '4:3'
    assert aspect_label({'dw': 1998, 'dh': 1080}) == '1.85:1'
    assert aspect_label({'w': 720, 'h': 576, 'dw': 1024, 'dh': 576}) == '16:9'   # anamorphic


def test_open_page_follows_mpv_without_flicker(window, monkeypatch):
    menu = window.settings_menu
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    menu.open_page('video')         # the ranges are on the Video page
    output = next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith('Output range'))
    output.setFocus()
    assert 'Output range Auto · Full' in names(menu)
    body = menu.body
    menu.refresh_status()                           # nothing changed: the page stays as it is
    assert menu.body is body
    prop(window, 'video-target-params', {**PQ_TARGET, 'colorlevels': 'limited', 'max-luma': 1000.0})
    assert menu.body is not body and menu.page == 'video'
    assert 'Output range Auto · Limited' in names(menu)
    assert menu.focusWidget().accessibleName().startswith('Output range')
    menu.open_page('display')
    assert 'Peak brightness Auto · 1000 nits' in names(menu)
    body = menu.body
    menu.refresh_status()
    assert menu.body is body
    # The main page too: the output changes while it is open.
    menu.main()
    body = menu.body
    assert 'HDR Auto · HDR10' in names(menu)
    prop(window, 'video-target-params', SDR_TARGET)
    assert menu.body is not body and menu.page == 'blocks' and 'HDR Auto · SDR · tone-mapped' in names(menu)


def test_live_rerender_keeps_the_scroll_position(window):
    menu = window.settings_menu
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    menu.open_page('display')
    bar = menu.scroll.verticalScrollBar()
    assert bar.maximum() > 0                        # the page is taller than the menu
    menu.focusWidget().clearFocus()
    bar.setValue(bar.maximum())
    scroll = bar.value()
    prop(window, 'video-target-params', {**PQ_TARGET, 'max-luma': 1000.0})
    assert 'Peak brightness Auto · 1000 nits' in names(menu) and bar.value() == scroll
    # The refocused row is kept in view.
    row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Dolby Vision' and b.isEnabled())
    row.setFocus()
    bar.setValue(0)
    prop(window, 'video-target-params', PQ_TARGET)
    row = menu.focusWidget()
    assert row.property('title') == 'Dolby Vision' and bar.value() > 0
    assert menu.scroll.viewport().rect().contains(row.mapTo(menu.scroll.viewport(), row.rect().center()))


def test_block_list_keeps_focus_on_live_change(window):
    menu = window.settings_menu
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    menu.main()
    menu.show()
    row = next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Post-processing')
    row.setFocus()
    body = menu.body
    prop(window, 'video-target-params', SDR_TARGET)
    assert menu.body is not body and menu.page == 'blocks'
    assert menu.focusWidget().property('title') == 'Post-processing'


def test_subtitle_mode_shows_what_happened(window):
    menu = window.settings_menu
    load(window, window.fake, window.files['Ep 1.mkv'])
    assert subtitle_mode_value(window) == 'Auto · English · Forced'    # the mode's pick (English audio)
    window.select_audio(2)                                            # Japanese audio: no new pick
    assert subtitle_mode_value(window) == 'Auto · English · Forced'
    window.select_subtitle(2)
    assert subtitle_mode_value(window) == 'Auto · your choice'
    window.set_subtitle_mode('always')
    assert subtitle_mode_value(window) == 'Always · next file'
    menu.open_page('sub_mode')
    assert 'Always next file' in names(menu) and 'Auto' in names(menu)
    window.set_subtitle_mode('auto')
    # A choice stored for the file is resumed; one made before the tracks arrive is kept.
    window.close_file()
    assert subtitle_mode_value(window) == 'Auto'
    window.library.record(window.files['Ep 2.mkv'], 300.0, 1000.0, sid=2)
    load(window, window.fake, window.files['Ep 2.mkv'])
    assert subtitle_mode_value(window) == 'Auto · resumed'
    window.open_path(window.files['Ep 10.mkv'])
    window.select_subtitle('no')
    load(window, window.fake, window.files['Ep 10.mkv'], open=False)
    assert subtitle_mode_value(window) == 'Auto · kept your choice'


def test_default_device_is_read_again_when_the_output_changes(window, monkeypatch):
    menu = window.settings_menu
    calls = []
    default = ['wasapi/{tv}']
    monkeypatch.setattr(local_audio_extras, 'default_output_device', lambda: calls.append(1) or default[0])
    prop(window, 'audio-device-list', DEVICES)
    load(window, window.fake, window.files['Ep 1.mkv'])
    menu.open_page('audio')
    assert 'Output device Default · HDMI TV' in names(menu)
    read = len(calls)
    for luma in (400.0, 600.0, 800.0):                       # per-frame HDR metadata: Windows is not asked
        prop(window, 'video-params', {**PQ_VIDEO, 'max-cll': luma})
        prop(window, 'video-target-params', {**PQ_TARGET, 'max-luma': luma})
    menu.refresh_status()
    assert len(calls) == read
    # Windows switched its default output: mpv's next report about the output reads it again.
    for name, data in (('current-ao', 'wasapi'), ('audio-out-params', {'format': 'floatp', 'channels': 'stereo'}),
                       ('audio-device-list', DEVICES)):
        before = len(calls)
        default[0] = 'wasapi/{desk}' if default[0] == 'wasapi/{tv}' else 'wasapi/{tv}'
        prop(window, name, data)
        assert len(calls) == before + 1, name
        expected = 'Speakers' if default[0] == 'wasapi/{desk}' else 'HDMI TV'
        assert f'Output device Default · {expected}' in names(menu), name


def test_hdr_frames_refresh_the_menu_only_when_a_shown_field_changes(window):
    menu = window.settings_menu
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    menu.open_page('video')
    computed = []
    live_values = menu.live_values
    menu.live_values = lambda: computed.append(1) or live_values()
    for luma in (400.0, 600.0, 800.0):
        prop(window, 'video-params', {**PQ_VIDEO, 'max-cll': luma, 'max-pq-y': luma / 10000})
    assert computed == []
    prop(window, 'video-params', {**PQ_VIDEO, 'colorlevels': 'full'})
    assert computed and 'Input range Auto · Full' in names(menu)


def test_output_target_is_forgotten_between_files(window, monkeypatch):
    menu = window.settings_menu
    held = []
    monkeypatch.setattr(window, 'rca_job_changing', lambda target=True: held.append(target))
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    assert menu.output_range_value() == 'Auto · Full' and window.target_params == PQ_TARGET
    menu.open_page('video')
    load(window, window.fake, window.files['Ep 2.mkv'])
    assert window.display.target is None and menu.output_range_value() == 'Auto · …'
    assert 'Output range Auto · …' in names(menu)
    assert window.display_status()[0] == 'Auto · …'
    prop(window, 'video-target-params', PQ_TARGET)          # the same target again
    assert menu.output_range_value() == 'Auto · Full' and 'Output range Auto · Full' in names(menu)
    window.close_file()
    assert window.display.target is None
    assert held == []                                       # RCA is never held off by the reset


SWITCH_ROWS = ('Noise reduction', 'Artifact removal', 'Debanding', 'Rescale', 'Motion', 'Sharpening')
ALL_ON = {'denoise': True, 'artifacts': True, 'deband': True, 'rescale': True, 'motion': 'Remove judder',
          'sharpen': True}


def switch_rows(window):
    from luxacris.player_ui import picture_rows
    return {r['title']: (r['checked'], r['value']) for r in picture_rows(window, 'post') if r['kind'] == 'toggle'}


def test_a_switch_row_says_what_runs_and_nothing_while_off(window):
    """Post-processing's six switch rows follow one rule (design 10 R2): on, the value says what runs or why it
    does not; off, nothing runs and the row has no value, as the switch says it (its page keeps the choice
    ticked: test_menu_rules). One definition, picture_rows, for every menu."""
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', SDR_VIDEO)
    prop(window, 'osd-dimensions', {'w': 3840, 'h': 2160})
    window._scaling_changed()
    window.set_picture(ALL_ON)
    on = switch_rows(window)
    assert list(on) == list(SWITCH_ROWS) and all(checked and value for checked, value in on.values()), on
    window.set_picture({key: 'Off' if key == 'motion' else False for key in ALL_ON})
    assert switch_rows(window) == {title: (False, '') for title in SWITCH_ROWS}


RGB_VIDEO = {**SDR_VIDEO, 'pixelformat': 'rgb24', 'colormatrix': 'rgb', 'colorlevels': 'full', 'gamma': 'srgb'}


@pytest.mark.parametrize('picks', [{'restorer': 'Auto', 'debander': 'Auto'},
                                   {'restorer': 'Restore · compressed video', 'debander': 'Deband · compressed video'}],
                         ids=['Auto', 'chosen'])
def test_a_switch_that_is_on_says_why_its_step_does_not_run(window, picks):
    """An RGB picture (a PNG): Noise reduction, Artifact removal and Debanding are on and cannot run, and each row
    says why (design 10 R2), not "Off for this video", nor "Auto · off" for a picture Auto never judged."""
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.set_picture({'denoise': True, 'artifacts': True, 'deband': True, **picks})
    prop(window, 'video-params', RGB_VIDEO)
    rows = switch_rows(window)
    assert [rows[title] for title in SWITCH_ROWS[:3]] == [
        (True, 'Off · pixel format rgb24 not supported'), (True, 'Off · pixel format rgb24 is not supported by Restore'),
        (True, 'Off · pixel format rgb24 is not supported by Deband')]


def test_in_compare_a_switch_row_shows_its_setting(window):
    """Compare original runs nothing: each switch row that is on says its setting (Motion's mode or Auto too, never
    Off beside a switch that is on); Rescale has no choice to name."""
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', SDR_VIDEO)
    window.set_picture(ALL_ON)
    window.compare.setChecked(True)
    assert switch_rows(window) == {'Noise reduction': (True, window.denoiser.currentText()),
                                   'Artifact removal': (True, 'Auto'), 'Debanding': (True, 'Auto'),
                                   'Rescale': (True, ''), 'Motion': (True, 'Remove judder'),
                                   'Sharpening': (True, 'Auto')}
    window.set_picture({'motion': 'Auto'})          # a choice ends Compare
    window.compare.setChecked(True)
    assert window.motion_auto and switch_rows(window)['Motion'][1] == 'Auto'


def test_post_processing_reads_as_settings_once_the_video_is_closed(window):
    """Close file: the home page's Post-processing rows say the settings, not the last video's statuses."""
    from luxacris.player_ui import picture_rows
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.deband.setChecked(True)
    window.sharpen.setChecked(True)
    window.artifacts.setChecked(True)
    prop(window, 'video-params', SDR_VIDEO)
    prop(window, 'osd-dimensions', {'w': 3840, 'h': 2160})
    window._scaling_changed()
    window.apply_picture()

    def post():
        rows = picture_rows(window, 'post')
        return ({r['title']: r['value'] for r in rows if 'title' in r},
                [r['text'] for r in rows if r['kind'] == 'section'])

    values, sections = post()
    assert any(text.startswith('Picture 1920×1080 → 3840×2160') for text in sections), sections
    # this video's status: quality not known, enlarged 2× on SDR without Double (sharpen.auto_local)
    assert values['Sharpening'] == 'Auto · Low', values
    window.close_file()
    values, sections = post()
    assert not any(text.startswith('Picture') for text in sections), sections
    assert window.video_params is None and window.scale_state is None
    for title in ('Sharpening', 'Artifact removal', 'Debanding', 'Noise reduction'):
        assert 'this video' not in values[title] and not values[title].startswith('Auto ·'), (title, values[title])
    assert values['Sharpening'] == window.sharpener.currentText()       # the choice, never an empty value
    closed = values, sections
    # The closed file's late reports, still in the pipe when stop was sent, do not bring its picture back.
    prop(window, 'video-params', SDR_VIDEO)
    prop(window, 'osd-dimensions', {'w': 3840, 'h': 2160})
    window._scaling_changed()
    window.apply_picture()
    assert window.video_params is None and post() == closed, post()
    # A file that fails after its first frames: its statuses go with it as well.
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', SDR_VIDEO)
    window._scaling_changed()
    window.apply_picture()
    assert post()[0]['Sharpening'] == 'Auto · Low'
    window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'unknown error'})
    prop(window, 'video-params', SDR_VIDEO)
    window._scaling_changed()
    assert window.video_params is None and post() == closed, post()
