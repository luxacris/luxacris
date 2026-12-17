# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Local Player's display and audio options: the
subtitles' white on an HDR output, the colour profile, the ranges on the Video
page, sync to the display, maximum volume and ReplayGain. Fakes only: no mpv, no
display or audio change. Real mpv: tests/test_local_display_options_mpv.py."""
from dataclasses import replace

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris import backend, local_app, local_audio_extras
from luxacris.display_output import (DEFAULT_SUB_WHITE, MPV_DEFAULTS, DisplaySetup, IccPlan, display_arguments,
                                  display_properties, dump_display, icc_plan, load_display, sub_white)
from luxacris.display_probe import DisplayInfo, icc_file_problem, icc_header_problem
from luxacris.backend import MpvBackend
from luxacris.display_menu import sub_white_value
from luxacris.display_integration import DisplayIntegration
from luxacris.local_refresh import SYNC_POLLED, SYNC_SETTLE_MS, RefreshRateFeature
from luxacris.local_replaygain import ReplayGainFeature, gain_text, track_gain
from luxacris.local_volume import VolumeFeature
from step_sliders import pick, slider, slider_names, step_titles
from test_local_player import AUDIO, load, make_window, media, no_display_probe, qapp  # noqa: F401

HDR = DisplayInfo(name='TV', hdr_enabled=True, hdr_supported=True, advanced_color=True, max_nits=1000.0,
                  sdr_white_nits=160.0)
SDR_ACM = DisplayInfo(name='TV', hdr_enabled=False, hdr_supported=True, advanced_color=True, max_nits=1000.0,
                      sdr_profile_name='TV.icm')
SDR_CLASSIC = DisplayInfo(name='Monitor', hdr_enabled=False, hdr_supported=False, advanced_color=False,
                          max_nits=300.0, sdr_profile_name='Monitor calibrated.icm')
PQ_VIDEO = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'limited', 'w': 3840, 'h': 2160,
            'dw': 3840, 'dh': 2160}
SDR_VIDEO = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'colorlevels': 'limited', 'w': 1920, 'h': 1080,
             'dw': 1920, 'dh': 1080}
PQ_TARGET = {'gamma': 'pq', 'primaries': 'bt.2020', 'colorlevels': 'full', 'max-luma': 1000.0}


def icc_header(device_class=b'mntr', colour_space=b'RGB '):
    header = bytearray(128)
    header[12:16], header[16:20], header[36:40] = device_class, colour_space, b'acsp'
    return bytes(header)


def prop(window, name, data):
    window._event({'event': 'property-change', 'name': name, 'data': data})


def names(menu):
    return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]


def click(menu, name):
    next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == name).click()


def feature(window, cls):
    return next(f for f in window.features if isinstance(f, cls))


@pytest.fixture
def window(tmp_path, monkeypatch, media):
    monkeypatch.setattr(local_audio_extras, 'default_output_device', lambda: 'auto')
    win, fake = make_window(tmp_path, monkeypatch)
    win.fake, win.files = fake, media[1]
    yield win
    win.settings_menu.hide()
    win.close()


# ------------------------------------------------------------------ subtitles' white (display_output)
def test_the_subtitles_white_goes_out_only_on_an_hdr_output():
    assert DisplaySetup().sub_white == DEFAULT_SUB_WHITE == 203
    assert display_properties(DisplaySetup(), HDR)['sub-hdr-peak'] == 203
    assert display_properties(DisplaySetup(sub_white=300), HDR)['sub-hdr-peak'] == 300
    # The Windows SDR white, as a number (the readback names it); unknown: mpv's own auto.
    assert display_properties(DisplaySetup(sub_white=0), HDR)['sub-hdr-peak'] == 160
    assert display_properties(DisplaySetup(sub_white=0), replace(HDR, sdr_white_nits=None))['sub-hdr-peak'] == 'auto'
    # Image subtitles (PGS) keep mpv's own handling: their colours are the video's.
    assert 'image-subs-hdr-peak' not in display_properties(DisplaySetup(sub_white=300), HDR)
    # SDR output (Windows HDR off, or SDR forced): mpv's default, nothing sent.
    for setup, info in ((DisplaySetup(sub_white=300), SDR_ACM), (DisplaySetup(mode='sdr', sub_white=300), HDR),
                        (DisplaySetup(), None)):
        assert display_properties(setup, info)['sub-hdr-peak'] == MPV_DEFAULTS['sub-hdr-peak'] == 'auto'
    assert '--sub-hdr-peak=250' in display_arguments(DisplaySetup(sub_white=250), HDR)
    assert sub_white(DisplaySetup(sub_white=5000)) == 1000 and sub_white(DisplaySetup(sub_white=3)) == 10
    # Only the overlays: never part of what Restore's programs are compiled for.
    props = display_properties(DisplaySetup(sub_white=300), HDR)
    assert 'sub-hdr-peak' not in DisplayIntegration.rca_target(props)


def test_the_new_display_settings_persist_and_bad_values_fall_back():
    setup = DisplaySetup(sub_white=0, icc_mode='file', icc_file='C:/Profiles/x.icm')
    values = dump_display(setup)
    assert values['sub_white'] == 'windows' and values['icc_mode'] == 'file' and values['icc_file'] == 'C:/Profiles/x.icm'
    assert load_display(values) == setup
    assert load_display(dump_display(DisplaySetup(sub_white=250))).sub_white == 250
    assert load_display({}).sub_white == 203 and load_display({}).icc_mode == 'auto'
    bad = load_display({'sub_white': 'bright', 'icc_mode': 'everything', 'icc_file': 7})
    assert (bad.sub_white, bad.icc_mode, bad.icc_file) == (203, 'auto', '')


# ------------------------------------------------------------------ colour profile
def test_the_colour_profile_runs_only_on_classic_sdr_output():
    ok = lambda path: ''
    assert icc_plan(DisplaySetup(), SDR_CLASSIC) == IccPlan('auto', auto=True)
    assert icc_plan(DisplaySetup(icc_mode='off'), SDR_CLASSIC) == IccPlan('off')
    chosen = DisplaySetup(icc_mode='file', icc_file='C:/p.icm')
    assert icc_plan(chosen, SDR_CLASSIC, ok) == IccPlan('file', path='C:/p.icm')
    # Off means off: each case says why it does nothing.
    assert icc_plan(chosen, HDR, ok).reason == 'HDR output'
    assert icc_plan(DisplaySetup(mode='hdr10'), SDR_CLASSIC).reason == 'HDR output'
    assert icc_plan(chosen, SDR_ACM, ok).reason == 'Windows manages colour'
    assert icc_plan(chosen, None, ok).reason == 'display not known'
    assert icc_plan(chosen, replace(SDR_CLASSIC, advanced_color=None), ok).reason == 'display not known'
    assert icc_plan(DisplaySetup(), replace(SDR_CLASSIC, sdr_profile_name=None)).reason == 'no Windows profile'
    assert icc_plan(DisplaySetup(icc_mode='file'), SDR_CLASSIC).reason == 'no file chosen'
    assert icc_plan(chosen, SDR_CLASSIC, lambda path: 'file not found').reason == 'file not found'
    # What mpv gets: the auto flag or the path, never both; nothing on HDR / ACM.
    props = display_properties(chosen, SDR_CLASSIC, icc_problem=ok)
    assert (props['icc-profile'], props['icc-profile-auto']) == ('C:/p.icm', False)
    props = display_properties(DisplaySetup(), SDR_CLASSIC)
    assert (props['icc-profile'], props['icc-profile-auto']) == ('', True)
    for info in (HDR, SDR_ACM):
        props = display_properties(chosen, info, icc_problem=ok)
        assert (props['icc-profile'], props['icc-profile-auto']) == ('', False)
    assert '--icc-profile=C:/p.icm' in display_arguments(chosen, SDR_CLASSIC, icc_problem=ok)


def test_a_profile_file_is_checked_before_it_is_used(tmp_path):
    assert icc_header_problem(icc_header()) == ''
    assert icc_header_problem(icc_header(b'scnr')) == 'not an RGB display profile'
    assert icc_header_problem(icc_header(colour_space=b'CMYK')) == 'not an RGB display profile'
    assert icc_header_problem(b'PNG' + bytes(200)) == 'not an ICC profile'
    assert icc_header_problem(b'') == 'not an ICC profile'
    good = tmp_path / 'display.icm'
    good.write_bytes(icc_header() + bytes(200))
    assert icc_file_problem(good) == ''
    assert icc_file_problem(tmp_path / 'missing.icc') == 'file not found'
    assert icc_file_problem(tmp_path) == 'file cannot be read'


def test_the_colour_profile_page_picks_a_file_and_reads_it_back(window, monkeypatch, tmp_path):
    menu = window.settings_menu
    window.display.info = SDR_CLASSIC
    assert menu.icc_value() == 'Auto · …'                       # mpv has not reported it: not shown as applied
    window.display.sent['icc-profile-auto'] = True
    assert window.display.colour_management() == '\nColour management: ICC profile Monitor calibrated.icm · …'
    prop(window, 'icc-profile-auto', False)                     # mpv does not apply it (yet)
    assert menu.icc_value() == 'Auto · …'
    prop(window, 'icc-profile-auto', True)
    assert menu.icc_value() == 'Auto · Monitor calibrated.icm'
    assert '(Windows SDR display profile)' in window.display.colour_management()
    good, bad = tmp_path / 'calibrated.icm', tmp_path / 'photo.jpg'
    good.write_bytes(icc_header() + bytes(200))
    bad.write_bytes(b'\xff\xd8' + bytes(300))
    picked = []

    def dialog(parent, title, folder, filters):
        picked.append((title, folder, filters))
        return (str(bad) if len(picked) == 1 else str(good)), ''
    monkeypatch.setattr(local_app.QFileDialog, 'getOpenFileName', dialog)
    menu.open_page('video')
    assert 'Colour profile Auto · Monitor calibrated.icm' in names(menu)
    click(menu, 'Colour profile Auto · Monitor calibrated.icm')
    assert menu.page == 'icc' and menu.PARENTS['icc'] == 'video'
    # The page says it is for SDR output only, and that HDR keeps Windows' calibration.
    assert any('MHC2' in label.text() and 'Only for SDR output' in label.text()
               for label in menu.body.findChildren(QLabel))
    window.fake.clear()
    click(menu, 'Choose file…')                     # not an ICC profile: refused, nothing changes
    assert picked[0][0] == 'Colour profile' and 'color' in picked[0][1] and '*.icm' in picked[0][2]
    assert window.display.setup.icc_mode == 'auto' and not window.fake.sets()
    assert 'not an ICC profile' in window.home.message_text()      # nothing plays: said on the home page
    menu.open_page('icc')
    click(menu, 'Choose file…')
    assert (window.display.setup.icc_mode, window.display.setup.icc_file) == ('file', str(good))
    assert ('icc-profile', str(good)) in window.fake.sets() and ('icc-profile-auto', False) in window.fake.sets()
    assert window.settings.value('display/icc_file') == str(good)
    assert menu.icc_value() == 'calibrated.icm · …'
    assert 'calibrated.icm · …' in window.display.colour_management()
    prop(window, 'icc-profile', str(tmp_path / 'previous.icm'))    # a late readback of an earlier pick
    assert menu.icc_value() == 'calibrated.icm · …'
    prop(window, 'icc-profile', str(good))
    assert menu.icc_value() == 'calibrated.icm'
    assert 'Colour management: ICC profile calibrated.icm (chosen file)' in window.display.colour_management()
    # A profile mpv cannot load (its log): the row, the status and the next change say so.
    log_line = {'event': 'log-message', 'level': 'error', 'prefix': 'vo/gpu-next/libplacebo',
                'text': 'lcms2: Corrupted tag table\n'}
    window._event({**log_line, 'level': 'info', 'text': 'Opened ICC profile\n'})
    window._event({**log_line, 'level': 'warn', 'prefix': 'cplayer', 'text': 'icc-profile: something\n'})
    window._event({**log_line, 'text': 'Unsupported ICC rendering intent\n'})     # not a failure to open
    assert menu.icc_value() == 'calibrated.icm'
    window._event(log_line)
    assert menu.icc_value() == 'Not used · profile cannot be read'
    assert 'Colour management: none · the ICC profile cannot be read' in window.display.colour_management()
    # A new file keeps mpv's profile (it reads it only when the path changes, and says
    # nothing again: measured), so the verdict stands, and so it does on another apply.
    window._event({'event': 'start-file'})
    window.display.apply()
    assert menu.icc_value() == 'Not used · profile cannot be read'
    # A new mpv reads the profile again: the verdict is void until mpv says it again.
    monkeypatch.setattr(window.display, 'probe', lambda: window.display.info)     # the same monitor
    window.display.arguments()
    assert window.display.icc_error == '' and menu.icc_value() == 'calibrated.icm'
    # Long after the profile was loaded, an ICC failure is a video's own embedded profile.
    window.display.icc_watch_until = 0.0
    window._event({**log_line, 'text': 'Failed opening ICC profile\n'})
    assert window.display.icc_error == ''
    window._event({'event': 'start-file'})                     # a new file is not a new profile
    window._event({**log_line, 'text': 'Failed opening ICC profile\n'})
    assert window.display.icc_error == ''
    window.display.arguments()
    window._event({**log_line, 'text': 'Failed opening ICC profile\n'})
    assert menu.icc_value() == 'Not used · profile cannot be read'
    # Auto on another monitor with another Windows profile: mpv queries it again.
    window.set_display_setup(icc_mode='auto')
    window._event({**log_line, 'text': 'Failed opening ICC profile\n'})
    assert window.display.icc_error
    window.display.info = replace(window.display.info, sdr_profile_name='Other monitor.icm')
    window.display.apply()
    assert window.display.icc_error == ''
    # Off; Auto again; the file stays offered.
    menu.open_page('icc')
    assert 'Profile file calibrated.icm' in names(menu)
    click(menu, 'Off')
    assert menu.icc_value() == 'Off' and ('icc-profile', '') in window.fake.sets()
    assert window.display.icc_error == ''                       # another choice: mpv's verdict is void
    # HDR output: Windows' calibration; the row says so.
    window.display.info = HDR
    window.set_display_setup(icc_mode='file')
    assert menu.icc_value() == 'Not used · HDR output'


def test_the_profile_file_is_read_only_when_chosen_started_or_applied(window, monkeypatch, tmp_path):
    good = tmp_path / 'calibrated.icm'
    good.write_bytes(icc_header() + bytes(200))
    window.display.info = SDR_CLASSIC
    window.set_display_setup(icc_mode='file', icc_file=str(good))
    reads = []
    monkeypatch.setattr(local_app.display_probe, 'icc_file_problem',
                        lambda path: reads.append(path) or '')
    menu = window.settings_menu
    for _ in range(3):
        menu.open_page('icc')
        menu.icc_value()
        menu.open_page('video')
        window.display.status()
    assert reads == []                                          # menus and status use what was read
    window.display.apply()
    assert reads == [str(good)]
    window.display.arguments()
    assert reads == [str(good)] * 2


def test_the_outputs_options_go_to_mpv_as_one_command(window):
    """Another output (here Windows HDR found on): the renderer's options it changes reach mpv as one command, which
    mpv's renderer takes in one update."""
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.display.info = HDR
    window.fake.clear()
    window.display.apply()
    assert window.fake.together('hdr-reference-white', 'sub-hdr-peak')


