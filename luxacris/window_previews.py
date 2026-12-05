# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube window's seek popup. Only the hovered sheet is requested."""
from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, QSize, QUrl
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest

from .config import clock_text
from .preview_popup import PreviewPopup
from .storyboards import sheet_url


# Keep all encoded sheets within Qt's allocation budget for one image (its default
# is 256 MiB). Only the sheet in use is decoded.
VIDEO_BYTES = (QImageReader.allocationLimit() or 256) * 1024 * 1024


class StoryboardPreview(PreviewPopup):
    def __init__(self, player):
        super().__init__(player)
        self.player = player
        self.hover = None
        self.sheets = {}
        self.decoded = None
        self.network = None
        self.reply = None
        player.seek.hoverMoved.connect(self.moved)
        player.seek.hoverLeft.connect(self.leave)

    def leave(self):
        self.hover = None
        self.hide()

    def clear_sheets(self):
        self.leave()
        self.sheets.clear()
        self.decoded = None
        self.set_pixmap(None)
        self.chapter.clear()
        self.stamp.clear()
        if self.network is not None:
            reply, self.reply = self.reply, None
            if reply is not None:
                reply.abort()
            self.network.deleteLater()
            self.network = None

    def moved(self, fraction, point):
        self.hover = fraction, point.x()
        self.refresh()

    def refresh(self):
        if self.hover is None:
            return
        w = self.player
        if not w.loaded or w.loading or w.duration <= 0 or not w.seek.isVisible():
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
        columns, rows = board['columns'], board['rows']
        sheet, cell = divmod(int(seconds * board['fps']), columns * rows)
        if sheet >= len(board['sheets']):
            return None
        url = board['sheets'][sheet]
        if url not in self.sheets and self.reply is None:
            self._request(url)
        data = self.sheets.get(url)
        if not data:
            return None
        width, height = board['width'], board['height']
        size = QSize(width * columns, height * rows)
        if self.decoded is None or self.decoded[:2] != (url, size):
            buffer = QBuffer()
            buffer.setData(data)
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
            reader.setScaledSize(size)
            if bytes(reader.format()) not in (b'jpeg', b'png', b'webp') or (image := reader.read()).isNull():
                self.sheets[url] = None
                return None
            self.decoded = url, size, image
        row, column = divmod(cell, columns)
        return QPixmap.fromImage(self.decoded[2].copy(column * width, row * height, width, height))

    def _request(self, url):
        self.sheets[url] = None  # pending or unavailable: either way, ask only once
        address = QUrl(url)
        if not address.isValid() or not sheet_url(url) or not sheet_url(address.toString()):
            return
        remaining = VIDEO_BYTES - sum(len(data) for data in self.sheets.values() if data)
        if remaining <= 0:
            return
        if self.network is None:
            self.network = QNetworkAccessManager(self)
            self.network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        request = QNetworkRequest(address)
        attr = QNetworkRequest.Attribute
        request.setAttribute(attr.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        for setting in (attr.CookieLoadControlAttribute, attr.CookieSaveControlAttribute,
                        attr.AuthenticationReuseAttribute):
            request.setAttribute(setting, QNetworkRequest.LoadControl.Manual.value)
        request.setRawHeader(b'Accept-Language', b'*')
        request.setRawHeader(b'User-Agent', b'LuxAcris')
        request.setRawHeader(b'Accept-Encoding', b'identity')
        request.setTransferTimeout(QNetworkRequest.DefaultTransferTimeout)
        reply = self.reply = self.network.get(request)
        reply.setReadBufferSize(remaining + 1)
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > remaining else None)

        def finished():
            reply.deleteLater()
            if self.reply is not reply:
                return
            self.reply = None
            if (reply.error() == QNetworkReply.NetworkError.NoError
                    and reply.attribute(attr.HttpStatusCodeAttribute) == 200 and reply.bytesAvailable() <= remaining):
                self.sheets[url] = reply.readAll()
            self.refresh()  # the pointer may now be on a different tile, or off the bar

        reply.finished.connect(finished)
