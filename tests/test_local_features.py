# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Local Player's foundation seams (design 9.1): features, extras, seek bar, async commands, reservations."""
import json
import logging
import math

import pytest
from PySide6.QtCore import SIGNAL, QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QColor, QMouseEvent, QWindowStateChangeEvent
from PySide6.QtWidgets import QApplication, QMenu, QPushButton

from luxacris import local_features, local_library, local_previews, local_refresh, local_shell
from luxacris.backend import MpvBackend
from luxacris.display_output import DisplaySetup, dump_display
from luxacris.local_app import FEATURE_MODULES, LocalPlayerWindow
from luxacris.local_features import ANCHORS, RESERVED_KEYS, RESERVED_SETTINGS, Action, Feature, key_id
from luxacris.local_keys import parse, window_actions
from luxacris.local_library import EXTRAS_LIMIT, PERSISTENT_EXTRAS, Entry, Library, clean_extras
from luxacris.local_ui import LocalSettingsMenu
from luxacris.player_ui import SeekBar
from test_local_player import CHAPTERS, load, loadfile, make_window, media, no_display_probe, qapp  # noqa: F401

K, M = Qt.Key, Qt.KeyboardModifier


class Recorder(Feature):
    """Records every hook and contributes one of everything."""
    PAGES = {'recorder': 'Recorder', 'recorder_more': 'More recording'}
    PARENTS = {'recorder_more': 'recorder'}
    OBSERVE = ('estimated-display-fps', 'aid')

    def __init__(self, window):
        super().__init__(window)
        self.calls = []
        self.defer = False
        self.entries = []
        self.state = {'view': 'fill', 'pair': (1, 2)}

    def arguments(self):
        return ['--recorder=yes']

    def load_options(self, entry):
        self.entries.append(entry)
        return {'recorder': 'yes', 'start': '0'}

    def entry_state(self):
        return self.state

    def restore(self, settings):
        self.calls.append(('restore', settings is self.window.settings))

    def actions(self):
        return [Action('recorder_q', 'Record q', 'Playback', ('Q',), lambda: self.calls.append('q')),
                Action('recorder_home', 'Record home q', 'Files', ('Ctrl+Shift+Q',), lambda: self.calls.append('home q'),
                       home=True)]

    def main_rows(self):
        return [('after:speed', ('Recorder', 'on', 'tune', 'recorder')),
                ('after:subtitles', ('Early', '', 'tune', 'recorder_more')),
                ('nowhere', ('Stray', '', 'tune', 'recorder')),
                ('video', ('Recording', 'tape', 'tune', 'recorder'))]

    def fill(self, menu, page):
        if page == 'recorder':
            menu.row('Recorded', 'yes')
            menu.status_note = menu.note(menu.status_text())
            return True
        if page == 'recorder_more':
            menu.row('More')
            return True
        return False

    def status_text(self, page):
        return 'Recorder status' if page == 'recorder' else None

    def context_actions(self, menu):
        menu.addAction('Recorder action')

    def event(self, message):
        self.calls.append(('event', message.get('event'), message.get('name')))

    def property(self, name, data):
        self.calls.append(('property', name))

    def file_loaded(self):
        self.calls.append('file_loaded')

    def file_closed(self):
        self.calls.append('file_closed')

    def window_state(self, fullscreen, minimized):
        self.calls.append(('window_state', fullscreen, minimized))

    def screen_changed(self):
        self.calls.append('screen_changed')

    def before_unpause(self):
        self.calls.append('before_unpause')
        return self.defer

    def before_pause(self):
        self.calls.append('before_pause')

    def close(self):
        self.calls.append('close')


class Broken(Feature):
    def close(self):
        raise RuntimeError('boom')


def recorded_window(tmp_path, monkeypatch, classes=(Recorder,), **kwargs):
    monkeypatch.setattr(LocalPlayerWindow, 'feature_classes', tuple(classes))  # only the test's features
    window, fake = make_window(tmp_path, monkeypatch, **kwargs)
    return window, fake, window.features[-1]