# ------------------------------------------------------------------ ranges on the Video page
def test_input_and_output_range_are_on_the_video_page(window):
    menu = window.settings_menu
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    menu.open_page('display')
    assert not any(n.startswith(('Input range', 'Output range')) for n in names(menu))
    menu.open_page('video')
    assert 'Input range Auto · Limited' in names(menu) and 'Output range Auto · Full' in names(menu)
    click(menu, 'Input range Auto · Limited')
    assert menu.page == 'input_range'
    click(menu, 'Full (0–255)')
    assert window.display.setup.input_range == 'full' and menu.page == 'video'
    # Changed during a video, the input range is that video's (design 11.29); the setting, the
    # same key, keeps the default until it is used for every video.
    from luxacris import local_film
    assert not window.settings.contains('display/input_range')
    assert local_film.feature_of(window).own() == {'hdr': {'input_range': 'full'}}
    assert 'Input range Full · file Limited' in names(menu)
    menu.options('output_range')
    click(menu, 'Limited (16–235)')
    assert window.display.setup.output_range == 'limited' and menu.page == 'video'
    assert window.settings.value('display/output_range') == 'limited'   # the output's: for every video
    assert menu.PARENTS['input_range'] == menu.PARENTS['output_range'] == 'video'


# ------------------------------------------------------------------ the subtitles' white (menu)
def test_the_subtitle_brightness_page(window):
    menu = window.settings_menu
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.display.info = HDR
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-target-params', PQ_TARGET)
    prop(window, 'sub-hdr-peak', 203)
    menu.open_page('subtitles')
    assert 'Brightness in HDR 203 nits' in slider_names(menu)          # a slider on the Subtitles page
    assert 'sub_hdr' not in menu.TITLES
    shown = slider(menu, 'Brightness in HDR')
    assert [(s['label'], s['title'], s['tip']) for s in shown.steps] == [
        ('Windows', 'Windows SDR white', '160 nits'), ('100', '100 nits', ''), ('150', '150 nits', ''),
        ('203', '203 nits', 'Default'), ('250', '250 nits', ''), ('300', '300 nits', '')]
    assert [s['checked'] for s in shown.steps] == [False, False, False, True, False, False]
    window.fake.clear()
    pick(menu, 'Brightness in HDR', '300 nits')
    assert window.display.setup.sub_white == 300 and ('sub-hdr-peak', 300) in window.fake.sets()
    assert window.settings.value('display/sub_white') == '300' and menu.page == 'subtitles'
    assert 'Brightness in HDR 203 nits' in slider_names(menu)          # mpv has not read it back yet
    assert menu.focusWidget().property('title') == 'Brightness in HDR'    # the pick keeps the slider in focus
    held = slider(menu, 'Brightness in HDR')
    held.track.setSliderDown(True)          # the handle held: mpv's reply waits, the page is not rebuilt under it
    prop(window, 'sub-hdr-peak', 300)
    assert slider(menu, 'Brightness in HDR') is held and 'Brightness in HDR 203 nits' in slider_names(menu)
    held.track.setSliderDown(False)
    menu.refresh_values()                   # the next status read after the release
    assert 'Brightness in HDR 300 nits' in slider_names(menu)          # the open page follows mpv
    window.set_display_setup(sub_white=180)                              # a saved level between the steps
    menu.open_page('subtitles')
    assert step_titles(menu, 'Brightness in HDR')[3:5] == ['180 nits', '203 nits']
    assert slider(menu, 'Brightness in HDR').steps[3]['tip'] == 'Custom'
    # mpv names 203 'sdr'; its 'auto' takes the Windows white (hdr-reference-white).
    prop(window, 'sub-hdr-peak', 'sdr')
    assert sub_white_value(window) == '203 nits'
    prop(window, 'sub-hdr-peak', 'auto')
    assert sub_white_value(window) == 'Windows'
    window.set_display_setup(sub_white=0)
    prop(window, 'sub-hdr-peak', 160)
    assert sub_white_value(window) == 'Windows · 160 nits'
    # Over SDR video subtitles follow the video's white; on an SDR output, the SDR white.
    prop(window, 'video-params', SDR_VIDEO)
    assert sub_white_value(window) == 'Not used · SDR video'
    window.set_display_setup(mode='sdr')
    prop(window, 'video-target-params', {**PQ_TARGET, 'gamma': 'gamma2.2'})
    assert sub_white_value(window) == 'Not used · SDR output'


def test_a_restart_restores_the_subtitles_white_and_the_profile(tmp_path, monkeypatch):
    qapp()
    started = []
    monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: started.append(k))
    monkeypatch.setattr(local_app.display_probe, 'display_info', lambda target=None: HDR)
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/sub_white', '250')
    settings.setValue('display/icc_mode', 'off')
    window = local_app.LocalPlayerWindow(settings=settings, library=local_app.Library(tmp_path / 'lib.json'))
    try:
        window._start_backend()
        assert '--sub-hdr-peak=250' in started[0]['extra']
        assert {'icc-profile', 'icc-profile-auto', 'sub-hdr-peak'} <= set(backend.OBSERVED)   # both players read them back
        assert window.display.setup.icc_mode == 'off'
    finally:
        window.close()


