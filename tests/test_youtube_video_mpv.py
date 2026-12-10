# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube window's Picture size and Screenshots in real mpv (local clips, off-screen, silent): a screenshot pair
asked as another video opens or cut between its shots, a reload at another quality with a crop, a page's first entry
reloaded, a file replaced in place, and a video's picture size gone with it. LUXACRIS_INTEGRATION=1."""
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from luxacris import crop_check, local_view, player_source
from luxacris.app import PlayerWindow
from luxacris.field_check import Video
from luxacris.page_playlist import page_playlist_of
from test_local_view_integration import write_y4m

pytestmark = pytest.mark.integration


def clip(path, width, height, seconds=8):
    luma = bytes(16 + ((x * 7 + y * 3) % 200) for y in range(height) for x in range(width))
    frame = luma + bytes([128]) * (width * height // 2)
    with path.open('wb') as output:
        output.write(f'YUV4MPEG2 W{width} H{height} F24:1 Ip A1:1 C420jpeg\n'.encode())
        for _ in range(24 * seconds):
            output.write(b'FRAME\n' + frame)


class Player:
    """A YouTube window off-screen on its first clip, with what mpv answers, says and reports."""

    def __init__(self, tmp_path, first):
        self.app = QApplication.instance() or QApplication([])
        self.shots = tmp_path / 'shots'
        settings = QSettings(str(tmp_path / 'settings.ini'), QSettings.Format.IniFormat)
        settings.setValue('screenshot/folder', str(self.shots))
        settings.setValue('rescale', False)
        self.window = window = PlayerWindow(str(first), settings=settings)
        self.answers, self.errors, self.shown, self.events, self.sets = {}, [], [], [], []
        window.backend.error.connect(self.errors.append)
        # a set mpv refuses (its own reads after a stop are the player's, logged only)
        window.backend.command_error.connect(lambda message: 'set_property' in message and self.errors.append(message))
        window.backend.event.connect(self._seen)
        real_show, real_set = window.show_text, window.backend.set
        window.show_text = lambda text, *rest: (self.shown.append(text), real_show(text, *rest))
        window.backend.set = lambda key, value: (self.sets.append((len(self.events), key, value)),
                                                 real_set(key, value))[1]
        window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        window.move(-20000, -20000)
        window.show()
        self.wait(lambda: window.loaded and window.position > 0.3, 'the first clip')
        self.view = local_view.feature_of(window)

    def _seen(self, message):
        if 'request_id' in message:
            self.answers[message['request_id']] = message
        if message.get('event') in ('start-file', 'file-loaded', 'end-file'):
            self.events.append(message['event'])

    def wait(self, done, what, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if done() or self.errors:
                break
            time.sleep(0.005)
        assert done() and not self.errors, (what, self.errors, self.window.backend.last_log[-600:])

    def query(self, prop):
        request = self.window.backend.command('get_property', prop)
        self.wait(lambda: request in self.answers, prop)
        return self.answers[request].get('data')

    def open(self, path, paused=False):
        loads = self.events.count('file-loaded')
        self.window.url.setText(str(path))
        self.window.open_source(start_paused=paused)
        self.wait(lambda: self.events.count('file-loaded') > loads and self.window.loaded, f'open {path.name}')

    def close(self):
        self.window.close()
        self.app.processEvents()


def test_a_pair_asked_as_another_video_opens_takes_nothing_of_the_next(tmp_path):
    first, second = tmp_path / 'first.y4m', tmp_path / 'second.y4m'
    clip(first, 640, 360)
    clip(second, 640, 360)
    player = Player(tmp_path, first)
    try:
        view = player.view
        view.screenshot_pair()
        player.window.url.setText(str(second))
        player.window.open_source(start_paused=True)        # paused: the pause rule does not end the pair first
        player.wait(lambda: player.window.loaded and 'second' in player.window.source and not view.shots
                    and view.pair_wait is None, 'the next video, every shot answered')
        time.sleep(0.5)
        player.app.processEvents()
        written = sorted(path.name for path in player.shots.glob('*'))
        assert all(name.startswith('first ') for name in written) and len(written) <= 1, written
        assert not player.window.compare.isChecked()
    finally:
        player.close()


def test_a_reload_at_another_quality_finds_its_crop_on_the_new_picture(tmp_path, monkeypatch):
    low, high = tmp_path / 'low.y4m', tmp_path / 'high.y4m'
    clip(low, 320, 180)
    clip(high, 1280, 720)
    # two files as one video at two qualities (a YouTube video's id)
    monkeypatch.setattr(player_source, 'file_video', lambda path, disc=False: Video('one video'))
    player = Player(tmp_path, low)
    try:
        view = player.view
        view.set_mode('crop-2.39', osd=False)
        assert player.query('video-crop') == '320x134+0+23'
        sent = len(player.sets)
        player.open(high)
        player.wait(lambda: view.crop == '1280x536+0+92', 'the crop of the new picture')
        assert view.mode == 'crop-2.39' and player.query('video-crop') == '1280x536+0+92'
        crops = [value for _, key, value in player.sets[sent:] if key.endswith('video-crop')]
        assert '320x134+0+23' not in crops and crops[-1] == '1280x536+0+92', crops
    finally:
        player.close()


def test_a_pair_cut_between_its_shots_by_the_next_video_puts_compare_back(tmp_path):
    """The viewer's Compare original on: the pair's original is saved and Compare switched off for its processed shot,
    which waits for its chain's shaders; mpv starts the next file meanwhile (as it does an entry of a page's playlist),
    and it plays with Compare as the viewer had it."""
    first, second = tmp_path / 'first.y4m', tmp_path / 'second.y4m'
    clip(first, 640, 360)
    clip(second, 640, 360)
    player = Player(tmp_path, first)
    window, waiting = player.window, 'a shader being written'
    try:
        view = player.view
        window.compare.setChecked(True)
        window.apply_picture()
        window._shader_jobs.add(waiting)            # the processed chain is still being written: the pair waits
        view.screenshot_pair()
        player.wait(lambda: not window.compare.isChecked(), 'the original saved, Compare off for the processed one')
        loads = player.events.count('file-loaded')
        window.backend.command('loadfile', str(second), 'replace')      # the pair's pause stays: only the video ends it
        player.wait(lambda: player.events.count('file-loaded') > loads, 'the next file')
        assert window.compare.isChecked() and view.pair_wait is None
        written = sorted(path.name for path in player.shots.glob('*'))
        assert len(written) == 1 and written[0].startswith('first ') and written[0].endswith(' original.png'), written
    finally:
        window._shader_jobs.discard(waiting)
        player.close()


def test_a_file_replaced_in_place_and_opened_again_is_checked_again(tmp_path, monkeypatch):
    """The window's open reads a file's size and time: written since it opened, it is another video, its bars looked
    for anew (a full frame in place of a letterboxed one: nothing cropped)."""
    monkeypatch.setattr(crop_check, 'ENABLED', True)
    film = write_y4m(tmp_path / 'film.y4m', 640, 360, frames=320, bars=46, level=128)
    player = Player(tmp_path, film)
    try:
        view = player.view
        view.set_mode('auto', osd=False)
        player.wait(lambda: view.crop == '640x268+0+46', 'the bars found', timeout=90)
        write_y4m(film, 640, 360, frames=320, level=128)        # replaced in place: a full frame
        player.open(film)
        player.wait(lambda: view.auto_verdict is not None, 'its own check', timeout=90)
        assert (view.mode, view.crop, player.query('video-crop')) == ('auto', '', '')
    finally:
        player.close()


def test_a_pages_first_entry_reloaded_at_another_quality_keeps_its_picture_size(tmp_path, monkeypatch):
    """A page's playlist from an address that names no video (an M3U stands in for its expansion): mpv may start its
    first entry before it gives the entry's address (held here until the entry has started, so the test does not hang
    on that race); a reload of that entry (another quality) keeps its picture size."""
    first, second = tmp_path / 'first.y4m', tmp_path / 'second.y4m'
    clip(first, 640, 360)
    clip(second, 640, 360)
    listed = tmp_path / 'list.m3u'
    listed.write_text(f'{first}\n{second}\n', encoding='utf-8')
    address = 'https://www.youtube.com/playlist?list=PLReviewPlaylist'
    player = Player(tmp_path, first)
    window = player.window
    real = window.backend.command
    monkeypatch.setattr(window.backend, 'command',
                        lambda *args: real(*(('loadfile', str(listed), *args[2:]) if args[:2] == ('loadfile', address)
                                             else args)))
    view, page = player.view, page_playlist_of(window)
    held, started, real_property = [], [], page.property

    def property(name, data):
        if name == 'playlist' and not started:
            held.append(data)
        else:
            real_property(name, data)

    def release(message):           # after the window's own handling of the entry's start
        if message.get('event') == 'start-file' and message.get('playlist_entry_id') in page.ids and not started:
            started.append(page.playing_video().key)     # as it starts (its address names it later)
            for data in held:
                real_property('playlist', data)
    monkeypatch.setattr(page, 'property', property)
    window.backend.event.connect(release)
    try:
        loads = player.events.count('file-loaded')
        window.url.setText(address)
        window.open_source()
        player.wait(lambda: player.events.count('file-loaded') > loads and window.loaded
                    and page.playing_address() == str(first), 'the first entry')
        assert started[0][0] == 'entry', 'the entry started before its address'
        view.set_mode('fill', osd=False)
        assert player.query('panscan') == 1.0
        loads = player.events.count('file-loaded')
        window.open_source(resume=True, status='Changing resolution…')
        player.wait(lambda: player.events.count('file-loaded') > loads and window.loaded, 'the entry again')
        assert view.mode == 'fill' and player.query('panscan') == 1.0
    finally:
        player.close()


def test_a_videos_picture_size_goes_with_it(tmp_path):
    first, second = tmp_path / 'first.y4m', tmp_path / 'second.y4m'
    clip(first, 640, 360)
    clip(second, 640, 360)
    player = Player(tmp_path, first)
    try:
        view = player.view
        view.set_mode('fill', osd=False)
        view.nudge_zoom(1)
        assert (player.query('panscan'), player.query('video-zoom')) == (1.0, 0.1)
        player.open(second)
        assert (view.mode, view.zoom) == ('fit', 0.0)
        assert (player.query('panscan'), player.query('video-zoom'), player.query('video-crop')) == (0.0, 0.0, '')
        view.set_mode('fill', osd=False)
        player.window.backend.command('stop')                           # the window gives the video back
        player.wait(lambda: player.events[-1] == 'end-file', 'the end')
        assert player.query('panscan') == 0.0                            # mpv put the file's own options back
    finally:
        player.close()