def test_each_feature_module_registers_its_one_feature():
    assert LocalPlayerWindow.feature_classes == tuple(m.FEATURES[0] for m in FEATURE_MODULES)
    for module in FEATURE_MODULES:
        (cls,) = module.FEATURES
        assert issubclass(cls, Feature) and cls.__module__ == module.__name__


def test_test_guards_keep_features_off_the_desktop(tmp_path):
    # Off even with LUXACRIS_SHELL_TESTS=1 (those tests call win_* with their own ids).
    assert local_shell.SMTC_ENABLED is False and local_shell.JUMPLIST_ENABLED is False
    assert local_shell.APP_ID.startswith('LuxAcris.Test.')
    assert local_previews.ENABLED is False
    with pytest.raises(AssertionError, match='display-mode API'):
        local_refresh.SYSTEM.switch
    temp = str(tmp_path.parent)
    for path in (local_refresh.MARKER, local_previews.CACHE, local_features.LOCAL_DATA):
        assert str(path).startswith(temp), path


def test_window_creates_features_without_changing_the_window(tmp_path, monkeypatch, media):
    folder, files = media
    started = []
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    try:
        assert [type(f) for f in window.features] == list(LocalPlayerWindow.feature_classes)
        assert all(f.window is window and f.backend is window.backend and f.settings is window.settings
                   and f.library is window.library for f in window.features)
        assert window.observed_properties() == tuple(dict.fromkeys(
            LocalPlayerWindow.OBSERVE + tuple(p for f in window.features for p in f.OBSERVE)))
        feature_keys = {parse(text) for f in window.features for a in f.actions() for text in a.keys}
        assert feature_keys <= {parse(text) for text in RESERVED_KEYS} and not window.keymap.clashes
        monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: started.append(k))
        window._start_backend()
        assert started[0]['observe'] == window.observed_properties()
    finally:
        window.close()


