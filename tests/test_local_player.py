# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""LocalPlayerWindow with a fake mpv: options, keys, audio output, library flow and pages."""
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QSettings, QSize, Qt, QUrl
from PySide6.QtGui import QDropEvent, QFont, QFontInfo, QFontMetricsF, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QWidget

from luxacris import display_integration, display_mode, local_app
from luxacris.backend import MpvBackend
from luxacris.display_output import DV_OUTPUT_REASON
from luxacris.local_app import LocalPlayerWindow, parse_arguments
from luxacris.player_ui import precise_clock
from luxacris.local_audio import AudioSetup
from luxacris.local_instance import LocalInstance, parse_message
from luxacris.local_library import Library
from luxacris.local_media import subtitle_options
from luxacris.local_ui import HomePage, LocalSettingsMenu, remaining_text
from luxacris.player_ui import ON_STYLE
from isolation import require_isolated
from step_sliders import pick

K, M = Qt.Key, Qt.KeyboardModifier

AUDIO = [{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True, 'demux-w': 3840, 'demux-h': 2160},
         {'type': 'audio', 'id': 1, 'lang': 'eng', 'codec': 'truehd', 'codec-profile': 'TrueHD + Atmos',
          'demux-channel-count': 8, 'default': True, 'selected': True},
         {'type': 'audio', 'id': 2, 'lang': 'jpn', 'codec': 'ac3', 'demux-channel-count': 6},
         {'type': 'audio', 'id': 3, 'lang': 'eng', 'title': 'Director commentary', 'codec': 'ac3',
          'demux-channel-count': 2},
         {'type': 'sub', 'id': 1, 'lang': 'eng', 'codec': 'hdmv_pgs_subtitle', 'forced': True},
         {'type': 'sub', 'id': 2, 'lang': 'ger', 'codec': 'subrip'}]
CHAPTERS = [{'title': 'Opening', 'time': 0.0}, {'title': 'Middle', 'time': 300.0}, {'time': 900.0}]


def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_display_probe(monkeypatch):
    """Deterministic: tests never depend on the monitor the machine has."""
    from luxacris import display_probe
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: None)
    # A real (modal, activating) file dialog must never open in a test.
    def dialog(*args, **kwargs):
        raise AssertionError('a test opened a real file dialog')
    for name in ('getOpenFileName', 'getOpenFileNames', 'getExistingDirectory'):
        monkeypatch.setattr(local_app.QFileDialog, name, dialog)


class Fake:
    """Records mpv commands; get_property replies are answered by the test. With ``backend`` (an MpvBackend on the
    player's build, which sets a picture change's options together: options_together) a picture change's options
    go as one command, set-options, recorded with them and after it each as it was set; what a change wrote before
    a command goes before it (MpvBackend._send)."""

    def __init__(self, backend=None):
        self.calls = []
        self.request = 0
        self.by_id = {}
        self.backend = backend
        if backend is not None:
            backend.options_together = True

    def command(self, *args):
        if self.backend is not None:
            self.backend._send_picture()    # as MpvBackend._send: what a picture change wrote before this
        self.request += 1
        self.calls.append(args)
        self.by_id[self.request] = args
        if args[0] == 'set-options':
            self.calls.extend(('set_property', name, value) for name, value in args[1].items())
        return self.request

    def queries(self, prop):
        """Request ids of get_property calls for ``prop`` (oldest first)."""
        return [i for i, a in self.by_id.items() if a == ('get_property', prop)]

    def reply(self, window, prop, data, error='success'):
        """Answer every pending query for ``prop``."""
        for request in self.queries(prop):
            if request in window._requests:
                window._event({'request_id': request, 'error': error, 'data': data})

    def sets(self):
        return [(a[1], a[2]) for a in self.calls if a[0] == 'set_property']

    def together(self, *names):
        """Whether one command carried every option of `names` (mpv takes them in one update)."""
        return any(call[0] == 'set-options' and set(names) <= set(call[1]) for call in self.calls)

    def named(self, name):
        return [a for a in self.calls if a[0] == name]

    def clear(self):
        self.calls.clear()


@pytest.fixture
def media(tmp_path):
    folder = tmp_path / 'Show'
    folder.mkdir()
    files = {}
    for name in ('Ep 1.mkv', 'Ep 2.mkv', 'Ep 10.mkv'):
        path = folder / name
        path.write_bytes(b'x' * 100)
        files[name] = path
    (folder / 'Ep 1.en.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nHi\n', encoding='utf-8')
    return folder, files


def make_window(tmp_path, monkeypatch, settings=None, library=None, connect=True):
    require_isolated('test_local_player.make_window')
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    values = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    for key, value in (settings or {}).items():
        values.setValue(key, value)
    library = library or Library(tmp_path / 'library.json')
    window = LocalPlayerWindow(settings=values, library=library)
    fake = Fake(window.backend)
    monkeypatch.setattr(window.backend, 'command', fake.command)
    monkeypatch.setattr(window.backend, 'command_now', fake.command)
    monkeypatch.setattr(local_app.LocalPlayerWindow, '_bring_to_front', lambda self: None)
    if connect:
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
    return window, fake


def listed(window, timeout=5):
    """A single file's folder is listed on a worker thread (local_queue.file_opening): wait for it."""
    from luxacris import local_queue
    feature = local_queue.queue_of(window)
    deadline = time.monotonic() + timeout
    while feature is not None and feature.listing is not None and time.monotonic() < deadline:
        QTest.qWait(5)
    assert feature is None or feature.listing is None, 'the folder listing never came back'


def load(window, fake, path, tracks=AUDIO, duration=1000.0, aid=1, chapters=None, open=True):
    if open:
        window.open_path(path)
    listed(window)
    window._event({'event': 'start-file'})
    window._event({'event': 'property-change', 'name': 'duration', 'data': duration})
    window._event({'event': 'file-loaded'})
    window._event({'event': 'property-change', 'name': 'track-list', 'data': tracks})
    window._event({'event': 'property-change', 'name': 'aid', 'data': aid})
    if chapters is not None:
        window._event({'event': 'property-change', 'name': 'chapter-list', 'data': chapters})
        window._event({'event': 'property-change', 'name': 'chapter', 'data': 0})
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': 0.0})


def loadfile(fake):
    commands = fake.named('loadfile')
    return commands[-1] if commands else None


def wait_scan(window, timeout=5):
    """A folder opens once its scan (a worker thread) is done: wait for it."""
    from luxacris import local_queue
    feature = local_queue.queue_of(window)
    deadline = time.monotonic() + timeout
    while feature.job is not None and time.monotonic() < deadline:
        QTest.qWait(5)
    assert feature.job is None, 'the folder scan did not finish'


def test_start_arguments_are_local_and_quiet(tmp_path, monkeypatch):
    qapp()
    started = []
    monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: started.append((a, k)))
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('audio/passthrough', 'truehd,ac3')
    settings.setValue('audio/channels', '7.1')
    settings.setValue('audio/delays', json.dumps({'auto|pcm': 0.12}))
    settings.setValue('languages/audio', 'jpn')
    window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'lib.json'))
    try:
        window._start_backend()
        (window_id,), kwargs = started[-1]
        assert window_id == int(window.video.winId())
        assert kwargs['web'] is False and kwargs['observe'] == window.observed_properties()
        assert kwargs['ytdl'] is True    # Open URL… (design 11.15)
        args = kwargs['extra']
        for expected in ('--resume-playback=no', '--cache=yes', '--demuxer-max-bytes=256MiB',
                         '--osd-font-size=28', '--alang=jpn,ja', '--audio-device=auto',
                         '--audio-spdif=ac3,truehd', '--audio-exclusive=yes',
                         '--audio-channels=7.1,5.1,stereo', '--audio-delay=0.12'):
            assert expected in args, expected
        assert any(a.startswith('--slang=') and 'en' in a for a in args)
        assert args[-1] == '--ao=null'  # conftest: tests never open a real audio device
        assert window.windowTitle() == 'Lux Acris'
        assert window.debander.currentText() == 'Auto'
        assert type(window.settings_menu) is LocalSettingsMenu
        # No Advanced window (design 11.1): the base's model widgets (quality
        # among them) stay in the hidden legacy root and are never shown.
        assert window.advanced is None and not window.sidebar.isVisibleTo(window)
        assert not window.quality.isVisibleTo(window)
        assert window.home_visible()
    finally:
        window.close()


def test_load_options_languages_modes_and_resume(tmp_path, monkeypatch, media):
    folder, files = media
    library = Library(tmp_path / 'library.json')
    library.record(files['Ep 2.mkv'], 600, 3000, aid=2, sid=5)
    window, fake = make_window(tmp_path, monkeypatch, {'languages/audio': 'jpn,eng', 'subtitles/mode': 'forced'},
                               library)
    try:
        window.open_path(files['Ep 1.mkv'])
        _, path, mode, index, options = loadfile(fake)
        assert path == str(files['Ep 1.mkv'].resolve()) and mode == 'replace'
        assert not any(key.startswith('ytdl') for key in options)
        assert options['start'] == '0' and options['pause'] == 'no'
        assert options['alang'] == 'jpn,ja,eng,en'
        # mpv's provisional pick; choose_subtitle decides after file-loaded.
        assert options['sid'] == subtitle_options('forced')['sid']
        # No library choice: mpv picks by alang, not a track left by a runtime `set aid`.
        assert options['aid'] == 'auto'

        window.open_path(files['Ep 2.mkv'])
        options = loadfile(fake)[4]
        assert options['start'] == '600.0' and options['aid'] == '2' and options['sid'] == '5'
        window._event({'event': 'file-loaded'})
        assert ('show-text', 'Resumed at 10:00 · Home: start over', 4000) in fake.calls

        window.set_subtitle_mode('off')
        window.open_path(files['Ep 10.mkv'])
        assert loadfile(fake)[4]['sid'] == 'no'
        assert window.settings.value('subtitles/mode') == 'off'
        # An explicit start (e.g. Home → start over from the library) wins over resume.
        window.open_path(files['Ep 2.mkv'], start=0)
        assert loadfile(fake)[4]['start'] == '0'
    finally:
        window.close()