# ------------------------------------------------------------------ sync to the display
def test_sync_to_the_display_persists_and_reads_mpv_back(window):
    menu = window.settings_menu
    sync = feature(window, RefreshRateFeature)
    # On by default (SYNC_DEFAULT): mpv starts with it; nothing is stored until the viewer chooses
    assert sync.sync == 'display-resample' and sync.arguments() == ['--video-sync=display-resample']
    assert window.settings.value('display/refresh_sync') is None
    menu.open_page('refresh')
    window.fake.clear()
    click(menu, next(n for n in names(menu) if n.startswith('Sync video to the display on')))
    assert sync.sync == 'audio' and ('video-sync', 'audio') in window.fake.sets()
    assert window.settings.value('display/refresh_sync') == 'audio' and sync.arguments() == []
    assert sync.sync_value().startswith('Off')
    # off, against the default: the Video page's Refresh rate row says so, whatever the switching policy
    assert dict((r[0], r[1]) for r in menu.video_rows())['Refresh rate'] == 'Off · display sync off'
    assert 'Sync video to the display off' in names(menu)
    window.fake.clear()
    click(menu, 'Sync video to the display off')
    assert sync.sync == 'display-resample' and ('video-sync', 'display-resample') in window.fake.sets()
    assert window.settings.value('display/refresh_sync') == 'display-resample' and menu.page == 'refresh'
    assert sync.arguments() == ['--video-sync=display-resample']
    assert sync.sync_value() == 'On · …'                        # mpv has not reported it yet
    prop(window, 'video-sync', 'display-resample')
    assert sync.sync_value() == 'On'                            # no file
    fake = window.fake
    load(window, fake, window.files['Ep 1.mkv'])
    prop(window, 'video-params', SDR_VIDEO)
    prop(window, 'pause', False)
    prop(window, 'display-fps', 60.0)
    # mpv never sends display-sync-active as an observed property: it is polled while
    # sync is on and the video plays, and the speed is asked only while sync runs.
    assert 'display-sync-active' not in window.observed_properties()
    assert sync._sync_timer.isActive()
    assert sync.sync_value() == 'On · …'                        # not asked yet
    fake.clear()
    sync.poll_sync()
    assert fake.queries('display-sync-active') and not fake.queries('video-speed-correction')
    fake.reply(window, 'display-sync-active', True)
    assert sync.sync_value() == 'On · active'
    fake.reply(window, 'video-speed-correction', 1.001)
    assert sync.sync_value() == 'On · speed +0.10 %'
    fake.clear()
    sync.poll_sync()
    fake.reply(window, 'display-sync-active', True)
    fake.reply(window, 'video-speed-correction', 1.0)
    assert sync.sync_value() == 'On · speed unchanged'
    # The Video page's Refresh rate row says nothing of sync while it is on, the default.
    assert dict((r[0], r[1]) for r in menu.video_rows())['Refresh rate'] == 'Off'
    # mpv's other reasons to leave display sync.
    fake.clear()
    sync.poll_sync()
    fake.reply(window, 'display-sync-active', False)
    assert sync.sync_speed is None
    refreshed = []
    menu.refresh_status, shown = (lambda: refreshed.append(True)), menu.refresh_status
    prop(window, 'pause', True)
    menu.refresh_status = shown
    assert refreshed                                            # an open menu shows the pause at once
    assert not sync._sync_timer.isActive()                      # paused: asked once, not polled
    assert sync.sync_value() == 'On · paused'
    fake.reply(window, 'display-sync-active', True)              # as mpv keeps it while paused
    fake.reply(window, 'video-speed-correction', 1.0)
    assert sync.sync_value() == 'On · paused'
    fake.reply(window, 'display-sync-active', False)
    prop(window, 'pause', False)
    assert sync._sync_timer.isActive()
    prop(window, 'display-fps', 0.0)
    assert sync.sync_value() == 'Not used · display rate unknown'
    prop(window, 'display-fps', 60.0)
    sync.minimized = True
    assert sync.sync_value() == 'Not used · minimized'
    sync.minimized = False
    # mpv leaves display sync while the sound is bitstreamed: the row says why.
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3', 'samplerate': 48000})
    assert sync.sync_value() == 'Not used · bitstreaming'
    prop(window, 'audio-out-params', {'format': 'floatp', 'samplerate': 48000})
    window.video_fps = 0.5
    assert sync.sync_value() == 'Not used · still frames'
    window.video_fps = 23.976
    assert sync.sync_value() == 'On · …'
    sync.poll_sync()
    answer_latest_sync(window, False)
    assert sync.sync_value() == 'On · not active'
    menu.open_page('refresh')
    click(menu, 'Sync video to the display on not active')
    assert sync.sync == 'audio' and ('video-sync', 'audio') in window.fake.sets()
    assert not sync._sync_timer.isActive() and sync.sync_value() == 'Off · …'
    # A reply that comes after the switch is ignored.
    sync.sync = 'display-resample'
    sync.poll_sync()
    sync.sync = 'audio'
    fake.reply(window, 'display-sync-active', True)
    assert 'display-sync-active' not in sync.sync_readback


def answer_latest_sync(window, active):
    request = window.fake.queries('display-sync-active')[-1]
    window._event({'request_id': request, 'error': 'success', 'data': active})


def confirm_sync(window):
    """Deliver the new request at the end of the confirmation interval."""
    timer = window._refresh_feature()._sync_check
    assert timer.isActive() and timer.isSingleShot()
    assert timer.interval() == SYNC_SETTLE_MS and timer.timerType() == Qt.TimerType.PreciseTimer
    timer.stop()
    timer.timeout.emit()
    return window.fake.queries('display-sync-active')[-1]


def test_fit_reads_mpvs_own_display_sync(window):
    """display_sync_said_off: mpv's polled display-sync-active false while Sync to the display asks for it (Fit to
    this GPU then charges no output stages' renders: the audio clock); not before mpv answers, nor while it syncs."""
    sync = feature(window, RefreshRateFeature)
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'pause', False)
    assert not window.display_sync_said_off()
    for value, off in ((False, True), (True, False), (False, True)):
        sync.poll_sync()
        window.fake.reply(window, 'display-sync-active', value)
        assert window.display_sync_said_off() is not off
        confirm_sync(window)
        answer_latest_sync(window, value)
        assert window.display_sync_said_off() is off


def test_sync_polling_stops_with_the_file(window):
    sync = feature(window, RefreshRateFeature)
    assert sync.sync == 'display-resample'              # on by default
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'pause', False)
    assert sync._sync_timer.isActive()
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', True)
    assert sync.sync_readback['display-sync-active'] is True
    # A seek or a new file: mpv decides again; a closed file forgets it.
    window.fake.clear()
    window._event({'event': 'playback-restart'})
    assert sync._sync_timer.isActive()
    sync.file_closed()
    assert not sync._sync_timer.isActive() and 'display-sync-active' not in sync.sync_readback


def test_sync_to_the_display_is_restored(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_sync': 'display-resample'})
    try:
        assert feature(window, RefreshRateFeature).arguments() == ['--video-sync=display-resample']
        observed = set(window.observed_properties())
        assert 'video-sync' in observed and not set(SYNC_POLLED) & observed     # polled, never observed
    finally:
        window.close()
    # the viewer's Off stays off; a value this player does not know is the default
    for folder, stored, mode in (('b', 'audio', 'audio'), ('c', 'tempo', 'display-resample')):
        window, fake = make_window(tmp_path / folder, monkeypatch, settings={'display/refresh_sync': stored})
        try:
            assert feature(window, RefreshRateFeature).sync == mode, stored
        finally:
            window.close()


# ------------------------------------------------------------------ maximum volume and ReplayGain
def test_maximum_volume_sets_the_slider_and_mpv(window):
    menu = window.settings_menu
    volume = feature(window, VolumeFeature)
    assert volume.arguments() == ['--volume-max=100'] and feature(window, ReplayGainFeature).arguments() == [
        '--replaygain=no']
    assert window.volume.maximum() == 100
    menu.open_page('audio')
    assert 'Maximum volume 100 %' in slider_names(menu) and 'volume_max' not in menu.TITLES   # a slider
    assert step_titles(menu, 'Maximum volume') == ['100 %', '130 %', '150 %', '200 %']
    window.fake.clear()
    pick(menu, 'Maximum volume', '150 %')
    assert window.volume.maximum() == 150 and ('volume-max', 150) in window.fake.sets()
    assert menu.page == 'audio' and menu.focusWidget().property('title') == 'Maximum volume'
    assert window.settings.value('audio/volume_max') == 150 or window.settings.value('audio/volume_max') == '150'
    window.volume.setValue(140)
    assert ('volume', 140) in window.fake.sets()
    prop(window, 'volume-max', 150.0)
    assert volume.volume_max_value() == '150 %'
    # Lowering it caps the volume, and mpv gets the lower volume.
    window.fake.clear()
    volume.set_volume_max(100)
    assert window.volume.value() == 100 and ('volume', 100) in window.fake.sets()


def test_a_saved_volume_above_100_survives_a_restart(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, settings={'audio/volume_max': '200', 'volume': 180,
                                                                'audio/replaygain': 'album'})
    try:
        assert window.volume.maximum() == 200 and window.volume.value() == 180
        assert feature(window, VolumeFeature).arguments() == ['--volume-max=200']
        assert feature(window, ReplayGainFeature).arguments() == ['--replaygain=album']
        assert {'volume-max', 'replaygain'} <= set(window.observed_properties())
    finally:
        window.close()
    window, fake = make_window(tmp_path / 'b', monkeypatch, settings={'audio/volume_max': '7', 'volume': 180})
    try:
        assert window.volume.maximum() == 100 and window.volume.value() == 100
    finally:
        window.close()


def test_replaygain_names_the_tracks_gain(window):
    menu = window.settings_menu
    volume = feature(window, ReplayGainFeature)
    assert gain_text(-6.5) == '−6.5 dB' and gain_text(1.25) == '+1.2 dB'
    tagged = {**AUDIO[1], 'replaygain-track-gain': -6.5, 'replaygain-track-peak': 0.9}
    assert track_gain(tagged, 'track') == (-6.5, 'track')
    assert track_gain(tagged, 'album') == (-6.5, 'track')       # no album gain: mpv uses the track's
    assert track_gain({**tagged, 'replaygain-album-gain': -7.0}, 'album') == (-7.0, 'album')
    assert track_gain(AUDIO[1], 'track') is None and track_gain(tagged, 'no') is None
    menu.open_page('audio')
    click(menu, 'ReplayGain Off')
    window.fake.clear()
    click(menu, 'Track')
    assert volume.replaygain == 'track' and ('replaygain', 'track') in window.fake.sets()
    assert window.settings.value('audio/replaygain') == 'track' and menu.page == 'audio'
    prop(window, 'replaygain', 'track')
    load(window, window.fake, window.files['Ep 1.mkv'], tracks=[AUDIO[0], tagged])
    assert volume.replaygain_value() == 'Track · −6.5 dB'
    volume.set_replaygain('album')
    prop(window, 'replaygain', 'album')
    assert volume.replaygain_value() == 'Album · −6.5 dB (track)'
    load(window, window.fake, window.files['Ep 2.mkv'])
    assert volume.replaygain_value() == 'Album · no tags in this file'
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-out-params', {'format': 'spdif-truehd'})
    assert volume.replaygain_value() == 'Not used · bitstreaming'


def test_fit_rejudges_when_the_display_clock_stops_and_resumes(window, monkeypatch):
    sync = window._refresh_feature()
    load(window, window.fake, window.files['Ep 1.mkv'])
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24.0)
    window.display_fps = 120.0
    for active, limit in ((False, 1000 / 24), (True, 1000 / 60)):
        sync.poll_sync()
        window.fake.reply(window, 'display-sync-active', active)
        confirm_sync(window)
        answer_latest_sync(window, active)
        assert window.frame_budget() == pytest.approx(limit)
        assert window._tier_rate_budget == window._tier_rate_key()