def test_feature_hooks_fan_out(tmp_path, monkeypatch, media):
    folder, files = media
    started = []
    window, fake, rec = recorded_window(tmp_path, monkeypatch, connect=False)
    try:
        assert ('restore', True) in rec.calls
        # No Advanced window, and no hook for one (design 11.1): features add gear-menu rows.
        assert window.advanced is None and not hasattr(Feature, 'build_advanced')
        monkeypatch.setattr(MpvBackend, 'start', lambda self, *a, **k: started.append(k))
        window._start_backend()
        # Arguments after the window's own (conftest's --ao=null wraps the result); OBSERVE deduplicated.
        assert started[0]['extra'][-2:] == ['--recorder=yes', '--ao=null']
        assert started[0]['observe'] == tuple(dict.fromkeys(
            (*LocalPlayerWindow.OBSERVE, *(p for f in window.features for p in f.OBSERVE))))
        assert 'estimated-display-fps' in started[0]['observe']

        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        rec.calls.clear()
        load(window, fake, files['Ep 1.mkv'], duration=3600)
        options = loadfile(fake)[-1]
        assert options['recorder'] == 'yes' and rec.entries == [None]
        assert 'file_loaded' in rec.calls and ('event', 'file-loaded', None) in rec.calls
        # The window handled the event first (file_loaded), then the feature saw it.
        assert rec.calls.index('file_loaded') < rec.calls.index(('event', 'file-loaded', None))
        assert ('property', 'duration') in rec.calls and ('event', 'property-change', 'duration') in rec.calls
        # Query replies are the window's own.
        rec.calls.clear()
        request = window.query('chapter', lambda value: None)
        window._event({'request_id': request, 'error': 'success', 'data': 1})
        assert rec.calls == []

        # Extras: recorded with the position, handed back on resume (load options win: start 0).
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 600.0})
        rec.state = {'view': 'crop', 'pair': (3, 4), 'bad': object()}
        window._record_current()
        assert window.library.entry(files['Ep 1.mkv']).extras == {'view': 'crop', 'pair': [3, 4]}
        window.open_path(files['Ep 2.mkv'])
        window.open_path(files['Ep 1.mkv'])
        assert rec.entries[-1].extras == {'view': 'crop', 'pair': [3, 4]}
        assert loadfile(fake)[-1]['start'] == '0'
        load(window, fake, files['Ep 1.mkv'], duration=3600, open=False)

        # Keys: through the window's registry while a file is open; only home actions on the home page.
        window.key_action(K.Key_Q, M.NoModifier)()
        window.key_action(K.Key_Q, M.ControlModifier | M.ShiftModifier | M.KeypadModifier)()
        assert rec.calls[-2:] == ['q', 'home q']

        # Menu: anchored rows, feature pages first, merged titles/parents, status.
        menu = window.settings_menu
        # The block list (the overflow button's page) keeps the anchors.
        assert [row[0] for row in menu.main_rows()] == ['Audio', 'Subtitles', 'Early', 'Recorder', 'Video', 'HDR',
                                                         'Stray', 'Post-processing']
        # A 'video' row is on the Video page, after the known pages (here only the window's
        # own: the ranges and the colour profile; no display is probed in tests).
        rows = menu.video_rows()
        assert [row[3] for row in rows] == ['input_range', 'output_range', 'icc', 'recorder']
        assert rows[-1] == ('Recording', 'tape', 'tune', 'recorder')
        menu.open_page('video')
        assert [b.accessibleName() for b in menu.body.findChildren(QPushButton)] == [
            'Video', 'Slower', 'Faster', 'Input range Auto · …', 'Output range Auto · …',
            'Colour profile Not used · display not known',
            'Recording tape']
        menu.open_page('recorder')
        names = [b.accessibleName() for b in menu.body.findChildren(QPushButton)]
        assert names == ['Recorder', 'Recorded yes'] and menu.status_note.text() == 'Recorder status'
        menu.options('recorder_more')
        assert menu.PARENTS['recorder_more'] == 'recorder' and menu.TITLES['recorder_more'] == 'More recording'
        menu.keyPressEvent(QKeyEventStub(K.Key_Escape))
        assert menu.page == 'recorder'
        assert 'recorder' not in LocalSettingsMenu.TITLES  # per window, not the class
        menu.hide()

        context = QMenu(window)
        window.context_actions(context)
        texts = [a.text() for a in context.actions()]
        assert 'Recorder action' in texts                    # the features' actions, then User guide and About…
        assert texts.index('Recorder action') < texts.index('About…')
        context.deleteLater()

        rec.calls.clear()
        QApplication.sendEvent(window, QWindowStateChangeEvent(Qt.WindowState.WindowNoState))
        window._screen_changed()
        assert rec.calls == [('window_state', False, False), 'screen_changed']

        rec.calls.clear()
        window.close_file()
        assert rec.calls == ['file_closed'] and window.key_action(K.Key_Q, M.NoModifier) is None
        window.key_action(K.Key_Q, M.ControlModifier | M.ShiftModifier)()
        assert rec.calls[-1] == 'home q'

        load(window, fake, files['Ep 1.mkv'])
        rec.calls.clear()
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'x'})
        assert 'file_closed' in rec.calls
    finally:
        window.close()
    assert rec.calls.count('close') == 1


class QKeyEventStub:
    def __init__(self, key):
        self._key = key

    def key(self):
        return self._key

    def isAutoRepeat(self):
        return False