def test_folder_opens_first_video_and_pending_open_waits_for_mpv(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    try:
        window.open_path(folder)
        wait_scan(window)
        assert loadfile(fake) is None and window.initial_source == str(files['Ep 1.mkv'].resolve())
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'].resolve())
        assert window.local_path == str(files['Ep 1.mkv'].resolve())
        assert window.stack.currentWidget() is window.video
        assert window.windowTitle() == 'Ep 1.mkv · Lux Acris'
        from scripts import locked_run    # the GPU tooling pauses while this window is in front
        assert locked_run.VIDEO_TITLE.search(window.windowTitle())
        assert not window.previous_button.isEnabled() and window.next_button.isEnabled()
    finally:
        window.close()


def test_key_actions(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        # Home page: only Ctrl+W and F (F11/Esc/Ctrl+O are shortcuts); the list keeps the rest.
        assert window.home_visible()
        for key in (K.Key_Space, K.Key_Left, K.Key_Down, K.Key_Return, K.Key_Delete, K.Key_5):
            assert window.key_action(key, M.NoModifier) is None, key
        assert window.key_action(K.Key_F, M.NoModifier).__func__ is LocalPlayerWindow.toggle_fullscreen
        assert window.key_action(K.Key_W, M.ControlModifier).__func__ is LocalPlayerWindow.close_file

        load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
        fake.clear()
        window.key_action(K.Key_N, M.ShiftModifier)()
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        load(window, fake, files['Ep 2.mkv'], chapters=CHAPTERS)
        fake.clear()
        window.key_action(K.Key_P, M.ShiftModifier)()
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'].resolve())
        load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
        fake.clear()
        window.key_action(K.Key_PageDown, M.NoModifier)()
        assert fake.calls == [('seek', 300.0, 'absolute+exact'), ('show-text', 'Chapter 2/3 · Middle', 2000)]
        window._event({'request_id': next(i for i, a in fake.by_id.items() if a[0] == 'seek'), 'error': 'success'})
        window._event({'event': 'seek'})
        window._event({'event': 'playback-restart'})
        fake.clear()
        window.key_action(K.Key_Period, M.NoModifier)()
        window.key_action(K.Key_Comma, M.KeypadModifier)()
        assert fake.calls == [('frame-step',), ('show-text', 'Stepping back…', 1500)]   # each after the one before
        window._event({'request_id': next(i for i, a in fake.by_id.items() if a == ('frame-step',)), 'error': 'success'})
        assert fake.calls[-1] == ('frame-back-step',)       # a forward step holds what follows to mpv's answer only
        fake.clear()
        window.key_action(K.Key_Equal, M.ControlModifier)()
        window.key_action(K.Key_Plus, M.ControlModifier | M.ShiftModifier)()
        assert fake.sets()[-1] == ('audio-delay', 0.02)
        window.key_action(K.Key_Minus, M.ControlModifier)()
        assert fake.sets()[-1] == ('audio-delay', 0.01)
        # Ctrl+−/= nudge this file's offset (WP-B), not the device's delay.
        assert window.file_audio_offset() == 0.01 and window.device_audio_delay() == 0
        assert window.settings.value('audio/delays') is None
        assert fake.calls[-1] == ('show-text', 'Audio delay +10 ms (file +10 · device 0)', 2000)
        fake.clear()
        targets = []
        for key, modifiers in ((K.Key_5, M.KeypadModifier), (K.Key_0, M.NoModifier), (K.Key_Home, M.NoModifier),
                               (K.Key_Right, M.ControlModifier), (K.Key_L, M.NoModifier)):
            window.key_action(key, modifiers)()
            targets.append(window.shown_position())
        # the back step still runs (mpv answers nothing here): each key moves the target of the seek after it
        # (test_seek_target.py)
        assert targets == [500.0, 0.0, 0.0, 60.0, 70.0] and fake.named('seek') == []
        fake.clear()
        window.key_action(K.Key_A, M.NoModifier)()  # cycle audio: 1 → 2
        assert ('aid', 2) in fake.sets()
        # Auto mode picked the English forced track (1) for English audio.
        window.key_action(K.Key_S, M.NoModifier)()  # cycle subtitles: 1 → 2
        assert ('sid', 2) in fake.sets()
        window._event({'event': 'property-change', 'name': 'sid', 'data': 2})
        fake.clear()
        window.key_action(K.Key_C, M.NoModifier)()  # off, then back on with the same track
        window.key_action(K.Key_C, M.NoModifier)()
        assert [s for s in fake.sets() if s[0] == 'sid'] == [('sid', 'no'), ('sid', 2)]
        window.key_action(K.Key_X, M.NoModifier)()
        assert fake.sets()[-1] == ('sub-delay', 0.1)
        window.key_action(K.Key_MediaNext, M.NoModifier)()
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        assert window.key_action(K.Key_N, M.NoModifier) is None  # plain N only during Up next
        fake.clear()
        window.key_action(K.Key_B, M.NoModifier)()
        assert window.compare.isChecked() and ('show-text', 'Original', 2000) in fake.calls
        window.key_action(K.Key_B, M.NoModifier)()
        assert ('show-text', 'Processed', 2000) in fake.calls
        assert window.key_action(K.Key_P, M.ControlModifier) is None
    finally:
        window.close()


def test_explicit_audio_pick_remembers_language(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.select_audio(2)
        assert window.audio_langs == ['jpn'] and window.settings.value('languages/audio') == 'jpn'
        window.select_audio(3)  # commentary: never becomes a language preference
        assert window.audio_langs == ['jpn']
        window.select_subtitle(2)
        assert window.sub_langs[0] == 'ger'
        rows = window.audio_menu_tracks()
        assert [r['id'] for r in rows] == [1, 2, 3] and rows[2]['selected']
        assert rows[0]['name'] == 'English · TrueHD Atmos 7.1 · Default'
        window.open_path(files['Ep 2.mkv'])
        assert loadfile(fake)[4]['alang'] == 'jpn,ja'
    finally:
        window.close()


def test_passthrough_reselects_track_and_forces_exclusive(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        window.set_passthrough('truehd', True)
        sets = fake.sets()
        assert ('audio-spdif', 'truehd') in sets and ('audio-exclusive', True) in sets
        assert sets[-2:] == [('aid', 'no'), ('aid', 1)]
        assert window.audio_setup() == AudioSetup(passthrough=('truehd',))
        assert window.audio_setup().exclusive_mode and window.audio_setup().exclusive_reason
        assert window.settings.value('audio/passthrough') == 'truehd'
        fake.clear()
        window.set_passthrough('ac3', True)
        assert ('audio-spdif', 'ac3,truehd') in fake.sets() and ('aid', 'no') in fake.sets()
        assert not fake.named('ao-reload')

        fake.clear()
        window.set_audio_setup(device='wasapi/{test}')
        assert ('audio-device', 'wasapi/{test}') in fake.sets() and fake.named('ao-reload')
        assert ('aid', 'no') not in fake.sets()
        assert window.settings.value('audio/device') == 'wasapi/{test}'
        fake.clear()
        window.set_audio_setup(channels='5.1')
        assert fake.sets() == [('audio-channels', '5.1,stereo')] and fake.named('ao-reload')
        fake.clear()
        window.set_audio_delay(0.05)
        assert fake.sets() == [('audio-delay', 0.05)] and not fake.named('ao-reload')
        assert window.device_audio_delay() == 0.05
        # The delay belongs to the device: back on the default device it is 0 again.
        fake.clear()
        window.set_audio_setup(device='auto')
        assert ('audio-delay', 0.0) in fake.sets()
        window.set_audio_setup(device='wasapi/{test}')
        assert window.audio_delay() == 0.05
    finally:
        window.close()


def test_bitstream_status_disables_volume(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'audio/passthrough': 'truehd'})
    try:
        assert window.audio_status() == ('No audio', 'No audio track')
        load(window, fake, files['Ep 1.mkv'])
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'truehd'),
                           ('audio-params', {'format': 'spdif-truehd', 'channel-count': 8}),
                           ('audio-out-params', {'format': 'spdif-truehd', 'samplerate': 192000,
                                                 'channel-count': 8})):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        assert window.audio_status() == ('Bitstream', 'Bitstream · TrueHD Atmos → default device · TV or receiver decodes')
        assert not window.volume.isEnabled()
        assert window.volume.toolTip() == 'Volume is controlled by your TV or receiver'
        fake.clear()
        window.key_action(K.Key_Up, M.NoModifier)()
        assert fake.calls == [('show-text', 'Volume is controlled by your TV or receiver', 2000)]
        window._event({'event': 'property-change', 'name': 'audio-out-params',
                       'data': {'format': 'float', 'channel-count': 2, 'channels': 'stereo', 'samplerate': 48000}})
        assert window.volume.isEnabled()
        assert window.audio_status()[1].startswith('Passthrough not accepted by device')
    finally:
        window.close()


def test_up_next_follows_a_choice_through_files_found_off_the_gui_thread(tmp_path, monkeypatch, media):
    """A countdown to the next file follows a change of Repeat or Shuffle; the next file is found as Next finds it, off
    the GUI thread (the folder and the next season are looked at: a share asleep would hold the window)."""
    import threading
    from luxacris import local_queue
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(window.up_next_timer, 'start', lambda interval: None)
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active() and Path(window.up_next_target).name == 'Ep 2.mkv'
        window.OPEN_WORKER = True       # (the routine tests' finder runs inline: conftest)
        on_gui = []
        find = local_queue.Route.find
        monkeypatch.setattr(local_queue.Route, 'find', lambda route, step: on_gui.append(
            threading.current_thread() is threading.main_thread()) or find(route, step))
        window.set_repeat('all')
        for _ in range(500):
            if window._neighbor_waiting is None and on_gui:
                break
            QTest.qWait(10)
        assert on_gui and not any(on_gui)
        assert window.up_next_active() and Path(window.up_next_target).name == 'Ep 2.mkv'
    finally:
        window.close()


def test_the_end_of_a_file_is_recorded(tmp_path, monkeypatch, media):
    """A file played to its end has its place saved there, as a pause saves it (the next open finds it played);
    with Play the next file automatically off, nothing else saves it then."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.set_autoplay(False)
        load(window, fake, files['Ep 1.mkv'])
        saved = []
        monkeypatch.setattr(window, '_record_soon', lambda: saved.append(window.local_path))
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert saved == [str(files['Ep 1.mkv'])]
    finally:
        window.close()


def test_the_up_next_card_plays_now_cancels_and_goes_with_the_file(tmp_path, monkeypatch, media):
    """Up next is a card on the picture: Play now and Cancel name their keys and do what N and Esc
    do; it sits at the picture's bottom left above the console's place, shows only with the
    picture and while the player is the active window, and Ctrl+W takes it away with nothing of it
    left on the home page."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.resize(1280, 720)
        window.show()
        QApplication.processEvents()
        card = window.up_next_card
        # Only the timeout emitted below advances the countdown while Qt processes layout events.
        monkeypatch.setattr(window.up_next_timer, 'start', lambda interval: None)
        assert card.isWindow()      # its flags: the next test (the fixture parks the player's windows)
        active = [window]
        monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: active[0]))
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active() and card.isVisible() and card.caption.text() == 'Up next in 5 s'
        assert (card.now_button.text(), card.cancel_button.text()) == ('Play now (N)', 'Cancel (Esc)')
        assert card.now_button.focusPolicy() == card.cancel_button.focusPolicy() == Qt.FocusPolicy.NoFocus
        video = window.video.rect().translated(window.video.mapToGlobal(QPoint(0, 0)))
        from luxacris.player_ui import Controls, ui_scale
        k = ui_scale(window)
        assert video.contains(card.geometry()) and card.x() - video.x() == round(card.MARGIN * k)
        assert card.geometry().bottom() < video.bottom() - round(Controls.HEIGHT * k)
        # Another app in front: shown, the card would lift the player above it; back with the player.
        active[0] = None
        card.follow()
        assert card.isHidden() and card.counting
        active[0] = window.settings_menu
        card.follow()
        assert card.isVisible()
        active[0] = window
        # A long name without spaces wraps (the name itself is kept for the screen reader).
        long_name = 'Some.Show.Name.S01E02.1080p.WEB-DL.DDP5.1.H.264-GROUP.mkv'
        card.show_for(long_name, 5, 'N', 'Esc')
        assert card.name == long_name and '\u200b' in card.title.text()
        assert card.accessibleDescription() == f'{long_name}, in 5 s'
        # Another scale (full screen on another display), shown or shown again by a new countdown: the
        # size fits it at once, up and down (the wrapped name's lines change with the width).
        from luxacris import player_ui
        for scale, again in ((2.0, False), (k, False), (3.0, True), (1.5, True), (k, True)):
            with monkeypatch.context() as patch:
                patch.setattr(player_ui, 'ui_scale', lambda player: scale)
                if again:
                    card.withdraw()
                    card.show_for(long_name, 5, 'N', 'Esc')
                else:
                    card.follow()
                placed = card.size()
                QApplication.processEvents()      # the fonts and sizes settled: what it needs
                card.layout().invalidate()
                width = round(card.WIDTH * scale)
                assert placed == QSize(width, card.layout().totalHeightForWidth(width)), scale
        window.up_next_timer.timeout.emit()
        assert card.caption.text() == 'Up next in 4 s'
        assert card.accessibleDescription() == f'{long_name}, in 4 s'
        # Hidden off the picture (the home page), back with it; gone once it ends.
        window.stack.setCurrentWidget(window.home)
        card.follow()
        assert card.isHidden() and card.counting
        window.stack.setCurrentWidget(window.video)
        card.follow()
        assert card.isVisible() and card.timer.isActive()      # placed again as the window moves
        for hidden in ('isMinimized', 'video_covered'):          # minimized; the preparation screen
            with monkeypatch.context() as patch:
                patch.setattr(LocalPlayerWindow, hidden, property(lambda self: True) if hidden == 'video_covered'
                              else lambda self: True)
                card.follow()
                assert card.isHidden(), hidden
            card.follow()
            assert card.isVisible(), hidden
        # Cancel: as Esc.
        fake.clear()
        card.cancel_button.click()
        assert not window.up_next_active() and card.isHidden() and not card.counting and not card.timer.isActive()
        assert ('show-text', 'Autoplay cancelled', 2000) in fake.calls
        card.follow()                                             # withdrawn: it stays so
        assert card.isHidden()
        # Play now: as N.
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active() and card.isVisible()
        fake.clear()
        card.now_button.click()
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve()) and card.isHidden()
        # Ctrl+W during Up next: the card goes, and the home page says nothing of it.
        load(window, fake, files['Ep 2.mkv'])
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active() and card.isVisible()
        window.close_file()
        QApplication.processEvents()
        assert window.home_visible() and card.isHidden() and not window.up_next_active()
        assert 'Up next' not in window.home.message_text()
    finally:
        window.close()