def test_fit_rechecks_output_when_both_clocks_give_the_same_frame_time(window, monkeypatch):
    load(window, window.fake, window.files['Ep 1.mkv'])
    monkeypatch.setattr(window, 'filtered_fps', lambda: 60.0)
    window.display_fps = 120.0
    sync = window._refresh_feature()
    window._tier_rate_changed()
    before = window._tier_rate_budget
    assert window._tier_renders() == 2
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', False)
    assert window.frame_budget() == pytest.approx(1000 / 60)
    confirm_sync(window)
    window.fake.reply(window, 'display-sync-active', False)
    assert window._tier_renders() == 1 and window._tier_rate_budget != before


def test_a_brief_loss_of_display_sync_keeps_the_quality_step(window, monkeypatch):
    load(window, window.fake, window.files['Ep 1.mkv'])
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24.0)
    window.display_fps = 120.0
    sync = window._refresh_feature()
    lead = window.frame_budget()
    assert lead == pytest.approx(1000 / 60)
    window._tier_take(('restore_chroma',), lead, 23, cached=False)
    changes, notes = [], []
    monkeypatch.setattr(window, 'apply_picture', lambda: changes.append(window.tier_steps))
    monkeypatch.setattr(window, '_player_note', notes.append)
    for active in (False, False, True):
        sync.poll_sync()
        window.fake.reply(window, 'display-sync-active', active)
        assert sync.sync_readback['display-sync-active'] is active
        assert window.frame_budget() == lead and window.tier_steps == ('restore_chroma',)
    assert sync._sync_check is None and not changes and not notes


@pytest.mark.parametrize('cancel', ['seek', 'playback-restart', 'sync-resumed'])
def test_cancelled_confirmation_cannot_switch_the_clock(window, cancel):
    load(window, window.fake, window.files['Ep 1.mkv'])
    sync = window._refresh_feature()
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', False)
    pending = confirm_sync(window)
    if cancel == 'sync-resumed':
        sync.poll_sync()
        answer_latest_sync(window, True)
    else:
        window._event({'event': cancel})
    assert pending in window._requests
    window._event({'request_id': pending, 'error': 'success', 'data': False})
    assert sync._sync_check is None and window._display_synced()


@pytest.mark.parametrize('change', ['new-file', 'sync-off-and-on'])
@pytest.mark.parametrize('new_reply_first', [False, True])
def test_display_sync_replies_belong_to_the_current_file_and_choice(window, change, new_reply_first):
    load(window, window.fake, window.files['Ep 1.mkv'])
    sync = window._refresh_feature()
    sync.poll_sync()
    old = window.fake.queries('display-sync-active')[-1]
    if change == 'new-file':
        load(window, window.fake, window.files['Ep 2.mkv'])
    else:
        sync.set_sync('audio')
        sync.set_sync('display-resample')
    sync.poll_sync()
    if new_reply_first:
        answer_latest_sync(window, True)
    assert old in window._requests
    window._event({'request_id': old, 'error': 'success', 'data': False})
    assert sync.sync_readback.get('display-sync-active') is (True if new_reply_first else None)
    assert sync._sync_check is None and window._display_synced()
    if not new_reply_first:
        answer_latest_sync(window, True)
    assert sync.sync_readback['display-sync-active'] is True


def test_a_failed_poll_keeps_the_last_confirmed_clock(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    sync = window._refresh_feature()
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', False)
    confirm_sync(window)
    window.fake.reply(window, 'display-sync-active', False)
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', None, error='error')
    assert window.display_sync_said_off()


@pytest.mark.parametrize('hz', [60.0, 120.0])
def test_a_confirmed_clock_change_updates_the_sounds_wait_for_the_screen(window, monkeypatch, hz):
    load(window, window.fake, window.files['Ep 1.mkv'])
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24.0)
    prop(window, 'current-gpu-context', 'winvk')
    prop(window, 'display-fps', hz)
    wait = 3 / hz
    assert window._screen_lag_sent == pytest.approx(wait)
    sync = window._refresh_feature()
    window.fake.clear()
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', False)
    assert window.screen_lag() == pytest.approx(wait)
    confirm_sync(window)
    window.fake.reply(window, 'display-sync-active', False)
    assert window.screen_lag() == 0 and window._screen_lag_sent == 0
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', True)
    assert window._screen_lag_sent == 0
    confirm_sync(window)
    answer_latest_sync(window, True)
    assert window._screen_lag_sent == pytest.approx(wait)
    assert [v for k, v in window.fake.sets() if k == 'audio-delay'] == pytest.approx([0, wait])


@pytest.mark.parametrize('change', ['new-file', 'sync-off-and-on'])
def test_a_previous_confirmation_cannot_change_the_new_pictures_clock(window, change):
    load(window, window.fake, window.files['Ep 1.mkv'])
    sync = window._refresh_feature()
    sync.poll_sync()
    window.fake.reply(window, 'display-sync-active', False)
    old = confirm_sync(window)
    if change == 'new-file':
        load(window, window.fake, window.files['Ep 2.mkv'])
    else:
        sync.set_sync('audio')
        sync.set_sync('display-resample')
    sync.poll_sync()
    answer_latest_sync(window, False)
    current = sync._sync_check
    assert old in window._requests
    window._event({'request_id': old, 'error': 'success', 'data': False})
    assert window._display_synced() and current.isActive() and sync._sync_check is current


def test_the_speed_shown_for_display_sync_belongs_to_the_current_file(window):
    def speed_request(filename):
        load(window, window.fake, window.files[filename])
        window._refresh_feature().poll_sync()
        answer_latest_sync(window, True)
        return window.fake.queries('video-speed-correction')[-1]

    first = speed_request('Ep 1.mkv')
    current = speed_request('Ep 2.mkv')
    window._event({'request_id': current, 'error': 'success', 'data': 1.0})
    window._event({'request_id': first, 'error': 'success', 'data': 1.01})
    assert window._refresh_feature().sync_speed == 1.0


def test_a_scheduled_sync_poll_stays_with_the_file_that_requested_it(window, monkeypatch):
    from luxacris import local_refresh

    load(window, window.fake, window.files['Ep 1.mkv'])
    polls = []

    class Timers(local_refresh.QTimer):
        @staticmethod
        def singleShot(ms, context, callback):
            polls.append(callback)

    monkeypatch.setattr(local_refresh, 'QTimer', Timers)
    window._refresh_feature()._sync_changed()
    old, = polls
    load(window, window.fake, window.files['Ep 2.mkv'])
    window.fake.clear()
    old()
    assert not window.fake.queries('display-sync-active')


def poll_clock(window, active):
    window._refresh_feature().poll_sync()
    answer_latest_sync(window, active)


