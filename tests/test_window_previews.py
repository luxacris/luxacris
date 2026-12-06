# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Seek-bar pictures in the YouTube window, with a loopback image server."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QImage, QMouseEvent
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication

from luxacris import local_previews, player_log, window_previews
from luxacris.browser_bridge import BrowserBridge
from test_diagnostics import wait_for
from test_youtube_parity import make_youtube


HOST = 'https://i.ytimg.com'
VIDEO = 'abcdefghijk'
CHAPTERS = [{'start': 2, 'end': 8, 'title': 'First'}, {'start': 8, 'end': 16, 'title': 'Second'}]


def sheet(number, width=12, height=4):
    # A distinct colour in each cell of a non-square grid.
    image = QImage(width, height, QImage.Format.Format_RGB32)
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
    images = {'/a': sheet(1), '/b': sheet(2), '/short': sheet(3, 8, 2)}
    for key in ('http_proxy', 'https_proxy', 'no_proxy'):
        monkeypatch.delenv(key, raising=False)
        monkeypatch.delenv(key.upper(), raising=False)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, dict(self.headers)))
            path = urlsplit(self.path).path
            if path == '/slow':
                release.wait()
            if path == '/proxy-auth':
                self.send_response(407)
                self.send_header('Proxy-Authenticate', 'Basic realm="preview"')
            elif path == '/flaky' and sum(p == path for p, _ in requests) == 1:
                self.send_response(503)
            elif path == '/redirect':
                self.send_response(302)
                self.send_header('Location', '/unexpected')
            else:
                self.send_response(404 if self.path == '/missing' else 200)
            self.send_header('Set-Cookie', 'sheet=fixture; Path=/')
            self.end_headers()
            body = b'unreadable' if path == '/bad' else images.get(path, images['/a'])
            try:
                self.wfile.write(body)
            except OSError:
                pass  # the player cancelled an outgoing video's request

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as http:
        class LoopbackManager(QNetworkAccessManager):
            def get(self, request):
                copy = QNetworkRequest(request)
                url = copy.url()
                assert url.host() == 'i.ytimg.com'
                url.setScheme('http')
                if self.proxy().type() == QNetworkProxy.ProxyType.HttpProxy:
                    assert (self.proxy().hostName(), self.proxy().port()) == ('127.0.0.1', http.server_port)
                    url.setHost('preview.invalid')  # the loopback proxy answers this request itself
                else:
                    assert self.proxy().type() == QNetworkProxy.ProxyType.NoProxy
                    url.setHost('127.0.0.1')
                    url.setPort(http.server_port)
                copy.setUrl(url)
                return super().get(copy)

        monkeypatch.setattr(window_previews, 'QNetworkAccessManager', LoopbackManager)
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        try:
            yield requests, release, http.server_port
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
    assert wait_for(lambda: not any(isinstance(v, QNetworkReply) for v in popup.sheets.values()), 3000)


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
    assert popup.x() == bar.mapToGlobal(point.toPoint()).x() - popup.width() // 2
    assert popup.x() < -5000 and popup.geometry().bottom() < bar.mapToGlobal(QPoint()).y()
    assert QApplication.focusWindow() is not popup.windowHandle()
    hover(player, 4)
    assert popup.x() == bar.mapToGlobal(QPoint(bar._x(.25), 0)).x() - popup.width() // 2
    bar.hide()
    assert not popup.isVisible() and popup.hover is None


def test_tiles_match_the_page_at_cell_row_sheet_and_duration_boundaries(player, server):
    requests, _, _ = server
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
    assert popup.network.cache() is None and not local_previews.CACHE.exists()
    player.journal.info('Sheet fixture finished')
    journal = (player_log.folder() / 'youtube.log').read_text(encoding='utf-8')
    assert 'Sheet fixture finished' in journal and HOST not in journal


