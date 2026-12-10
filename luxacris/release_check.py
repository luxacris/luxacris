# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""New versions of the players: GitHub's latest release, compared with the version that runs.

Both installed players (the local player and the browser player) ask GitHub's API for the latest
release of the public repository at most once a day, in the background, while the user's switch
is on (``enabled``, on by default; shared by both players and Browser setup). A newer stable
release is said by a quiet notice (``player_ui.NoticeBanner``: Download opens the release's page in
the default browser, Close keeps it quiet for that version); the player never downloads or runs
anything. The request carries a plain user agent (``LuxAcris/<version>``) and nothing else:
no identifier, no settings, no system information.

The last result and its time are kept in ``%LOCALAPPDATA%\\LuxAcris\\Updates\\release\\state.json``
(the yt-dlp updater's lock and state helpers, so two players starting together ask once). Offline,
a refused request or an answer the player cannot read: nothing is shown, the reason is logged once
(not again while it stays the same) and kept for the settings pages, and the check retries after a
day. Off means off: switched off, nothing is requested; a build that cannot check (run from a
checkout, no TLS, no version) shows the switch off and greyed with the reason (``off_reason``).
"""
from contextlib import suppress
from datetime import datetime
import json
import re
import sys
import threading
import time
import urllib.error
from urllib.parse import urlsplit

from . import app_ids
from . import component_updates as updates

from .app_ids import RELEASES, REPOSITORY
API = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
DAY = 24 * 3600
START_DELAY = 30            # seconds after launch before the check: the player starts first
LIMIT = 1024 * 1024         # the latest release's JSON (its notes included) is a few KiB
DEADLINE = 60
SETTING = 'checkReleases'   # in app_ids.MAINTENANCE_SCOPE, beside the yt-dlp and mpv switches
# A stable version tag: an optional lower-case 'v' and two to four numbers ('v1.0.0', '1.2'); nothing
# else counts ('v1', 'V1.0.0', 'v1.2.0-rc.1', '1.2.0b1', a space or a line break around it).
STABLE = re.compile(r'v?(\d{1,5}(?:\.\d{1,5}){1,3})')
# The only pages Download opens: a stable tag's release page, or the latest release.
PAGE = re.compile(re.escape(f'https://github.com/{REPOSITORY}/releases/') + r'(?:latest|tag/v?\d{1,5}(?:\.\d{1,5}){1,3})')
TITLE = 'New versions'
SWITCH = 'Tell me about new versions'
NOTE = ('Once a day the player asks GitHub for the latest release and tells you when a newer version '
        'is out. GitHub sees your IP address and the player\'s version; nothing else is sent. Nothing '
        'is downloaded or installed: Download opens the release page in your browser. Shared by both '
        'players.')
DOWNLOAD_TIP = 'Open the release page in your browser'
# The YouTube page's notice: no version number in a document the site's scripts read (the numbers are in the
# extension's menu).
PAGE_NOTICE = 'A new version is out.'
NO_RELEASE = 'no release is published yet'


def _store():
    from .settings_check import open_store
    return open_store(app_ids.MAINTENANCE_SCOPE)


def enabled():
    return _store().value(SETTING, True, type=bool)


def set_enabled(value, check=None):
    """True when the change was saved; `check`, a player's, says one that was not (settings_check.wrote)."""
    from . import settings_check
    settings = _store()
    settings.setValue(SETTING, bool(value))
    settings.sync()
    return settings_check.wrote(settings, check)


def folder():
    return updates.cache_root() / 'release'


def version(value):
    """A stable version ('v1.2.0', '1.2') as a comparable 4-tuple; None for anything else (a
    pre-release tag such as 'v1.2.0-rc.1' or '1.2.0b1', or no version at all)."""
    match = STABLE.fullmatch(str(value or ''))
    if not match:
        return None
    parts = tuple(map(int, match.group(1).split('.')))
    return parts + (0,) * (4 - len(parts))


def shown(tag):
    """A tag as the user reads it: 'v1.2.0' -> '1.2.0'."""
    return str(tag).strip().removeprefix('v')


def running_version():
    """The version that runs (the extension manifest's, equal to pyproject's: diagnostics)."""
    from .diagnostics import app_version
    return app_version()


def off_reason(frozen=None, current=None):
    """Why this build cannot check for new versions at all, or '' when it can."""
    frozen = getattr(sys, 'frozen', False) if frozen is None else frozen
    if not frozen:
        return 'only in the installed player'
    try:
        import ssl  # noqa: F401  (a build without it could not make the HTTPS request)
    except ImportError:
        return 'this build cannot make secure connections'
    if version(running_version() if current is None else current) is None:
        return "the player's version is not known"
    return ''


def read_state():
    return updates.read_state(folder())


def newer(state, current):
    """(tag, url) of the release ``state`` last saw when it is newer than ``current``; else None."""
    tag, mine = state.get('latest'), version(current)
    found = version(tag)
    if found is None or mine is None or found <= mine:
        return None
    return str(tag), release_page(tag)


def release_page(tag):
    """The page of the release ``tag``, built from the tag alone (GitHub's own html_url is never
    used); the latest release's page for a tag that is not a stable version."""
    return f'{RELEASES}/tag/{tag}' if version(tag) is not None else RELEASES + '/latest'


def page_url(url):
    """``url`` when it is exactly one of the pages Download may open (PAGE), else the latest
    release's page: nothing steers the browser elsewhere."""
    return url if isinstance(url, str) and PAGE.fullmatch(url) else RELEASES + '/latest'


def notice_text(tag, current):
    return f'Version {shown(tag)} is out. You have {shown(current)}.'


def describe(error):
    """A short reason for the settings pages and the log, never shown on its own."""
    if isinstance(error, urllib.error.HTTPError) and error.code == 404:
        return NO_RELEASE
    if isinstance(error, urllib.error.HTTPError) and error.code in (403, 429):
        return 'GitHub is limiting requests right now'
    if isinstance(error, TimeoutError):
        return 'GitHub did not answer in time'
    return updates.describe(error)


def due(state, now):
    try:
        next_check = float(state['next_check']) if 'next_check' in state else float(state.get('last_check', 0)) + DAY
    except (TypeError, ValueError):
        return True
    # A clock that was once far ahead must not stop the check until that date.
    return not now < next_check <= now + DAY


def trusted(url):
    """The request goes to GitHub's API only; a redirect anywhere else is refused."""
    parts = urlsplit(url)
    return parts.scheme == 'https' and (parts.hostname or '').lower() == 'api.github.com'


def latest(current):
    """(tag, url) of the latest stable release from GitHub's API; ValueError for an answer the
    player cannot read, a draft or a pre-release (none of them is offered)."""
    headers = {'User-Agent': f'LuxAcris/{shown(current)}', 'Accept': 'application/vnd.github+json'}
    body = updates.fetch(API, LIMIT, deadline=DEADLINE, trusted=trusted, headers=headers)
    try:
        release = json.loads(body)
        tag = release['tag_name']
        if not isinstance(tag, str):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        raise ValueError("GitHub's answer could not be read") from None
    if release.get('draft'):
        raise ValueError('the latest release is a draft')
    if release.get('prerelease'):
        raise ValueError('the latest release is a pre-release')
    if version(tag) is None:
        raise ValueError('the latest release has no version number the player reads')
    return tag, release_page(tag)


def check(current=None, now=None, log=None):
    """Ask GitHub once, when due and while the switch is on; the saved state afterwards, or None
    when nothing was asked. ``log(line)`` gets a failure once (not again while it stays the same)
    and a new latest version once."""
    now = time.time() if now is None else now
    current = running_version() if current is None else current
    if not enabled() or off_reason(frozen=True, current=current):
        return None
    where = folder()
    try:
        with updates.locked(where):
            state = updates.read_state(where)
            if not due(state, now):
                return None
            # Claimed before the request: another player starting now skips it, and an
            # interrupted check retries after a day.
            state.update(next_check=now + DAY, checking_since=now)
            updates.save_state(where, state)
    except updates.Busy:
        return None             # the other player holds the lock: it is checking
    try:
        tag, _ = latest(current)
        result = dict(latest=tag, error='')
    except Exception as error:      # offline, refused, unreadable: quiet, the last result stays
        result = dict(error=describe(error))
    with updates.locked(where, wait=10):
        state = updates.read_state(where)
        if log is not None:
            with suppress(Exception):
                if result['error'] and result['error'] != state.get('error'):
                    log(f'new versions: could not check: {result["error"]}')
                elif result.get('latest') and result['latest'] != state.get('latest'):
                    log(f'new versions: the latest release is {shown(result["latest"])}')
        state.pop('checking_since', None)
        state.update(result, last_check=now, next_check=now + DAY)
        updates.save_state(where, state)
    return state


def status_line(state=None, current=None, on=None):
    """What the settings pages say: off and why, the last check's outcome, or not checked yet."""
    state = read_state() if state is None else state
    current = running_version() if current is None else current
    reason = off_reason(current=current)
    if reason:
        return f'Off: {reason}.'
    if not (enabled() if on is None else on):
        return 'Off: nothing is checked.'
    found = newer(state, current)
    try:
        checked = updates.shown_date(datetime.fromtimestamp(float(state['last_check'])))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        checked = ''
    if found:
        return notice_text(found[0], current)
    if not checked:
        return f'Version {shown(current)}. Not checked yet.'
    if state.get('error') == NO_RELEASE:
        return f'Version {shown(current)}. Checked {checked}: {NO_RELEASE}.'
    if state.get('error'):
        return f'Version {shown(current)}. Could not check on {checked}: {state["error"]}. The player tries again after a day.'
    return f'Version {shown(current)} is up to date (checked {checked}).'


def row_value(state=None, current=None):
    """The settings row's value: 'On', 'On · 1.2.0 is out', 'Off', 'Off · <why>'."""
    current = running_version() if current is None else current
    reason = off_reason(current=current)
    if reason:
        return f'Off · {reason}'
    if not enabled():
        return 'Off'
    found = newer(read_state() if state is None else state, current)
    return f'On · {shown(found[0])} is out' if found else 'On'


def open_page(url):
    """The release page in the default browser (Download): the player downloads nothing itself."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl(page_url(url)))


def dismiss(tag):
    """Close on a notice of release `tag` (the settings pages still say it is out): the record keeps the newest
    release closed (``dismissed``), raised to `tag` only where it is newer, never lowered, so a Close of an older one
    changes nothing. True when the record keeps `tag` quiet; False where it could not be written (the notice stays,
    for another Close)."""
    where = folder()
    try:
        with updates.locked(where, wait=2):
            state = updates.read_state(where)
            closed = version(state.get('dismissed'))
            if closed is None or version(tag) > closed:
                state['dismissed'] = str(tag)
                updates.save_state(where, state)
    except OSError:
        return False
    return True


def close_due(current=None):
    """Close on a player's notice: the release due now (the record's, which may be newer than the one the notice was
    drawn with) kept quiet. True when the notice can go: kept, or nothing due any more."""
    found = notice_due(current=current)
    return True if found is None else dismiss(found[0])


# ------------------------------------------------------------------ the players' notice

def idle(window):
    """Nothing plays: the local player's home page, or the browser player without a video. The
    notice waits for it, so it never covers or moves a picture that plays."""
    home = getattr(window, 'home_visible', None)
    if home is not None:
        return bool(home())
    return not getattr(window, 'source', '') and not getattr(window, 'loading', False)


def notice_due(state=None, current=None):
    """(tag, url) of the newer release a notice says now, or None: the switch on, this build able to check, a newer
    release seen and newer than the newest one closed (Close in any player: ``dismissed``). The players' notice
    (offer) and the YouTube page's (native_host.status_extras) both ask it."""
    if off_reason(current=current) or not enabled():
        return None
    current = running_version() if current is None else current
    state = read_state() if state is None else state
    found = newer(state, current)
    closed = version(state.get('dismissed'))
    return None if not found or closed is not None and closed >= version(found[0]) else found


