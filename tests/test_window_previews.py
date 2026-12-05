# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Seek-bar pictures in the YouTube window, with a loopback image server."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QImage, QMouseEvent
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QApplication

from luxacris import local_previews, player_log, window_previews
from test_diagnostics import wait_for
from test_youtube_parity import make_youtube


HOST = 'https://i.ytimg.com'
VIDEO = 'abcdefghijk'
CHAPTERS = [{'start': 2, 'end': 8, 'title': 'First'}, {'start': 8, 'end': 16, 'title': 'Second'}]


def sheet(number):
    # A distinct colour in each cell of a non-square grid.
    image = QImage(12, 4, QImage.Format.Format_RGB32)
    for y in range(image.height()):
        for x in range(image.width()):
            image.setPixelColor(x, y, QColor(number * 60, x // 4 * 60, y // 2 * 60))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, 'PNG')
    return bytes(buffer.data())


@pytest.fixture
def server(monkeypatch):
    requests, release = [], threading.Event()
    images = [sheet(1), sheet(2)]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, dict(self.headers)))
            if self.path == '/slow':
                release.wait(5)
            if self.path == '/redirect':
                self.send_response(302)
                self.send_header('Location', '/unexpected')
            else:
                self.send_response(404 if self.path == '/missing' else 200)
            self.send_header('Set-Cookie', 'sheet=fixture; Path=/')
            self.end_headers()
            body = b'unreadable' if self.path == '/bad' else images[int(self.path == '/b')]
            try:
                self.wfile.write(body)
            except OSError:
                pass  # the player cancelled an outgoing video's request

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as http:
        original = QNetworkAccessManager.get

        def get(manager, request):
            copy = QNetworkRequest(request)
            assert copy.url().host() == 'i.ytimg.com'
            copy.setUrl(QUrl(f'http://127.0.0.1:{http.server_port}' + copy.url().path()))
            return original(manager, copy)

        monkeypatch.setattr(QNetworkAccessManager, 'get', get)
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        try:
            yield requests, release
        finally:
            release.set()
            http.shutdown()
            thread.join()


@pytest.fixture
def player(tmp_path, monkeypatch):
    w = make_youtube(tmp_path, monkeypatch)
    w.source = f'https://www.youtube.com/watch?v={VIDEO}'
    w.loaded, w.loading, w.duration = True, False, 16
    w.show()
    QApplication.processEvents()
    w.controls.timer.stop()
    w.controls.setGeometry(w.controls.bar_rect())
    w.controls.show()
    w.seek.setEnabled(True)
    yield w
    w.close()


def metadata(w, *paths):
    board = dict(width=4, height=2, columns=3, rows=2, fps=.75,
                 sheets=[HOST + path for path in paths]) if paths else None
    w._event(dict(event='property-change', name='storyboard',
                  data=dict(video=VIDEO, storyboard=board, chapters=CHAPTERS)))


def hover(w, seconds):
    bar = w.seek
    point = QPointF(bar.inset() + seconds / w.duration * (bar.width() - 2 * bar.inset()), 0)
    QApplication.sendEvent(bar, QMouseEvent(QEvent.Type.MouseMove, point, bar.mapToGlobal(point),
                                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                            Qt.KeyboardModifier.NoModifier))
    return w.browser_preview


def settled(popup):
    assert wait_for(lambda: popup.reply is None, 3000)


