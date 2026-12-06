# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube window's seek popup. Only the hovered sheet is requested."""
from PySide6.QtCore import QPoint, QRect, QUrl
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest

from .config import clock_text
from .manifests import environment_proxies
from .preview_popup import PreviewPopup


def _proxy(address):
    route = environment_proxies(address.authority()).get(address.scheme())
    if not route:
        return QNetworkProxy(QNetworkProxy.ProxyType.NoProxy)
    proxy = QUrl(route if '://' in route else 'http://' + route)
    # Qt tunnels through an HTTP proxy. Never substitute a direct connection
    # or send the viewer's credentials for a route the anonymous client cannot use.
    if not proxy.isValid() or proxy.scheme() != 'http' or not proxy.host() or proxy.userInfo():
        return None
    return QNetworkProxy(QNetworkProxy.ProxyType.HttpProxy, proxy.host(), proxy.port(80))


class StoryboardPreview(PreviewPopup):
    def __init__(self, player):
        super().__init__(player)
        self.player = player
        self.hover = None
        self.wanted = None
        self.sheets = {}  # current storyboard URLs: pending reply, obtained bytes, or None after failure
        self.decoded = None  # (URL, natural-size image) for the sheet in use
        self.network = None
        player.seek.hoverMoved.connect(self.moved)
        player.seek.hoverLeft.connect(self.leave)

    def leave(self):
        self.hover = self.wanted = None
        self.hide()
        self.set_pixmap(None)

    def cancel_pending(self):
        self.leave()
        # Withdraw queued requests before aborting transfers that could free a connection.
        for reply in reversed(self.findChildren(QNetworkReply)):
            if reply.isRunning():
                reply.abort()

    def keep_sheets(self, board):
        urls = set(board['sheets']) if board else set()
        for url in self.sheets.keys() - urls:
            entry = self.sheets.pop(url)
            if isinstance(entry, QNetworkReply):
                entry.abort()
        if self.decoded and self.decoded[0] not in urls:
            self.decoded = None
        if self.wanted not in urls:
            self.wanted = None
        if not board and self.network is not None:
            self.network.deleteLater()
            self.network = None

    def moved(self, fraction, point):
        self.hover = fraction, point.x()
        self.refresh()

    def refresh(self):
        if self.hover is None:
            return
        w = self.player
        if not w.loaded or w.duration <= 0:
            self.leave()
            return
        fraction, x = self.hover
        seconds = fraction * w.duration
        at = max(0, min(seconds, w.duration - .001))
        chapter = next((c['title'] for c in w.chapters if c['start'] <= at < c['end']), '')
        picture = QRect(w.video.mapToGlobal(QPoint()), w.video.size())
        self.show_at(picture, w.seek.mapToGlobal(QPoint()).y(), x, clock_text(seconds), chapter,
                     self._tile(w.storyboard, at))

    def _tile(self, board, seconds):
        if not board:
            return None
        columns = board['columns']
        sheet, cell = divmod(int(seconds * board['fps']), columns * board['rows'])
        if sheet >= len(board['sheets']):
            self.wanted = None
            return None
        url = board['sheets'][sheet]
        entry = self.sheets.get(url)
        if entry is None and self.wanted != url:
            entry = self.sheets[url] = self._request(url)
        self.wanted = url
        if entry is None or isinstance(entry, QNetworkReply):
            return None
        if self.decoded is None or self.decoded[0] != url:
            image = QImage.fromData(entry)
            if image.isNull():
                self.sheets[url] = None
                return None
            self.decoded = url, image
        image = self.decoded[1]
        row, column = divmod(cell, columns)
        width, height = board['width'], board['height']
        rect = QRect(column * width, row * height, width, height)
        return QPixmap.fromImage(image.copy(rect)) if image.rect().contains(rect) else None

    def _request(self, url):
        address = QUrl(url)  # storyboard() validates each sheet URL when reading the video metadata
        proxy = _proxy(address)
        if proxy is None:
            return None
        if self.network is None:
            self.network = QNetworkAccessManager(self)
        self.network.setProxy(proxy)
        request = QNetworkRequest(address)
        attr = QNetworkRequest.Attribute
        request.setAttribute(attr.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        for setting in (attr.CookieLoadControlAttribute, attr.CookieSaveControlAttribute):
            request.setAttribute(setting, QNetworkRequest.LoadControl.Manual.value)
        request.setRawHeader(b'Accept-Language', b'*')
        request.setRawHeader(b'User-Agent', b'LuxAcris')
        request.setTransferTimeout(QNetworkRequest.DefaultTransferTimeout)
        reply = self.network.get(request)

        def finished():
            reply.deleteLater()
            if self.sheets.get(url) is reply:
                data = None
                if (reply.error() == QNetworkReply.NetworkError.NoError
                        and reply.attribute(attr.HttpStatusCodeAttribute) == 200):
                    data = reply.readAll()
                self.sheets[url] = data or None
                if self.wanted == url:
                    self.refresh()

        reply.finished.connect(finished)
        return reply
