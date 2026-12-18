# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Picture choices remembered per video (design 11.29), with a fake mpv and one
test with the bundled mpv off-screen: what is kept, what comes back, the cue and its two
actions, the defaults the settings keep, and a remembered choice this build no longer offers
(off means off: said, its default runs). State goes to tmp_path only (the window's own
QSettings file and library)."""
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLabel, QPushButton

from luxacris import local_film
from luxacris.local_library import PERSISTENT_EXTRAS
from test_local_player import load, make_window, media, no_display_probe  # noqa: F401


def film_window(tmp_path, monkeypatch, **kwargs):
    window, fake = make_window(tmp_path, monkeypatch, **kwargs)
    return window, fake, local_film.feature_of(window)


def texts(fake):
    return [a[1] for a in fake.named('show-text')]


def names(menu):
    return [b.accessibleName() for b in menu.page_widgets(QPushButton) if b.accessibleName()]


def notes(menu):
    return [label.text() for label in menu.page_widgets(QLabel)]


MODE_ROWS = {'Remove judder', 'Partial', 'Smooth'}


def click(menu, name):
    next(b for b in menu.page_widgets(QPushButton) if b.accessibleName() == name).click()


def test_choices_changed_during_a_video_are_its_own(tmp_path, monkeypatch, media):
    folder, files = media
    one, two = files['Ep 1.mkv'], files['Ep 2.mkv']
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        assert window.deband.isChecked() and window.display.setup.tone_curve == 'auto'
        load(window, fake, one)
        assert film.defaults is not None and film.own() == {} and film.entry_state() == {}
        window.set_picture({'deband': False})
        window.set_display_setup(tone_curve='spline')
        assert film.own() == {'post': {'deband': False}, 'hdr': {'tone_curve': 'spline'}}
        # The settings keep the defaults while the video's own choices are in effect.
        assert not window.settings.contains('display/tone_curve')
        menu = window.settings_menu
        menu.open_block('post')
        assert names(menu)[1] == "This video's choices Debanding, Tone curve"
        click(menu, "This video's choices Debanding, Tone curve")
        assert menu.page == 'film' and menu.PARENTS['film'] == 'post'
        assert 'Debanding: Off (default On)' in notes(menu) and 'Tone curve: Spline (default Auto)' in notes(menu)
        assert names(menu)[-2:] == ['Save to preset Defaults', 'Back to the preset Defaults']
        menu.open_block('display')
        assert "This video's choices Debanding, Tone curve" in names(menu)
        menu.hide()

        # The next video starts from the defaults; this one's are kept in its entry.
        load(window, fake, two)
        assert window.deband.isChecked() and window.display.setup.tone_curve == 'auto'
        stored = window.library.entry(one).extras['picture']
        assert stored == {'post': {'deband': False}, 'hdr': {'tone_curve': 'spline'}} and 'picture' in PERSISTENT_EXTRAS
        assert film.own() == {}
        # Opened again: its choices come back, said with the opening message and in the Playback log.
        fake.clear()
        load(window, fake, one)
        assert not window.deband.isChecked() and window.display.setup.tone_curve == 'spline'
        assert any(text.endswith("This video's choices") for text in texts(fake)), texts(fake)
        assert "Player: this video's own picture choices: Debanding: Off (default On); " \
               "Tone curve: Spline (default Auto)" in window.backend.last_log
        # Back to the defaults: the defaults run, nothing is kept for it.
        film.back_to_defaults()
        assert window.deband.isChecked() and window.display.setup.tone_curve == 'auto' and film.entry_state() == {}
        # Home: the defaults are in place, and choices made there are the defaults.
        window.set_picture({'denoise': True})
        window.close_file()
        assert window.library.entry(one).extras.get('picture') == {'post': {'denoise': True}}
        assert not window.denoise.isChecked() and film.defaults is None
        window.set_picture({'dither': 'Error diffusion'})
        assert film.own() == {}           # no video: the defaults themselves
    finally:
        window.close()
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    assert not settings.contains('deband') and settings.value('dither') == 'ed'     # its stored key


def test_motion_page_names_the_way_back_to_a_greyed_preset_mode(tmp_path, monkeypatch, media):
    """The preset's Motion mode is greyed for this video (nothing judders at 60 fps on 60 Hz) and this
    video has its own Motion choice: the page cannot pick the mode, so it names the way back."""
    folder, files = media
    window, fake, film = film_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        window.set_picture({'motion': 'Remove judder'})          # the preset's mode
        load(window, fake, files['Ep 1.mkv'])
        window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
        window.osd_dimensions = {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        window.display_fps, window.video_fps = 60.0, 60.0
        assert window.motion_menu()['why'].get('Remove judder') and 'motion' not in film.own().get('post', {})
        menu.options('motion')
        assert not any('the preset' in text for text in notes(menu)), notes(menu)   # the preset's own mode
        window.set_picture({'motion': 'Off'})                    # this video's own choice
        assert film.own().get('post', {}).get('motion') == 'Off'
        menu.options('motion')
        assert ("Remove judder, the preset's mode, is not needed for this video, so it cannot be picked here. "
                "Back to it: This video's choices ▸ Back to the preset (every choice of this video goes back). "
                "Motion's switch on Post-processing turns Motion off.") in notes(menu)
        # the page's own rows follow the note (each named with its value)
        assert all(any(name.startswith(mode) for name in names(menu)) for mode in MODE_ROWS), names(menu)
        window.display_fps, window.video_fps = 60.0, 23.976       # 3:2 judder, the mode helps: no note
        menu.options('motion')
        assert not any('the preset' in text for text in notes(menu)), notes(menu)
    finally:
        menu.hide()
        window.close()


def test_a_videos_own_text_choice_is_kept_by_its_key(tmp_path, monkeypatch, media):
    """A video's own choice is kept in its entry by the choice's key, not its menu label (a later wording
    of the label still finds it), and comes back as the label; one no longer offered as the choice it folded into
    (config.FOLDED_CHOICES), unsaid."""
    folder, files = media
    one, two = files['Ep 1.mkv'], files['Ep 2.mkv']
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        load(window, fake, one)
        window.set_picture({'dither': 'Blue noise'})
        load(window, fake, two)
        assert window.library.entry(one).extras['picture'] == {'post': {'dither': 'temporal'}}
        load(window, fake, one)
        assert window.dither.currentText() == 'Blue noise'
        window.close_file()
        window.library.record(one, 0.0, 1000.0, extras={'picture': {'post': {'dither': 'static'}}})   # an older build's
        load(window, fake, one)
        assert window.dither.currentText() == 'Blue noise' and not film.problems
    finally:
        window.close()


def test_a_files_deband_strength_leaves_the_shared_fine_adjustment_intact(tmp_path, monkeypatch, media):
    _, files = media
    window, fake, _ = film_window(tmp_path, monkeypatch, settings={'fine/balanced/strength': 50, 'fine/balanced/grain': 11})
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.set_picture({'debandStrength': 'Strong'})
        assert (window.strength.value(), window.grain.value()) == (48, 6)
        load(window, fake, files['Ep 2.mkv'])
        assert (window.strength.value(), window.grain.value()) == (50, 11)
        window.set_picture({'debandStrength': 'Mild'})
    finally:
        window.close()
    assert window.deband_fine('Balanced') == (50, 11)


def test_save_to_preset_and_the_settings_at_close(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.set_picture({'deband': False, 'denoise': True})
        window.set_display_setup(input_range='full')
    finally:
        window.close()       # with the video open: the settings keep the defaults
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        assert window.deband.isChecked() and not window.denoise.isChecked()
        assert window.display.setup.input_range == 'auto'
        load(window, fake, files['Ep 1.mkv'])
        assert not window.deband.isChecked() and window.denoise.isChecked()
        assert window.display.setup.input_range == 'full'
        menu = window.settings_menu
        menu.open_block('post')
        click(menu, "This video's choices 3 choices")
        click(menu, 'Save to preset Defaults')
        assert menu.page == 'post' and "This video's choices 3 choices" not in names(menu)
        assert film.own() == {} and window.settings.value('display/input_range') == 'full'
        # an explicit save to the preset in effect: saved at once, not changed
        assert window.presets.defaults.values['post']['deband'] is False and not window.presets.changed()
        assert "'deband': false" in window.settings.value('presets/defaults').replace('"', "'")
        menu.hide()
        load(window, fake, files['Ep 2.mkv'])
        assert not window.deband.isChecked() and window.display.setup.input_range == 'full'
    finally:
        window.close()


def test_saving_a_files_choices_keeps_the_other_windows_working_edits(tmp_path, monkeypatch, media):
    from luxacris.app import PlayerWindow
    window, fake, film = film_window(tmp_path, monkeypatch)
    youtube = PlayerWindow(settings=QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat))
    try:
        load(window, fake, media[1]['Ep 1.mkv'])
        window.set_picture({'deband': False})
        window.set_display_setup(tone_curve='spline')
        youtube.set_picture({'sharpen': True, 'sharpener': 'High', 'chroma': 'bilinear'})
        youtube.set_display_setup(peak=600)
        assert not youtube.settings.contains('deband') and not youtube.settings.contains('display/tone_curve')
        film.save_to_preset()
        assert film.own() == {} and window.presets.changed() == {}
        assert window.sharpener.currentText() == 'High' and window.rescale_policy.chroma == 'bilinear'
        assert youtube.settings.value('display/peak', 0, int) == 600
        assert youtube.settings.value('display/tone_curve') == 'spline'
        youtube.presets.file_changed()
        assert not youtube.deband.isChecked()
    finally:
        youtube.close()
        window.close()


def test_saving_a_files_shrink_keeps_a_threshold_changed_in_the_other_window(tmp_path, monkeypatch, media):
    from luxacris import config, rescale_pipeline
    from luxacris.app import PlayerWindow
    window, fake, film = film_window(tmp_path, monkeypatch)
    youtube = PlayerWindow(settings=QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat))
    try:
        window.set_picture({'rescaleDoubleFrom': 2.0})
        load(window, fake, media[1]['Ep 1.mkv'])
        window.set_picture({'rescaleShrink': 'plain'})
        assert film.own()['pipeline'] == {'bands': config.rescale_data(window.rescale_policy)['bands']}
        youtube.set_picture({'rescaleDoubleFrom': 3.0})
        film.save_to_preset()
        youtube.presets.file_changed()
        assert rescale_pipeline.fields(youtube.rescale_policy)[:3] == (3.0, 'plain', 'upscale')
        assert film.own() == {}
    finally:
        window.close()
        youtube.close()



def test_promoting_a_files_bands_keeps_its_enlarge_and_independent_chroma(tmp_path, monkeypatch, media):
    from luxacris import rescale_pipeline
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        window.set_picture({'rescaleDoubleFrom': None})
        load(window, fake, media[1]['Ep 1.mkv'])
        window.set_picture({'rescaleEnlarge': 'plain', 'chroma': 'bilinear'})
        film.save_to_preset()
        load(window, fake, media[1]['Ep 2.mkv'])
        fields = rescale_pipeline.fields(window.rescale_policy)
        assert (fields.enlarge, fields.chroma) == ('plain', 'bilinear')
    finally:
        window.close()


def test_file_keeps_its_band_table_through_preset_changes_and_library_writes(tmp_path, monkeypatch, media):
    from luxacris import config
    window, fake, film = film_window(tmp_path, monkeypatch)
    one, two = (media[1][name] for name in ('Ep 1.mkv', 'Ep 2.mkv'))
    try:
        window.presets.command({'op': 'new'})
        named = window.presets.effect                       # 1.6× with Downscale
        window.presets.command({'op': 'choose', 'id': 'defaults'})
        window.set_picture({'rescaleDoubleFrom': 2.0})
        load(window, fake, one)
        window.set_picture({'rescaleShrink': 'plain'})
        saved = {'bands': config.rescale_data(config.RescalePolicy(config.rescale_bands(2.0, False)))['bands']}
        assert film.entry_state()['picture']['pipeline'] == saved
        window.presets.command({'op': 'choose', 'id': named})   # while the file plays
        assert film.entry_state()['picture']['pipeline'] == saved
        load(window, fake, two)
        assert window.rescale_policy.double_above == 1.6
        assert window.library.entry(one).extras['picture']['pipeline'] == saved
        load(window, fake, one)
        assert window.rescale_policy.double_above == 2.0 and window.rescale_policy.bands[0].chain == ()
        load(window, fake, two)
        assert window.library.entry(one).extras['picture']['pipeline'] == saved
    finally:
        window.close()


def test_reselecting_a_strength_only_changes_that_files_fine_pair(tmp_path, monkeypatch, media):
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        window.strength.setValue(70)
        window.grain.setValue(11)
        one, two = media[1]['Ep 1.mkv'], media[1]['Ep 2.mkv']
        load(window, fake, one)
        window.set_picture({'debandStrength': 'Balanced'})
        assert film.entry_state()['picture']['fine'] == {'strength': 32, 'grain': 4}
        load(window, fake, two)
        assert (window.strength.value(), window.grain.value()) == (70, 11)
        load(window, fake, one)
        assert (window.strength.value(), window.grain.value()) == (32, 4)
    finally:
        window.close()


def test_a_file_keeps_its_choices_if_the_preset_write_fails(tmp_path, monkeypatch, media):
    from test_settings_check import read_only, wait
    window, fake, film = film_window(tmp_path, monkeypatch)
    store = window.settings.picture
    try:
        load(window, fake, media[1]['Ep 1.mkv'])
        window.set_display_setup(tone_curve='spline')
        store.sync()
        read_only(store.fileName())
        film.save_to_preset()
        assert film.entry_state()['picture']['hdr']['tone_curve'] == 'spline'
        wait('settings warning', lambda: window.settings_unsaved)
    finally:
        read_only(store.fileName(), False)
        window.close()


def test_a_remembered_choice_this_build_no_longer_offers_is_said(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, film = film_window(tmp_path, monkeypatch)
    one = files['Ep 1.mkv']
    try:
        load(window, fake, one)
        window.close_file()
        window.library.record(one, 0.0, 1000.0, extras={'picture': {
            'post': {'debander': 'Deband · old', 'denoise': True, 'bogus': 1},
            'hdr': {'tone_curve': 'nope', 'sdr_mode': 'brighter', 'mode': 'hdr10'},
            'pipeline': {'bands': 'removed steps', 'chroma': 'lanczos-sharp'}}})
        load(window, fake, one)
        assert any(p.startswith('Rescale pipeline: bands:') for p in film.problems)
        assert window.denoise.isChecked() and window.display.setup.sdr_mode == 'brighter'
        assert window.debander.currentText() == 'Auto' and window.display.setup.tone_curve == 'auto'
        assert window.display.setup.mode == 'auto'                   # the output's own setting is never per video
        log = window.backend.last_log
        assert 'Player: a remembered picture choice was not used, the default runs: Debanding: Deband · old is no ' \
               'longer offered' in log
        assert 'Tone curve: nope is no longer offered' in log and 'mode: a setting this version does not have' in log
        assert 'bogus: a setting this version does not have' in log and 'Rescale pipeline: ' in log
        assert "'" not in log.split('Rescale pipeline: ')[1].splitlines()[0]       # no Python quoting
        menu = window.settings_menu
        menu.open_block('display')
        row = next(name for name in names(menu) if name.startswith("This video's choices"))
        click(menu, row)
        assert menu.page == 'film_hdr' and menu.PARENTS['film_hdr'] == 'display'
        assert any(text.startswith('Not used, the default runs: Debanding: Deband · old') for text in notes(menu))
        menu.hide()
    finally:
        window.close()


def test_streams_are_not_remembered(tmp_path, monkeypatch, media):
    from luxacris.local_app import LocalPlayerWindow
    from test_local_streams import HLS, loaded_stream
    monkeypatch.setattr(LocalPlayerWindow, 'ask_url', lambda self: HLS)
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        window.open_url()
        loaded_stream(window)
        window.set_picture({'deband': False})
        assert film.own() == {'post': {'deband': False}} and film.entry_state() == {}
        window.close_file()
        assert window.deband.isChecked()
    finally:
        window.close()


@pytest.mark.integration
def test_the_bundled_mpv_gets_each_videos_own_choice(tmp_path):
    """Real mpv, off-screen: a tone curve set during video A is A's (mpv's tone-mapping follows it
    across B and a new window), and the settings keep the default."""
    from test_local_integration import Player
    from test_local_view_integration import write_y4m
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    one = write_y4m(tmp_path / 'one.y4m', 320, 180, frames=24)
    two = write_y4m(tmp_path / 'two.y4m', 320, 180, frames=24)
    player = Player(app, tmp_path)
    window = player.window
    try:
        window.open_path(one)
        player.loaded(one)
        window.set_display_setup(tone_curve='spline')
        player.wait(lambda: player.query('tone-mapping') == 'spline')
        window.open_path(two)
        player.loaded(two)
        player.wait(lambda: player.query('tone-mapping') == 'auto')
    finally:
        player.close()
    player = Player(app, tmp_path, library=player.library)
    window = player.window
    try:
        assert window.display.setup.tone_curve == 'auto'
        window.open_path(one)
        player.loaded(one)
        player.wait(lambda: player.query('tone-mapping') == 'spline')
        assert window.display.setup.tone_curve == 'spline' and not player.errors
    finally:
        player.close()


def test_the_first_change_during_a_video_says_it_is_for_this_video(tmp_path, monkeypatch, media):
    from PySide6.QtTest import QTest
    folder, files = media
    one, two = files['Ep 1.mkv'], files['Ep 2.mkv']
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        load(window, fake, one)
        QTest.qWait(20)
        assert not any(text.endswith(local_film.ONLY) for text in texts(fake))     # opening: nothing changed
        fake.clear()
        window.set_display_setup(tone_curve='spline')       # its own message, then said as this video's
        QTest.qWait(20)
        assert texts(fake)[-1].endswith(local_film.ONLY) and texts(fake)[-1].startswith('Tone curve: '), texts(fake)
        assert texts(fake)[-1] == texts(fake)[-2] + local_film.ONLY
        assert local_film.POINTER in window.backend.last_log
        assert 'Save to preset' in local_film.POINTER and "This video's choices" in local_film.POINTER
        fake.clear()
        window.deband.setChecked(False)                     # the second change: not said again
        QTest.qWait(20)
        assert not any(text.endswith(local_film.ONLY) for text in texts(fake))
        # A choice set back to its default stays this video's: a later default change leaves it.
        window.deband.setChecked(True)
        QTest.qWait(20)
        assert film.own() == {'post': {'deband': True}, 'hdr': {'tone_curve': 'spline'}}
        load(window, fake, two)
        QTest.qWait(20)
        assert window.library.entry(one).extras['picture'] == {'post': {'deband': True},
                                                               'hdr': {'tone_curve': 'spline'}}
        # The next video: its first change is said again; a widget has no message of its own.
        fake.clear()
        window.denoise.setChecked(True)
        QTest.qWait(20)
        assert texts(fake)[-1] == 'Noise reduction: On' + local_film.ONLY, texts(fake)
        window.close_file()
        fake.clear()
        window.set_picture({'deband': False})                # no video: the defaults, nothing said
        QTest.qWait(20)
        assert not any(text.endswith(local_film.ONLY) for text in texts(fake))
        load(window, fake, one)
        assert window.deband.isChecked() and window.display.setup.tone_curve == 'spline'
        load(window, fake, two)
        assert not window.deband.isChecked() and window.denoise.isChecked()
    finally:
        window.close()


def test_a_remembered_value_this_build_cannot_read_is_named_as_stored(tmp_path, monkeypatch, media):
    folder, files = media
    one = files['Ep 1.mkv']
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        load(window, fake, one)
        window.close_file()
        window.library.record(one, 0.0, 1000.0, extras={'picture': {
            'post': {'deband': None, 'debander': 7}, 'hdr': {'sdr_white': 'bright'}}})
        load(window, fake, one)
        assert window.deband.isChecked()
        problems = film.problems
        assert 'Debanding: null is no longer offered' in problems and 'Debanding: 7 is no longer offered' in problems
        assert 'SDR video · white level: bright is no longer offered' in problems, problems
    finally:
        window.close()


def test_a_level_changed_during_a_video_is_its_own(tmp_path, monkeypatch, media):
    from luxacris import config, mpv_build
    monkeypatch.setattr(mpv_build, 'carries', lambda _, prefix: prefix == config.LEVELS_PATCH)  # where they run
    folder, files = media
    one, two = files['Ep 1.mkv'], files['Ep 2.mkv']
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        load(window, fake, one)
        window.set_picture({'brightness': 5, 'contrast': 125, 'saturation': 65})
        assert film.own() == {'post': {'brightness': 5, 'contrast': 125, 'saturation': 65}}
        assert film.describe(film.own()) == ('Brightness: +5 (default 0); Contrast: 125 % (default 100 %); '
                                             'Saturation: 65 % (default 100 %)')
        load(window, fake, two)
        assert (window.brightness.value(), window.contrast.value(), window.saturation.value()) == (0, 100, 100)
        load(window, fake, one)
        assert (window.brightness.value(), window.contrast.value(), window.saturation.value()) == (5, 125, 65)
        # an output the levels have no form for: the video's choices say why, as the rows do
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'hlg', 'primaries': 'bt.2020'}})
        assert film.describe(film.own()).startswith('Brightness: +5 · not on an HLG output (default 0); ')
    finally:
        window.close()


def test_a_videos_choices_are_named_by_their_labels(tmp_path, monkeypatch, media):
    """The page, the OSD and the Playback log name a choice as its row does, never by its stored value."""
    folder, files = media
    window, fake, film = film_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        own = {'pipeline': {'chroma': 'spline36', 'double': 'double-stream'},
               'hdr': {'input_range': 'limited', 'tone_curve': 'bt.2390', 'sdr_mode': 'expand', 'sdr_white': 250}}
        parts = film.describe(own).split('; ')
        assert parts == ['Rescale pipeline · chroma upscaler: Spline36 (default Chroma)',
                         'Rescale pipeline · Double model: Double Stream (default Double Movie)',
                         'Input range: Limited (16–235) (default Auto)', 'Tone curve: BT.2390 (default Auto)',
                         'SDR video: Expand to HDR (default As SDR)',
                         'SDR video · white level: 250 nits (default 203 nits)'], parts
        assert film.describe({'fine': {'strength': 70, 'grain': 11}}, defaults=False) == (
            'Debanding threshold: 70; Debanding grain: 11')
        assert film.describe({'pipeline': {'chroma': 'chroma'}}, defaults=False) == \
            'Rescale pipeline · chroma upscaler: Chroma'
    finally:
        window.close()


def test_a_videos_own_motion_choice_stays_and_autos_level_is_none(tmp_path, monkeypatch, media,
                                                                  shipped_display_defaults):
    """On a 60 Hz-only display Auto gives 23.976p Remove judder: that level is not the video's own choice. Off chosen
    during a video is its own, kept for it when it plays again; the next video gets the preset's Auto, and Back
    to the preset brings Auto back."""
    from PySide6.QtTest import QTest
    from luxacris import local_refresh
    from test_refresh_rate import FakeModes, pictures
    monkeypatch.setattr(local_refresh, 'SYSTEM', FakeModes(rates=(60,)))
    folder, files = media
    one, two = files['Ep 1.mkv'], files['Ep 2.mkv']
    window, fake, film = film_window(tmp_path, monkeypatch)

    def play(path):
        load(window, fake, path)
        pictures(window, fake, 23.976)
        QTest.qWait(1)
    try:
        play(one)
        assert window.motion_auto and window.motion.currentText() == 'Remove judder' and film.own() == {}
        window.set_picture({'motion': 'Off'})
        assert film.own() == {'post': {'motion': 'Off'}} and not window.motion_auto
        play(two)
        assert window.motion_auto and window.motion.currentText() == 'Remove judder' and film.own() == {}
        play(one)
        assert not window.motion_auto and window.motion.currentText() == 'Off'
        assert film.own() == {'post': {'motion': 'Off'}}
        film.back_to_defaults()
        QTest.qWait(1)
        assert window.motion_auto and window.motion.currentText() == 'Remove judder' and film.own() == {}
    finally:
        window.close()