def test_a_stationary_hover_follows_late_metadata_and_the_latest_pointer(player, server):
    requests, release, _ = server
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
    requests, release, _ = server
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
def test_unavailable_sheets_leave_the_text_without_retrying_on_the_same_sheet(player, server, path):
    requests, _, _ = server
    metadata(player, path)
    popup = hover(player, 4)
    settled(popup)
    hover(player, 0)
    hover(player, 4)
    assert popup.stamp.text() == '0:04' and popup.chapter.text() == 'First'
    assert popup.pixmap is None and [p for p, _ in requests] == [path]
    assert hover(player, 8).pixmap is None  # beyond the supplied sheet


def test_a_new_open_discards_the_displayed_sheet_and_pending_reply(player, server, monkeypatch):
    requests, release, _ = server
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
    assert player.storyboard is None and popup.network is None and not popup.sheets
    release.set()
    assert [p for p, _ in requests] == ['/a', '/slow']


def test_the_last_sheet_holds_only_its_own_tiles(player, server):
    requests, _, _ = server
    metadata(player, '/a', '/short')          # 6 tiles a sheet at .75 per second: 16 s = 12 tiles
    popup = hover(player, 9.5)                # tile 7: the short sheet's second tile (column 1, row 0)
    settled(popup)
    image = popup.pixmap.toImage()
    assert (image.width(), image.height()) == (4, 2)
    assert [image.pixelColor(x, y) for x in range(4) for y in range(2)] == [QColor(180, 60, 0)] * 8
    assert [path for path, _ in requests] == ['/short']
    for seconds in (11, 12):  # missing column, then missing row
        assert hover(player, seconds).pixmap is None and popup.isVisible()


def test_a_sheet_that_failed_once_is_asked_again_when_the_pointer_comes_back(player, server):
    requests, _, _ = server
    metadata(player, '/flaky', '/b')
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap is None
    settled(hover(player, 12))
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap is not None and [p for p, _ in requests] == ['/flaky', '/b', '/flaky']


def test_a_quality_reload_of_the_same_video_keeps_its_sheets(player, server, monkeypatch):
    requests, _, _ = server
    metadata(player, '/a')
    settled(hover(player, 4))
    monkeypatch.setattr(type(player.backend), 'connected', property(lambda _: True))
    player.url.setText(player.source)
    player.open_source(resume=True)
    player.loaded, player.loading = True, False
    player.seek.setEnabled(True)
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap is not None and [p for p, _ in requests] == ['/a']


def test_hover_on_reachable_sheet_is_not_waiting_for_a_previous_sheet(player, server):
    requests, release, _ = server
    metadata(player, '/slow', '/b')
    popup = hover(player, 4)
    assert wait_for(lambda: len(requests) == 1, 3000)
    hover(player, 16)
    before_release = wait_for(lambda: popup.pixmap is not None, 3000)
    paths_before_release = [path for path, _ in requests]
    release.set()
    settled(popup)
    assert popup.pixmap and [path for path, _ in requests] == ['/slow', '/b']
    assert (before_release, paths_before_release) == (True, ['/slow', '/b'])
    assert popup.pixmap.toImage().pixelColor(0, 0) == QColor(120, 120, 60)
    hover(player, 4)
    assert popup.pixmap.toImage().pixelColor(0, 0) == QColor(60, 0, 60)
    assert [path for path, _ in requests] == ['/slow', '/b']