@pytest.fixture
def countdown(tmp_path, monkeypatch, media):
    from conftest import styled_app
    styled_app()
    _, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.show()
        monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))
        monkeypatch.setattr(window, 'UP_NEXT_SECONDS', 2)
        monkeypatch.setattr(window.up_next_timer, 'start', lambda interval: None)
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_card.caption.isVisible()
        yield window
    finally:
        window.close()


def test_up_next_countdown_keeps_its_clock_font_at_each_size(countdown, monkeypatch):
    from luxacris import design_tokens as T, player_ui
    card = countdown.up_next_card
    for scale in (1, 1.2, 2, 3, 1):
        monkeypatch.setattr(player_ui, 'ui_scale', lambda player: scale)
        card.follow()
        font = card.caption.font()
        assert font.families() == [T.FONT_FAMILY, T.FONT_FALLBACK]
        assert font.pixelSize() == round(T.TYPE_CAPTION[0] * scale) and font.weight() == QFont.Weight.Normal
        assert not font.italic() and font.letterSpacing() == 0
        assert QFont.Tag('tnum') in font.featureTags() and font.featureValue(QFont.Tag('tnum')) == 1


def assert_steady_width(font, first, second):
    control = QFont(font)
    control.setFeature(QFont.Tag('tnum'), 0)
    advance = QFontMetricsF(control).horizontalAdvance
    if advance(first) == advance(second):
        pytest.skip(f'{QFontInfo(control).family()} already gives these readings equal widths without tabular figures')
    advance = QFontMetricsF(font).horizontalAdvance
    assert advance(first) == advance(second)


@pytest.mark.parametrize('scale', (1, 1.2, 2, 3))
def test_up_next_countdown_stays_the_same_width_as_it_ticks(countdown, monkeypatch, scale):
    from luxacris import player_ui
    monkeypatch.setattr(player_ui, 'ui_scale', lambda player: scale)
    countdown.up_next_card.follow()
    caption = countdown.up_next_card.caption
    first = caption.text()
    countdown.up_next_timer.timeout.emit()
    assert caption.isVisible() and (first, caption.text()) == ('Up next in 2 s', 'Up next in 1 s')
    assert_steady_width(caption.font(), first, caption.text())


def test_the_up_next_card_never_takes_the_keys_or_activation():
    """Its own flags, on a card built without a player (the tests park the player's windows with
    the same flags, so a card of a player window would not show their loss)."""
    from luxacris.player_ui import UpNextCard
    qapp()
    owner = QWidget()
    card = UpNextCard(owner, lambda: None, lambda: None)
    try:
        assert card.isWindow() and card.windowFlags() & Qt.WindowType.Tool
        assert card.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert card.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        assert card.now_button.focusPolicy() == card.cancel_button.focusPolicy() == Qt.FocusPolicy.NoFocus
    finally:
        owner.deleteLater()


def test_up_next_countdown_opens_neighbor_and_escape_cancels(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_SECONDS', 1)
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_TICK_MS', 10)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.position = 999.5
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active()
        card = window.up_next_card
        assert card.counting and card.title.text() == 'Ep 2.mkv' and card.caption.text() == 'Up next in 1 s'
        assert not any(c[0] == 'show-text' and 'Up next' in c[1] for c in fake.calls)   # the card, not the OSD
        assert window.library.entry(files['Ep 1.mkv']).watched
        # Esc cancels the countdown instead of leaving full screen.
        window.escape()
        assert not window.up_next_active() and not card.counting and card.isHidden()
        fake.clear()
        QTest.qWait(50)
        assert loadfile(fake) is None

        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        deadline = time.monotonic() + 2
        while loadfile(fake) is None and time.monotonic() < deadline:
            QTest.qWait(10)
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        assert not window.up_next_active()

        # N plays the next file at once; autoplay off never counts down.
        load(window, fake, files['Ep 2.mkv'])
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        fake.clear()
        window.key_action(K.Key_N, M.NoModifier)()
        assert loadfile(fake)[1] == str(files['Ep 10.mkv'].resolve())
        load(window, fake, files['Ep 1.mkv'])
        window.set_autoplay(False)
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert not window.up_next_active()
        assert window.settings.value('library/autoplay') in (False, 'false')
    finally:
        window.close()


def drop(window, paths):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.NoButton,
                       Qt.KeyboardModifier.NoModifier)
    window.dropEvent(event)
    return event


def test_drop_subtitle_folder_and_video(tmp_path, monkeypatch, media):
    folder, files = media
    subtitle = folder / 'Ep 1.en.srt'
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        drop(window, [subtitle])  # nothing is playing: explains instead of failing silently
        assert not fake.named('sub-add') and not window.error_banner.isHidden()
        drop(window, [folder])
        wait_scan(window)
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'].resolve())
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        drop(window, [subtitle])
        assert fake.named('sub-add') == [('sub-add', str(subtitle), 'select')]
        assert window.external_subtitles == [str(subtitle)]
        drop(window, [files['Ep 10.mkv']])
        assert window.library.entry(files['Ep 1.mkv']).sid_external == str(subtitle)
        assert loadfile(fake)[1] == str(files['Ep 10.mkv'].resolve())
    finally:
        window.close()


@pytest.mark.parametrize('from_combo', [False, True])
def test_resume_restores_external_subtitle_and_tracks(tmp_path, monkeypatch, media, from_combo):
    folder, files = media
    subtitle = str(tmp_path / 'extra.ass')
    (tmp_path / 'extra.ass').write_text('', encoding='utf-8')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.add_subtitle(subtitle)
        tracks = AUDIO + [{'type': 'sub', 'id': 3, 'external': True, 'external-filename': subtitle, 'codec': 'ass'}]
        window._event({'event': 'property-change', 'name': 'track-list', 'data': tracks})
        window.select_subtitle('no')
        if from_combo:
            window.subtitles.setCurrentIndex(window.subtitles.findData(3))
        else:
            window.select_subtitle(3)    # picking an external row saves its path
        window._event({'event': 'property-change', 'name': 'sid', 'data': 3})
        window.select_audio(2)
        window._event({'event': 'property-change', 'name': 'aid', 'data': 2})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 123.0})
        window.key_action(K.Key_W, M.ControlModifier)()
        assert window.home_visible() and not window.local_path and ('stop',) in fake.calls
        entry = window.library.entry(files['Ep 1.mkv'])
        assert (entry.position, entry.aid, entry.sid, entry.sid_external) == (123.0, 2, None, subtitle)
        assert [e.path for e in window.home.entries] == [str(files['Ep 1.mkv'].resolve())]

        fake.clear()
        window.open_path(files['Ep 1.mkv'])
        options = loadfile(fake)[4]
        assert options['start'] == '123.0' and options['aid'] == '2'
        assert options['sid'] == subtitle_options('auto')['sid']
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        assert ('sub-add', subtitle, 'select') in fake.calls
        assert window.external_subtitles == [subtitle]
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})   # sub-add still in flight
        window._event({'event': 'property-change', 'name': 'duration', 'data': 1000})
        window.close_file()
        assert window.library.entry(files['Ep 1.mkv']).sid_external == subtitle
    finally:
        window.close()


@pytest.mark.parametrize('saved, after_list, turn_off, expected', [
    (2, False, False, 2), (2, True, False, 2), (2, True, True, 0),
    (None, False, False, None), (99, True, False, 0),
])
def test_closing_during_resume_keeps_the_saved_track_choices(tmp_path, monkeypatch, media, saved, after_list, turn_off,
                                                             expected):
    _, files = media
    path = files['Ep 1.mkv']
    window, _fake = make_window(tmp_path, monkeypatch)
    try:
        window.library.record(path, 90, 1000, aid=2, sid=saved)
        window.open_path(path)
        window._event({'event': 'start-file'})
        window._event({'event': 'property-change', 'name': 'duration', 'data': 1000})
        window._event({'event': 'property-change', 'name': 'aid', 'data': 2})
        window._event({'event': 'file-loaded'})
        if turn_off:
            window.select_subtitle('no')
        elif not after_list:
            window.select_subtitle(1)    # no such row yet
        if after_list:
            selected = {'video': 1, 'audio': 2, 'sub': saved}
            tracks = [dict(t, selected=t['id'] == selected[t['type']]) for t in AUDIO]
            window._event({'event': 'property-change', 'name': 'track-list', 'data': tracks})
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 95})
        window.close_file()
        entry = window.library.entry(path)
        assert (entry.position, entry.aid, entry.sid) == (95, 2, expected)
    finally:
        window.close()


def test_close_event_records_position(tmp_path, monkeypatch, media):
    folder, files = media
    library = Library(tmp_path / 'library.json')
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    load(window, fake, files['Ep 2.mkv'], duration=3600)
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': 1800.0})
    window.close()
    assert library.entry(files['Ep 2.mkv']).position == 1800.0
    # Settings are written by their setters only: closing never overwrites what
    # another window saved meanwhile.
    assert window.settings.value('audio/device') is None