def test_every_unpause_path_asks_the_features(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake, rec = recorded_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        window.play.setEnabled(True)
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(5, 5), QPointF(5, 5),
                              Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, M.NoModifier)
        paths = {'space': lambda: window.key_action(K.Key_Space, M.NoModifier)(),
                 'k': lambda: window.key_action(K.Key_K, M.NoModifier)(),
                 'media toggle': lambda: window.key_action(K.Key_MediaTogglePlayPause, M.NoModifier)(),
                 'media play': lambda: window.key_action(K.Key_MediaPlay, M.NoModifier)(),
                 'play button': window.play.click,
                 'click': lambda: window.video.mouseReleaseEvent(release)}
        unpaused = lambda: [c for c in fake.calls if c in (('cycle', 'pause'), ('set_property', 'pause', False))]
        rec.defer = True
        toggles = [name for name in paths if name != 'media play']
        for name, run in paths.items():
            fake.clear()
            rec.calls.clear()
            run()
            assert rec.calls == ['before_unpause'] and not unpaused(), name
            assert window.unpause_waiting, name
            # While the feature prepares it, Play keeps waiting and a toggle pauses.
            fake.clear()
            rec.calls.clear()
            paths['media play']()
            assert rec.calls == [] and not unpaused() and window.unpause_waiting, name
            paths[toggles[0]]()
            assert rec.calls == ['before_pause'] and fake.calls == [('set_property', 'pause', True)], name
            assert not window.unpause_waiting
        fake.clear()
        window.unpause()  # the feature finishing its deferred unpause
        assert unpaused() == [('set_property', 'pause', False)]
        rec.defer = False
        for name, run in paths.items():
            fake.clear()
            run()
            assert len(unpaused()) == 1, name
        # Pausing never asks; every pause path goes through request_pause (before_pause).
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        for name, run in {**paths, 'media pause': lambda: window.key_action(K.Key_MediaPause, M.NoModifier)()}.items():
            if name == 'media play':
                continue
            rec.calls.clear()
            fake.clear()
            run()
            assert rec.calls == ['before_pause'] and fake.calls == [('set_property', 'pause', True)], name
    finally:
        window.close()


def test_close_runs_once_guarded_on_close_or_quit(tmp_path, monkeypatch, caplog):
    """The window's aboutToQuit slot is called here as the signal would call it: emitting the shared
    application's signal would also close the features of every other window alive in the test process."""
    app = qapp()
    def quit_slots():
        return app.receivers(SIGNAL('aboutToQuit()'))
    before = quit_slots()
    window, fake, rec = recorded_window(tmp_path, monkeypatch, classes=(Broken, Recorder))
    assert quit_slots() == before + 1
    with caplog.at_level(logging.ERROR, logger='luxacris.local_app'):
        window.close()
    assert rec.calls.count('close') == 1 and 'Broken.close() failed' in caplog.text
    assert quit_slots() == before     # closed: a quit no longer reaches it
    window._close_features()
    assert rec.calls.count('close') == 1

    other = tmp_path / 'other'
    other.mkdir()
    window, fake, rec = recorded_window(other, monkeypatch)
    try:
        assert quit_slots() == before + 1
        window._close_features()      # the quit, before any close
        assert rec.calls.count('close') == 1 and quit_slots() == before
    finally:
        window.close()
    assert rec.calls.count('close') == 1


def test_reserved_and_feature_keys_never_collide(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
        # The window's own default keys stay out of the reservations.
        taken = {parse(text) for action in window_actions(window) for text in action.keys}
        assert key_id(K.Key_W, M.ControlModifier) in taken and key_id(K.Key_N, M.ShiftModifier) in taken
        reserved = {parse(text): owner for text, owner in RESERVED_KEYS.items()}
        assert None not in reserved and not taken & reserved.keys(), [k for k in taken if k in reserved]
        owners, ids = {}, {a.id for a in window_actions(window)}
        for feature in window.features:
            for action in feature.actions():
                assert action.id not in ids, (type(feature).__name__, action.id)
                ids.add(action.id)
                for text in action.keys:
                    key = parse(text)
                    assert key in reserved, (type(feature).__name__, text)
                    assert key not in owners, (type(feature).__name__, owners.get(key))
                    owners[key] = type(feature).__name__
        assert not window.keymap.clashes
        assert all(window.keymap.owner(key) for key in reserved)   # every reservation is in use
    finally:
        window.close()


def test_window_settings_stay_out_of_reserved_namespaces(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], chapters=CHAPTERS)
        window.set_audio_setup(device='wasapi/{tv}', passthrough=('ac3',), channels='stereo')
        window.set_audio_delay(0.05)
        window.set_display_setup(mode='sdr', peak=600)
        window.set_subtitle_mode('always')
        window.set_autoplay(False)
        window.select_audio(2)
    finally:
        window.close()
    keys = window.settings.allKeys()
    # display/tone_* keys are DisplaySetup's, which WP-A (owner of display/tone_*) also owns.
    own = {f'display/{key}' for key in dump_display(DisplaySetup()) if key.startswith('tone_')}
    # queue/items is WP-D's own: the opened file brought its folder into the playlist.
    own.add('queue/items')
    clashes = [k for k in keys for prefix in RESERVED_SETTINGS if k.startswith(prefix) and k not in own]
    assert 'audio/device' in keys and not clashes


