# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The seek-bar hover popup: time, chapter title and, once ready, a thumbnail.

The layout is the browser extension's (edge-extension/seek-preview.js): at most
192 px wide, centred on the pointer, clamped to the player with an 8 px margin,
12 px above the seek bar. Like the controls it is an owned tool window, since
Qt children cannot draw over mpv's GPU picture; it never activates, takes
focus or receives input. Its place comes only from the player's geometry, so
it stays wherever the player is (tests keep players off-screen).
"""
from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from . import design_tokens as T
from .player_ui import time_font

WIDTH, MIN_WIDTH = 192, 80
MARGIN, GAP = 8, 12
RADIUS = 8


def popup_width(player_width):
    return int(min(WIDTH, max(MIN_WIDTH, player_width - 24)))


def popup_position(player: QRect, bar_top: int, x: int, width: int, height: int) -> QPoint:
    """Top-left (global) of a ``width`` x ``height`` popup centred on ``x``,
    inside ``player`` and ``GAP`` above ``bar_top``."""
    left = max(player.left() + MARGIN, min(player.left() + player.width() - width - MARGIN, x - width // 2))
    return QPoint(left, bar_top - GAP - height)


class PreviewPopup(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.frame = QFrame()
        self.frame.setObjectName('preview')
        self.frame.setStyleSheet(f'QFrame#preview {{ background: {T.SURFACE_RAISED}; border-radius: {RADIUS}px; }}'
                                 f'QLabel {{ color: {T.TEXT_PRIMARY}; font: 600 13px "{T.FONT_FAMILY}", "{T.FONT_FALLBACK}"; '
                                 'background: transparent; }')
        outer.addWidget(self.frame)
        rows = QVBoxLayout(self.frame)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.hide()
        self.chapter = QLabel()
        self.chapter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chapter.setContentsMargins(8, 8, 8, 0)
        self.chapter.setTextFormat(Qt.TextFormat.PlainText)
        self.chapter.hide()
        self.stamp = QLabel()
        self.stamp.setFont(time_font())
        self.stamp.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stamp.setContentsMargins(6, 6, 6, 6)
        for widget in (self.picture, self.chapter, self.stamp):
            rows.addWidget(widget)
        self.pixmap = None

    def set_pixmap(self, pixmap, width=None):
        """The thumbnail (None hides it); scaled to the popup's width, crisp at
        the screen's pixel ratio."""
        self.pixmap = pixmap if pixmap is not None and not pixmap.isNull() else None
        if self.pixmap is None:
            self.picture.hide()
            self.picture.clear()
            return
        width = width or self.minimumWidth() or WIDTH
        ratio = self.devicePixelRatioF() or 1.0
        height = max(1, round(width * self.pixmap.height() / max(1, self.pixmap.width())))
        scaled = self.pixmap.scaled(round(width * ratio), round(height * ratio),
                                    Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        # The popup's rounded top corners clip the picture (the frame cannot).
        rounded = QPixmap(scaled.size())
        rounded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, scaled.width(), scaled.height() + 2 * RADIUS * ratio),
                            RADIUS * ratio, RADIUS * ratio)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, scaled)
        painter.end()
        rounded.setDevicePixelRatio(ratio)
        self.picture.setPixmap(rounded)
        self.picture.setFixedSize(width, height)
        self.picture.show()

    def show_at(self, player: QRect, bar_top: int, x: int, time_text: str, chapter: str = '', pixmap=None):
        """Show (or move) the popup for the pointer at global ``x``; ``player`` is
        the player's global rectangle and ``bar_top`` the seek bar's global top."""
        width = popup_width(player.width())
        self.setFixedWidth(width)
        self.stamp.setText(time_text)
        self.chapter.ensurePolished()       # the style sheet's font decides the elision
        metrics = self.chapter.fontMetrics()
        self.chapter.setText(metrics.elidedText(chapter or '', Qt.TextElideMode.ElideRight, width - 16))
        self.chapter.setVisible(bool(chapter))
        if pixmap is not self.pixmap or (pixmap is not None and self.picture.width() != width):
            self.set_pixmap(pixmap, width)
        self.layout().activate()
        self.frame.layout().activate()
        height = self.sizeHint().height()
        self.setFixedHeight(height)
        self.move(popup_position(player, bar_top, x, width, height))
        if not self.isVisible():
            self.show()