def test_settings_popup_pages(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(LocalPlayerWindow, 'feature_classes', ())  # the window's own rows/actions
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    names = lambda: [b.accessibleName() for b in menu.page_widgets(QPushButton) if b.accessibleName()]
    try:
        load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
        menu.main()     # no main page: the block list (the overflow button's page)
        assert menu.page == 'blocks'
        # The blocks (no Playlist without its feature); Chapters (with Refresh rate and Picture
        # size) are on the Video page (design 11.1); no Advanced anywhere.
        assert [row[0] for row in menu.main_rows()] == ['Audio', 'Subtitles', 'Video', 'HDR', 'Post-processing']
        assert [block[0] for block in menu.blocks()] == ['audio', 'subtitles', 'video', 'display', 'post']
        values = {row[0]: row[1] for row in menu.main_rows()}
        assert values['Audio'] == 'English · TrueHD' and values['Video'] == ''   # no Picture size feature here
        # Playback speed is the Video page's inline control, not a row (design 11.24).
        assert menu.video_rows()[:1] == [('Chapters', '1/3', 'bookmark-multiple-outline', 'chapters')]
        assert window.seek.marks == [0.3, 0.9]       # mpv's chapters after the first, on the seek bar
        # The ranges and the colour profile are on the Video page, not HDR.
        assert [row[3] for row in menu.video_rows()] == ['chapters', 'input_range', 'output_range', 'icc']
        # Auto mode, English audio: the English forced track (choose_subtitle).
        assert values['Subtitles'] == 'English · PGS · Forced'
        # Playback info is the control bar's button, not a menu row.
        assert not any(name.startswith('Playback info') for name in names())
        assert window.info_button.accessibleName() == 'Playback info (I)' and not window.info_button.styleSheet()
        window.info_button.click()
        assert window.info_visible and window.info_button.styleSheet() == ON_STYLE   # as the subtitles button
        window.info_button.click()
        assert not window.info_visible and not window.info_button.styleSheet()

        menu.open_block('audio')
        # Track first; the former Audio output page's rows below the sound's (no page of its own).
        assert names()[:2] == ['Audio', 'Track English · TrueHD']
        assert menu.status_note.text().startswith('Now: ')
        assert not any(name.startswith('Audio output') for name in names())
        menu.options('audio_track')
        assert names() == ['Track', 'English · TrueHD Atmos 7.1 · Default', 'Japanese · AC3 5.1',
                           'English · Director commentary · AC3 2.0']
        assert [b.property('marked') for b in menu.body.findChildren(QPushButton)][1:] == [True, False, False]
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Japanese · AC3 5.1').click()
        # A track pick returns to its block, on the Track row.
        assert ('aid', 2) in fake.sets() and menu.page == 'audio' and menu.isVisible()
        assert menu.focusWidget().property('title') == 'Track'
        QTest.keyClick(menu, K.Key_Escape)        # Escape on a block's top page closes it
        assert not menu.isVisible()

        menu.open_block('subtitles')
        assert names()[:2] == ['Subtitles', 'Track English · PGS · Forced']
        assert 'Subtitle mode Auto · English · Forced' in names() and 'Load subtitles…' in names()
        menu.options('sub_track')
        assert names() == ['Track', 'Off', 'English · PGS · Forced', 'German · SRT']
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'German · SRT').click()
        assert any(k == 'sid' for k, _ in fake.sets()) and menu.page == 'subtitles'
        assert menu.focusWidget().property('title') == 'Track' and names()[1] == 'Track German · SRT'
        menu.options('sub_track')
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Off').click()
        assert menu.page == 'subtitles' and names()[1] == 'Track Off'
        # Subtitle delay (Z / X), before design 11.1 only in Advanced: a page like Audio delay.
        assert 'Subtitle delay 0 ms' in names()
        menu.options('sub_delay')
        assert names() == ['Subtitle delay', '−1 s', '−100 ms', '+100 ms', '+1 s', 'Reset']
        fake.clear()
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == '+100 ms').click()
        assert window.subtitle_delay() == 0.1 and ('sub-delay', 0.1) in fake.sets() and menu.page == 'sub_delay'
        assert ('show-text', 'Subtitle delay +100 ms', 2000) in fake.calls
        assert menu.focusWidget().accessibleName() == '+100 ms'
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == '−1 s').click()
        assert window.subtitle_delay() == -0.9
        window.key_action(K.Key_X, M.NoModifier)()      # Z / X change the same delay
        assert window.subtitle_delay() == -0.8 and fake.calls[-1] == ('show-text', 'Subtitle delay -800 ms', 2000)
        menu.options('sub_delay')
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Reset').click()
        assert window.subtitle_delay() == 0 and fake.calls[-1] == ('show-text', 'Subtitle delay 0 ms', 2000)
        QTest.keyClick(menu, K.Key_Escape)
        assert menu.page == 'subtitles'
        menu.options('sub_mode')
        # The chosen mode says what it did for this file; the others apply from the next one.
        assert names() == ['Subtitle mode', 'Auto your choice', 'Always', 'Forced only', 'Off']
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Always').click()
        assert window.subtitle_mode == 'always' and menu.page == 'subtitles'
        assert 'Subtitle mode Always · next file' in names()
        QTest.keyClick(menu, K.Key_Escape)
        assert not menu.isVisible()

        menu.open_block('video')
        assert names() == ['Video', 'Slower', 'Faster', 'Chapters 1/3', 'Input range Auto · …',
                           'Output range Auto · …', 'Colour profile Not used · display not known']
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Chapters 1/3').click()
        assert names() == ['Chapters', 'Opening 0:00', 'Middle 5:00', 'Chapter 3 15:00']
        QTest.keyClick(menu, K.Key_Escape)      # back to the Video page, then closed
        assert menu.page == 'video'
        QTest.keyClick(menu, K.Key_Escape)
        assert not menu.isVisible()
        # Playback speed: the Video block's inline control (design 11.24; tests/test_local_speed.py).
        menu.open_block('video')
        menu.speed_control.plus.click()
        assert window.speed.value() == 1.1 and menu.page == 'video' and ('speed', 1.1) in fake.sets()
        window.speed.setValue(1)
        menu.open_page('chapters')
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Middle 5:00').click()
        assert ('seek', 300.0, 'absolute+exact') in fake.calls and not menu.isVisible()

        menu.open_block('audio')
        # The switch to the Japanese track still runs (its decoder has not reported): the layout is not known yet.
        assert names() == ['Audio', 'Track Japanese · AC3', 'Output device Default', 'Passthrough (HDMI) Off',
                           'Speaker layout Windows · …', 'Encode to Dolby Digital off', 'Exclusive mode off',
                           'Audio delay 0 ms', 'Restart audio output']
        assert menu.status_note.text().startswith('Now: ')
        menu.options('passthrough')
        toggle = next(b for b in menu.body.findChildren(QPushButton)
                      if b.accessibleName().startswith('Dolby TrueHD / Atmos'))
        toggle.click()
        assert window.audio_setup().passthrough == ('truehd',) and menu.page == 'passthrough'
        assert menu.focusWidget().accessibleName().startswith('Dolby TrueHD / Atmos on')
        QTest.keyClick(menu, K.Key_Left)
        assert menu.page == 'audio'
        exclusive = next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith('Exclusive'))
        assert exclusive.accessibleName() == 'Exclusive mode on Required for passthrough' and not exclusive.isEnabled()
        menu.options('delay')
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == '+50 ms').click()
        assert window.audio_delay() == 0.05 and menu.page == 'delay'
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == 'Reset').click()
        assert window.audio_delay() == 0
        menu.options('channels')
        next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == '5.1 surround').click()
        assert window.audio_setup().channels == '5.1' and menu.page == 'audio'
        assert menu.focusWidget().property('title') == 'Speaker layout'
        # Windows' shared mixer would fold 5.1 to its own (often stereo) setup.
        assert window.audio_setup().exclusive_mode and ('audio-exclusive', True) in fake.sets()
        exclusive = next(b for b in menu.body.findChildren(QPushButton) if b.accessibleName().startswith('Exclusive mode'))
        assert not exclusive.isEnabled() and exclusive.accessibleName() == 'Exclusive mode on Required for passthrough'
        menu.options('device')
        assert names() == ['Output device', 'System default']
        menu.options('post')
        assert 'Compare original off B' in names() and not any(name.startswith('Advanced') for name in names())
        menu.hide()
        # One way into audio (the Audio block button): no other control-bar button.
        assert not hasattr(window, 'audio_button') and not hasattr(window, 'gear')
        # A click on a block button while the menu is open closes it instead of reopening it.
        assert menu.testAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
    finally:
        window.close()


def test_home_page_lists_recent_files(tmp_path, monkeypatch, media):
    folder, files = media
    clock = iter(range(100, 200))
    library = Library(tmp_path / 'library.json', clock=lambda: next(clock))
    library.record(files['Ep 1.mkv'], 600, 3000)
    library.record(files['Ep 2.mkv'], 2990, 3000)  # finished → watched
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    home = window.home
    try:
        assert isinstance(home, HomePage) and window.stack.currentWidget() is home
        # Continue watching first, then Watched under its own heading.
        assert [e.path for e in home.entries] == [str(files['Ep 1.mkv'].resolve()), str(files['Ep 2.mkv'].resolve())]
        assert remaining_text(home.entries[0]) == '40 min left' and remaining_text(home.entries[1]) == 'Watched'
        assert home.list.count() == 3 and not home.list.isHidden() and home.empty.isHidden()
        assert home.recent_title.text() == 'Continue watching' and home.list.row(home.heading) == 1
        assert home.list.itemWidget(home.heading).text() == 'Watched'
        assert home.section_of(str(files['Ep 2.mkv'].resolve())) == 'watched'
        home.list.setCurrentRow(0)
        QTest.keyClick(home.list, K.Key_Down)                 # the heading is passed by
        assert home.list.currentRow() == 2
        QTest.keyClick(home.list, K.Key_Up)
        assert home.list.currentRow() == 0
        QTest.keyClick(home.list, K.Key_Return)
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'].resolve())
        assert loadfile(fake)[4]['start'] == '600.0'
        window._event({'event': 'property-change', 'name': 'duration', 'data': 3000.0})
        window._event({'event': 'file-loaded'})
        window.close_file()  # recorded again: now the most recent, still selected
        assert home.list.currentRow() == 0 and home.list.current_path() == str(files['Ep 1.mkv'].resolve())
        QTest.keyClick(home.list, K.Key_Delete)
        assert [e.path for e in home.entries] == [str(files['Ep 2.mkv'].resolve())]
        assert home.heading is None and home.recent_title.text() == 'Watched'
        menu = home.context_menu()
        # No Advanced (design 11.1): the gear menu instead, also without a file.
        assert [a.text() for a in menu.actions() if a.text()] == ['Open file…\tCtrl+O', 'Open folder…\tCtrl+F',
                                                               'Open URL…\tCtrl+L',
                                                               'Clear viewing history…', 'Settings', 'Always on top\tShift+T']
        # Clearing asks first (confirm_clear: a question box, never shown in tests).
        answers = []
        monkeypatch.setattr(home, 'confirm_clear', lambda: answers.append('asked') or False)
        next(a for a in menu.actions() if a.text() == 'Clear viewing history…').trigger()
        assert answers == ['asked'] and len(home.entries) == 1 and library.entry(files['Ep 2.mkv']) is not None
        monkeypatch.setattr(home, 'confirm_clear', lambda: True)
        next(a for a in menu.actions() if a.text() == 'Clear viewing history…').trigger()
        assert home.entries == [] and home.list.isHidden() and not home.empty.isHidden()
        assert library.entry(files['Ep 2.mkv']) is None
        # Settings: a submenu with the blocks, each opened directly (the bar is hidden here).
        settings = next(a for a in home.context_menu().actions() if a.text() == 'Settings').menu()
        assert [a.text() for a in settings.actions()] == ['Audio\tCtrl+1', 'Subtitles\tCtrl+2', 'Playlist\tCtrl+3',
                                                         'Video\tCtrl+4', 'HDR\tCtrl+5', 'Post-processing\tCtrl+6',
                                                         'Processed copy\tCtrl+7']
        next(a for a in settings.actions() if a.text().startswith('HDR')).trigger()
        assert window.settings_menu.isVisible() and window.settings_menu.page == 'display'
        window.settings_menu.hide()
        calls = []
        monkeypatch.setattr(local_app.QFileDialog, 'getOpenFileName', lambda *a: calls.append(a) or ('', ''))
        home.open_button.click()
        assert calls and calls[0][1] == 'Open file' and 'Video files (' in calls[0][3] and '*.m3u8' in calls[0][3]
    finally:
        window.close()


def layout_item_wrappers():
    """Python wrappers of layout items that Qt created and owns."""
    import shiboken6
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QLayoutItem
    return {id(w): w for w in shiboken6.getAllValidWrappers()
            if isinstance(w, QLayoutItem) and not isinstance(w, QObject) and not shiboken6.createdByPython(w)}


def test_no_layout_item_wrappers_outlive_their_items(tmp_path, monkeypatch, media):
    """Qt deletes a layout item (its widget is reparented or deleted) without
    telling shiboken, so a wrapper of it stays mapped to the freed address. The
    next object allocated there came back as that wrapper: windowHandle() or
    mimeData() returned a QWidgetItem and tests failed now and then.
    addLayout() of an already filled layout wraps every item in it, so the UI
    attaches each sub-layout before filling it."""
    folder, files = media
    library = Library(tmp_path / 'library.json')
    library.record(files['Ep 1.mkv'], 600, 3000)  # a home page row with its own sub-layout
    before = layout_item_wrappers()
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
        window.settings_menu.main()
        window.close_file()
        created = [type(w).__name__ for key, w in layout_item_wrappers().items() if key not in before]
        assert created == []
    finally:
        window.close()


def test_a_held_delete_or_enter_acts_on_one_home_entry(tmp_path, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        listing = window.home.list
        removed, opened = [], []
        monkeypatch.setattr(listing, 'current_path', lambda: 'C:/Films/A.mkv')
        listing.removeRequested.connect(removed.append)
        listing.openRequested.connect(opened.append)
        for key in (K.Key_Delete, K.Key_Return):
            for repeat in (False, True, True):
                listing.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, M.NoModifier, '', repeat))
        assert removed == ['C:/Films/A.mkv'] and opened == ['C:/Films/A.mkv']
    finally:
        window.close()


def test_a_sheet_row_shows_a_focus_ring_for_the_keyboard_only(tmp_path, monkeypatch):
    """Hover and keyboard focus look different: keyboard focus adds the white ring, a click does not.
    The focus events are sent to the row directly (no OS focus)."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QFocusEvent
    from luxacris import player_ui
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.open_page('audio')
        row = next(b for b in menu.body.findChildren(player_ui.MenuRow) if b.isEnabled() and b.width() > 40)
        edge = lambda: row.grab().toImage().pixelColor(row.width() // 2, 0).lightness()  # noqa: E731
        plain = edge()
        row.focusInEvent(QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
        assert row.ring_shown() and edge() > 200 > plain
        row.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
        row.focusInEvent(QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.MouseFocusReason))
        assert not row.ring_shown() and edge() == plain
        menu.hide()
    finally:
        window.close()


def test_right_click_menus_are_not_kept(tmp_path, monkeypatch):
    """Each right-click builds a menu; once it closes it is deleted. The menus are a subclass whose
    exec only records (no popup is ever shown)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QContextMenuEvent
    from luxacris import local_ui, player_ui
    shown, deleted = [], []

    class Recorded(QMenu):
        def exec(self, *args):
            shown.append(self)

        def deleteLater(self):
            deleted.append(self)
            super().deleteLater()
    monkeypatch.setattr(player_ui, 'QMenu', Recorded)
    monkeypatch.setattr(local_ui, 'QMenu', Recorded)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.video.customContextMenuRequested.emit(QPoint(5, 5))
        window.home.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(5, 5)))
        assert len(shown) == 2 and deleted == shown
    finally:
        window.close()