def test_feature_pages_have_titles_and_parents(tmp_path, monkeypatch):
    for classes in (LocalPlayerWindow.feature_classes, (*LocalPlayerWindow.feature_classes, Recorder)):
        own = {}
        for cls in classes:
            for page, title in cls.PAGES.items():
                assert isinstance(title, str) and title, (cls.__name__, page)
                assert page not in LocalSettingsMenu.TITLES and page not in own, (cls.__name__, page)
                own[page] = cls.__name__
        for cls in classes:
            for page, parent in cls.PARENTS.items():
                assert page in cls.PAGES, (cls.__name__, page)
                assert parent in own or parent in LocalSettingsMenu.TITLES, (cls.__name__, parent)
    window, fake, rec = recorded_window(tmp_path, monkeypatch)
    try:
        for feature in window.features:
            assert all(anchor in ANCHORS for anchor, _ in feature.main_rows()) or feature is rec
    finally:
        window.close()


# ---------------------------------------------------------------- library extras

def video(tmp_path, name='movie.mkv', size=100):
    path = tmp_path / name
    path.write_bytes(b'x' * size)
    return path


def test_extras_are_json_safe_bounded_and_kept(tmp_path):
    library = Library(tmp_path / 'library.json')
    path = video(tmp_path)
    entry = library.record(path, 600, 7200, extras={'edition': 2, 'view': ('crop', 2.39), 1: 'int key',
                                                    'bad': object(), 'nan': math.nan, 'nested': {'a': [1]}})
    assert entry.extras == {'edition': 2, 'view': ['crop', 2.39], 'nested': {'a': [1]}}
    assert library.entry(path).extras == entry.extras
    # None keeps the stored extras; a dict replaces them.
    assert library.record(path, 700, 7200).extras == entry.extras
    assert library.record(path, 700, 7200, extras={}).extras == {}
    # Too large: the largest values go first.
    big = {'edition': 1, 'huge': 'x' * EXTRAS_LIMIT, 'title': 'y' * 100}
    kept = library.record(path, 700, 7200, extras=big).extras
    assert kept == {'edition': 1, 'title': 'y' * 100}
    assert len(json.dumps(clean_extras(big), separators=(',', ':'))) <= EXTRAS_LIMIT
    # A video's own picture choices go last, after a larger key; every drop is logged.
    picture = {'post': {'debander': 'p' * 2500}}
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logging.getLogger('luxacris.library').addHandler(handler)
    try:
        assert set(clean_extras({'picture': picture, 'positions': 'q' * 2000, 'edition': 1})) == {'picture', 'edition'}
        assert clean_extras({'picture': {'post': {'x': 'p' * EXTRAS_LIMIT}}, 'edition': 1}) == {'edition': 1}
    finally:
        logging.getLogger('luxacris.library').removeHandler(handler)
    said = [record.getMessage() for record in records]
    assert said == ["extras 'positions' dropped: the entry's extras are over 4096 bytes",
                    "extras 'picture' dropped: the entry's extras are over 4096 bytes"], said
    # Finished: only the file's lasting choices survive.
    assert PERSISTENT_EXTRAS == {'audio_offset', 'view', 'kind', 'edition', 'picture'}
    done = library.record(path, 7190, 7200, extras={'audio_offset': 0.02, 'view': 'fill', 'edition': 1,
                                                    'title': 800, 'positions': {'1': [60, 600]}})
    assert done.watched and done.extras == {'audio_offset': 0.02, 'view': 'fill', 'edition': 1}
    # A replaced file (new size) does not inherit them.
    video(tmp_path, size=200)
    assert library.record(path, 100, 7200).extras == {}