def test_a_seek_keeps_its_clock_until_playback_resumes(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    window._event({'event': 'seek'})
    poll_clock(window, False)
    sync = window._refresh_feature()
    assert sync.sync_readback['display-sync-active'] is False and sync._sync_check is None
    window._event({'event': 'playback-restart'})
    poll_clock(window, False)
    assert window._display_synced()
    confirm_sync(window)
    answer_latest_sync(window, False)
    assert not window._display_synced()


@pytest.mark.parametrize('change', ['file', 'choice'])
def test_a_new_file_or_sync_choice_can_confirm_its_clock_during_an_unfinished_seek(window, change):
    load(window, window.fake, window.files['Ep 1.mkv'])
    window._event({'event': 'seek'})
    if change == 'file':
        load(window, window.fake, window.files['Ep 2.mkv'])
    else:
        sync = window._refresh_feature()
        sync.set_sync('audio')
        sync.set_sync('display-resample')
    poll_clock(window, False)
    confirm_sync(window)
    answer_latest_sync(window, False)
    assert window.display_sync_said_off()


def test_a_brief_return_to_display_sync_keeps_the_audio_clock(window, monkeypatch):
    load(window, window.fake, window.files['Ep 1.mkv'])
    changes = []
    monkeypatch.setattr(window, '_tier_rate_changed', lambda: changes.append(window._display_synced()))
    poll_clock(window, False)
    confirm_sync(window)
    answer_latest_sync(window, False)
    poll_clock(window, True)
    poll_clock(window, False)
    assert changes == [False] and window._refresh_feature()._sync_check is None


@pytest.mark.parametrize('change', ['file', 'choice'])
def test_a_confirmed_audio_clock_belongs_to_its_file_and_choice(window, change):
    load(window, window.fake, window.files['Ep 1.mkv'])
    poll_clock(window, False)
    confirm_sync(window)
    answer_latest_sync(window, False)
    if change == 'file':
        load(window, window.fake, window.files['Ep 2.mkv'])
    else:
        sync = window._refresh_feature()
        sync.set_sync('audio')
        sync.set_sync('display-resample')
    assert window._display_synced()


def test_another_inactive_reply_keeps_the_original_confirmation_time(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    poll_clock(window, False)
    timer = window._refresh_feature()._sync_check
    poll_clock(window, False)
    assert timer is window._refresh_feature()._sync_check and timer.isActive()


def test_closing_cancels_an_outstanding_clock_confirmation(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    poll_clock(window, False)
    request = confirm_sync(window)
    sync = window._refresh_feature()
    window.close()
    window._event({'request_id': request, 'error': 'success', 'data': False})
    assert sync._sync_check is None and not sync.sync_inactive


@pytest.mark.parametrize('failure', ['disconnected', 'send-failed'])
def test_a_clock_check_can_be_retried_after_the_connection_fails(window, monkeypatch, failure):
    load(window, window.fake, window.files['Ep 1.mkv'])
    poll_clock(window, False)
    sync = window._refresh_feature()
    timer = sync._sync_check
    timer.stop()
    with monkeypatch.context() as patch:
        if failure == 'disconnected':
            patch.setattr(type(window.backend), 'connected', property(lambda self: False))
        else:
            patch.setattr(window.backend, 'command', lambda *args: None)
        timer.timeout.emit()
    poll_clock(window, False)
    confirm_sync(window)
    answer_latest_sync(window, False)
    assert window.display_sync_said_off()


def test_fit_uses_the_audio_clock_on_the_first_bitstreamed_output(window, monkeypatch):
    load(window, window.fake, window.files['Ep 1.mkv'])
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24.0)
    prop(window, 'display-fps', 120.0)
    prop(window, 'current-gpu-context', 'winvk')
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.display_sync_said_off() and window.frame_budget() == pytest.approx(1000 / 24)
    assert window._tier_rate_budget == window._tier_rate_key() and window._screen_lag_sent == 0


@pytest.mark.parametrize('output', ['spdif-ac3', 'floatp'])
def test_fit_after_motion_follows_the_current_sound_output(window, monkeypatch, output):
    load(window, window.fake, window.files['Ep 1.mkv'])
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24.0)
    prop(window, 'display-fps', 120.0)
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    poll_clock(window, False)
    window._motion_wants_sync = True
    window.apply_video_sync()
    assert window.motion_sync_mode() == 'display-vdrop'
    poll_clock(window, True)
    prop(window, 'audio-out-params', {'format': output})
    window._motion_wants_sync = False
    window.apply_video_sync()
    assert window.frame_budget() == pytest.approx(1000 / (24 if output == 'spdif-ac3' else 60))


def test_a_replacement_file_waits_for_its_own_sound_output(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    window._ask_audio('audio-out-params')
    old = window.fake.queries('audio-out-params')[-1]
    load(window, window.fake, window.files['Ep 2.mkv'])
    prop(window, 'audio-params', {'format': 'floatp'})
    window._event({'request_id': old, 'error': 'success', 'data': {'format': 'spdif-ac3'}})
    assert not window.display_sync_said_off()
    window.fake.reply(window, 'audio-out-params', {'format': 'floatp'})
    assert window._clock_has_output() and not window.display_sync_said_off()


def test_switching_audio_tracks_counts_only_the_new_tracks_output(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.display_sync_said_off()
    for aid, previous, current in ((2, 'spdif-ac3', 'floatp'), (1, 'floatp', 'spdif-ac3')):
        window.select_audio(aid)
        prop(window, 'audio-out-params', {'format': previous})
        prop(window, 'audio-params', {'format': current})
        assert not window.display_sync_said_off()
        window._ask_audio('audio-out-params')
        window.fake.reply(window, 'audio-out-params', {'format': current})
        assert window.display_sync_said_off() is (current == 'spdif-ac3')


def test_a_cached_picture_that_fits_bitstreamed_sound_keeps_restore(window):
    from luxacris import quality_tiers as qt
    from test_quality_tiers import only_ladder_steps, play

    load(window, window.fake, window.files['Ep 1.mkv'])
    play(window, fps=24)
    prop(window, 'display-fps', 120.0)
    only_ladder_steps(window, 'restore_chroma')
    window.apply_picture()
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    reading = qt.Costs(23, restore=12, restore_chroma=10, between=1, arrival=1,
                       frame_with_output=23, passes=(.125,) * 8)
    assert qt.cache().put(window._tier_key, reading)
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.tier_steps == ()


def test_a_video_only_file_ignores_an_audio_output_report(window):
    load(window, window.fake, window.files['Ep 1.mkv'],
         tracks=[{'type': 'video', 'id': 1, 'selected': True}], aid='no')
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert not window.display_sync_said_off()


def test_an_output_requested_while_switching_cannot_become_the_next_tracks_output(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'current-ao', 'wasapi')
    window.select_audio(2)
    window._ask_audio('audio-out-params')
    pending = tuple(window.fake.queries('audio-out-params'))
    prop(window, 'audio-params', {'format': 'floatp'})
    for request in pending:
        window._event({'request_id': request, 'error': 'success', 'data': {'format': 'spdif-ac3'}})
    assert not window.display_sync_said_off()


def bitstream_on_receiver(window):
    window.audio = replace(window.audio, passthrough=('ac3',))
    load(window, window.fake, window.files['Ep 1.mkv'], aid=2)
    prop(window, 'display-fps', 120.0)
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    prop(window, 'video-sync', 'display-resample')
    assert window.audio_bitstreamed()


def test_switching_between_receiver_tracks_keeps_the_cached_picture(window):
    from luxacris import quality_tiers as qt
    from test_quality_tiers import only_ladder_steps, play

    bitstream_on_receiver(window)
    play(window, fps=24)
    prop(window, 'display-fps', 120.0)
    only_ladder_steps(window, 'restore_chroma')
    window.apply_picture()
    assert qt.cache().put(window._tier_key, qt.Costs(23, restore=12, restore_chroma=10))
    window.select_audio(3)
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.frame_budget() == pytest.approx(1000 / 24) and window.tier_steps == ()


def test_switching_between_receiver_tracks_keeps_motions_sync(window):
    bitstream_on_receiver(window)
    window._motion_wants_sync = True
    window.apply_video_sync()
    assert window.motion_sync_mode() == 'display-vdrop'
    window.fake.clear()
    window.select_audio(3)
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert not [v for k, v in window.fake.sets() if k == 'video-sync']


def test_switching_between_receiver_tracks_keeps_the_screens_wait(window, monkeypatch):
    bitstream_on_receiver(window)
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24)
    prop(window, 'current-gpu-context', 'winvk')
    prop(window, 'display-fps', 120.0)
    window.fake.clear()
    window.select_audio(3)
    assert window.screen_lag() == 0 and not [v for k, v in window.fake.sets() if k == 'audio-delay']


def test_the_sync_row_keeps_bitstreaming_until_the_new_receiver_track_reports_pcm(window):
    bitstream_on_receiver(window)
    sync = window._refresh_feature()
    window.select_audio(3)
    prop(window, 'audio-out-params', None)
    prop(window, 'audio-params', {'format': 'floatp'})
    assert sync.sync_value() == 'Not used · bitstreaming'
    prop(window, 'audio-out-params', {'format': 'floatp'})
    assert not window.audio_bitstreamed() and sync.sync_value() == 'On · …'


def test_an_uncovered_track_drops_the_previous_bitstream_immediately(window):
    bitstream_on_receiver(window)
    window.select_audio(1)  # TrueHD, only AC-3 is enabled
    assert not window.audio_bitstreamed()


def test_a_device_change_drops_the_previous_bitstream_immediately(window):
    bitstream_on_receiver(window)
    window._reload_output()
    assert not window.audio_bitstreamed()


def test_an_unchanged_output_on_the_next_file_rejudges_fit(window, monkeypatch):
    load(window, window.fake, window.files['Ep 1.mkv'], aid=2)
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24)
    prop(window, 'display-fps', 120.0)
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    load(window, window.fake, window.files['Ep 2.mkv'], aid=2)
    assert not window.audio_bitstreamed()
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.display_sync_said_off() and window._tier_rate_budget == window._tier_rate_key()


def test_unchanged_sound_leaves_the_pending_clock_check_running(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    poll_clock(window, False)
    check = window._refresh_feature()._sync_check
    prop(window, 'current-ao', 'wasapi')
    assert window._refresh_feature()._sync_check is check and check.isActive()


def test_the_next_pcm_output_can_use_display_sync_after_a_confirmed_audio_clock(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    poll_clock(window, False)
    confirm_sync(window)
    answer_latest_sync(window, False)
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'floatp'})
    assert window._display_synced()


def test_a_clock_reply_for_one_sound_output_cannot_describe_the_next(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    sync = window._refresh_feature()
    sync.poll_sync()
    old = window.fake.queries('display-sync-active')[-1]
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'floatp'})
    window._event({'request_id': old, 'error': 'success', 'data': True})
    assert sync.sync_readback.get('display-sync-active') is None