def test_context_menu_and_info(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(LocalPlayerWindow, 'feature_classes', ())  # the window's own rows/actions
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = QMenu(window)
        window.context_actions(menu)
        assert [a.text() for a in menu.actions()][:12] == [  # features' actions follow
            'Open file…	Ctrl+O', 'Open folder…	Ctrl+F', 'Open URL…	Ctrl+L', 'Close file	Ctrl+W', '', 'Settings',
            'Window size', 'Always on top	Shift+T',
            'Playback info	I', 'Playback log', 'Save diagnostics…', 'Keyboard shortcuts…']  # no Advanced… (11.1)
        assert not menu.actions()[3].isEnabled()
        menu.deleteLater()
        load(window, fake, files['Ep 1.mkv'])
        window.video_params = {'w': 3840, 'h': 2160, 'gamma': 'pq', 'primaries': 'bt.2020', 'pixelformat': 'p010'}
        window._event({'event': 'property-change', 'name': 'video-target-params',
                       'data': {'gamma': 'bt.1886', 'primaries': 'bt.709'}})
        fake.clear()
        window.toggle_info()
        # The output is the observed video-target-params: nothing is queried.
        assert ('get_property', 'video-target-params') not in fake.calls and window.info_timer.isActive()
        text = fake.calls[-1][1]
        # The signal path: Input, Processing (one indented line per stage), Output, Audio.
        from luxacris.picture_status import INDENT as indent
        assert text.startswith(f'Ep 1.mkv\nInput: MKV · HEVC · 3840×2160 · 10-bit 4:2:0\n{indent}HDR10 · PQ · BT.2020\n'
                               'Processing:\n')
        assert f'\n{indent}Chroma upscaling: 4:2:0 → 4:4:4 · Spline36\n' in text
        assert f'\n{indent}Tone mapping: player · Auto · BT.2390 · measured peak\n' in text  # no target peak yet
        assert 'Output: SDR · tone-mapped · BT.1886 · BT.709' in text and '\nAudio: ' in text
        # A failed query is not a playback error.
        window._error("mpv: property unavailable (('get_property', 'video-target-params'))")
        assert window.error_banner.isHidden()
        # The overlay's backdrop: one box fitted to its lines in the console's ink, while it shows.
        assert ('osd-border-style', 'background-box') in fake.sets() and ('osd-back-color', '#E60F0F10') in fake.sets()
        fake.clear()
        window.toggle_info()
        assert fake.calls[0] == ('show-text', '', 0) and not window.info_timer.isActive()
        assert fake.sets() == [('osd-border-style', 'outline-and-shadow'), ('osd-back-color', '#AF000000'),
                               ('osd-shadow-offset', 0)]
        assert precise_clock(3123.125) == '0:52:03.125'
    finally:
        window.close()


def test_frame_back_step_reports_after_playback_restart(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        window.frame_step(False)
        assert fake.calls == [('show-text', 'Stepping back…', 1500), ('frame-back-step',)]
        window._event({'event': 'playback-restart'})                       # an earlier seek's: not the step's
        window._event({'request_id': fake.request, 'error': 'success'})
        window._event({'event': 'playback-restart'})                       # nor one before its seek event
        assert fake.calls[-1] == ('frame-back-step',)
        window._event({'event': 'seek'})
        window._event({'event': 'playback-restart'})
        assert fake.calls[-2:] == [('get_property', 'estimated-frame-number'), ('get_property', 'time-pos')]
        fake.reply(window, 'estimated-frame-number', 1249)
        fake.reply(window, 'time-pos', 52.042)
        assert fake.calls[-1] == ('show-text', 'Frame 1249 · 0:00:52.042', 2000)
    finally:
        window.close()


def test_forwarded_open_brings_window_to_front(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    raised = []
    monkeypatch.setattr(local_app.LocalPlayerWindow, '_bring_to_front', lambda self: raised.append(True))
    try:
        window.open_forwarded([str(files['Ep 10.mkv'])])
        assert raised and loadfile(fake)[1] == str(files['Ep 10.mkv'].resolve())
        window.open_forwarded([])
        assert len(raised) == 2
    finally:
        window.close()


def test_local_instance_round_trip():
    app = qapp()
    name = f'luxacris-local-test-{uuid.uuid4().hex[:12]}'
    server = LocalInstance(name)
    received = []
    server.opened.connect(received.append)
    assert server.listen()
    assert LocalInstance(name).listen() is False  # a second window does not steal the name
    # The second launch is a separate process, exactly like "Open with".
    code = ("import sys; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]); "
            "from luxacris.local_instance import LocalInstance; "
            f"sys.exit(0 if LocalInstance({name!r}).hand_off(['C:/a b.mkv', 'D:/\\u00fc.mkv'], seconds=15) else 1)")
    child = subprocess.Popen([sys.executable, '-c', code], cwd=str(Path(__file__).resolve().parent.parent),
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    deadline = time.monotonic() + 20
    while (child.poll() is None or not received) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    if child.poll() is None:
        child.kill()
    assert child.wait(5) == 0 and received == [['C:/a b.mkv', 'D:/ü.mkv']]
    server.close()
    assert LocalInstance(name).forward(['x'], timeout=200) is False
    assert parse_message(b'{"open": ["a", 1]}') is None and parse_message(b'[1]') is None
    assert parse_message(b'x' * 70000) is None and parse_message(b'{"open": []}') == []


def test_arguments():
    args = parse_arguments(['a.mkv', 'b', '--new-window'])
    assert args.paths == ['a.mkv', 'b'] and args.new_window
    assert parse_arguments([]).paths == [] and not parse_arguments([]).new_window


def test_display_output_arguments_runtime_changes_and_pages(tmp_path, monkeypatch, media):
    from luxacris import display_probe
    from luxacris.display_probe import DisplayInfo
    folder, files = media
    display = DisplayInfo(name='TV', hdr_enabled=False, hdr_supported=True, advanced_color=False,
                          max_nits=1000.0, min_nits=0.05)
    probes = []
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: probes.append(target) or display)
    started = []
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: started.append(k))
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/mode', 'hdr10')
    window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / 'lib.json'))
    fake = Fake(window.backend)
    monkeypatch.setattr(window.backend, 'command', fake.command)
    monkeypatch.setattr(window.backend, 'command_now', fake.command)
    try:
        window._start_backend()
        args = started[-1]['extra']
        assert '--target-colorspace-hint=yes' in args and '--target-trc=pq' in args and '--target-prim=bt.2020' in args
        assert probes and probes[-1] == int(window.video.winId())
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        fake.clear()
        window.set_display_setup(mode='sdr')
        sets = dict(fake.sets())
        assert sets['target-colorspace-hint'] == 'no' and sets['target-trc'] == 'auto'
        assert 'video-output-levels' not in sets  # unchanged values are not re-sent
        assert window.settings.value('display/mode') == 'sdr'
        fake.clear()
        window.set_display_setup(dolby_vision=False)
        assert fake.named('vf') == [('vf', 'add', '@luxacris-display:format:dolbyvision=no')]
        assert not window.display_setup().dolby_vision
        # Dolby Vision profile 5 has no base layer: the RPU is kept (filter removed).
        load(window, fake, files['Ep 1.mkv'], tracks=[{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True,
                                                      'dolby-vision-profile': 5}])
        assert fake.named('vf')[-1] == ('vf', 'remove', '@luxacris-display')
        fake.clear()
        window._screen_changed()
        assert not fake.named('vf') and not fake.sets()  # same display: nothing re-sent

        menu = window.settings_menu
        assert any(row[0] == 'HDR' and row[3] == 'display' for row in menu.main_rows())
        assert menu.TITLES['display'] == 'HDR'      # the YouTube player keeps HDR output
        menu.open_page('display')
        buttons = {b.accessibleName(): b for b in menu.body.findChildren(QPushButton)}
        assert menu.status_note.text().startswith('Output:')
        # The output modes are on their own page, behind the Output format row.
        assert not any(name.startswith('HDR10') for name in buttons)
        buttons[f'Output format {window.display_status()[0]}'].click()
        assert menu.page == 'display_mode' and menu.TITLES['display_mode'] == 'Output format'
        buttons = {b.accessibleName(): b for b in menu.body.findChildren(QPushButton)}
        assert not buttons[f'Dolby Vision {DV_OUTPUT_REASON.short}'].isEnabled()     # greyed, saying why
        assert buttons['HDR10 · PQ, BT.2020 Windows SDR'].isEnabled()
        assert menu.status_note.text().startswith('Output:')
        buttons['HDR10 · PQ, BT.2020 Windows SDR'].click()
        assert window.display_setup().mode == 'hdr10' and menu.page == 'display_mode'
        QTest.keyClick(menu, K.Key_Escape)
        assert menu.page == 'display'
        pick(menu, 'Peak brightness', '1000 nits')        # a slider on the HDR output page
        assert window.display_setup().peak == 1000 and ('target-peak', 1000) in fake.sets()
        assert menu.page == 'display' and 'peak' not in menu.TITLES
        menu.hide()
        window._display_target({'gamma': 'bt.1886', 'primaries': 'bt.709'})
        window.video_params = {'gamma': 'pq', 'primaries': 'bt.2020'}
        lines = window.info_lines()
        assert lines[1].startswith('Input: MKV · HEVC') and lines[2].lstrip().startswith('Dolby Vision 5')
        assert any('Windows display settings' in line for line in lines)
        assert window.display_status()[0] == 'HDR requested · display in SDR'
    finally:
        window.close()


# ---------------------------------------------------------------- state across files, tracks and windows
SUBS = [{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True},
        {'type': 'audio', 'id': 1, 'lang': 'eng', 'codec': 'ac3', 'demux-channel-count': 6, 'selected': True},
        {'type': 'audio', 'id': 2, 'lang': 'jpn', 'codec': 'ac3', 'demux-channel-count': 6},
        {'type': 'sub', 'id': 1, 'lang': 'eng', 'codec': 'subrip'},
        {'type': 'sub', 'id': 2, 'lang': 'ger', 'codec': 'ass', 'forced': True}]