def test_old_library_files_without_extras_load(tmp_path):
    path = video(tmp_path)
    store = tmp_path / 'library.json'
    store.write_text(json.dumps({'version': 1, 'entries': {Library.key(path): {
        'path': str(path), 'size': 100, 'position': 120.0, 'duration': 7200.0, 'updated': 5.0}}}), encoding='utf-8')
    entry = Library(store).entry(path)
    assert entry.position == 120.0 and entry.extras == {}
    assert Entry.from_dict({'path': 'x', 'extras': ['not', 'a', 'dict']}).extras == {}
    assert Entry.from_dict({'path': 'x', 'extras': {'view': 'fill', 'x': {1, 2}}}).extras == {'view': 'fill'}
    assert local_library.VERSION == 1


# ---------------------------------------------------------------- seek bar and backend

def move(bar, x, buttons=Qt.MouseButton.NoButton, kind=QEvent.Type.MouseMove, button=Qt.MouseButton.NoButton):
    point = QPointF(x, 8)
    QApplication.sendEvent(bar, QMouseEvent(kind, point, QPointF(bar.mapToGlobal(point.toPoint())),
                                            button, buttons, M.NoModifier))


def test_seek_bar_hover_signals():
    qapp()
    bar = SeekBar(Qt.Orientation.Horizontal)
    bar.resize(412, 16)
    bar.setRange(0, 10000)
    hovers, left = [], []
    bar.hoverMoved.connect(lambda fraction, point: hovers.append((fraction, point)))
    bar.hoverLeft.connect(lambda: left.append(True))
    try:
        assert bar.hasMouseTracking()
        move(bar, 106)
        assert hovers == [(pytest.approx(0.25), bar.mapToGlobal(QPoint(106, 8)))] and not left
        QApplication.sendEvent(bar, QEvent(QEvent.Type.Leave))
        assert left == [True]
        QApplication.sendEvent(bar, QEvent(QEvent.Type.Leave))
        assert left == [True]  # once per hover
        # Dragging: the hover ends and no hover is reported while the handle moves.
        move(bar, 206)
        hovers.clear()
        move(bar, 206, Qt.MouseButton.LeftButton, QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton)
        assert len(left) == 2
        move(bar, 306, Qt.MouseButton.LeftButton)
        move(bar, 306, Qt.MouseButton.NoButton, QEvent.Type.MouseButtonRelease, Qt.MouseButton.LeftButton)
        assert hovers == [] and bar.value() == 7500
        # Disabled: nothing, and a hover in progress ends.
        move(bar, 6)
        assert hovers[-1][0] == 0.0
        bar.setEnabled(False)
        assert len(left) == 3
        move(bar, 106)
        assert len(hovers) == 1
    finally:
        bar.deleteLater()


def test_seek_bar_ranges_band():
    qapp()
    bar = SeekBar(Qt.Orientation.Horizontal)
    bar.resize(412, 16)
    try:
        assert bar.ranges == []
        plain = bar.grab().toImage()
        bar.ranges = [(0.5, 0.25, QColor('#00ff00'))]  # either order
        banded = bar.grab().toImage()
        ratio = banded.devicePixelRatio()  # grab() renders at the screen's scale
        pixel = lambda image, x, y: image.pixelColor(int(x * ratio), int(y * ratio))
        x = round(6 + 0.375 * 400)
        assert pixel(banded, x, 7).green() > 200 and pixel(banded, x, 7).red() < 60
        assert pixel(banded, x, 2) == pixel(plain, x, 2)  # a 4 px band at the centre only
        assert pixel(banded, 6 + 0.8 * 400, 7) == pixel(plain, 6 + 0.8 * 400, 7)
    finally:
        bar.deleteLater()


def test_command_async_sends_the_async_flag(monkeypatch):
    qapp()
    backend = MpvBackend()
    written = []
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    monkeypatch.setattr(backend.socket, 'write', lambda data: written.append(json.loads(bytes(data))))
    try:
        first = backend.command('show-text', 'hi')
        second = backend.command_async('screenshot-to-file', 'a.jpg', 'subtitles')
        assert written == [{'command': ['show-text', 'hi'], 'request_id': first},
                           {'command': ['screenshot-to-file', 'a.jpg', 'subtitles'], 'request_id': second,
                            'async': True}]
        assert backend.pending[second] == ('screenshot-to-file', 'a.jpg', 'subtitles')
    finally:
        backend.deleteLater()
