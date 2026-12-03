# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Opt-in YouTube sign-in for yt-dlp.

When the user turns on "Use my browser sign-in" in the browser menu, the
extension sends that browser's youtube.com cookies with each open. yt-dlp then
requests the streams the account may play, such as 1080p Premium. Cookies are
validated, kept only in a per-player file in the user's temporary folder, never
logged, and deleted when sign-in is turned off or the player closes.
"""
import itertools
import os
from pathlib import Path
import re
import time

from . import app_ids, atomic_file
from .child_jobs import running as _running, same_program as _ours

# TEMP, not LocalAppData: Store Python virtualizes LocalAppData writes, which
# mpv's yt-dlp child could then not read. TEMP is private to the Windows user.
DIRECTORY = app_ids.temp_data()
PREFIX = "youtube-signin-"
MAX_COOKIES = 100
NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,256}")
DOMAIN = re.compile(r"\.?(?:[a-z0-9-]+\.)*youtube\.com")
# Signed-in YouTube sessions always carry one of these.
ACCOUNT_COOKIES = {"SAPISID", "__Secure-1PAPISID", "__Secure-3PAPISID"}


def _printable(text, limit):
    # Tabs and line breaks would forge fields or lines in the cookie file.
    return isinstance(text, str) and len(text) <= limit and all(" " <= ch <= "~" for ch in text)


def validate(cookies):
    """Allowlisted youtube.com cookies from the extension, or None (signed out).
    A cookie this file format cannot carry safely (a control character, another
    domain, ...) is left out rather than failing the whole sign-in; the list
    itself must be a list of at most MAX_COOKIES entries."""
    if cookies is None:
        return None
    if not isinstance(cookies, list) or not 1 <= len(cookies) <= MAX_COOKIES:
        raise ValueError("Expected YouTube sign-in cookies.")
    clean = []
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        name, value, domain = cookie.get("name"), cookie.get("value"), cookie.get("domain")
        path, secure, expires = cookie.get("path", "/"), cookie.get("secure", False), cookie.get("expires", 0)
        if (not isinstance(name, str) or not NAME.fullmatch(name) or not _printable(value, 4096)
                or not isinstance(domain, str) or not DOMAIN.fullmatch(domain)
                or not _printable(path, 1024) or not path.startswith("/")
                or not isinstance(secure, bool) or isinstance(expires, bool)
                or not isinstance(expires, int) or not 0 <= expires < 2 ** 41):
            continue
        clean.append({"name": name, "value": value, "domain": domain, "path": path,
                      "secure": secure, "expires": expires})
    return clean or None


def signed_in(cookies):
    return bool(cookies) and any(c["name"] in ACCOUNT_COOKIES for c in cookies)


def cookie_text(cookies):
    """Netscape cookie file, the format yt-dlp reads with --cookies."""
    lines = ["# Netscape HTTP Cookie File", "# Written by Lux Acris for yt-dlp; deleted when it closes.", ""]
    for c in cookies:
        lines.append("\t".join((c["domain"], "TRUE" if c["domain"].startswith(".") else "FALSE", c["path"],
                                "TRUE" if c["secure"] else "FALSE", str(c["expires"]), c["name"], c["value"])))
    return "\n".join(lines) + "\n"


_WRITES = itertools.count(1)


def write(cookies, directory=DIRECTORY):
    """Write the cookies to a new file of this player's and return its path: the process id and a
    count name it, so a yt-dlp still reading or writing back the last one is never in the way.
    Raises OSError when the file cannot be written (no partial file is left)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{PREFIX}{os.getpid()}-{next(_WRITES)}.txt"
    atomic_file.write_text(path, cookie_text(cookies), newline="\n")
    return path


def remove(path):
    """Delete a cookie file; False if it is still there (yt-dlp may hold it
    open; the player retries when it closes, prune() on a later start)."""
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            return False
    return True


def prune(directory=DIRECTORY, age=12 * 3600):
    """Delete sign-in files that a crashed or killed player left behind: those
    of players no longer running (the file name carries the process id), or whose
    id another program runs now, and any other file older than `age`."""
    try:
        files = list(Path(directory).glob(f"{PREFIX}*"))
    except OSError:
        return
    now = time.time()
    for path in files:
        pid = re.split(r"[-.]", path.name[len(PREFIX):])[0]
        try:
            if pid.isdigit() and 0 < int(pid) < 2 ** 32:
                stale = not _running(int(pid)) or not _ours(int(pid))
            else:
                stale = now - path.stat().st_mtime > age
            if stale:
                path.unlink()
        except OSError:
            continue