def test_hover_shows_time_and_chapter_before_any_image_and_hides_with_bar(player):
    metadata(player)
    bar = player.seek
    point = QPointF(bar.width() / 2, 0)
    event = QMouseEvent(QEvent.Type.MouseMove, point, bar.mapToGlobal(point), Qt.MouseButton.NoButton,
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(bar, event)
    popup = player.browser_preview
    assert popup.isVisible() and popup.stamp.text() == '0:08' and popup.chapter.text() == 'Second'
    assert popup.pixmap is None and popup.network is None
    assert popup.x() < -5000 and popup.geometry().bottom() < bar.mapToGlobal(QPoint()).y()
    assert QApplication.focusWindow() is not popup.windowHandle()
    bar.hide()
    assert not popup.isVisible() and popup.hover is None


def test_tiles_match_the_page_at_cell_row_sheet_and_duration_boundaries(player, server):
    requests, _ = server
    metadata(player, '/a', '/b')
    assert not requests and player.browser_preview.network is None
    # (seconds, sheet, column, row), including an exact end on the next sheet's first frame.
    for seconds, number, column, row in [(0, 1, 0, 0), (1.3, 1, 0, 0), (2, 1, 1, 0),
                                         (4, 1, 0, 1), (7.99, 1, 2, 1), (8, 2, 0, 0),
                                         (16, 2, 2, 1), (4, 1, 0, 1)]:
        popup = hover(player, seconds)
        settled(popup)
        image = popup.pixmap.toImage()
        assert (image.width(), image.height()) == (4, 2)
        assert image.pixelColor(2, 1) == QColor(number * 60, column * 60, row * 60)
    assert [path for path, _ in requests] == ['/a', '/b']
    for _, headers in requests:
        headers = {key.lower(): value for key, value in headers.items()}
        assert headers['accept-language'] == '*' and headers['user-agent'] == 'LuxAcris'
        assert not {'cookie', 'authorization', 'proxy-authorization', 'referer'} & headers.keys()
    metadata(player)
    assert popup.pixmap is None
    metadata(player, '/a', '/b')
    assert popup.pixmap and popup.reply is None  # metadata refreshed for the same video
    assert popup.network.cache() is None and not local_previews.CACHE.exists()
    player.journal.info('Sheet fixture finished')
    journal = (player_log.folder() / 'youtube.log').read_text(encoding='utf-8')
    assert 'Sheet fixture finished' in journal and HOST not in journal


def test_a_stationary_hover_follows_late_metadata_and_the_latest_pointer(player, server):
    requests, release = server
    popup = hover(player, 4)
    assert popup.stamp.text() == '0:04' and not popup.chapter.isVisible()
    metadata(player, '/slow', '/b')
    assert popup.chapter.text() == 'First' and popup.pixmap is None
    assert wait_for(lambda: len(requests) == 1, 3000)
    hover(player, 16)
    release.set()
    settled(popup)
    assert popup.stamp.text() == '0:16' and popup.chapter.text() == 'Second'
    assert popup.pixmap.toImage().pixelColor(0, 0) == QColor(120, 120, 60)
    assert [path for path, _ in requests] == ['/slow', '/b']


def test_a_reply_after_leaving_does_not_show_the_popup(player, server):
    requests, release = server
    metadata(player, '/slow')
    popup = hover(player, 4)
    assert wait_for(lambda: len(requests) == 1, 3000)
    player.seek.hoverLeft.emit()
    release.set()
    settled(popup)
    assert not popup.isVisible()
    assert hover(player, 4).pixmap is not None
    assert [path for path, _ in requests] == ['/slow']


@pytest.mark.parametrize('path', ['/redirect', '/missing', '/bad'])
def test_unavailable_sheets_leave_the_text_and_are_only_requested_once(player, server, path):
    requests, _ = server
    metadata(player, path)
    popup = hover(player, 4)
    settled(popup)
    hover(player, 0)
    hover(player, 4)
    assert popup.reply is None and popup.stamp.text() == '0:04' and popup.chapter.text() == 'First'
    assert popup.pixmap is None and [p for p, _ in requests] == [path]
    assert hover(player, 8).pixmap is None  # beyond the supplied sheet


def test_a_new_open_discards_the_displayed_sheet_and_pending_reply(player, server, monkeypatch):
    requests, release = server
    metadata(player, '/a', '/slow')
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap and popup.sheets[HOST + '/a']
    hover(player, 16)
    assert wait_for(lambda: len(requests) == 2, 3000)
    monkeypatch.setattr(type(player.backend), 'connected', property(lambda _: True))
    player.url.setText('https://www.youtube.com/watch?v=lmnopqrstuv')
    player.open_source()
    assert not popup.isVisible() and popup.pixmap is None and popup.decoded is None
    assert popup.network is popup.reply is None and not popup.sheets
    release.set()
    assert [p for p, _ in requests] == ['/a', '/slow']


def test_a_response_larger_than_the_remaining_memory_budget_stays_text_only(player, server, monkeypatch):
    requests, _ = server
    monkeypatch.setattr(window_previews, 'VIDEO_BYTES', len(sheet(1)) + 1)
    metadata(player, '/a', '/b')
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap
    hover(player, 16)
    settled(popup)
    assert popup.pixmap is None and popup.sheets[HOST + '/b'] is None
    assert hover(player, 4).pixmap and [p for p, _ in requests] == ['/a', '/b']


def test_a_rejected_sheet_address_never_reaches_the_transport(player, server):
    requests, _ = server
    metadata(player, '/a')
    player.storyboard['sheets'][0] = 'https://example.invalid/sheet'
    popup = hover(player, 4)
    assert popup.isVisible() and popup.pixmap is None
    assert popup.network is None and not requests