def test_drag_and_close_stop_the_preview(player, server):
    requests, release, _ = server
    metadata(player, '/a', '/slow')
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap
    hover(player, 16)
    assert wait_for(lambda: len(requests) == 2, 3000)
    bar = player.seek
    point = QPointF(bar.width() / 2, 0)
    mouse = QMouseEvent(QEvent.Type.MouseButtonPress, point, bar.mapToGlobal(point),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(bar, mouse)
    assert bar.isSliderDown() and not popup.isVisible() and popup.hover is None
    mouse = QMouseEvent(QEvent.Type.MouseButtonRelease, point, bar.mapToGlobal(point),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(bar, mouse)
    hover(player, 16)
    assert popup.isVisible()
    player.close()
    release.set()
    settled(popup)
    assert not popup.isVisible() and not player.isVisible()


def test_a_signed_query_reaches_the_image_server(player, server):
    requests, _, _ = server
    metadata(player, '/a?sigh=fixture%2Fsignature')
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap and [path for path, _ in requests] == ['/a?sigh=fixture%2Fsignature']


def test_replacing_metadata_keeps_only_sheets_still_in_the_storyboard(player, server):
    requests, release, _ = server
    metadata(player, '/a', '/b', '/slow')
    popup = hover(player, 4)
    settled(popup)
    player.duration = 24
    hover(player, 12)
    settled(popup)
    hover(player, 22)
    assert wait_for(lambda: len(requests) == 3, 3000)
    pending = popup.sheets[HOST + '/slow']
    player.seek.hoverLeft.emit()
    metadata(player, '/a')
    assert pending.isFinished() and pending.error() == QNetworkReply.NetworkError.OperationCanceledError
    release.set()
    assert set(popup.sheets) == {HOST + '/a'} and popup.decoded is None
    assert hover(player, 4).pixmap and [path for path, _ in requests] == ['/a', '/b', '/slow']


def test_a_pending_browser_open_dismisses_the_previous_preview(player, server, monkeypatch):
    metadata(player, '/a')
    popup = hover(player, 4)
    settled(popup)
    assert popup.isVisible() and popup.pixmap
    bridge = player.browser_bridge = BrowserBridge(player, name='luxacris-test-' + str(id(player)))
    monkeypatch.setattr(type(player.backend), 'connected', property(lambda _: False))
    bridge.handle({'action': 'open', 'mode': 'detached', 'url': 'https://youtu.be/lmnopqrstuv'})
    assert bridge.pending_open and player.loading and not player.seek.isEnabled()
    assert not popup.isVisible() and not popup.sheets and player.storyboard is None


@pytest.mark.parametrize('variable', ['http_proxy', 'https_proxy'])
def test_previews_use_the_environment_proxy_and_its_bypass_list(player, server, monkeypatch, variable):
    requests, _, port = server
    monkeypatch.setenv(variable, f'http://127.0.0.1:{port}')
    metadata(player, '/a', '/b')
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap
    monkeypatch.setenv('no_proxy', '.ytimg.com')
    hover(player, 12)
    settled(popup)
    assert popup.pixmap and [path for path, _ in requests] == ['http://preview.invalid/a', '/b']


def test_a_proxy_requiring_credentials_leaves_the_time_and_chapter(player, server, monkeypatch):
    requests, _, port = server
    monkeypatch.setenv('https_proxy', f'http://127.0.0.1:{port}')
    metadata(player, '/proxy-auth', '/b')
    popup = hover(player, 4)
    settled(popup)
    assert [path for path, _ in requests] == ['http://preview.invalid/proxy-auth']
    assert 'proxy-authorization' not in {k.lower() for k in requests[0][1]}
    assert popup.isVisible() and popup.pixmap is None
    monkeypatch.setenv('https_proxy', f'http://viewer@127.0.0.1:{port}')
    hover(player, 12)
    settled(popup)
    assert popup.pixmap is None and popup.stamp.text() == '0:12' and popup.chapter.text() == 'Second'
    assert len(requests) == 1


def test_reentering_the_bar_retries_an_interrupted_sheet(player, server):
    requests, release, _ = server
    metadata(player, '/slow')
    popup = hover(player, 4)
    assert wait_for(lambda: len(requests) == 1, 3000)
    reply = popup.sheets[HOST + '/slow']
    assert reply.request().transferTimeout() == QNetworkRequest.DefaultTransferTimeout
    reply.abort()
    settled(popup)
    assert popup.pixmap is None
    release.set()
    player.seek.hoverLeft.emit()
    hover(player, 4)
    settled(popup)
    assert popup.pixmap and [path for path, _ in requests] == ['/slow', '/slow']


def test_an_https_proxy_is_never_contacted_over_plain_http(player, server, monkeypatch):
    requests, _, port = server
    monkeypatch.setenv('https_proxy', f'https://127.0.0.1:{port}')
    metadata(player, '/a')
    popup = hover(player, 4)
    settled(popup)
    assert popup.isVisible() and popup.pixmap is None and popup.network is None and not requests
    monkeypatch.setenv('https_proxy', f'http://127.0.0.1:{port}')
    player.seek.hoverLeft.emit()
    settled(hover(player, 4))
    assert popup.pixmap and [path for path, _ in requests] == ['http://preview.invalid/a']


def test_a_storyboard_that_comes_back_is_asked_for_under_a_still_pointer(player, server):
    requests, _, _ = server
    metadata(player, '/a')
    popup = hover(player, 4)
    settled(popup)
    metadata(player)
    assert popup.pixmap is None and not popup.sheets
    metadata(player, '/a')
    settled(popup)
    assert popup.pixmap and [path for path, _ in requests] == ['/a', '/a']


def test_returning_from_beyond_the_last_sheet_retries_a_failed_tile(player, server):
    requests, _, _ = server
    metadata(player, '/flaky')
    popup = hover(player, 4)
    settled(popup)
    assert popup.pixmap is None
    hover(player, 12)
    assert popup.pixmap is None and popup.stamp.text() == '0:12'
    hover(player, 4)
    settled(popup)
    assert popup.pixmap and [path for path, _ in requests] == ['/flaky', '/flaky']


def test_a_loaded_video_without_duration_has_no_hover_picture(player, server):
    requests, _, _ = server
    metadata(player, '/a')
    player.duration = 0
    player.seek.hoverMoved.emit(.25, player.seek.mapToGlobal(QPoint()))
    popup = player.browser_preview
    settled(popup)
    assert not popup.isVisible() and popup.pixmap is None and not requests
    player.duration = 16
    settled(hover(player, 4))
    assert popup.pixmap and [path for path, _ in requests] == ['/a']


def test_return_to_a_private_page_cancels_queued_transfers_and_keeps_received_sheets(player, server, monkeypatch):
    requests, release, _ = server
    bridge = player.browser_bridge = BrowserBridge(player, name='luxacris-test-' + str(id(player)))
    monkeypatch.setattr(type(player.backend), 'connected', property(lambda _: True))
    bridge.handle({'action': 'open', 'history': 'off', 'url': 'https://youtu.be/' + VIDEO})
    player.loaded, player.loading, player.duration = True, False, 64
    player.controls.timer.stop()
    player.controls.setGeometry(player.controls.bar_rect())
    player.controls.show()
    player.seek.setEnabled(True)
    assert player.youtube_resume.video is None
    metadata(player, '/a', '/flaky', *(f'/slow?sheet={i}' for i in range(6)))
    popup = hover(player, 4)
    settled(popup)
    obtained = popup.sheets[HOST + '/a']
    settled(hover(player, 12))  # the first request for this sheet fails
    for i in range(6):
        hover(player, 20 + i * 8)
    assert wait_for(lambda: len(requests) == 8, 3000)  # one success, one failure, six connections held
    hover(player, 12)  # the new request for an earlier sheet is queued last
    pending = [entry for entry in popup.sheets.values() if isinstance(entry, QNetworkReply)]
    assert len(pending) == 7
    before = [path for path, _ in requests]
    bridge.handle({'action': 'release', 'video': VIDEO})
    assert player._parked and not popup.isVisible()
    assert all(reply.error() == QNetworkReply.NetworkError.OperationCanceledError for reply in pending)
    release.set()
    settled(popup)
    assert [path for path, _ in requests] == before and popup.sheets[HOST + '/a'] == obtained