def offer(window, state=None, current=None):
    """Show the notice of a newer release on ``window`` while nothing plays, unless the switch is off
    or the user closed it for that version (asked again when the window is activated or the home page shows, so a
    notice showing follows a Close or an Off made elsewhere). Its Close closes the release due then (close_due)."""
    banner = getattr(window, 'notice_banner', None)
    if banner is None:
        return False
    found = notice_due(state, current) if idle(window) else None
    if found is None:
        banner.hide()
        return False
    current = running_version() if current is None else current
    tag, url = found
    banner.show_notice(notice_text(tag, current), 'Download', DOWNLOAD_TIP,
                       lambda: open_page(url), lambda: close_due(current))
    return True


def withdraw(window):
    """A video opens: the notice goes (not dismissed; it comes back when nothing plays)."""
    banner = getattr(window, 'notice_banner', None)
    if banner is not None:
        banner.hide()


_NOTIFIERS = []


def start(window, delay=START_DELAY):
    """At a player's launch (installed builds only): the notice of a release already seen, then,
    when due, one check in the background after ``delay`` seconds; its result reaches ``window`` on
    the GUI thread. One worker per window at a time: the switch turned on again later (local_release)
    starts a new one once the earlier one has finished, so a check that is due runs then."""
    if off_reason() or not enabled():
        return None
    running = getattr(window, 'release_notifier', None)
    if running is not None and running.worker.is_alive():
        offer(window)
        return running
    from PySide6.QtCore import QObject, Signal

    class Notifier(QObject):
        done = Signal(object)

    notifier = Notifier()
    _NOTIFIERS.append(notifier)
    with suppress(AttributeError):
        window.release_notifier = notifier
    notifier.done.connect(lambda state: offer(window, state))
    offer(window)
    journal = getattr(window, 'journal', None)
    log = journal.info if journal is not None else None
    current = running_version()

    def work():
        time.sleep(delay)
        try:
            state = check(current, log=log)
        except Exception as error:      # a check must never stop the player: the log says why it ended
            updates.say(log, updates.unfinished('new versions', error, describe))
            return
        if state is not None:
            notifier.done.emit(state)
    notifier.worker = threading.Thread(target=work, name='luxacris-release-check', daemon=True)
    notifier.worker.start()
    return notifier
