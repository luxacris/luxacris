# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The persistent player log: %LOCALAPPDATA%\\LuxAcris\\Logs\\<name>.log.

The Playback log window shows only the running session; when mpv or the player dies, that
text dies with it. This file keeps mpv's warnings and errors, mpv starts and exits, renderer
restarts and the browser handoffs, so the next crash leaves evidence.
It rotates by size: at most MAX_BYTES per file and
BACKUPS older files (three files of 2 MB). Lines are scrubbed: web addresses become the
ordinary YouTube video id or `<url>`, and the user's profile folder becomes %USERPROFILE% (with either
slash: Qt dialogs give forward slashes, and mpv echoes them), and the values of Cookie,
Authorization and Proxy-Authorization headers and of the request headers the user typed (``hide``)
become `<hidden>`. Local file names are kept: which file played is part of what a crash report
needs. For a private browser source the journal replaces its heading and outside text before
anything is written. Fixed player events and overlay positions remain available.
The browser player's in-page window keeps its own file there, overlay.log (`write_line`,
attached_overlay.trace_path), scrubbed and rotated the same way.
LUXACRIS_LOG_DIR moves the folder (tests point it at a temporary one).
"""
import functools
import logging
import logging.handlers
import os
from pathlib import Path
import re

from . import app_ids

MAX_BYTES = 2 * 1024 * 1024
BACKUPS = 2

# An address: a scheme (a letter, then letters, digits, + . -), :// and what follows up to a space or
# a quote. Found from each '://' backwards (`_addresses`): a regex tried from every letter of a long
# word scans that word again from each (seconds for an mpv log of the test pack).
_SCHEME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-')
_URL_REST = re.compile(r"[^\s'\"<>]+")
# A yt-dlp search (ytsearch:, ytsearch5:, ytsearchall:, ytsearchdate:, scsearch:, gvsearch:…, with
# or without mpv's ytdl://): its query is what was looked for, so it goes to the line's end, or to
# its quote's last match on the line when it is quoted (`_searches`). Found from each "search…:"
# backwards over the key's letters, so a long word is not scanned again from each letter.
_SEARCH = re.compile(r'search(?:date)?(?:[1-9][0-9]*|all)?:')
_SEARCH_SCHEME = 'ytdl://'
# yt-dlp's search extractor names the query as its ID: "[youtube:search] our wedding: no results"
# keeps the extractor and the message, the query as <search> (`ids_to_colon`).
_SEARCH_EXTRACTOR = re.compile(r'\[[A-Za-z0-9:_.-]*(?i:search)[A-Za-z0-9:_.-]*\] +')
_EXTRACTING_URL = 'Extracting URL: '
# A secret header's value wherever a line shows one (Cookie: …, authorization=…).
_SECRET = re.compile(r'\b((?:set-)?cookie|authorization|proxy-authorization)(\s*[:=]\s*)[^\r\n]+', re.I)
_loggers = {}
_files = {}         # path -> the handler of a file of its own (write_line)
_hidden = set()


def hide(values):
    """Strings ``scrub`` writes as <hidden> from now on: the request headers' values
    (local_addresses), which are the user's and can hold a token. Values under 4 characters are
    left: they would hide ordinary words."""
    for value in values:
        value = str(value or '').strip()
        if len(value) >= 4:
            _hidden.add(value)


def folder():
    base = os.environ.get('LUXACRIS_LOG_DIR')
    if base:
        return Path(base)
    return app_ids.local_data() / 'Logs'


def open_folder():
    """Show the log folder in Explorer (the Playback log's Open log folder), made first if it is
    not there yet. Tests replace this: Explorer would come to the front."""
    path = folder()
    path.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        os.startfile(str(path))
    else:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    return path


def _addresses(text):
    """`text` with each address as `_url` writes it: the scheme starts at the first ASCII letter of
    the run of scheme characters before '://' ('403.https://…' and '2https://…' are addresses from
    the 'h'; 'redirect-https://…' from the 'r')."""
    out, at, find = [], 0, text.find('://')
    while find >= 0:
        begin = find
        while begin > at and text[begin - 1] in _SCHEME_CHARS:
            begin -= 1
        while begin < find and not (text[begin].isascii() and text[begin].isalpha()):
            begin += 1
        rest = _URL_REST.match(text, find + 3)
        if begin < find and rest:
            out += [text[at:begin], _url(text[begin:rest.end()])]
            at = rest.end()
        find = text.find('://', max(at, find + 3))
    return ''.join(out) + text[at:]


def _searches(text):
    """`text` with each yt-dlp search (`_SEARCH`) as `<search>`: from its key (lower-case letters
    before "search", after no letter, digit or _.+- of a word) or mpv's ytdl:// before it, to the
    line's end, or to the last of its opening quote on the line."""
    out, at = [], 0
    for match in _SEARCH.finditer(text):
        if match.start() < at:
            continue
        begin = match.start()
        while begin > at and 'a' <= text[begin - 1] <= 'z':
            begin -= 1
        if begin == match.start():
            continue
        if text.startswith(_SEARCH_SCHEME, begin - len(_SEARCH_SCHEME)) and begin - len(_SEARCH_SCHEME) >= at:
            begin -= len(_SEARCH_SCHEME)
        before = text[begin - 1] if begin > 0 else '\0'
        if before.isascii() and (before.isalnum() or before in '_.+-'):
            continue
        end = len(text)
        for stop in '\r\n':
            found = text.find(stop, match.end())
            if 0 <= found < end:
                end = found
        if before in '"\'':
            quote = text.rfind(before, match.end(), end)
            if quote >= 0:
                end = quote
        out += [text[at:begin], '<search>']
        at = end
    return ''.join(out) + text[at:]


def ids_to_colon(text, at, token):
    """`text` with the ID after each match of `at` (yt-dlp's "[extractor] ID: message") as
    `token`: the ID runs to the first ": " after it on its line (a colon without a space, as in
    "10:30", is part of it); it starts with no space or colon and is not yt-dlp's
    "Extracting URL: <url>". The extractor keeps one
    space after it; one that begins right after a blanked ID ("ERROR: [x] <id>: [y] ID:") counts.
    Each ": " and line end is looked up once from where the last one was, so a line of many
    extractors costs one pass."""
    out, at_end, colon, line_end = [], 0, -1, -1
    for match in at.finditer(text):
        start, bracket = match.end(), match.start() + match.group(0).index('[')
        if bracket < at_end or start >= len(text) or text[start].isspace() or text[start] == ':':
            continue
        if colon < start:
            colon = text.find(': ', start)
            if colon < 0:
                break
        if line_end < start:
            line_end = text.find('\n', start)
            if line_end < 0:
                line_end = len(text)
        if colon > line_end or text.startswith(_EXTRACTING_URL, start):
            continue
        begin = max(at_end, match.start())
        head = text[begin:start]
        out += [text[at_end:begin], head[:head.index('] ') + 2], token, ': ']
        at_end = colon + 2
    return ''.join(out) + text[at_end:]


def _url(text):
    from .browser_protocol import youtube_id
    try:
        video = youtube_id(text)
    except ValueError:
        video = None
    return f'<youtube {video}>' if video else '<url>'


@functools.lru_cache(maxsize=16)
def path_forms(path):
    """The folder as given, in its long form and in its 8.3 short form ('C:\\Users\\JOHNSM~1'):
    Windows hands out either (TEMP is often the short one), and both name the user."""
    forms = {str(path)}
    if os.name == 'nt' and path:
        import ctypes
        kernel32 = ctypes.WinDLL('kernel32')
        for convert in (kernel32.GetShortPathNameW, kernel32.GetLongPathNameW):
            buffer = ctypes.create_unicode_buffer(1024)
            length = convert(str(path), buffer, 1024)
            if 0 < length < 1024:
                forms.add(buffer.value)
    return tuple(sorted((f.rstrip('\\/') for f in forms if f and len(f) > 3), key=len, reverse=True))


def replace_folder(text, folder, token):
    """`text` with every form of `folder` (path_forms, either slash, any case) as `token`."""
    for form in path_forms(folder):
        parts = [re.escape(part) for part in re.split(r'[\\/]+', form)]
        text = re.sub(r'[\\/]+'.join(parts) + r'(?=[\\/]|\b|$)', token, text, flags=re.I)
    return text


def scrub(text):
    """A log line without addresses (they can carry account or session parameters), yt-dlp
    searches (what was looked for) or the user's name in paths (the profile folder in its long and
    its 8.3 short form)."""
    for value in sorted(_hidden, key=len, reverse=True):
        text = text.replace(value, '<hidden>')
    text = _SECRET.sub(lambda m: m.group(1) + m.group(2) + '<hidden>', text)
    text = _addresses(ids_to_colon(_searches(text), _SEARCH_EXTRACTOR, '<search>'))
    home = os.environ.get('USERPROFILE') or str(Path.home())
    if home and len(home) > 3:
        text = replace_folder(text, home, '%USERPROFILE%')
    return text


HIDDEN = 'Playback details <hidden>'


class PlaybackJournal:
    """The browser source whose identity must stay out of logs and saved positions."""
    def __init__(self, name):
        self.logger = get(name)
        self.crash_marker = os.environ.pop('LUXACRIS_CRASH_LOG_MARKER', None) if name == 'youtube' else None
        self.private_video = None
        self.crash_private = False

    def select(self, private_video):
        self.private_video = private_video
        if private_video:
            self.crash_span(True)

    def crash_span(self, private):
        # Enter before a private source can produce stderr. Leave only when mpv can
        # actually receive the ordinary load, after the outgoing private file is idle.
        if private != self.crash_private and self.crash_marker:
            # The launcher's reader can go away while its player continues.
            import sys
            if sys.stderr is not None:
                try:
                    sys.stderr.flush()
                except (OSError, ValueError):
                    pass    # the stream was closed; fd 2 may still have the launcher
            try:
                os.write(2, self.crash_marker.encode('ascii'))
            except OSError:
                self.crash_marker = None
        self.crash_private = private

    def text(self, message, hidden=HIDDEN):
        return hidden if self.private_video else message

    def info(self, message, *, hidden=HIDDEN):
        self.logger.info(self.text(message, hidden))

    def event(self, summary):
        """A player event made solely from fixed labels and numeric values."""
        self.logger.info(summary)


def get(name):
    """The logger for one player ('youtube', 'local'). A folder that cannot be written leaves
    it without a handler: logging must never stop playback."""
    if name in _loggers:
        return _loggers[name]
    log = logging.getLogger(f'luxacris.player.{name}')
    log.setLevel(logging.INFO)
    log.propagate = False
    try:
        path = folder()
        path.mkdir(parents=True, exist_ok=True)
        log.addHandler(_handler(path / f'{name}.log'))
    except OSError:
        pass
    _loggers[name] = log
    return log


class _SharedRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """A RotatingFileHandler for a file other processes may hold open (two windows of one player write
    one log; the pid in each line tells them apart). Windows refuses to rename a file that is open
    elsewhere: then this process keeps appending to it and tries the rotation again after another
    quarter of MAX_BYTES, instead of losing every later line to a rotation that fails each time."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._deferred = 0          # size the file must reach before the next try (0: none failed)

    def shouldRollover(self, record):
        if self._deferred and self.stream is not None and self.stream.tell() < self._deferred:
            return False
        return super().shouldRollover(record)

    def doRollover(self):
        try:
            super().doRollover()
        except OSError:
            if self.stream is None:
                self.stream = self._open()          # the same file, appended to
            self._deferred = self.stream.tell() + self.maxBytes // 4
        else:
            self._deferred = 0


def _handler(path):
    handler = _SharedRotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                         encoding='utf-8', delay=True)
    handler.setFormatter(logging.Formatter(f'%(asctime)s.%(msecs)03d [{os.getpid()}] %(message)s',
                                           '%Y-%m-%d %H:%M:%S'))
    return handler


def write_line(path, line):
    """One line, scrubbed, into the log file at `path`, with a time like the players' logs and their
    limits (MAX_BYTES, BACKUPS older files): the browser player's in-page window log
    (attached_overlay.trace_path). A file that cannot be written is skipped: it must never stop
    playback."""
    path = Path(path)
    key = os.path.normcase(os.path.abspath(path))
    try:
        handler = _files.get(key)
        if handler is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = _files[key] = _handler(path)
        handler.handle(logging.makeLogRecord({'msg': scrub(str(line)), 'levelno': logging.INFO,
                                              'levelname': 'INFO'}))
    except OSError:
        pass


def close():
    """Release the files (tests remove their folders)."""
    for log in _loggers.values():
        for handler in list(log.handlers):
            handler.close()
            log.removeHandler(handler)
    _loggers.clear()
    for handler in _files.values():
        handler.close()
    _files.clear()