def test_an_unanswered_sync_reading_does_not_start_a_clock_change(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    poll_clock(window, None)
    assert window._refresh_feature()._sync_check is None


def test_a_track_switch_that_times_out_asks_for_the_output_again(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    before = window.fake.queries('audio-out-params')
    window._audio_switch_until = .1
    window._audio_switch_expired()
    assert len(window.fake.queries('audio-out-params')) == len(before) + 1
    window.fake.reply(window, 'audio-out-params', None)
    assert not window.audio_bitstreamed()


def test_a_new_file_can_report_sound_during_an_unfinished_track_switch(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    load(window, window.fake, window.files['Ep 2.mkv'], aid=2)
    assert not window._audio_switching()
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.display_sync_said_off()


def test_the_sync_row_uses_the_current_bitstream_before_the_last_poll(window):
    load(window, window.fake, window.files['Ep 1.mkv'])
    prop(window, 'video-sync', 'display-resample')
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    poll_clock(window, True)
    assert window._refresh_feature().sync_value() == 'Not used · bitstreaming'


def test_a_new_pcm_output_waits_for_its_own_speed(window):
    bitstream_on_receiver(window)
    poll_clock(window, True)
    window.fake.reply(window, 'video-speed-correction', 1.01)
    prop(window, 'audio-out-params', {'format': 'floatp'})
    sync = window._refresh_feature()
    assert sync.sync_value() == 'On · …'
    prop(window, 'pause', False)
    poll_clock(window, True)
    assert sync.sync_value() == 'On · active'


def start_receiver_picture(window, aid=2):
    from test_quality_tiers import only_ladder_steps, play

    window.audio = replace(window.audio, passthrough=('ac3',))
    tracks = [dict(t, selected=t['id'] == aid) if t['type'] == 'audio' else t for t in AUDIO]
    load(window, window.fake, window.files['Ep 1.mkv'], tracks=tracks, aid=aid)
    play(window, fps=24)
    prop(window, 'display-fps', 120.0)
    only_ladder_steps(window, 'restore_chroma')
    window.apply_picture()


@pytest.mark.parametrize(('ms', 'steps'), [(23, ()), (55, ('restore_chroma',))])
def test_a_new_receiver_track_waits_only_for_a_choice_that_depends_on_its_clock(window, ms, steps):
    from luxacris import quality_tiers as qt

    start_receiver_picture(window)
    assert qt.cache().put(window._tier_key, qt.Costs(ms, restore=ms - 3, restore_chroma=ms - 8))
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.tier_steps == steps


@pytest.mark.parametrize('result', ['floatp', 'spdif-ac3', None, 'timeout'])
def test_a_new_files_output_settles_its_cached_picture(window, result):
    from luxacris import quality_tiers as qt

    start_receiver_picture(window)
    assert qt.cache().put(window._tier_key, qt.Costs(23, restore=12, restore_chroma=10))
    assert not window._tier_judge_cached(window._tier_key, window.frame_budget())
    if result == 'timeout':
        timer = window._clock_start
        assert timer.isActive() and timer.isSingleShot() and 0 < timer.interval() <= 3000
        timer.stop()
        timer.timeout.emit()
    else:
        prop(window, 'audio-params', {'format': result or 'floatp'})
        if result is None:
            prop(window, 'current-ao', None)
        window._ask_audio('audio-out-params')
        window.fake.reply(window, 'audio-out-params', {'format': result} if result else None)
    assert window.tier_steps == (() if result == 'spdif-ac3' else ('restore_chroma',))


def test_a_receiver_track_adds_no_display_lead_before_its_output_is_known(window):
    start_receiver_picture(window)
    prop(window, 'current-gpu-context', 'winvk')
    assert window.screen_lag() == 0
    prop(window, 'audio-params', {'format': 'floatp'})
    prop(window, 'audio-out-params', {'format': 'floatp'})
    assert window._screen_lag_sent == pytest.approx(.025)


@pytest.mark.parametrize('source', ['passthrough-off', 'uncovered', 'video-only'])
def test_a_file_with_no_receiver_track_uses_the_lead_immediately(window, monkeypatch, source):
    if source != 'passthrough-off':
        window.audio = replace(window.audio, passthrough=('ac3',))
    if source == 'video-only':
        load(window, window.fake, window.files['Ep 1.mkv'], tracks=[{'type': 'video', 'selected': True}], aid='no')
    else:
        load(window, window.fake, window.files['Ep 1.mkv'], aid=1 if source == 'uncovered' else 2)
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24)
    prop(window, 'current-gpu-context', 'winvk')
    prop(window, 'display-fps', 120.0)
    assert not window.audio_clock_pending() and window.screen_lag() == pytest.approx(.025)


def test_a_new_open_can_wait_for_its_sound_before_the_file_is_loaded(window):
    from test_local_player import listed

    window.audio = replace(window.audio, passthrough=('ac3',))
    window.open_path(window.files['Ep 1.mkv'])
    listed(window)
    assert not window.loaded and window.audio_clock_pending()


def test_a_missing_output_format_while_the_device_opens_keeps_the_choice_pending(window):
    start_receiver_picture(window)
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', None)
    assert window.audio_clock_pending()
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.display_sync_said_off() and not window.audio_clock_pending()


def test_an_early_bitstream_report_waits_for_the_current_files_track(window):
    from test_local_player import listed

    window.audio = replace(window.audio, passthrough=('ac3',))
    window.open_path(window.files['Ep 1.mkv'])
    listed(window)
    window._event({'event': 'start-file'})
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    window._event({'event': 'file-loaded'})
    assert window.audio_clock_pending()
    prop(window, 'track-list', [dict(t, selected=t['id'] == 2) if t['type'] == 'audio' else t for t in AUDIO])
    assert window.display_sync_said_off() and not window.audio_clock_pending()


def test_a_starting_picture_takes_the_shared_step_while_the_second_depends_on_the_clock(window):
    from luxacris import quality_tiers as qt
    from test_quality_tiers import only_ladder_steps

    start_receiver_picture(window)
    only_ladder_steps(window, 'restore_chroma', 'restore')
    window.apply_picture()
    assert qt.cache().put(window._tier_key, qt.Costs(60, restore=46, restore_chroma=24))
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.tier_steps == ('restore_chroma',)


def test_a_stepped_picture_waits_for_a_clock_dependent_second_step(window):
    from luxacris import quality_tiers as qt

    start_receiver_picture(window)
    key = window._tier_step_key = 'picture with an earlier step'
    assert qt.cache().put(key, qt.Costs(23, restore=12, restore_chroma=10))
    assert not window._tier_judge_stepped(window.frame_budget(), window._tier_rate_key())
    assert window.tier_steps == ()


def test_an_existing_step_up_waits_when_only_the_audio_clock_has_room(window, monkeypatch):
    from luxacris import quality_tiers as qt

    start_receiver_picture(window)
    monkeypatch.setattr(window, '_tier_up_off', lambda: '')
    window.tier_up = True
    key = window._tier_up_key = 'picture with Double Max'
    assert qt.cache().put(key, qt.Costs(23))
    assert not window._tier_up_judge(window.frame_budget(), window._tier_rate_key())
    assert window.tier_up


def test_a_starting_picture_waits_when_the_audio_clock_would_measure_again(window):
    from luxacris import quality_tiers as qt

    start_receiver_picture(window)
    assert qt.cache().put(window._tier_key, qt.Costs(45, restore=37, restore_chroma=35))
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.tier_steps == ()


def test_a_reading_for_two_renders_cannot_choose_for_the_audio_clock(window):
    from luxacris import quality_tiers as qt

    start_receiver_picture(window)
    window._set_fps(60)
    assert window._tier_renders() == 2
    assert qt.cache().put(window._tier_key, qt.Costs(24, restore=14, restore_chroma=12, renders=2))
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.tier_steps == ()


@pytest.mark.parametrize('passthrough', [(), ('ac3',)])
def test_switching_to_an_encoded_multichannel_track_keeps_the_audio_clock(window, passthrough):
    bitstream_on_receiver(window)
    window.audio = replace(window.audio, passthrough=passthrough, encode_ac3=True)
    window.select_audio(1)  # TrueHD 7.1, decoded for Dolby Digital encoding
    assert window.display_sync_said_off()


def test_switching_to_stereo_gives_back_the_display_clock_with_encoding_on(window):
    bitstream_on_receiver(window)
    window.audio = replace(window.audio, passthrough=(), encode_ac3=True)
    window.select_audio(3)
    assert not window.audio_bitstreamed()


@pytest.mark.parametrize('passthrough', [(), ('ac3',)])
def test_an_encoded_files_first_cached_picture_keeps_restore_chroma(window, passthrough):
    from luxacris import quality_tiers as qt
    from test_quality_tiers import only_ladder_steps, play

    window.audio = replace(window.audio, passthrough=passthrough, encode_ac3=True)
    load(window, window.fake, window.files['Ep 1.mkv'], aid=1)
    play(window, fps=24)
    prop(window, 'display-fps', 120.0)
    only_ladder_steps(window, 'restore_chroma')
    window.apply_picture()
    assert qt.cache().put(window._tier_key, qt.Costs(23, restore=12, restore_chroma=10))
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.tier_steps == ()


@pytest.mark.parametrize('value', [None, {'samplerate': 48000}])
def test_a_track_switch_keeps_its_clock_until_the_output_reply_has_a_format(window, value):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'audio-params', {'format': 'floatp'})
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', value)
    assert window.display_sync_said_off()


@pytest.mark.parametrize('observed', [True, False], ids=['reported', 'asked'])
def test_an_output_with_only_a_sample_rate_keeps_the_first_picture_pending(window, observed):
    start_receiver_picture(window)
    prop(window, 'current-ao', 'wasapi')
    value = {'samplerate': 48000}
    if observed:
        prop(window, 'audio-out-params', value)
    else:
        window._ask_audio('audio-out-params')
        window.fake.reply(window, 'audio-out-params', value)
    assert window.audio_clock_pending()


def test_a_switch_from_pcm_keeps_the_display_clock_until_the_new_track_bitstreams(window):
    bitstream_on_receiver(window)
    prop(window, 'audio-out-params', {'format': 'floatp'})
    window.select_audio(3)
    assert not window.audio_bitstreamed()


def test_starting_the_next_file_discards_a_clock_kept_for_a_track_switch(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    assert window.audio_bitstreamed()
    window._event({'event': 'start-file'})
    assert not window.audio_bitstreamed()


def test_starting_another_file_waits_for_its_own_output(window):
    bitstream_on_receiver(window)
    assert not window.audio_clock_pending()
    window._event({'event': 'start-file'})
    assert window.audio_clock_pending()


def test_motions_own_clock_does_not_wait_for_the_starting_sound_output(window):
    start_receiver_picture(window)
    window._motion_wants_sync = True
    assert window.motion_sync_mode() and not window.audio_clock_pending()


def test_the_screen_delay_is_sent_when_the_starting_output_times_out(window):
    start_receiver_picture(window)
    prop(window, 'current-gpu-context', 'winvk')
    window.fake.clear()
    window._clock_start.stop()
    window._clock_start.timeout.emit()
    assert ('audio-delay', .025) in window.fake.sets()


def test_new_gpu_readings_keep_restore_chroma_until_the_output_settles(window, monkeypatch):
    from luxacris import quality_tiers as qt

    start_receiver_picture(window)
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    monkeypatch.setattr(window, '_render_stalled', lambda *_: False)
    reading = qt.Costs(23, restore=12, restore_chroma=10, frame_with_output=23, between=1, arrival=1)
    window._tier_reading(reading)
    window._tier_reading(reading)
    assert window.tier_steps == ()
    prop(window, 'audio-params', {'format': 'floatp'})
    prop(window, 'audio-out-params', {'format': 'floatp'})
    window._tier_reading(reading)
    window._tier_reading(reading)
    assert window.tier_steps == ('restore_chroma',)


def test_the_starting_audio_clock_prices_one_output_on_a_frame_rendered_ahead(window):
    from luxacris import quality_tiers as qt
    from test_quality_tiers import settled

    start_receiver_picture(window)
    window._tier_ahead_line(qt.AHEAD_ON)
    settled(window)
    cost = qt.Costs(51, frame_with_output=51, between=2, arrival=2, passes=(.125,) * 8,
                    restore=32, restore_chroma=30)
    assert qt.cache().put(window._tier_key, cost)
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    assert window.tier_steps == ('restore_chroma',)


def test_a_starting_audio_clock_can_save_sharpen_on_its_one_output(window, monkeypatch):
    from luxacris import quality_tiers as qt
    from test_quality_tiers import settled

    start_receiver_picture(window)
    window._tier_ahead_line(qt.AHEAD_ON)
    settled(window)
    order = ('sharpen',) + tuple(step for step in qt.LADDER if step != 'sharpen')
    plan = qt.Plan(order=order, allowed=frozenset(('sharpen', 'restore_chroma')))
    monkeypatch.setattr(window.presets, 'plan', lambda: plan)
    key = window._tier_step_key = 'picture with a previous step'
    cost = qt.Costs(41.85, frame_with_output=41.85, between=.4, arrival=.4, passes=(.125,) * 8,
                    sharpen=.3, redraw_sharpen=.3, restore=21, restore_chroma=20)
    for play in ('first', 'second'):
        assert qt.cache().put(key, cost, steps=('denoise',), over=True, play=play)
    assert qt.cache().confirmed(key)
    # Rendering ahead needs Restore luma only. One output on the audio clock fits with Sharpen off.
    window._tier_judge_stepped(window.frame_budget(), window._tier_rate_key())
    assert window.tier_steps == ()


def expired_audio_switch(window):
    window._audio_switch_until = .1
    window._audio_switch_expired()


def ended_receiver_track(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    expired_audio_switch(window)


def test_an_ended_track_releases_the_kept_clock_at_the_deadline(window):
    ended_receiver_track(window)
    assert not window.audio_bitstreamed()


@pytest.mark.parametrize('observed', [False, True], ids=['asked', 'reported'])
def test_an_ended_track_cannot_claim_the_last_devices_bitstream(window, observed):
    ended_receiver_track(window)
    if observed:
        prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    else:
        window.fake.reply(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert not window.display_sync_said_off()


def test_a_reopened_device_accepts_the_new_decoders_pcm_format(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'audio-params', {'format': 'floatp'})
    window.fake.reply(window, 'audio-out-params', {'format': 'floatp'})
    assert not window.audio_bitstreamed() and window._clock_output_current


def test_a_device_that_could_not_open_stops_claiming_bitstreamed_sound(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'current-ao', None)
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    expired_audio_switch(window)
    window.fake.reply(window, 'audio-out-params', None)
    assert not window.audio_bitstreamed() and window.audio_status()[0] == 'No output'


def test_a_receiver_start_waits_if_the_device_has_not_answered(window):
    start_receiver_picture(window)
    prop(window, 'audio-params', {'format': 'floatp'})
    window.fake.reply(window, 'audio-out-params', None)
    assert window.audio_clock_pending()


def test_an_absent_device_cannot_confirm_a_retained_bitstream_format(window):
    ended_receiver_track(window)
    prop(window, 'current-ao', '')
    prop(window, 'audio-params', {'format': 'floatp'})
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert not window.audio_bitstreamed()


def test_a_format_requested_before_the_new_decoder_cannot_set_its_clock(window):
    ended_receiver_track(window)
    old = window.fake.queries('audio-out-params')[-1]
    prop(window, 'audio-params', {'format': 'floatp'})
    window._event({'request_id': old, 'error': 'success', 'data': {'format': 'spdif-ac3'}})
    assert not window.audio_bitstreamed()


def test_the_next_file_cannot_use_the_previous_files_decoder(window):
    bitstream_on_receiver(window)
    window._event({'event': 'start-file'})
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert not window.audio_bitstreamed()


@pytest.mark.parametrize('event', ['seek', 'playback-restart'])
def test_returning_to_a_tracks_sound_asks_for_its_decoder_again(window, monkeypatch, event):
    ended_receiver_track(window)
    monkeypatch.setattr(window, 'AUDIO_QUERY_MS', (0,))
    window.fake.clear()
    window._event({'event': event})
    QTest.qWait(1)
    assert window.fake.queries('audio-params')


@pytest.mark.parametrize('observed', [False, True], ids=['asked', 'reported'])
def test_a_returning_decoder_asks_for_the_output_even_if_its_format_was_kept(window, observed):
    ended_receiver_track(window)
    window._ask_audio('audio-params')
    before = len(window.fake.queries('audio-out-params'))
    if observed:
        prop(window, 'audio-params', {'format': 'spdif-ac3'})
    else:
        window.fake.reply(window, 'audio-params', {'format': 'spdif-ac3'})
    assert len(window.fake.queries('audio-out-params')) > before
    window.fake.reply(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.display_sync_said_off()


def test_confirmed_display_timing_releases_only_the_provisional_bitstream_clock(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    poll_clock(window, True)
    assert window.audio_bitstreamed()
    confirm_sync(window)
    answer_latest_sync(window, True)
    assert not window.audio_bitstreamed() and window._audio_switching()


def test_a_brief_display_sync_answer_keeps_the_switching_tracks_clock(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    poll_clock(window, True)
    confirm_sync(window)
    answer_latest_sync(window, False)
    assert window.audio_bitstreamed()


def test_a_confirming_display_reply_cannot_end_the_following_tracks_wait(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    poll_clock(window, True)
    old = confirm_sync(window)
    window.select_audio(2)
    window._event({'request_id': old, 'error': 'success', 'data': True})
    assert window.audio_bitstreamed() and window._refresh_feature()._sync_check is None


def test_motions_display_timing_cannot_cancel_a_switching_tracks_bitstream(window):
    bitstream_on_receiver(window)
    window._motion_wants_sync = True
    window.apply_video_sync()
    window.select_audio(3)
    prop(window, 'video-sync', 'display-vdrop')
    poll_clock(window, True)
    assert window._refresh_feature()._sync_check is None and window.audio_bitstreamed()


def test_a_device_closes_after_the_new_decoder_opens(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'audio-params', {'format': 'floatp'})
    assert not window._audio_switching() and window.audio_bitstreamed()
    prop(window, 'current-ao', None)
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', None)
    assert not window.display_sync_said_off()


def test_a_missing_device_on_the_previous_file_cannot_settle_the_new_files_output(window):
    start_receiver_picture(window)
    prop(window, 'current-ao', None)
    tracks = list(window.media_tracks)
    load(window, window.fake, window.files['Ep 2.mkv'], tracks=tracks, aid=2)
    assert window.audio_clock_pending()
    prop(window, 'audio-params', {'format': 'floatp'})
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', None)
    assert window.audio_clock_pending()


def release_receiver(window):
    bitstream_on_receiver(window)
    window.audio_extras.set_receiver(release_after=30)
    prop(window, 'pause', True)
    window.audio_extras._release()
    assert window.audio_extras.released
    prop(window, 'aid', False)
    prop(window, 'audio-params', None)
    prop(window, 'audio-out-params', None)
    prop(window, 'current-ao', None)


def test_seeking_while_the_receiver_is_released_keeps_the_picture_clock(window, monkeypatch):
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24)
    prop(window, 'current-gpu-context', 'winvk')
    release_receiver(window)
    window._event({'event': 'seek'})
    window._ask_audio('audio-out-params')
    window.fake.reply(window, 'audio-out-params', None)
    assert not window.audio_bitstreamed() and window.audio_extras.released
    assert window.display_sync_said_off() and window.frame_budget() == pytest.approx(1000 / 24)
    assert window.screen_lag() == 0


def test_a_restored_receiver_uses_its_new_output_clock(window):
    release_receiver(window)
    assert window.audio_extras.before_unpause()
    prop(window, 'aid', 2)
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-params', {'format': 'floatp'})
    assert window.display_sync_said_off()
    window.fake.reply(window, 'audio-out-params', {'format': 'floatp'})
    assert window._display_synced()


def test_a_reply_asked_while_released_cannot_hold_back_the_restored_output(window):
    """A query asked while the device was released (after a seek) is answered once the track is back: it
    describes no output, and the restored decoder and output still settle the clock."""
    release_receiver(window)
    window._event({'event': 'seek'})
    window._ask_audio('audio-params')
    stale = window.fake.queries('audio-params')[-1]
    assert window.audio_extras.before_unpause()
    prop(window, 'aid', 2)
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    window._event({'request_id': stale, 'error': 'success', 'data': None})
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.audio_extras.kept_said_off is None and window.audio_bitstreamed()


def test_a_receiver_that_stays_closed_uses_the_clock_at_the_restore_deadline(window, monkeypatch):
    """Unpaused before the paused poll confirmed the release, the receiver never reopens: at the restore deadline
    the clock is the display's, Fit judges its budget and the screen's lag is sent."""
    monkeypatch.setattr(window, 'filtered_fps', lambda: 24)
    prop(window, 'current-gpu-context', 'winvk')
    release_receiver(window)
    assert window.audio_extras.before_unpause()
    prop(window, 'pause', False)
    assert window.display_sync_said_off()
    held = window.frame_budget()
    window.fake.clear()
    timer = window.audio_extras.clock_deadline
    assert timer.isActive() and timer.interval() == window.audio_extras.RESTORE_MS
    timer.stop()
    timer.timeout.emit()
    assert window._display_synced()
    assert window.frame_budget() < held and window._tier_rate_budget == window._tier_rate_key()
    lag = window.screen_lag()
    assert lag > 0 and window._screen_lag_sent == lag
    assert [value for name, value in window.fake.sets() if name == 'audio-delay'] == [pytest.approx(lag)]


@pytest.mark.parametrize('change', ['file', 'reload', 'track', 'mpv track', 'setup'])
def test_a_released_clock_belongs_to_its_file_track_and_audio_setup(window, change):
    release_receiver(window)
    if change == 'file':
        load(window, window.fake, window.files['Ep 2.mkv'], aid=1)
    elif change == 'reload':        # the same file again at its position, its track kept
        window.open_source(resume=True)
        load(window, window.fake, window.files['Ep 1.mkv'], aid=2, open=False)
    elif change == 'track':
        window.select_audio(1)
    elif change == 'mpv track':
        prop(window, 'aid', 1)      # mpv picked another track by itself
    else:
        window.set_passthrough('ac3', False)
    assert window._display_synced()


def test_releasing_pcm_keeps_the_display_clock_while_paused(window):
    bitstream_on_receiver(window)
    prop(window, 'audio-params', {'format': 'floatp'})
    prop(window, 'audio-out-params', {'format': 'floatp'})
    window.audio_extras.set_receiver(release_after=30)
    prop(window, 'pause', True)
    window.audio_extras._release()
    poll_clock(window, False)
    confirm_sync(window)
    answer_latest_sync(window, False)
    assert window._display_synced() and not window.display_sync_said_off()


def test_a_receiver_that_reopens_during_a_track_switch_keeps_its_clock(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'current-ao', None)
    prop(window, 'audio-out-params', None)
    assert window.audio_bitstreamed()
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'current-ao', 'wasapi')
    prop(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.audio_bitstreamed()


def test_a_new_files_missing_device_waits_for_its_decoder(window):
    start_receiver_picture(window)
    prop(window, 'current-ao', None)
    prop(window, 'audio-out-params', None)
    assert window.audio_clock_pending()


def test_the_display_clock_after_a_track_switch_reaches_the_sound_and_picture(window):
    from luxacris import quality_tiers as qt
    from test_quality_tiers import only_ladder_steps, play

    bitstream_on_receiver(window)
    play(window, fps=24)
    prop(window, 'current-gpu-context', 'winvk')
    prop(window, 'display-fps', 120.0)
    only_ladder_steps(window, 'restore_chroma')
    window.apply_picture()
    assert qt.cache().put(window._tier_key, qt.Costs(23, restore=12, restore_chroma=10))
    window.select_audio(3)
    prop(window, 'pause', False)
    window.fake.clear()
    poll_clock(window, True)
    confirm_sync(window)
    answer_latest_sync(window, True)
    assert ('audio-delay', 0.025) in window.fake.sets()
    assert window.tier_steps == ('restore_chroma',)
    assert window._refresh_feature().sync_value() == 'On · active'


@pytest.mark.parametrize('condition', ['paused', 'another mode', 'Motion'])
def test_only_playing_display_resampling_can_end_a_receiver_switch_early(window, monkeypatch, condition):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'pause', condition == 'paused')
    if condition == 'another mode':
        prop(window, 'video-sync', 'audio')
    if condition == 'Motion':
        monkeypatch.setattr(window, 'motion_sync_mode', lambda: 'display-vdrop')
    poll_clock(window, True)
    assert window._refresh_feature()._sync_check is None and window.audio_bitstreamed()


def test_a_poll_from_another_video_sync_mode_cannot_restore_the_display_clock(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'pause', False)
    prop(window, 'video-sync', 'display-vdrop')
    window._refresh_feature().poll_sync()
    prop(window, 'video-sync', 'display-resample')
    answer_latest_sync(window, True)
    assert window._refresh_feature()._sync_check is None


def delay_sections(window):
    """The delay page's output section ('This output', 'Last output', or the chosen device's name), with the delay
    keys where they move it (no file open)."""
    menu = window.settings_menu
    menu.options('delay')
    return [label.text() for label in menu.body.findChildren(QLabel)
            if label.text().endswith((' ms', ' ms · Ctrl+− / Ctrl+=')) and ' · ' in label.text()
            and not label.text().startswith('This file')]


def test_a_track_without_sound_at_the_switch_deadline_has_no_output_rows(window):
    """A switch to a track mpv has no decoder for (one picked after its end) reaches its deadline, mpv keeping the
    last track's device open: from the deadline the rows say the track has no sound, with neither "Starting…" nor
    the old output in between, and the last output's delay stays for the sound to come."""
    bitstream_on_receiver(window)
    window.set_audio_delay(0.12)
    window.select_audio(3)
    assert window.audio_status()[0] == 'Starting…' and not window.volume.isEnabled()
    window._audio_switch_until = .1     # the deadline passes: the rows read no sound before its timer runs
    assert window.audio_status()[0] == 'No sound'
    window._audio_switch_expired()
    assert window.audio_status() == ('No sound', 'This track has no sound at this point')
    assert window.audio_line().endswith('This track has no sound at this point')
    assert window.settings_menu.channels_value() == 'Not used · no sound'
    assert window.volume.isEnabled() and window.volume.toolTip() == 'Volume'
    assert window.output_path == 'ac3' and window.device_audio_delay() == 0.12
    assert delay_sections(window) == ['Last output · AC3 passthrough · +120 ms']
    prop(window, 'audio-params', {'format': 'spdif-ac3'})     # a seek back into the track: its decoder reports
    window.fake.reply(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.audio_status()[0] == 'Bitstream' and not window.volume.isEnabled()
    assert window.settings_menu.channels_value() == 'TV or receiver decodes'
    assert delay_sections(window) == ['This output · AC3 passthrough · +120 ms']


@pytest.mark.parametrize('change', ['reselect', 'reopen'])
def test_an_output_switch_without_a_decoder_has_no_sound_too(window, change):
    """A passthrough change (the track reselected) or a device reopened on a track with no decoder at this
    point: its deadline reads no sound as a track switch's does."""
    bitstream_on_receiver(window)
    if change == 'reselect':
        window.set_passthrough('eac3', True)
    else:
        window.set_audio_setup(channels='5.1')
    assert window._audio_switching()
    expired_audio_switch(window)
    assert window.audio_status()[0] == 'No sound'


def test_a_track_without_sound_and_no_device_reads_no_output(window):
    bitstream_on_receiver(window)
    window.select_audio(3)
    prop(window, 'current-ao', None)
    expired_audio_switch(window)
    assert not window.track_has_no_sound()
    assert window.audio_status() == ('No output', 'No audio output (see the Playback log)')


def test_a_file_that_keeps_its_output_shows_it_from_the_start(window):
    """At a file's start the rows keep the output mpv keeps (it sends nothing when the format stays): no sound
    only comes from a switch's deadline."""
    bitstream_on_receiver(window)
    window.select_audio(3)      # a switch the next file ends before its decoder reported
    load(window, window.fake, window.files['Ep 2.mkv'], aid=2)
    window._audio_switch_until = .1
    assert not window.track_has_no_sound() and window.audio_status()[0] == 'Bitstream'
    assert not window.volume.isEnabled()


def test_a_track_without_sound_has_no_bitstream_encoding_or_night_mode_rows(window):
    """Night mode and ReplayGain read the output open now: the setting while it opens, whatever the kept device
    answered, no sound after the deadline (its reply left aside), and once the decoder reports the output is
    asked again."""
    bitstream_on_receiver(window)
    extras, volume = window.audio_extras, feature(window, ReplayGainFeature)
    extras.set_night('light')
    volume.set_replaygain('track')
    prop(window, 'replaygain', 'track')
    window.select_audio(3)
    extras._output({'format': 'spdif-ac3'})     # the kept device, asked during the switch
    assert extras.bitstreaming and extras.night_value() == 'Light'
    assert volume.replaygain_value() == 'Track · no tags in this file'
    expired_audio_switch(window)
    extras._output({'format': 'floatp'})        # the kept device again, after the deadline
    extras._decoded({'format': 'floatp'})       # a decoder reply asked before it
    assert extras.bitstreaming and extras.night_value() == 'Not used · no sound'
    assert volume.replaygain_value() == 'Track · no tags in this file'
    window.audio = replace(window.audio, encode_ac3=True)
    assert window.encode_status() == 'Not used · no sound'
    window.audio = replace(window.audio, encode_ac3=False)
    asked = len(window.fake.queries('audio-out-params'))
    prop(window, 'audio-params', {'format': 'floatp'})      # the decoder reports: night mode asks again
    assert len(window.fake.queries('audio-out-params')) == asked + 2
    window.fake.reply(window, 'audio-out-params', {'format': 'floatp'})
    assert extras.bitstreaming is False and extras.night_value() == 'Light'


def test_the_switch_deadline_takes_effect_when_its_timer_fires(window):
    """The deadline's precise timer fires at the deadline: the switch ends then, the kept clock drops and the
    rows and the volume follow, also where time.monotonic, coarser than the timer (15.6 ms steps on Windows),
    still reads a moment before it."""
    bitstream_on_receiver(window)
    window.select_audio(3)
    timer = window._audio_switch_timer
    assert timer.isActive() and timer.interval() == window.AUDIO_SWITCH_S * 1000
    assert timer.timerType() == Qt.TimerType.PreciseTimer
    assert window._audio_switching() and window.audio_bitstreamed() and not window.volume.isEnabled()
    assert window.audio_status()[0] == 'Starting…'
    timer.stop()
    timer.timeout.emit()
    assert not window._audio_switching() and not window.audio_bitstreamed()
    assert window.audio_status()[0] == 'No sound' and window.volume.isEnabled()


def released_picture(window):
    """A bitstreamed track at 24 fps on 120 Hz (Vulkan) with a cached picture that fits the audio clock
    (41.67 ms) but not the display lead (16.67 ms)."""
    from luxacris import quality_tiers as qt
    from test_quality_tiers import only_ladder_steps, play

    bitstream_on_receiver(window)
    play(window, fps=24)
    prop(window, 'display-fps', 120.0)
    prop(window, 'current-gpu-context', 'winvk')
    only_ladder_steps(window, 'restore_chroma')
    window.apply_picture()
    assert qt.cache().put(window._tier_key, qt.Costs(23, restore=12, restore_chroma=10))
    window._tier_judge_cached(window._tier_key, window.frame_budget())
    window.audio_extras.set_receiver(release_after=30)


def test_a_release_on_pause_keeps_the_cached_picture_and_the_sound_delay(window):
    """Release when paused on a bitstreamed track, the cycle in mpv's order: the release, mpv's
    display sync read inactive while paused and confirmed, a seek and its no-output replies, the track restored on
    unpause. Fit's budget, its steps and the screen's share of the delay stay throughout; nothing is sent."""
    released_picture(window)

    def stage():
        return round(window.frame_budget(), 2), window.tier_steps, window.screen_lag()

    stages = [stage()]
    assert stages[0] == (41.67, (), 0.0)
    window.fake.clear()
    prop(window, 'pause', True)
    window.audio_extras._release()
    assert window.audio_extras.released
    for name, data in (('aid', False), ('audio-params', None), ('audio-out-params', None), ('current-ao', None)):
        prop(window, name, data)
    stages.append(stage())
    poll_clock(window, False)
    confirm_sync(window)
    answer_latest_sync(window, False)
    assert window._refresh_feature().sync_inactive
    stages.append(stage())
    window._event({'event': 'seek'})
    window._event({'event': 'playback-restart'})
    for name in ('current-ao', 'audio-params', 'audio-out-params'):
        window._ask_audio(name)
        window.fake.reply(window, name, None)
    stages.append(stage())
    assert window.audio_extras.before_unpause()
    for name, data in (('aid', 2), ('audio-params', {'format': 'spdif-ac3'}), ('current-ao', 'wasapi'),
                       ('audio-out-params', {'format': 'spdif-ac3'})):
        prop(window, name, data)
    prop(window, 'pause', False)
    stages.append(stage())
    assert all(row == stages[0] for row in stages), stages
    assert window.audio_extras.kept_said_off is None and window.audio_bitstreamed()
    assert not [s for s in window.fake.sets() if s[0] == 'audio-delay']


def test_picking_the_released_track_again_keeps_its_clock(window):
    release_receiver(window)
    window.select_audio(2)
    assert window.audio_extras.kept_said_off is True and window.display_sync_said_off()
    prop(window, 'aid', 2)
    assert not window.audio_extras.released and window.audio_extras.restoring_output()
    prop(window, 'audio-params', {'format': 'spdif-ac3'})
    prop(window, 'current-ao', 'wasapi')
    window.fake.reply(window, 'audio-out-params', {'format': 'spdif-ac3'})
    assert window.audio_extras.kept_said_off is None and window.audio_bitstreamed()


def test_dolby_digital_encoding_turned_on_while_released_ends_the_kept_clock(window):
    release_receiver(window)
    window.set_audio_setup(encode_ac3=True)
    assert window.audio_extras.kept_said_off is None and not window.display_sync_said_off()


def test_motion_and_the_audio_page_follow_the_released_output(window):
    from luxacris.local_audio import RELEASED
    release_receiver(window)
    assert window.display_sync_said_off()
    assert window.audio_status() == RELEASED and window._refresh_feature().sync_value() == 'On · paused'
    window._motion_wants_sync = True
    assert window.motion_sync_mode() == 'display-resample'      # no bitstream now: Motion may resample