def test_audio_output_state_survives_the_next_file_and_is_requeried(tmp_path, monkeypatch, media):
    """mpv keeps the output (and never re-sends current-ao/audio-out-params)
    when the next file has the same format."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.set_passthrough('ac3', True)
        load(window, fake, files['Ep 1.mkv'], tracks=SUBS)
        for name, data in (('current-ao', 'wasapi'), ('audio-codec-name', 'ac3'),
                           ('audio-params', {'format': 'floatp', 'samplerate': 48000, 'channel-count': 6}),
                           ('audio-out-params', {'format': 'spdif-ac3', 'samplerate': 48000, 'channel-count': 2})):
            window._event({'event': 'property-change', 'name': name, 'data': data})
        assert window.audio_status()[0] == 'Bitstream' and not window.volume.isEnabled()
        fake.clear()
        load(window, fake, files['Ep 2.mkv'], tracks=SUBS)  # no audio events at all
        assert window.audio_status()[0] == 'Bitstream' and not window.volume.isEnabled()
        QTest.qWait(400)
        assert all(fake.queries(prop) for prop in window.AUDIO_QUERY)
        # The re-query corrects a state that did change without an event.
        fake.reply(window, 'audio-out-params', {'format': 'float', 'samplerate': 48000, 'channel-count': 2})
        assert window.audio_status()[0].startswith('PCM') and window.volume.isEnabled()

        # A transient aid=no (between 'aid no' and 'aid N') never loses the track.
        window._event({'event': 'property-change', 'name': 'aid', 'data': False})
        fake.clear()
        window.set_passthrough('ac3', False)
        assert [s for s in fake.sets() if s[0] == 'aid'] == [('aid', 'no'), ('aid', 1)]
        QTest.qWait(400)
        assert fake.queries('audio-out-params')  # reselect re-reads the output
    finally:
        window.close()


def test_subtitle_mode_picks_once_and_never_overrides_a_choice(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'languages/subtitles': 'en'})
    try:
        # Auto with English audio: only a forced English track would show; German forced must not.
        load(window, fake, files['Ep 1.mkv'], tracks=SUBS)
        assert window.subtitles.currentData() in (None, 'no') and ('sid', 2) not in fake.sets()
        window.set_subtitle_mode('always')
        load(window, fake, files['Ep 2.mkv'], tracks=SUBS)
        assert ('sid', 1) in fake.sets() and window.subtitles.currentData() == 1
        # A later track-list (e.g. an external file) does not pick again.
        fake.clear()
        window._event({'event': 'property-change', 'name': 'sid', 'data': 1})
        window.select_subtitle(2)
        selected = [dict(t, selected=True) if t['type'] == 'sub' and t['id'] == 2 else t for t in SUBS]
        window._event({'event': 'property-change', 'name': 'track-list', 'data': selected})
        assert [s for s in fake.sets() if s[0] == 'sid'] == [('sid', 2)]
        # The explicit choice is this file's: stored and resumed, not re-picked.
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 300.0})
        window.open_path(files['Ep 10.mkv'])
        assert window.library.entry(files['Ep 2.mkv']).sid == 2
        fake.clear()
        load(window, fake, files['Ep 2.mkv'], tracks=SUBS)
        assert loadfile(fake)[4]['sid'] == '2' and not [s for s in fake.sets() if s[0] == 'sid']
    finally:
        window.close()


def test_subtitles_off_is_remembered_per_file_and_c_prefers_the_language(tmp_path, monkeypatch, media):
    from luxacris.local_library import SUBS_OFF
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, {'languages/subtitles': 'en', 'subtitles/mode': 'always'})
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=SUBS)
        assert window.subtitles.currentData() == 1
        window.select_subtitle('no')
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 300.0})
        window.open_path(files['Ep 2.mkv'])
        assert window.library.entry(files['Ep 1.mkv']).sid == SUBS_OFF
        # A file whose subtitles were left to the mode stores no choice.
        load(window, fake, files['Ep 2.mkv'], tracks=SUBS)
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 300.0})
        fake.clear()
        load(window, fake, files['Ep 1.mkv'], tracks=SUBS)
        assert window.library.entry(files['Ep 2.mkv']).sid is None
        assert loadfile(fake)[4]['sid'] == 'no' and not [s for s in fake.sets() if s[0] == 'sid']
        # C (no track used yet in this file) turns on the preferred language, not the
        # previous file's track and not simply the first one.
        tracks = [dict(t) for t in SUBS]
        tracks[3], tracks[4] = dict(tracks[4], id=1), dict(tracks[3], id=2)  # German first
        load(window, fake, files['Ep 10.mkv'], tracks=tracks)
        window.select_subtitle('no')
        window.last_sid = None
        fake.clear()
        window.key_action(K.Key_C, M.NoModifier)()
        assert fake.sets() == [('sid', 2)]
    finally:
        window.close()


def test_subtitle_files_with_a_video_and_duplicates(tmp_path, monkeypatch, media):
    folder, files = media
    subtitle = folder / 'Ep 1.en.srt'
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        drop(window, [subtitle, files['Ep 2.mkv']])  # the video opens, then the subtitle is added
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve()) and not fake.named('sub-add')
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert fake.named('sub-add') == [('sub-add', str(subtitle), 'select')]
        tracks = AUDIO + [{'type': 'sub', 'id': 3, 'external': True, 'external-filename': str(subtitle)}]
        window._event({'event': 'property-change', 'name': 'track-list', 'data': tracks})
        fake.clear()
        drop(window, [subtitle])  # already loaded: selected, not added twice
        assert not fake.named('sub-add') and ('sid', 3) in fake.sets()
        assert window.external_subtitles == [str(subtitle)]
        # "Open with" several files behaves the same.
        fake.clear()
        window.open_forwarded([str(files['Ep 10.mkv']), str(subtitle)])
        assert loadfile(fake)[1] == str(files['Ep 10.mkv'].resolve())
        load(window, fake, files['Ep 10.mkv'], open=False)
        assert fake.named('sub-add') == [('sub-add', str(subtitle), 'select')]
    finally:
        window.close()


def test_escape_cancels_up_next_but_fullscreen_still_toggles(tmp_path, monkeypatch, media):
    folder, files = media
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_TICK_MS', 10000)
    window, fake = make_window(tmp_path, monkeypatch)
    full, restored = [True], []
    monkeypatch.setattr(window, 'isFullScreen', lambda: full[0])
    monkeypatch.setattr(window, 'showNormal', lambda: restored.append(True) or full.__setitem__(0, False))
    try:
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active()
        window.escape()  # Esc: cancels the countdown, stays in full screen
        assert not window.up_next_active() and not restored
        window.escape()  # Esc again: leaves full screen
        assert restored
        full[0], restored[:] = True, []
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': False})
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
        assert window.up_next_active()
        window.toggle_fullscreen()  # F during the countdown leaves full screen
        assert restored
    finally:
        window.close()


def test_hdr_status_follows_the_observed_target(tmp_path, monkeypatch, media):
    """video-target-params is observed (mpv reports it for each displayed frame):
    after a switch the status says "Switching output…" until the swapchain has
    changed, then settles by itself. A paused mpv reports no frames, so a switch
    that ends while paused reads the target once."""
    folder, files = media
    monkeypatch.setattr(display_integration.DisplayIntegration, 'PENDING_SECONDS', 0.05)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        sdr, pq = {'gamma': 'bt.1886', 'primaries': 'bt.709'}, {'gamma': 'pq', 'primaries': 'bt.2020'}

        def target(data):
            window._event({'event': 'property-change', 'name': 'video-target-params', 'data': data})
        target(sdr)
        window.set_display_setup(mode='hdr10')
        assert window.display.pending() and window.display_status()[0] == 'Switching output…'
        target(pq)
        assert window.display.target == pq and window.display_status()[0].startswith('HDR10')
        assert window.display_status()[1].startswith('Output: HDR10')
        QTest.qWait(300)                # the switch ended while playing: nothing to read
        assert not window.display.pending() and not fake.queries('video-target-params')
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window.set_display_setup(mode='sdr')
        QTest.qWait(300)
        (request,) = fake.queries('video-target-params')
        window._event({'request_id': request, 'error': 'success', 'data': sdr})
        assert window.display.target == sdr and window.display_status()[0].startswith('SDR')
        # Peak: 1-9 nits is no valid target (mpv rejects < 10); 0 means Auto.
        window.set_display_setup(peak=5)
        assert window.display_setup().peak == 10
        window.set_display_setup(peak=0)
        assert window.display_setup().peak is None
    finally:
        window.close()


def test_rca_warm_up_follows_the_display_output(tmp_path, monkeypatch, media):
    """RCA's programs are compiled for the output target and the hooked planes'
    colours: the warm-up gets the display options and the input-range override,
    and Auto RCA steps aside before an output or input-range switch reaches mpv
    (mpv would compile in-line at its next frame), until it is warm again."""
    from test_shader_warmup import FakeWarmup
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        assert window.warmup_arguments() == ['--hdr-peak-percentile=99.995']     # Auto on an unknown display: mpv's defaults but the peak's
        window.set_display_setup(mode='hdr10', peak=1000, input_range='full')
        args = window.warmup_arguments()
        assert {'--target-colorspace-hint=yes', '--target-trc=pq', '--target-prim=bt.2020',
                '--target-peak=1000'} <= set(args) and not any(a.startswith('--vf') for a in args)
        window.set_display_setup(mode='auto', peak=0, input_range='auto')
        load(window, fake, files['Ep 1.mkv'], tracks=[{'type': 'video', 'id': 1, 'codec': 'h264', 'selected': True,
                                                      'demux-bitrate': 3e6}])
        window.rca_warmup = warm = FakeWarmup()
        warm.warm = True

        def change(name, data):
            window._event({'event': 'property-change', 'name': name, 'data': data})

        def rca():
            shaders = [value for key, value in fake.sets() if key == 'glsl-shaders']
            return [Path(s).name for s in (shaders[-1] if shaders else []) if Path(s).name.startswith('rca-')]
        change('video-params', {'w': 1280, 'h': 720, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886',
                                'colorlevels': 'limited'})
        change('container-fps', 23.976)
        change('video-target-params', {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0})
        assert rca() and ('colorlevels', 'limited') in window._rca_job()[1]
        # Read as full range: the hooks see full range, another job that is not warm yet
        warm.warm = False
        fake.clear()
        window.set_display_setup(input_range='full')
        job = window._rca_job()
        assert ('colorlevels', 'full') in job[1] and rca() == [] and warm.requested[-1] == job
        assert fake.calls.index(('vf', 'add', '@luxacris-display:format:colorlevels=full')) > max(
            i for i, call in enumerate(fake.calls) if call[:2] == ('set_property', 'glsl-shaders'))
        warm.warm = True
        window._rca_warmed(job, True)
        assert rca()
        # An HDR mode switch: RCA steps aside before the output options are sent
        fake.clear()
        window.set_display_setup(mode='hdr10')
        sets = [key for key, _ in fake.sets()]
        assert sets.index('glsl-shaders') < sets.index('target-trc') and rca() == []
        change('video-target-params', {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0})
        assert rca() and window._rca_hold is None       # warm for the new target
        # Another monitor, likewise
        monkeypatch.setattr(display_mode, 'window_device', lambda hwnd: r'\\.\DISPLAY9')
        window._screen_changed()
        assert rca() == [] and window._rca_hold is not None
    finally:
        window.close()


def test_clearing_the_history_takes_the_thumbnails_and_an_older_history(tmp_path, monkeypatch):
    from luxacris import local_previews, previews
    film = tmp_path / 'Film.mkv'
    film.write_bytes(b'x' * 100)
    library = Library(tmp_path / 'library.json')
    library.record(film, 600, 3000)
    older = tmp_path / 'library.json.bad'
    older.write_text('{', encoding='utf-8')
    thumbnails = local_previews.CACHE / 'film-key'
    thumbnails.mkdir(parents=True)
    (thumbnails / '0001.jpg').write_bytes(b'x')
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        threads, clear = [], previews.clear_async
        monkeypatch.setattr(previews, 'clear_async', lambda root: threads.append(clear(root)) or threads[-1])
        window.home.clear()
        for thread in threads:
            thread.join(5)
        assert threads and threads[0] is not None and not thumbnails.exists()
        assert not older.exists() and library.entry(film) is None
    finally:
        window.close()


def test_a_hand_off_brings_a_minimized_window_back_as_it_was(tmp_path, monkeypatch):
    """Minimized from maximized (or full screen): it comes back so, not as a normal window.
    The window's state calls are recorded, never made (no window comes to the front)."""
    from PySide6.QtCore import Qt
    bring = local_app.LocalPlayerWindow._bring_to_front
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        states, calls = [], []
        state = Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized
        monkeypatch.setattr(window, 'isMinimized', lambda: True)
        monkeypatch.setattr(window, 'windowState', lambda: state)
        monkeypatch.setattr(window, 'setWindowState', states.append)
        for name in ('showNormal', 'show', 'raise_', 'activateWindow'):
            monkeypatch.setattr(window, name, lambda name=name: calls.append(name))
        bring(window)
        assert states == [Qt.WindowState.WindowMaximized] and 'showNormal' not in calls
    finally:
        window.close()


def test_a_failed_monitor_lookup_is_no_monitor_change(tmp_path, monkeypatch, media):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        calls = []
        monkeypatch.setattr(window, 'rca_job_changing', lambda: calls.append('rca'))
        monkeypatch.setattr(window.display, 'switching', lambda: calls.append('switching'))
        monkeypatch.setattr(display_mode, 'window_device', lambda hwnd: '')
        window._screen_changed()
        assert calls == []
    finally:
        window.close()


def test_display_uses_the_players_dolby_vision_profile(tmp_path, monkeypatch, media):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window._tracks([{'type': 'video', 'id': 1, 'codec': 'hevc', 'selected': True, 'dolby-vision-profile': 8}])
        assert window.dv_profile == 8 and window.display.dolby_vision_profile() == 8
        window._tracks([])
        assert window.display.dolby_vision_profile() is None
    finally:
        window.close()


def test_main_enables_the_rca_warm_up(monkeypatch):
    """The Local Player warms RCA's programs in the background like the YouTube
    player (the warm-up itself waits while the home page hides the picture)."""
    import types
    qapp()      # QIcon needs a QApplication: run first or alone, the test would crash its process
    calls = []

    class Window:
        LOG_NAME = local_app.LocalPlayerWindow.LOG_NAME

        def enable_rca_warmup(self):
            calls.append('warm-up')

        def enable_preparation(self, screen=True):
            calls.append(('prepare', screen))      # no file given: the preparation screen may show

        def open_paths(self, paths):
            calls.append('open')

        def show(self):
            calls.append('show')

    class Instance:
        opened = types.SimpleNamespace(connect=lambda slot: None)
        first, refusal = None, ''

        def listen(self):
            return True

    app = types.SimpleNamespace(setStyle=lambda *_: None, setStyleSheet=lambda *_: None, exec=lambda: 0,
                                setWindowIcon=lambda icon: calls.append(
                                    ('icon', sorted(s.width() for s in icon.availableSizes()))))
    monkeypatch.setattr(local_app, 'QApplication', types.SimpleNamespace(instance=lambda: app))
    monkeypatch.setattr(local_app, 'LocalPlayerWindow', Window)
    monkeypatch.setattr(local_app, 'LocalInstance', Instance)
    monkeypatch.setattr(local_app, 'set_app_id', lambda: None)
    monkeypatch.setattr(local_app.app_identity, 'attach',
                        lambda window, app_id, local: calls.append(('identity', app_id, local)))
    assert local_app.main(['--new-window']) == 0
    assert calls == [('icon', [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]), 'warm-up', ('prepare', True), 'open',
                     ('identity', 'LuxAcris.LocalPlayer', True), 'show']   # the Breakout icon; the taskbar identity


def test_main_starts_the_weekly_checks_before_the_window(monkeypatch):
    """The local player starts mpv's check and the downloaded yt-dlp's (with the Deno the player downloaded),
    as the browser player does, each with the Playback log for why a check did not finish, before its window
    (yt-dlp's selects a staged copy before mpv starts with one). Whether they run (an installed build, the
    switch, a downloaded copy, a week since the last) is theirs: test_component_updates, test_mpv_updates."""
    import types
    from luxacris import component_updates, mpv_updates
    qapp()
    lines, started = [], []

    class Window:
        LOG_NAME = local_app.LocalPlayerWindow.LOG_NAME
        enable_rca_warmup = enable_preparation = open_paths = show = lambda self, *a, **k: None

        def __init__(self):
            started.append('window')

    class Instance:
        opened = types.SimpleNamespace(connect=lambda slot: None)
        first, refusal = None, ''

        def listen(self):
            return True

    app = types.SimpleNamespace(setStyle=lambda *_: None, setStyleSheet=lambda *_: None, exec=lambda: 0,
                                setWindowIcon=lambda icon: None)
    monkeypatch.setattr(local_app, 'QApplication', types.SimpleNamespace(instance=lambda: app))
    monkeypatch.setattr(local_app, 'LocalPlayerWindow', Window)
    monkeypatch.setattr(local_app, 'LocalInstance', Instance)
    monkeypatch.setattr(local_app, 'set_app_id', lambda: None)
    monkeypatch.setattr(local_app.app_identity, 'attach', lambda *a, **k: None)
    monkeypatch.setattr(local_app.player_log, 'get', lambda name: types.SimpleNamespace(info=lines.append))
    monkeypatch.setattr(component_updates, 'start_optional_update',
                        lambda log=None: started.append(('yt-dlp', log)))
    monkeypatch.setattr(mpv_updates, 'start_optional_update', lambda log=None: started.append(('mpv', log)))
    assert local_app.main(['--new-window']) == 0
    assert started == [('mpv', lines.append), ('yt-dlp', lines.append), 'window']


@pytest.mark.parametrize('first', [True, False])
def test_main_logs_why_hand_offs_are_not_served_or_sent(monkeypatch, first):
    """The first window that cannot serve hand-offs (another program holds the pipe's name), and a
    launch whose hand-off was refused, say so in the Playback log and once on the new window's
    Warning line."""
    import types
    qapp()
    lines, warnings = [], []

    class Window:
        LOG_NAME = local_app.LocalPlayerWindow.LOG_NAME
        enable_rca_warmup = enable_preparation = open_paths = show = lambda self, *a, **k: None
        message_banner = types.SimpleNamespace(show_message=lambda text, kind: warnings.append((kind, text)))

    class Instance:
        opened = types.SimpleNamespace(connect=lambda slot: None)
        refusal = ''

        def claim(self):
            self.first = first
            return first

        def hand_off(self, paths):
            self.refusal = "the hand-off pipe is not this player's: another account owns it"
            return False

        def listen(self):
            self.refusal = 'another program holds its name'
            return False

    app = types.SimpleNamespace(setStyle=lambda *_: None, setStyleSheet=lambda *_: None, exec=lambda: 0,
                                setWindowIcon=lambda icon: None)
    monkeypatch.setattr(local_app, 'QApplication', types.SimpleNamespace(instance=lambda: app))
    monkeypatch.setattr(local_app, 'LocalPlayerWindow', Window)
    monkeypatch.setattr(local_app, 'LocalInstance', Instance)
    monkeypatch.setattr(local_app, 'set_app_id', lambda: None)
    monkeypatch.setattr(local_app.app_identity, 'attach', lambda *a, **k: None)
    monkeypatch.setattr(local_app.player_log, 'get', lambda name: types.SimpleNamespace(info=lines.append))
    assert local_app.main([]) == 0
    hand_off = [line for line in lines if 'hand-off' in line]
    assert hand_off == (['Player: hand-offs not served: another program holds its name'] if first else
                        ["Player: hand-off not sent: the hand-off pipe is not this player's: another account owns it"])
    assert warnings == ([('warning', "Videos opened later each open a new window: another program holds this "
                                     "player's connection.")] if first else
                        [('warning', 'The player opened a new window: another program holds the connection to '
                                     'the player already open.')])


def test_hand_off_messages_are_plain_words():
    """The window's line names what happened and why in plain words, one colon (its kind's word
    aside); a window of this player holding the pipe is a normal state, a Note."""
    from luxacris import local_instance, local_pipes
    held = "the hand-off pipe is not this player's: another account owns it"
    assert local_app.hand_off_message(['a.mkv'], held) == (
        'This video opened in a new window: another program holds the connection to the player already open.',
        'warning')
    assert local_app.hand_off_message(['a.mkv', 'b.mkv'], local_instance.TOO_MANY) == (
        'These videos opened in a new window: there were too many files to pass to the player already open.',
        'warning')
    assert local_app.hand_off_message([], "the hand-off pipe is not this player's: its owner could not be read") == (
        'The player opened a new window: the connection to the player already open could not be checked.',
        'warning')
    assert local_app.hand_off_message([], '', local_pipes.HELD_BY['own']) == (
        'Videos opened later open in the other window of this player.', 'info')
    assert local_app.hand_off_message([], '', 'the pipe could not be made: Access is denied') == (
        "Videos opened later each open a new window: this player's connection could not be made.", 'warning')
    assert local_app.hand_off_message([], '', '') == ('', '')
    for refusal in (held, local_instance.TOO_MANY, *local_pipes.HELD_BY.values()):
        for sent, served in ((refusal, ''), ('', refusal)):
            text, _ = local_app.hand_off_message(['a.mkv'], sent, served)
            assert text.count(':') <= 1 and 'pipe' not in text and 'hand-off' not in text, text


def test_message_banner_shows_its_word_icon_and_close():
    """The line both players show when they cannot be reached: "Warning: " + the text on the
    warning surface, or "Note: " on the info surface, with Close; it never takes the keyboard."""
    from luxacris import player_ui
    from PySide6.QtWidgets import QWidget
    qapp()
    window = QWidget()      # never shown: the banner is a child, as in the players
    banner = player_ui.MessageBanner(parent=window)
    banner.show_message('another program holds its name')
    assert not banner.isHidden()
    assert banner.text() == 'Warning: another program holds its name'
    assert banner.message() == 'another program holds its name'
    assert banner.kind() == 'warning' and banner.objectName() == 'warningBanner'
    banner.show_message('another window has it', 'info')
    assert banner.text() == 'Note: another window has it' and banner.kind() == 'info'
    assert banner.objectName() == 'noteBanner'
    assert banner.labels['warning'].isHidden() and not banner.labels['info'].isHidden()
    assert 'QFrame#warningBanner' in player_ui.STYLE and 'QFrame#noteBanner' in player_ui.STYLE
    assert banner.close_button.focusPolicy() == player_ui.Qt.FocusPolicy.TabFocus
    banner.close_button.click()
    assert banner.isHidden()
    window.deleteLater()


def test_close_file_clears_tracks_and_ignores_late_replies(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        assert len(window.audio_menu_tracks()) == 3
        window.close_file()
        assert window.audio_menu_tracks() == [] and window.subtitles.count() <= 1
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        window._event({'event': 'property-change', 'name': 'aid', 'data': 1})
        assert window.audio_menu_tracks() == [] and not window.media_tracks
    finally:
        window.close()


def test_audio_only_info_has_no_processing_line(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=[t for t in AUDIO if t['type'] == 'audio'])
        window.video_params = {}
        assert not any(line.startswith('Processing:') for line in window.info_lines())
        load(window, fake, files['Ep 2.mkv'])
        assert any(line.startswith('Processing:') for line in window.info_lines())
    finally:
        window.close()


def test_closing_a_window_keeps_settings_another_window_changed(tmp_path, monkeypatch, media):
    first, _ = make_window(tmp_path, monkeypatch)
    second, _ = make_window(tmp_path, monkeypatch)
    try:
        first.set_autoplay(False)
        first.set_audio_setup(exclusive=True)
        first.settings.sync()
        second.close()
        values = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
        assert values.value('library/autoplay') in (False, 'false')
        assert values.value('audio/exclusive') in (True, 'true')
    finally:
        first.close()
        second.close()


def test_keypad_keys_stay_with_a_focused_slider(tmp_path, monkeypatch, media):
    """NumLock off: keypad arrows/Home/PgUp carry KeypadModifier; the shared
    filter must still leave them to a focused slider."""
    from luxacris import app as app_module
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        monkeypatch.setattr(app_module.QApplication, 'activeWindow', staticmethod(lambda: window))
        focus = [window.volume]
        monkeypatch.setattr(app_module.QApplication, 'focusWidget', staticmethod(lambda: focus[0]))
        key = lambda k, m: QKeyEvent(QEvent.Type.KeyPress, k, m)
        fake.clear()
        for k in (K.Key_Left, K.Key_Home, K.Key_PageUp):
            assert window.eventFilter(window.volume, key(k, M.KeypadModifier)) is False
            assert window.eventFilter(window.volume, key(k, M.NoModifier)) is False
        assert not fake.named('seek')
        focus[0] = window.video
        assert window.eventFilter(window.video, key(K.Key_Left, M.KeypadModifier)) is True
        assert fake.named('seek') == [('seek', 0.0, 'absolute+exact')]     # 5 s back from the start
    finally:
        window.close()


def test_relative_paths_resolve_against_the_launch_folder(tmp_path, monkeypatch):
    monkeypatch.setenv('LUXACRIS_LAUNCH_CWD', str(tmp_path))
    assert local_app.resolve_paths(['a b.mkv', str(tmp_path / 'x' / 'c.mkv')]) == [
        str(tmp_path / 'a b.mkv'), str(tmp_path / 'x' / 'c.mkv')]
    monkeypatch.delenv('LUXACRIS_LAUNCH_CWD')
    assert local_app.resolve_paths(['d.mkv']) == [str(Path.cwd() / 'd.mkv')]
    # A name that starts with ~ is a file name; only ~ itself is the user's folder.
    assert local_app.resolve_paths(['~tmp.mkv'], cwd=str(tmp_path)) == [str(tmp_path / '~tmp.mkv')]
    assert local_app.resolve_paths(['~\\x.mkv'], cwd=str(tmp_path)) == [str(Path.home() / 'x.mkv')]
    # A web address stays one.
    url = 'https://example.com/live/index.m3u8'
    assert local_app.resolve_paths([url], cwd=str(tmp_path)) == [url]


def test_a_web_address_on_the_command_line_plays_as_a_stream(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        streams = []
        monkeypatch.setattr(window, 'open_stream', lambda text: streams.append(text) or True)
        assert window.open_paths(['https://example.com/live/index.m3u8']) is True
        assert streams == ['https://example.com/live/index.m3u8']
    finally:
        window.close()


def test_local_backend_shares_the_shader_cache_and_keeps_app_arguments_last(tmp_path, monkeypatch):
    from luxacris import backend as backend_module
    qapp()
    monkeypatch.setattr(backend_module, 'GPU_SHADER_CACHE', tmp_path / 'GpuShaders')
    monkeypatch.setattr(backend_module, 'executable', lambda name: 'mpv.exe')
    monkeypatch.setattr(backend_module, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    player = backend_module.MpvBackend()
    started = []
    monkeypatch.setattr(player.process, 'start', lambda program, args: started.append(args))
    monkeypatch.setattr(player.retry, 'start', lambda *a: None)
    player.start(1, extra=['--ao=null'], web=False)
    args = started[0]
    cache = f'--gpu-shader-cache-dir={tmp_path / "GpuShaders"}'
    assert cache in args and '--ytdl=no' in args
    assert args.index('--ao=null') > args.index(cache)


def test_the_shader_cache_folder_exists_before_mpv_starts(tmp_path, monkeypatch):
    """mpv makes only the last folder of --gpu-shader-cache-dir: under a missing parent folder mpv saved
    nothing, and Direct3D 11 compiled every program again for each new output. The backend makes the whole path first."""
    from luxacris import backend as backend_module
    qapp()
    cache = tmp_path / 'missing' / 'GpuShaders'
    monkeypatch.setattr(backend_module, 'GPU_SHADER_CACHE', cache)
    monkeypatch.setattr(backend_module, 'executable', lambda name: 'mpv.exe')
    monkeypatch.setattr(backend_module, 'renderer_arguments', lambda *a, **k: ['--vo=gpu-next'])
    player = backend_module.MpvBackend()
    started = []
    monkeypatch.setattr(player.process, 'start', lambda program, args: started.append(cache.is_dir()))
    monkeypatch.setattr(player.retry, 'start', lambda *a: None)
    player.start(1, web=False)
    assert started == [True]


def run_child(code, name):
    return subprocess.Popen([sys.executable, '-c', code.replace('NAME', repr(name))],
                            cwd=str(Path(__file__).resolve().parent.parent),
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def pump_until(app, done, seconds=20):
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)


def test_simultaneous_launches_hand_off_to_the_first_instance():
    """Several files opened at once start several processes before any listens:
    the mutex makes the later ones wait for the first; a retried hand-off is
    opened once."""
    app = qapp()
    name = f'luxacris-local-test-{uuid.uuid4().hex[:12]}'
    first = LocalInstance(name)
    assert first.claim()
    other = LocalInstance(name)
    assert other.claim() is False  # the name is held, although nobody listens yet
    other.close()
    received = []
    first.opened.connect(received.append)
    # The second launch starts before the first listens and keeps trying.
    child = run_child("import sys; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]); "
                      "from luxacris.local_instance import LocalInstance; i = LocalInstance(NAME); "
                      "sys.exit(0 if not i.claim() and i.hand_off(['C:/b.mkv'], seconds=15) else 1)", name)
    twice = None
    try:
        pump_until(app, lambda: False, 1.0)
        assert first.listen()
        pump_until(app, lambda: child.poll() is not None and received)
        assert child.wait(5) == 0 and received == [['C:/b.mkv']]
        # The same hand-off id twice (a retry after a late acknowledgement): opened once.
        received.clear()
        twice = run_child("import sys; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]); "
                          "from luxacris.local_instance import LocalInstance; i = LocalInstance(NAME); "
                          "sys.exit(0 if i.forward(['x'], 5000, 'same') and i.forward(['x'], 5000, 'same') else 1)",
                          name)
        pump_until(app, lambda: twice.poll() is not None)
        pump_until(app, lambda: False, 0.2)
        assert twice.wait(5) == 0 and received == [['x']]
    finally:
        for process in (child, twice):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(5)
        first.close()
    # Released: a new first instance can claim the name.
    again = LocalInstance(name)
    assert again.claim()
    again.close()


def test_long_names_do_not_widen_the_menu(tmp_path, monkeypatch, media):
    """Long device and track names take two lines in the gear menu, or end in … where two do not
    hold them (it keeps its width); the full text is then the row's tooltip. (Was: the Advanced combos.)"""
    from luxacris.player_ui import ElideLabel, MenuRow
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    menu = window.settings_menu
    try:
        long = 'HDMI TV (HDMI Audio) on the audio-video receiver, HDMI input 2'
        window._event({'event': 'property-change', 'name': 'audio-device-list',
                       'data': [{'name': 'auto', 'description': 'Autoselect device'},
                                {'name': 'wasapi/{1}', 'description': long}]})
        title = 'English Dolby TrueHD Atmos 7.1 with a very long title from the remux'
        load(window, fake, files['Ep 1.mkv'], tracks=[dict(AUDIO[1], title=title)])
        (track,) = window.audio_menu_tracks()
        assert len(track['name']) > len(title)
        def kept_width():
            # WIDTH, plus the scroll bar's width on a page that scrolls (player_ui.SettingsMenu.fit)
            scrolls = menu.content_height() + 16 > menu.height()
            return menu.WIDTH + (menu.scroll.verticalScrollBar().sizeHint().width() if scrolls else 0)

        for page, text in (('device', long), ('audio_track', track['name'])):
            menu.open_page(page)
            QApplication.processEvents()
            label = next(l for l in menu.body.findChildren(ElideLabel) if text in l.full_text)
            row = label.parentWidget()
            while not isinstance(row, MenuRow):
                row = row.parentWidget()
            # whole (on one line or two), or ended in … where two do not hold it, the whole on hover:
            # never a wider menu
            shown = label.text().replace('\n', ' ')
            assert shown == label.full_text or (shown.endswith('…') and label.full_text in row.hover_text()), shown
            assert menu.width() == kept_width() and label.width() < menu.WIDTH
        # The status text wraps inside the page.
        menu.open_page('audio')
        assert menu.status_note.wordWrap() and menu.width() == kept_width()
    finally:
        menu.hide()
        window.close()


def test_command_line_video_and_subtitle_before_mpv_is_ready(tmp_path, monkeypatch, media):
    folder, files = media
    subtitle = folder / 'Ep 1.en.srt'
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    try:
        window.open_paths([str(subtitle), str(files['Ep 2.mkv'])])
        assert window.initial_source == str(files['Ep 2.mkv'].resolve()) and not fake.calls
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        assert loadfile(fake)[1] == str(files['Ep 2.mkv'].resolve())
        load(window, fake, files['Ep 2.mkv'], open=False)
        assert fake.named('sub-add') == [('sub-add', str(subtitle), 'select')]
    finally:
        window.close()



def test_clear_history_is_offered_for_files_that_are_gone(tmp_path, monkeypatch, media):
    """Continue watching skips files that no longer exist (an unplugged drive),
    but their positions are still stored: Clear viewing history stays offered."""
    folder, files = media
    library = Library(tmp_path / 'library.json')
    library.record(files['Ep 1.mkv'], 600, 3000)
    files['Ep 1.mkv'].unlink()
    window, fake = make_window(tmp_path, monkeypatch, library=library)
    try:
        assert window.home.entries == []
        menu = window.home.context_menu()
        assert 'Clear viewing history…' in [a.text() for a in menu.actions()]
        window.home.clear()
        assert 'Clear viewing history…' not in [a.text() for a in window.home.context_menu().actions()]
    finally:
        window.close()


def test_a_deinterlacing_change_goes_after_the_renderers_options_and_leaves_them_one_command(tmp_path, monkeypatch,
                                                                                               media):
    """Deinterlacing is mpv's filter chain, no option of the renderer: a picture change that sets it sends it after
    the renderer's options, which go as one command (MpvBackend.picture)."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        fake.clear()
        window.set_picture({'deinterlace': 'Off'})
        sent = [call for call in fake.calls if call[0] != 'set_property' or call[1] == 'deinterlace']
        assert [call[0] for call in sent] == ['set-options', 'set_property']
        assert {'scale', 'glsl-shaders'} <= set(sent[0][1]) and sent[1] == ('set_property', 'deinterlace', 'no')
    finally:
        window.close()


def test_a_custom_speed_sits_between_steps_and_a_named_deband_strength_applies_its_values(tmp_path, monkeypatch):
    from luxacris.app import DEBAND_STRENGTHS
    window, fake = make_window(tmp_path, monkeypatch, {'fine/mild/strength': '50', 'fine/mild/grain': '20', 'deband_strength': 'Mild'})
    try:
        assert (window.strength.value(), window.grain.value()) == (50, 20)
        window.set_picture({'debandStrength': 'Strong'})
        _, threshold, _, grain = DEBAND_STRENGTHS['Strong']
        assert (window.strength.value(), window.grain.value()) == (threshold, grain)
        window.set_picture({'debandStrength': 'Mild'})
        _, threshold, _, grain = DEBAND_STRENGTHS['Mild']
        assert (window.strength.value(), window.grain.value()) == (threshold, grain)
        window.speed.setValue(2.25)
        menu = window.settings_menu
        menu.options('speed')       # the shared presets page is the Video page's inline control here
        control = menu.speed_control
        assert menu.page == 'video' and control.field.text() == '2.25×'
        assert control.slider.value() == 1850      # halfway between 2 (18) and 2.5 (19)
    finally:
        window.close()


def test_renderer_restart_resumes_the_file_with_the_audio_setup_chosen_since(tmp_path, monkeypatch, media):
    """A renderer restart (PlayerWindow._restart_mpv, luxacris.player_events) starts the new mpv with the
    arguments of now: Dolby Digital encoding turned on after the first start stays on (it
    lives in mpv only as a runtime filter until then). The same file reopens at the same
    place; a query the dead mpv never answered gets its failure reply."""
    from luxacris.local_audio import ENCODE_FILTER
    _, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    starts, restarts = [], []
    monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: starts.append(k.get('extra', a[1:2])))
    monkeypatch.setattr(MpvBackend, 'restart', lambda self, start=None: restarts.append(start))
    monkeypatch.setattr(LocalPlayerWindow, 'RESTART_DELAY_MS', 0)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.position = 321.5
        window.set_audio_setup(encode_ac3=True)
        replies = []
        window.query('estimated-vf-fps', replies.append)
        window.backend._lines('stderr', b'[vo/gpu-next/libplacebo] Device lost!\n')
        assert window.restart_pending and window.loading and not window.loaded
        QApplication.processEvents()
        (start,) = restarts
        start()                                   # what backend.restart() calls once the old mpv is gone
        assert f'--af-append={ENCODE_FILTER}' in starts[-1]
        fake.clear()
        window._ready()
        assert replies == [None] and not window.restart_pending
        (load_command,) = fake.named('loadfile')
        assert Path(load_command[1]) == files['Ep 1.mkv'] and load_command[4]['start'] == '321.5'
        assert window.status.text().startswith('The display driver reset at ')
    finally:
        window.close()


def test_renderer_stop_and_restart_with_files_opened_from_the_local_player(tmp_path, monkeypatch, media):
    """The local player opens files through open_path: one opened during a restart's delay
    plays in the new mpv with its own start; after a stop (a second loss) an open says how long
    is left, and 10 minutes after the last restart it starts the renderer again."""
    import luxacris.app as A
    lost = b'[vo/gpu-next/libplacebo] Device lost!\n'
    _, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    restarts = []

    def restart(self, start=None):
        restarts.append(start)
        self.failed = self.closing = self._lost = False
        self.generation += 1
    monkeypatch.setattr(MpvBackend, 'restart', restart)
    monkeypatch.setattr(LocalPlayerWindow, 'RESTART_DELAY_MS', 0)
    now = [5000.0]
    monkeypatch.setattr(A.time, 'monotonic', lambda: now[0])
    try:
        window.library.record(files['Ep 2.mkv'], 400.0, 1000.0)   # a library position to resume from
        load(window, fake, files['Ep 1.mkv'])
        window.backend._lines('stderr', lost)
        fake.clear()
        window.open_path(files['Ep 2.mkv'], start=12.0)          # during the delay
        assert window.restart_pending and not fake.named('loadfile')
        assert window.local_path == str(files['Ep 1.mkv'])       # nothing changed yet
        QApplication.processEvents()
        assert len(restarts) == 1
        fake.clear()
        window._ready()
        (command,) = fake.named('loadfile')
        assert Path(command[1]) == files['Ep 2.mkv'] and float(command[4]['start']) == 12.0
        load(window, fake, None, open=False)
        now[0] += 30
        window.backend._lines('stderr', lost)                    # a second loss: stop
        assert window.backend.failed and window.stopped_after_loss and not window.restart_pending
        fake.clear()
        window.open_path(files['Ep 1.mkv'])
        assert 'It starts again for a video played in 10 min' in window.error_banner.text()
        assert len(restarts) == 1 and not fake.named('loadfile')
        now[0] += window.RESTART_WINDOW_S
        window.open_path(files['Ep 1.mkv'], start=5.0)
        assert len(restarts) == 2 and window.restart_pending and not fake.named('loadfile')
        window._ready()
        (command,) = fake.named('loadfile')
        assert Path(command[1]) == files['Ep 1.mkv'] and float(command[4]['start']) == 5.0
    finally:
        window.close()


def test_a_refocused_row_is_found_by_its_title_before_a_longer_one():
    """Presets Anime HDR (listed first) and Anime: choosing Anime keeps the focus on Anime."""
    from luxacris.player_ui import row_named
    qapp()
    rows = []
    for title, value in (('Anime HDR', ''), ('Anime', 'in effect'), (None, '')):
        button = QPushButton()
        button.setAccessibleName(f'{title or "Keep receiver awake"} {value}'.strip())
        if title:
            button.setProperty('title', title)
        rows.append(button)
    assert row_named(rows, 'Anime') is rows[1] and row_named(rows, 'Anime HDR') is rows[0]
    assert row_named(rows, 'Keep receiver') is rows[2] and row_named(rows, 'Nothing') is None
