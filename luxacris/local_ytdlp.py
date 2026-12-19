# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Addresses and yt-dlp in the local player (design 11.30): the Video page's Addresses row and its
pages (Quality, yt-dlp, Browser sign-in, the user's config and plugins, Extra arguments), what
each page address tells yt-dlp, and a failed page's reason in the banner and the Playback log.

What every page and every entry of a page's playlist runs with is mpv's own ytdl-format and
ytdl-raw-options (set at start and whenever a choice changes). mpv_scripts/ytdlp_addresses.lua, at
each address's on_load before mpv's ytdl hook, gives it the same as its own, with Browser sign-in
by its own host (user-data/luxacris/ytdlp, ``state``): an entry mpv expands from a page's playlist is
never loaded by the player, so its loadfile options cannot reach it.

What runs and how it is checked is luxacris.ytdlp's: the player ships no yt-dlp,
so it runs the user's own copy or the one it downloaded when the user asked (Download yt-dlp, after a
confirmation); that copy's download and updates, verified against yt-dlp's signed checksums, are
luxacris.component_updates'. Network use is the user's alone: Check for updates, Update and Download
contact GitHub when pressed, nothing else here does.

The yt-dlp page is one definition for both players (YtdlpPage): this player's, and Browser setup's yt-dlp card
(luxacris.extension_setup), which draws the same rows; the copy chosen on either is the one both players run.
Browser sign-in is one definition for both players too (SigninPage): this player's, and Video ▸ Browser sign-in in
the YouTube player's own window (WindowSigninFeature), one setting for both (settings_check.YTDLP_KEYS), as Use
my yt-dlp config and plugins is (config_chosen).
"""
from datetime import datetime
from pathlib import Path
import threading

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLineEdit, QMessageBox

from . import component_updates as updates
from . import deno_runtime
from . import player_log
from . import ytdlp
from .local_features import Feature
from .picture_status import Reason
from .ytdlp import (BROWSERS, DOWNLOAD_QUESTION, DOWNLOAD_TITLE, QUALITIES, SOURCES, TERMS_NOTE,
                    ExtraError, check_extra, check_sites)

TITLE = 'Addresses'
DENO_FOUND_NONE = 'needs a JavaScript runtime for some sites, and none was found'
# Gives each address mpv opens (a page's playlist entries too) the player's options as its own.
SCRIPT = Path(__file__).resolve().parent / 'mpv_scripts' / 'ytdlp_addresses.lua'
CONFIG_TITLE = 'Use my yt-dlp config and plugins'
SIGNIN_TITLE, SIGNIN_PAGE = 'Browser sign-in', 'ytdlp_signin'
RECENT_PROFILE = 'Most recently used'
ALL_CONTAINERS, NO_CONTAINER = 'All containers', 'No container'
FIREFOX_OWN = "Firefox's own"          # beside a built-in container named as one of the user's
CONFIG_NOTE = ("Off: yt-dlp runs with --ignore-config and --no-plugin-dirs, so only the player's options "
               'apply. On: your yt-dlp configuration files and yt-dlp plugins also run for every page; they '
               "can change what plays, or make a page fail, but not the player's sign-in: a cookie option of "
               'yours applies only where the player uses none, and yt-dlp never updates itself. A yt-dlp too old '
               'to know --no-plugin-dirs fails pages while this is off, and says so.')
EXTRA_NOTE = ('Given to yt-dlp for every page, as on its command line: --option value. Options that run '
              'programs, write or read files, turn off verified connections, change what yt-dlp tells the '
              'player, hold a password or a cookie, or that this page sets are refused, with the reason.')
SIGNIN_NOTE = ("Off by default. When on, each time an address of a site you list opens (or an entry of a "
               "playlist that is on a listed site), yt-dlp reads the chosen browser's cookie store on this PC "
               "(every site's cookies, in memory) and sends that site its own, so the site sees your account: "
               'what you watch can appear in its history and recommendations. For that address yt-dlp also '
               'sends the matching cookies to the sites the page redirects to or embeds (a video host, a '
               'player), and they see your account there too. Addresses you open on other sites never use it. '
               'The player does not keep or log the cookies. If yt-dlp cannot read them (a browser can lock or '
               'protect them while it runs), the address fails and says so.')
ADDRESSES_NOTE = ('Web videos from sites yt-dlp supports open through yt-dlp, a separate open-source '
                  'program: your own copy, or one the player downloads when you ask. HLS and DASH streams and '
                  'video files on the web open in mpv directly. ' + TERMS_NOTE)
REMOVE_TITLE = 'Remove downloaded yt-dlp'
REMOVE_QUESTION = ('Remove yt-dlp {version}, the copy the player downloaded? {then} Your own copy and the copies '
                   'next to the player and on PATH stay.')
NO_COPY_LEFT = 'pages cannot open until you download yt-dlp again or choose another copy'
NEXT_COPY = {'beside': 'the copy next to the player', 'path': 'the copy on PATH', 'own': 'your own copy'}
REMOVE_DENO_TITLE = 'Remove downloaded Deno'
REMOVE_DENO_QUESTION = 'Remove Deno {version}, the copy the player downloaded? {then}'
NO_DENO_LEFT = 'pages that need a JavaScript runtime cannot open until you download Deno again or put Deno on PATH'
# The page's jobs (busy) as the actions they hold say them (design 10 R6): in short beside each but the job's own,
# whose row says its own word ('Checking…'), and whole as their tip.
JOBS = {'check': Reason('A check for a newer yt-dlp runs; the other actions wait for it.', 'Checking for updates…'),
        'update': Reason('yt-dlp is being downloaded; the other actions wait for it.', 'Downloading yt-dlp…'),
        'deno': Reason('Deno is being downloaded; the other actions wait for it.', 'Downloading Deno…'),
        'remove': Reason('yt-dlp is being removed; the other actions wait for it.', 'Removing yt-dlp…'),
        'deno-remove': Reason('Deno is being removed; the other actions wait for it.', 'Removing Deno…')}


def copy_words(origin):
    """A copy named in Remove downloaded yt-dlp's question and messages, by its origin (ytdlp.ORIGINS)."""
    return NEXT_COPY.get(origin, 'yt-dlp ' + ytdlp.ORIGINS.get(origin, ''))

UPDATES_NOTE = ("A download comes from yt-dlp's official releases on GitHub, and is used only when yt-dlp's "
                'SHA2-256SUMS, signed with its release key, lists the same checksum as the download. It goes '
                'to your user folder, and the copy in use stays if an update fails. The player updates only '
                'the copy it downloaded: your own copy, the one next to the player and the one on PATH are '
                'never changed, so update them yourself.')
# Use updates' note: the switch is for what the player downloaded (component_updates.start_optional_update).
USE_UPDATES_NOTE = ('For the yt-dlp and Deno the player downloaded, one setting for both players: each player checks '
                    'weekly for a newer yt-dlp while it runs, and downloads the newer Deno an update of the player '
                    'names.')


def feature_of(window):
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, AddressesFeature)), None)


def config_chosen(settings):
    """Use my yt-dlp config and plugins, one setting for both players (settings_check.YTDLP_KEYS), read where used."""
    return settings.value('ytdlp/user_config', False, type=bool)


def fill_config(menu, page, on, change, shared):
    """Use my yt-dlp config and plugins on ``page``, one definition for both players' pages: the switch, ``on`` as
    drawn (a click saves the state opposite to it: the other player may have changed it since) and ``change`` saving
    one, and its note, after the other player's place (``shared``)."""
    menu.toggle_row(CONFIG_TITLE, '', on, menu._stay(page, lambda: change(not on), CONFIG_TITLE))
    menu.note(f'{shared} {CONFIG_NOTE}', 'muted')


def hook_path():
    """The yt-dlp mpv's hook runs: the copy both players run (ytdlp.chosen)."""
    return ytdlp.chosen().hook_path


def url_note():
    """Open URL…'s note: pages go through yt-dlp, or cannot open without it (and where to get it),
    and the user's part (TERMS_NOTE)."""
    copy = ytdlp.chosen()
    if copy.path:
        text = 'Pages of sites yt-dlp supports open through yt-dlp, a separate program.'
    elif ytdlp.override_missing(copy):
        text = f'Pages cannot open: {copy.reason} HLS and DASH streams and video files play.'
    else:
        text = (f'yt-dlp is not installed, so pages cannot open: Download yt-dlp or choose your copy in '
                f'{ytdlp.PLACE} ▸ yt-dlp. HLS and DASH streams and video files play.')
    return f'{text} {TERMS_NOTE}'


class _Bridge(QObject):
    done = Signal(object, object)


_BRIDGE = []


def run_async(work, done):
    """``done(work())`` on the GUI thread, ``work`` on its own thread (a version probe, a check or a
    download must never stop playback). Tests run both at once."""
    if not _BRIDGE:
        bridge = _Bridge()
        bridge.done.connect(lambda callback, value: callback(value))
        _BRIDGE.append(bridge)
    bridge = _BRIDGE[0]

    def run():
        try:
            value = work()
        except Exception as error:      # reported by ``done`` as a value, never raised in a thread
            value = error
        bridge.done.emit(done, value)
    threading.Thread(target=run, name='luxacris-ytdlp', daemon=True).start()


def probe_version(path):
    return ytdlp.probe_version(path)


def _date(stamp):
    try:
        return updates.shown_date(datetime.fromtimestamp(float(stamp))) if stamp else ''
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


# A Quality change while a video file on the web plays (AddressesFeature._reopen)
ONE_QUALITY = 'A video file on the web has one quality: the change applies to the next address'


class YtdlpPage:
    """The yt-dlp page, one definition for both players: the local player's Video ▸ Addresses ▸ yt-dlp
    (AddressesFeature) and Browser setup's yt-dlp card (extension_setup), which draws the same rows. Which copy runs
    is one choice both players share (ytdlp.choice); the copies, the version of each, Download, Check for updates,
    Update, Use updates and Remove, Deno's, with their questions and outcomes. What its host provides: ``window``
    (the questions' parent), where an outcome is said (``_say``) and logged (``_log``), the settings check that
    says a change not kept (``_check``), the page drawn again (``_refresh``), and what a changed copy or Deno does
    to its player (``copy_changed``, ``runtime_changed``)."""
    SHARED_NOTE = ''        # under the copies: the other player that runs the same copy

    def __init__(self):
        self.versions = {}          # (path, mtime, size) -> (version, why) of a probed copy
        self.probing = set()
        self.check_text = ''        # Check for updates' outcome
        self.update_text = ''       # Update's or Download's outcome
        self.deno_text = ''         # Download Deno's or Update Deno's outcome
        self.remove_text = ''       # Remove downloaded yt-dlp's outcome
        self.deno_remove_text = ''  # Remove downloaded Deno's outcome
        self.busy = ''              # 'check', 'update', 'deno', 'remove', 'deno-remove' while one runs

    # -- the host's
    def _say(self, text, ms):
        """An outcome said to the viewer for about ``ms`` milliseconds."""
        raise NotImplementedError

    def _log(self, line):
        """An outcome's line in the player's log (none where there is no log)."""

    def _check(self):
        """The settings check that says a change its store did not keep."""
        raise NotImplementedError

    def _refresh(self):
        """Show what changed."""
        raise NotImplementedError

    def copy_changed(self):
        """Another copy is chosen, installed or removed: what the player that shows the page does with it."""

    def runtime_changed(self):
        """Deno was installed or removed: what the player that shows the page does with it."""

    def names_runtime(self):
        """True when a page names a Deno found since mpv started to its yt-dlp (ytdlp.names_runtime)."""
        return ytdlp.names_runtime(self.copy())

    # -- the copy
    @property
    def source(self):
        return ytdlp.choice()[0]

    @property
    def own(self):
        return ytdlp.choice()[1]

    def copy(self):
        return ytdlp.chosen()

    def version_of(self, copy):
        """(version, why) of ``copy``: known, probed, or ('', '') while its probe runs (started here)."""
        if not copy.path:
            return '', copy.reason
        if copy.version:
            return copy.version, ''
        try:
            info = Path(copy.path).stat()
            key = (copy.path, info.st_mtime_ns, info.st_size)
        except OSError:
            return '', 'it cannot be read'
        if key not in self.versions and key not in self.probing:
            self.probing.add(key)
            run_async(lambda: probe_version(copy.path), lambda found, key=key: self._probed(key, found))
        return self.versions.get(key, ('', ''))

    def _probed(self, key, found):
        self.probing.discard(key)
        self.versions[key] = found if isinstance(found, tuple) else ('', 'it could not be started')
        # Shown from the next event pass: the answer can come while a page is being built.
        QTimer.singleShot(0, self.window, self._refresh)

    def updatable(self, copy=None):
        """'' when Update can run for the copy in use (the one the player downloaded), else why not."""
        copy = copy or self.copy()
        if not ytdlp.installed():
            return 'only in the installed player'
        if copy.origin == 'override':
            return 'LUXACRIS_YT_DLP chooses the copy'
        if copy.origin != 'downloaded':
            return 'the player updates only the copy it downloaded'
        return ''

    def downloadable(self):
        """'' when Download yt-dlp can run (no copy downloaded yet), else why not; None: the player has
        downloaded one already (Update updates it)."""
        if not ytdlp.installed():
            return 'only in the installed player'
        if self.copy().origin == 'override':
            return 'LUXACRIS_YT_DLP chooses the copy'
        return None if ytdlp.resolve('downloaded').path else ''

    def status_line(self):
        copy = self.copy()
        if ytdlp.override_missing(copy):
            return (f'Pages cannot open: {copy.reason} HLS and DASH streams and video files '
                    'play.')
        if not copy.path:
            return (f'yt-dlp is not installed: {copy.reason}. Pages cannot open; HLS and DASH streams and '
                    'video files on the web still play. Download yt-dlp below, or choose your own copy.')
        version, why = self.version_of(copy)
        origin = {**ytdlp.ORIGINS, 'override': 'chosen by LUXACRIS_YT_DLP'}.get(copy.origin, copy.origin)
        text = f"yt-dlp {version or ('version unknown: ' + why if why else '…')} · {origin}"
        if copy.updated:
            text += f' on {_date(copy.updated)}'
        if copy.origin in ('own', 'path', 'beside', 'override'):
            text += f'\n{copy.path}'
        if copy.origin == 'downloaded':
            last = updates.status_text(updates.read_state(updates.cache_root()))
            if last:
                text += f'\n{last}'
        return text

    def _fill_ytdlp(self, menu):
        menu.status_note = menu.note(self.status_line())
        source, own = ytdlp.choice()
        for key, name in SOURCES.items():
            copy = ytdlp.resolve(key, own)
            if key == 'auto':
                # What Automatic finds, in its order: downloaded, next to the player, on PATH.
                found = ytdlp.ORIGINS.get(copy.origin, copy.origin)
                value = found[:1].upper() + found[1:] if copy.path else (
                    'LUXACRIS_YT_DLP: not a file' if ytdlp.override_missing(copy) else 'None found')
            else:
                value = '' if copy.path else 'Not there'
            # Your own copy with no file chosen (or the chosen one gone) asks for the file first (set_source).
            menu.row(name, value, checked=source == key,
                     callback=lambda _=False, key=key, name=name: (self.set_source(key, menu), menu.options('ytdlp', name)),
                     opens='dialog' if key == 'own' and not copy.path else None)
        menu.row('Choose file…', Path(own).name if own else '',
                 callback=lambda: (self.choose_own(), menu.options('ytdlp', 'Choose file…')), opens='dialog')
        menu.note(self.SHARED_NOTE, 'muted')
        copy = self.copy()
        download = self.downloadable()
        if download is not None:
            # No copy downloaded yet: the one way to get one, asked for and confirmed by the user.
            menu.section('Download')
            menu.row(DOWNLOAD_TITLE + '…', self.update_text, callback=lambda: self.download(), opens='download',
                     reason=self._held({'update': 'Downloading…'}, download))
            menu.note(ytdlp.DOWNLOAD_NOTE, 'muted')
        self._fill_deno(menu)
        menu.section('Updates')
        menu.row('Check for updates', self.check_text, callback=lambda: self.check_updates(), opens='network',
                 reason=self._held({'check': 'Checking…'}))
        if download is None:
            menu.row('Update', self.update_text, callback=lambda: self.update_now(), opens='download',
                     reason=self._held({'update': 'Updating…'}, self.updatable(copy)))
        if download is None or ytdlp.deno().origin == 'downloaded':
            # Wherever the player downloaded something it updates (yt-dlp, Deno). A click saves the state asked, the
            # one opposite to the switch as drawn (the other player may have changed it since); a change not saved:
            # the player says it (settings_check), and the row shows the setting in use.
            on = updates.enabled()
            menu.toggle_row('Use updates', '', on,
                            menu._stay('ytdlp', lambda: updates.set_enabled(not on, self._check()), 'Use updates'))
            menu.note(USE_UPDATES_NOTE, 'muted')
        if download is None:
            menu.row(REMOVE_TITLE + '…', self.remove_text, callback=lambda: self.remove(), opens='dialog',
                     reason=self._held({'remove': 'Removing…'}))
        menu.note(UPDATES_NOTE, 'muted')

    def _held(self, own, why=''):
        """Why an action of this page cannot run now (a Reason, design 10 R6), or None: a job of the page running
        (busy, JOBS; the job's own row says its own word, `own`: {job: word}), or `why`, why it cannot run at all."""
        if self.busy:
            job = JOBS[self.busy]
            return Reason(job, own.get(self.busy, job.short))
        return Reason(why) if why else None

    def deno_downloadable(self, runtime=None):
        """'' when Download Deno (or Update Deno) can run, else why not; None: a runtime is there and
        nothing is to update (the user's own Deno on PATH is never changed)."""
        runtime = runtime or ytdlp.deno()
        if runtime.origin == 'override':
            return None
        if runtime.path and not (runtime.origin == 'downloaded' and deno_runtime.update_due()):
            return None
        if not ytdlp.installed():
            return 'only in the installed player'
        return ''

    def _fill_deno(self, menu):
        """yt-dlp's JavaScript runtime: what yt-dlp finds, and Download Deno while there is none (off
        means off: without one the pages that need it fail and say why)."""
        runtime = ytdlp.deno()
        menu.section('JavaScript runtime')
        if runtime.path:
            origin = ytdlp.DENO_ORIGINS.get(runtime.origin, runtime.origin)
            value = ' · '.join(part for part in (f'Deno {runtime.version}' if runtime.version else 'Deno', origin))
        else:
            value = 'LUXACRIS_DENO: not a file' if ytdlp.override_missing(runtime) else 'None found'
        menu.row('Deno', value)
        if ytdlp.override_missing(runtime):
            # Off means off: no other Deno, and nothing to download in its place.
            menu.note(f'yt-dlp uses no JavaScript runtime: {runtime.reason}', 'warning')
        why = self.deno_downloadable(runtime)
        if why is not None:
            update = bool(runtime.path)
            title = 'Update Deno' if update else ytdlp.DENO_TITLE + '…'
            menu.row(title, self.deno_text, callback=lambda: self.download_deno(), opens='download',
                     reason=self._held({'deno': 'Downloading…'}, why))
            if update:
                menu.note(f'This player uses Deno {deno_runtime.DENO_VERSION}: Update Deno replaces the copy it '
                          'downloaded.', 'muted')
            else:
                menu.note(f'yt-dlp {DENO_FOUND_NONE}. ' + ytdlp.DENO_NOTE.format(version=deno_runtime.DENO_VERSION),
                          'muted')
        if runtime.origin == 'downloaded':
            menu.row(REMOVE_DENO_TITLE + '…', self.deno_remove_text, callback=lambda: self.remove_deno(),
                     opens='dialog', reason=self._held({'deno-remove': 'Removing…'}))

    def ask_deno(self):
        """Download Deno's confirmation: True only when the user says yes (tests replace it)."""
        answer = QMessageBox.question(self.window, ytdlp.DENO_TITLE,
                                      ytdlp.DENO_QUESTION.format(version=deno_runtime.DENO_VERSION),
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def download_deno(self):
        """Download Deno (asked first) or Update Deno (the copy the player downloaded): the pinned
        release, verified (luxacris.deno_runtime)."""
        runtime = ytdlp.deno()
        why = self.deno_downloadable(runtime)
        if why or why is None or self.busy:
            if why:
                self._say(f'Deno not downloaded: {why}', 4000)
            return
        if not runtime.path and not self.ask_deno():
            return
        self.busy, self.deno_text, self.deno_remove_text = 'deno', '', ''     # an earlier removal's outcome too
        self._refresh()
        run_async(self._download_deno, self._deno_downloaded)

    @staticmethod
    def _download_deno():
        result = deno_runtime.download()
        if 'deno' in result or result.get('status') == deno_runtime.UP_TO_DATE:
            try:
                deno_runtime.activate()
            except OSError as error:      # the update folder's state not readable now: the Deno in use stays
                return {'status': f"Deno not installed: {updates.reason(error, 'Deno')}"}
        return result

    def ask_remove_deno(self, version):
        """Remove downloaded Deno's confirmation, naming the Deno pages use without it (ytdlp.deno without the
        downloaded copy) or none. True only when the user says yes (No is the default)."""
        found = ytdlp.deno(downloaded=False)
        then = (f'Pages then use the Deno {ytdlp.DENO_ORIGINS.get(found.origin, found.origin)}.' if found.path
                else f'Then {NO_DENO_LEFT}.')
        answer = QMessageBox.question(self.window, REMOVE_DENO_TITLE,
                                      REMOVE_DENO_QUESTION.format(version=version, then=then),
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def remove_deno(self):
        """Remove downloaded Deno (with the downloaded copy in use): only after the user confirms
        (luxacris.deno_runtime.remove). Pages then use the next Deno found, or none (off means off)."""
        runtime = ytdlp.deno()
        if self.busy or runtime.origin != 'downloaded':
            return
        if not self.ask_remove_deno(runtime.version):
            return
        self.busy, self.deno_remove_text = 'deno-remove', ''
        self._refresh()
        run_async(self._remove_deno, lambda why: self._deno_removed(why, runtime.version))

    @staticmethod
    def _remove_deno():
        try:
            return deno_runtime.remove(updates.cache_root())
        except OSError as error:      # another update running (Busy), or the update folder's own error
            return updates.reason(error, 'Deno')

    def _deno_removed(self, why, version):
        self.busy = ''
        if isinstance(why, Exception):
            why = updates.describe(why)
        now = ytdlp.deno()
        if why and now.origin == 'downloaded':      # nothing changed: this player keeps its copy
            self.deno_remove_text = 'Not removed'
            self._say(f'Deno {version} not removed: {why}', 6000)
            self._log(f'Player: Deno {version} not removed: {why}')
        else:                           # remove_deno() cleared deno_remove_text
            self.deno_text = ''         # Download or Update Deno's outcome was the removed copy's
            then = (f'the next page uses the Deno {ytdlp.DENO_ORIGINS.get(now.origin, now.origin)}' if now.path
                    else NO_DENO_LEFT)
            self._say(f'Deno {version} removed · {then}', 6000)
            # An error after the copy was deleted (its record could not be saved) is the log's only.
            self._log(f'Player: Deno {version} removed; {then}' + (f'; afterwards {why}' if why else ''))
            self.runtime_changed()        # mpv's own options and the script's: the Deno found now
        self._refresh()

    def _deno_downloaded(self, result):
        self.busy = ''
        if isinstance(result, Exception):
            result = {'status': f'Deno not downloaded: {updates.describe(result)}'}
        status = str((result or {}).get('status', ''))
        if 'deno' in result:
            version = result['deno']['version']
            self.deno_text = f'{version} installed'
            used = 'the next page uses it' if self.names_runtime() else 'used from the next start of the player'
            self._say(f'Deno {version} installed · {used}', 5000)
            self._log(f'Player: Deno {version} downloaded; {used}')
            self.runtime_changed()        # named to yt-dlp for the next page (ytdlp.runtime_options)
        elif status == deno_runtime.UP_TO_DATE:
            self.deno_text = 'Up to date'
        else:
            self.deno_text = 'Failed'
            self._say(status, 6000)
            self._log(f'Player: {status}')
        self._refresh()

    def set_source(self, key, menu=None):
        if key not in SOURCES:
            return
        if key == 'own' and not ytdlp.resolve('own', self.own).path:
            self.choose_own()           # nothing chosen yet (or it is gone): ask for the file first
            if not ytdlp.resolve('own', self.own).path:
                return                  # the dialog cancelled: the source stays as it was
        ytdlp.choose(key, self.own, self._check())
        self.check_text = self.update_text = ''
        self.copy_changed()

    def choose_own(self):
        path = self.ask_file()
        if not path:
            return
        ytdlp.choose(self.source, str(Path(path)), self._check())
        if self.source == 'own':
            self.copy_changed()

    # -- questions (tests replace them)
    def ask_download(self):
        """Download yt-dlp's confirmation: True only when the user says yes."""
        answer = QMessageBox.question(self.window, DOWNLOAD_TITLE, DOWNLOAD_QUESTION,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def ask_remove(self, version):
        """Remove downloaded yt-dlp's confirmation, naming what pages run without it, as the choice would find it
        then (ytdlp.resolve without the downloaded copy): Automatic's next copy (in its order), the chosen copy, or
        none (Downloaded by the player, a chosen copy not there). True only when the user says yes (No is the
        default)."""
        source, own = ytdlp.choice()
        found = ytdlp.resolve(source, own, downloaded=False)
        if not found.path:
            then = f'Then {NO_COPY_LEFT}.'
        elif source in NEXT_COPY:
            then = f'Pages keep using {NEXT_COPY[source]}, which you chose.'
        else:
            then = f'Pages then open with {copy_words(found.origin)}.'
        answer = QMessageBox.question(self.window, REMOVE_TITLE, REMOVE_QUESTION.format(version=version, then=then),
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def ask_file(self):
        start = str(Path(self.own).parent) if self.own else ''
        path, _ = QFileDialog.getOpenFileName(self.window, 'Your own yt-dlp', start,
                                              'yt-dlp (yt-dlp*.exe);;Programs (*.exe)')
        return path or None

    # -- updates (the user's own actions: the only network use here)
    def check_updates(self):
        if self.busy:
            return
        self.busy, self.check_text = 'check', ''
        self._refresh()
        run_async(updates.latest_release, self._checked)

    def _checked(self, found):
        self.busy = ''
        if isinstance(found, Exception):
            self.check_text = f'Could not check: {updates.describe(found)}'
        else:
            copy = self.copy()
            version, _ = self.version_of(copy)
            try:
                # A nightly's fourth part (2026.08.19.232816) is the time of that day's build.
                newer = not version or updates.version(found) > updates.version('.'.join(version.split('.')[:3]))
            except ValueError:
                newer = True
            if not newer:
                self.check_text = f'Up to date · {found}'
            elif not copy.path:
                self.check_text = f'{found} is out'
            elif self.updatable(copy):
                self.check_text = f'{found} is out · update your copy yourself'
            else:
                self.check_text = f'{found} is out · Update installs it'
        self._refresh()

    def update_now(self):
        why = self.updatable()
        if why:
            self._say(f'yt-dlp not updated: {why}', 4000)
            return
        if self.busy:
            return
        self.busy, self.update_text = 'update', ''
        self._refresh()
        run_async(self._update, self._updated)

    def download(self):
        """Download yt-dlp: only after the user confirms; then the latest release, verified as an
        update is. A chosen copy that is not Automatic's or the downloaded one becomes the downloaded
        one: the user asked for it, while that choice stands (_downloaded)."""
        why = self.downloadable()
        if why or why is None or self.busy:
            if why:
                self._say(f'yt-dlp not downloaded: {why}', 4000)
            return
        confirmed = ytdlp.choice()      # what the viewer sees as the question opens (a pick meanwhile wins)
        if not self.ask_download():
            return
        self.busy, self.update_text = 'update', ''
        self._refresh()
        run_async(self._update, lambda result: self._downloaded(result, confirmed))

    def remove(self):
        """Remove downloaded yt-dlp: only after the user confirms. The copy choice stays (off means off):
        Downloaded by the player then has no copy until one is downloaded again; Automatic finds the next."""
        if self.busy or self.downloadable() is not None:
            return
        version = ytdlp.resolve('downloaded').version
        if not self.ask_remove(version):
            return
        self.busy, self.remove_text = 'remove', ''
        self._refresh()
        run_async(self._remove, lambda why: self._removed(why, version))

    @staticmethod
    def _remove():
        try:
            return updates.remove(updates.cache_root())
        except OSError as error:      # another update running (Busy), or the update folder's own: nothing deleted
            return [], '', updates.reason(error, 'yt-dlp')

    def _removed(self, report, version):
        """The outcome as updates.remove reports it: what it deleted, the staged update it left, why."""
        self.busy = ''
        removed, left, why = ([], '', updates.describe(report)) if isinstance(report, Exception) else report
        if why and not removed:         # nothing deleted: this player keeps its copy
            self.remove_text = 'Not removed'
            self._say(f'yt-dlp {version} not removed: {why}', 6000)
            self._log(f'Player: yt-dlp {version} not removed: {why}')
        else:                           # remove() cleared remove_text
            if left:
                self.remove_text = 'Not removed'
            now = self.copy()
            then = f'the next address uses {copy_words(now.origin)}' if now.path else NO_COPY_LEFT
            done = f'yt-dlp {version} removed' + (f' · yt-dlp {left} not removed: {why}' if left else '')
            self._say(f'{done} · {then}', 6000)
            # An error after the copies were deleted (their record could not be saved) is the log's only.
            self._log(f'Player: {done}; {then}' + (f'; afterwards {why}' if why and not left else ''))
        self.copy_changed()               # also after a failure: a removal can delete the copy, then fail to save
        self._refresh()

    def _downloaded(self, result, confirmed):
        """Download's end: the copy downloaded becomes the choice when the one it was ``confirmed`` with would not
        run it (Next to the player, Your own copy, On PATH), while that choice stands: a copy chosen since, here or
        in the other player, wins."""
        if (isinstance(result, dict) and ytdlp.resolve('downloaded').path
                and confirmed[0] not in ('auto', 'downloaded') and ytdlp.choice() == confirmed):
            ytdlp.choose('downloaded', confirmed[1], self._check())
        self._updated(result)

    @staticmethod
    def _update():
        try:
            result = updates.check_for_update(updates.cache_root(), force=True)
            if result and not str(result.get('status', '')).startswith('Update deferred'):
                # Promote and start-check it here, off the GUI thread (it runs the new copy once); also
                # when it was up to date: another process (Browser setup) may have downloaded it.
                updates.activate()
            return result
        except OSError as error:      # another update running (Busy), or the update folder's own error
            return {'status': f"Update deferred: {updates.reason(error, 'yt-dlp')}"}

    def _updated(self, result):
        self.busy = ''
        before = self.copy()
        if isinstance(result, Exception):
            result = {'status': f'Update deferred: {updates.describe(result)}'}
        result = result or {}
        status = str(result.get('status', ''))
        if 'pending' in result:
            tag = result['pending']['version']
            now = self.copy()
            if now.path and now.version == tag:
                self.update_text = f'{tag} installed'
                self._say(f'yt-dlp {tag} installed · the next address uses it', 4000)
                self.copy_changed()
            else:
                self.update_text = f'{tag} is ready for the next start'
        elif status == updates.UP_TO_DATE:
            self.update_text = 'Up to date'
            self.copy_changed()
        else:
            reason = status.removeprefix('Update deferred: ') or 'the update did not finish'
            # Off means off: the copy in use stays, and the player says so.
            kept = f'yt-dlp {before.version} stays in use' if before.path and before.version else (
                'yt-dlp stays in use' if before.path else 'yt-dlp is still not installed')
            self.update_text = 'Failed'
            self._say(f'yt-dlp not updated: {reason} · {kept}', 6000)
            self._log(f'Player: yt-dlp not updated: {reason}; {kept}')
        self._refresh()


class SigninPage:
    """Browser sign-in, one definition for both players: the local player's Video ▸ Addresses ▸ Browser sign-in
    (AddressesFeature) and Video ▸ Browser sign-in in the YouTube player's own window (WindowSigninFeature), with the
    same rows, notes, values and rules. Its choices are one setting for both players (settings_check.YTDLP_KEYS,
    the store both share), which owns them: each is read where used, as restore read it once (a value this version
    cannot use reads as unset), so a change made in either player is the other's from its next open and its page, and
    Off in one is Off in both. What its host provides: ``window`` (the dialog's parent, where a refusal is said),
    ``settings``, ``refused`` (the last list typed and refused, which the page says), the note naming the other player
    (SIGNIN_SHARED_NOTE) and what a change does in its player (``_prepare``)."""
    SIGNIN_SHARED_NOTE = ''

    # -- the choice (the store's)
    @property
    def signin(self):
        return self.settings.value('ytdlp/signin', False, type=bool)

    @property
    def browser(self):
        browser = str(self.settings.value('ytdlp/browser', '') or '')
        return browser if browser in BROWSERS else ''

    @property
    def profile(self):
        """The profile folder ('': the one yt-dlp finds used last)."""
        profile = str(self.settings.value('ytdlp/profile', '') or '')
        return profile if ytdlp.has_profiles(self.browser) and ytdlp.plain_profile(profile) else ''

    @property
    def container(self):
        """Firefox's container ('': all; 'none': the cookies outside every one). A container is its profile's: one
        saved with a profile no longer taken is not used with another."""
        container = str(self.settings.value('ytdlp/container', '') or '')
        saved = str(self.settings.value('ytdlp/profile', '') or '')
        return container if self.browser == 'firefox' and self.profile == saved and (
            container == 'none' or ytdlp.plain_container(container)) else ''

    @property
    def sites(self):
        try:
            return check_sites(self.settings.value('ytdlp/sites', '') or '')
        except ExtraError:
            return []

    def _save(self, key, value):
        self.settings.setValue(f'ytdlp/{key}', value)

    def cookie_source(self):
        """Browser sign-in's browser, with its chosen profile and Firefox's container (ytdlp.cookie_source). A
        Firefox profile's folder holds the profile's name (`<salt>.<name>`): what the Playback log copies, saves and
        keeps, and diagnostics, hide it where yt-dlp's lines name it (the window shows the lines as they come, as it
        shows the files' folders). A short folder made by hand (Firefox's own have 8 characters before the dot) may
        hide that word elsewhere in those lines too, which only hides more. A container's name can be the user's
        own words, of any length: hidden in the two forms the lines name it in, each longer than the shortest value
        player_log.hide keeps (4 characters): the whole value (`firefox::<name>`, in mpv's and yt-dlp's lines) and
        yt-dlp's `container "<name>"`, so a name of one character is hidden too and one that is a word of an
        address (`youtube`) leaves the address to be scrubbed whole. yt-dlp's `--verbose` (an Extra argument) lists
        its arguments as Python quotes them, which escapes a backslash, or a quote when the name holds both: those
        forms are hidden too. mpv's option echo keeps its length prefix (`%14%<hidden>`): a length, not a word."""
        browser, profile = self.browser, self.profile
        container = self.container if browser == 'firefox' else ''
        source = ytdlp.cookie_source(browser, profile, container)
        if browser == 'firefox':
            named = [source, f'container "{container}"'] if container and container != 'none' else []
            values = [profile, *named]
            player_log.hide([*values, *(repr(value)[1:-1] for value in values if value)])
        return source

    def browser_for(self, url):
        """Browser sign-in's browser (and profile) for ``url`` (its own host listed), else ''."""
        return self.cookie_source() if (self.signin and self.browser and ytdlp.site_of(url, self.sites)) else ''

    # -- rows
    def signin_value(self):
        if not self.signin:
            return 'Off'
        browser, sites = self.browser, self.sites
        if not browser:
            return 'On · choose a browser'
        if not sites:
            return 'On · no sites listed'
        count = len(sites)
        profile = f' · {self.profile_name()}' if self.profile else ''
        container = f' · {self.container_name()}' if browser == 'firefox' and self.container else ''
        return f"On · {BROWSERS[browser]}{profile}{container} · {count} site{'s' if count != 1 else ''}"

    def profile_name(self):
        """The chosen profile as its browser names it (its folder when it is not on this PC)."""
        return dict(ytdlp.browser_profiles(self.browser)).get(self.profile, self.profile)

    def container_name(self):
        """The chosen container as Firefox names it (No container for 'none')."""
        container = self.container
        if container == 'none':
            return NO_CONTAINER
        found = dict(ytdlp.firefox_containers(self.profile))
        return found.get(container, ytdlp.container_name(container))

    def _fill_signin(self, menu):
        """The page. A click on the switch saves the state asked, the one opposite to the switch as drawn (the other
        player may have changed it since)."""
        menu.note(SIGNIN_NOTE, 'warning')
        on, browser = self.signin, self.browser
        menu.toggle_row(SIGNIN_TITLE, self.signin_value() if on else '', on,
                        menu._stay(SIGNIN_PAGE, lambda: self.set_signin(not on), SIGNIN_TITLE))
        menu.note(self.SIGNIN_SHARED_NOTE, 'muted')
        menu.section('Browser')
        for name, label in BROWSERS.items():
            menu.row(label, checked=browser == name,
                     callback=lambda _=False, name=name, label=label: (self.set_browser(name),
                                                                        menu.options(SIGNIN_PAGE, label)))
        menu.row('Sites…', ', '.join(self.sites) or 'None listed',
                 callback=lambda: (self.edit_sites(), menu.options(SIGNIN_PAGE, 'Sites')), opens='dialog')
        if self.refused:
            menu.note(f'Not saved: {self.refused}.', 'warning')
        if browser and ytdlp.has_profiles(browser):
            self._fill_profiles(menu)
        if browser == 'firefox':
            self._fill_containers(menu)

    def _fill_profiles(self, menu):
        """The browser's profiles on this PC (ytdlp.browser_profiles), by the names it shows: Most recently used
        (yt-dlp's choice when none is named) or one of them. A chosen one no longer there stays chosen and says
        so: sign-in fails for it, and no other profile is used in its place. Two rows of one name (two profiles
        named alike, a profile named as a browser) are told apart by the folder beside them; after a choice the
        focus goes to the first of that name, and the check mark to the chosen one."""
        browser, profile = self.browser, self.profile
        found = ytdlp.browser_profiles(browser)
        menu.section('Profile')
        menu.row(RECENT_PROFILE, checked=not profile,
                 callback=lambda _=False: (self.set_profile(''), menu.options(SIGNIN_PAGE, RECENT_PROFILE)))
        for folder, name in found:
            menu.row(name, folder if name != folder else '', checked=profile == folder,
                     callback=lambda _=False, folder=folder, name=name: (self.set_profile(folder),
                                                                         menu.options(SIGNIN_PAGE, name)))
        if profile and profile not in dict(found):
            menu.row(profile, 'Not there', checked=True)
        if not found:
            menu.note(f'No {BROWSERS[browser]} profile found on this PC.', 'muted')

    def _fill_containers(self, menu):
        """Firefox's containers in the chosen profile, or the one used last (ytdlp.firefox_containers), by the
        names Firefox shows: All containers (yt-dlp's own: every cookie of the profile), No container (the
        cookies outside every container) or one of them. A chosen one no longer there stays chosen and says so:
        sign-in fails for it, and no other is used in its place. A built-in container named as one of the user's
        (Firefox's Work and a Work of one's own) says "Firefox's own" beside it. A container named as a row above
        it gets the check mark, and the focus after a choice goes to the first row of that name."""
        chosen = self.container
        found = ytdlp.firefox_containers(self.profile)
        names = [label for _, label in found]
        menu.section('Container')
        for value, label in (('', ALL_CONTAINERS), ('none', NO_CONTAINER), *found):
            own = value not in ('', 'none') and value != label and names.count(label) > 1
            menu.row(label, FIREFOX_OWN if own else '', checked=chosen == value,
                     callback=lambda _=False, value=value, label=label: (self.set_container(value),
                                                                         menu.options(SIGNIN_PAGE, label)))
        if chosen not in ('', 'none') and chosen not in dict(found):
            menu.row(self.container_name(), 'Not there', checked=True)

    # -- changes
    def set_signin(self, on):
        self._save('signin', bool(on))
        self._prepare()

    def set_browser(self, name):
        if name in BROWSERS:
            if name != self.browser:
                self._save('profile', '')       # a profile is its browser's, a container Firefox's
                self._save('container', '')
            self._save('browser', name)
            self._prepare()

    def set_profile(self, folder):
        """Browser sign-in's profile: a folder of the browser's (ytdlp.browser_profiles), or '' for the one
        yt-dlp finds used last."""
        if folder == '' or (ytdlp.has_profiles(self.browser) and ytdlp.plain_profile(folder)):
            if folder != self.profile:
                self._save('container', '')     # a container is its profile's
            self._save('profile', folder)
            self._prepare()

    def set_container(self, value):
        """Browser sign-in's Firefox container: '' (all), 'none' (the cookies outside every container) or a
        value of ytdlp.firefox_containers; saved with the profile in use, whose container it is."""
        if self.browser == 'firefox' and (value in ('', 'none') or ytdlp.plain_container(value)):
            self._save('profile', self.profile)
            self._save('container', value)
            self._prepare()

    def edit_sites(self):
        text = self.ask_text(SIGNIN_TITLE, 'Sites that use your browser\'s sign-in, such as youtube.com, vimeo.com:',
                             ', '.join(self.sites))
        if text is None:
            return
        try:
            sites = check_sites(text)
        except ExtraError as error:
            self.refused = str(error)
            self.window.show_text(f'Sites not saved: {error}', 4000)
            return
        self.refused = ''
        self._save('sites', ', '.join(sites))
        self._prepare()

    # -- dialogs (tests replace them)
    def ask_text(self, title, label, text):
        value, ok = QInputDialog.getText(self.window, title, label, QLineEdit.EchoMode.Normal, text)
        return value if ok else None


class AddressesFeature(Feature, YtdlpPage, SigninPage):
    PAGES = {'addresses': TITLE, 'address_quality': 'Quality', 'ytdlp': 'yt-dlp', SIGNIN_PAGE: SIGNIN_TITLE}
    PARENTS = {'addresses': 'video', 'address_quality': 'addresses', 'ytdlp': 'addresses',
               SIGNIN_PAGE: 'addresses'}
    SHARED_NOTE = 'One setting for both players: the browser player uses this copy too.'
    CONFIG_SHARED_NOTE = 'One setting for both players: the browser player uses it too.'
    SIGNIN_SHARED_NOTE = ('One setting for both players: the browser player uses it too, for the addresses you open '
                          f'in its own window ({ytdlp.WINDOW_SIGNIN_PLACE}).')

    def __init__(self, window):
        super().__init__(window)
        YtdlpPage.__init__(self)
        self.quality = 'best'
        self.extra_text, self.extra, self.extra_error = '', [], ''
        self.refused = ''           # the last Extra arguments or Sites typed and refused (the page says why)
        self.sent_path = None       # the path mpv's hook was last given
        self.prepared = None        # (Copy, the Deno found) the next open runs with (_prepare)
        self.used = None            # (address, Copy, browser, the Deno found, whether it is named) of the address opening
        self.reopened = None        # (entry id, start) of the entry a Quality change opens again, until it loads

    # -- the page's host (YtdlpPage)
    def _say(self, text, ms):
        self.window.show_text(text, ms)

    def _log(self, line):
        self.backend.note(line)

    def _check(self):
        return self.window.settings_check

    def copy_changed(self):
        self._send_options()

    def runtime_changed(self):
        self._send_options()

    # -- settings
    @property
    def user_config(self):
        return config_chosen(self.settings)

    def restore(self, settings):
        quality = str(settings.value('ytdlp/quality', 'best'))
        self.quality = quality if quality in QUALITIES else 'best'
        self._set_extra(str(settings.value('ytdlp/extra', '') or ''), save=False)

    def _set_extra(self, text, save=True):
        """Store Extra arguments ``text`` (check_extra must accept it); a stored text the current
        check refuses is kept but not used, and says why (extra_error)."""
        self.extra_text = text.strip()
        try:
            self.extra, self.extra_error = check_extra(self.extra_text), ''
        except ExtraError as error:
            self.extra, self.extra_error = [], str(error)
        if save:
            self._save('extra', self.extra_text)
            self._send_options()

    # -- what every page runs with (mpv's own options; a file's own, below, add to them)
    def arguments(self):
        # The script gives each address (the player's, or an entry of a page's playlist that mpv opens
        # itself) these as its own, with Browser sign-in by its host, before mpv's ytdl hook runs.
        return [f'--ytdl-format={self.format()}', f'--ytdl-raw-options={self.raw()}', f'--script={SCRIPT}']

    def format(self):
        return ytdlp.format_for(self.quality)

    def raw(self, browser='', copy=None, found=None):
        """mpv's ytdl-raw-options for ``copy`` (the copy in use) with Browser sign-in's ``browser``: a Deno ``found``
        (the one found now) that mpv did not start with is named to yt-dlp (ytdlp.runtime_options, names_runtime)."""
        return ytdlp.raw_options(self.user_config, self.extra, browser, getattr(self.backend, 'deno_path', None),
                                 self.copy() if copy is None else copy, found)

    def names_runtime(self, copy=None):
        """True when pages run by ``copy`` (the copy in use) name a Deno found since mpv started
        (ytdlp.names_runtime)."""
        return ytdlp.names_runtime(self.copy() if copy is None else copy, self.user_config, self.extra)

    def _send_options(self):
        """After a change (a choice of these pages, the copy, Deno): what every page, and every entry mpv opens from
        a playlist, runs with (_prepare), and DASH's height (stream_quality.lua)."""
        from . import local_addresses
        self._prepare()
        streams = local_addresses.streams_of(self.window)
        if streams is not None:
            streams._send_state()

    def _prepare(self):
        """What the next address runs with, resolved once and given to mpv in one step before it: the copy in use (its
        path to mpv's hook), the Deno found, and mpv's own ytdl-format and ytdl-raw-options for them (Browser sign-in,
        for a listed site's host, is the address's own: load_options). Never the path without the options, or the
        options without the path. Before each address the player opens (load_options), after a change (a Quality
        reopen among them: _send_options), and at each end-file and at idle while no address is open: a file (or
        playlist entry) with options of its own gets mpv's previous ones put back when it ends, which would undo a
        change made while it played. Each entry of a page's playlist gets its own as it starts (entry_options).
        Returns them, (Copy, the Deno found)."""
        copy, found = self.prepared = (self.copy(), ytdlp.deno())
        if self.backend.connected:
            if copy.hook_path != self.sent_path:
                self.sent_path = copy.hook_path
                self.backend.command('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={copy.hook_path}')
            self.backend.set('ytdl-format', self.format())
            self.backend.set('ytdl-raw-options', self.raw(copy=copy, found=found))
        return self.prepared

    def _send_resume(self, entry, start):
        """The playlist entry the script opens at ``start`` seconds once, a Quality change while it plays or
        opens (_reopen): user-data/luxacris/ytdlp-resume, which the script deletes when it reads it."""
        if self.backend.connected:
            self.backend.set('user-data/luxacris/ytdlp-resume', {'entry': entry, 'start': start})

    # -- mpv's hook (the copy in use)
    def hook_path(self):
        path = self.copy().hook_path
        self.sent_path = path
        return path

    # -- rows
    def copy_value(self, short=False):
        copy = self.copy()
        if ytdlp.override_missing(copy):
            return 'LUXACRIS_YT_DLP: not a file'
        if not copy.path:
            return 'Not installed'
        version, _ = self.version_of(copy)
        origin = ytdlp.ORIGINS.get(copy.origin, copy.origin)
        if short:
            return f'yt-dlp {version}' if version else f'yt-dlp · {origin}'
        return f'{version} · {origin}' if version else origin[:1].upper() + origin[1:]

    def extra_value(self):
        if self.extra_error:
            return 'Not used · refused'
        return self.extra_text or 'None'

    def main_rows(self):
        return [('video', (TITLE, self.copy_value(short=True), 'web', 'addresses'))]

    def live_value(self):
        copy = self.copy()
        return (copy, self.version_of(copy) if copy.path else '', self.busy, self.check_text, self.update_text,
                self.deno_text, self.deno_remove_text, ytdlp.deno().path)

    def status_text(self, page):
        return self.status_line() if page == 'ytdlp' else None

    def fill(self, menu, page):
        if page not in self.PAGES:
            return False
        stay = menu._stay
        if page == 'addresses':
            menu.note(ADDRESSES_NOTE, 'muted')
            menu.row('Quality', QUALITIES[self.quality][0], callback=lambda: menu.options('address_quality'),
                     arrow=True)
            from .local_addresses import streams_of
            streams = streams_of(self.window)
            if streams is not None:
                streams.address_rows(menu)      # Request headers, Recent addresses (design 11.31)
            menu.row('yt-dlp', self.copy_value(), callback=lambda: menu.options('ytdlp'), arrow=True)
            menu.row(SIGNIN_TITLE, self.signin_value(), callback=lambda: menu.options(SIGNIN_PAGE), arrow=True)
            fill_config(menu, 'addresses', self.user_config, self.set_user_config, self.CONFIG_SHARED_NOTE)
            menu.row('Extra arguments', self.extra_value(), callback=lambda: self.edit_extra(menu), opens='dialog')
            if self.extra_error:
                menu.note(f'Saved Extra arguments not used: {self.extra_error}.', 'warning')
            elif self.refused:
                menu.note(f'Not saved: {self.refused}.', 'warning')
            menu.note(EXTRA_NOTE, 'muted')
        elif page == 'address_quality':
            menu.note('For pages through yt-dlp: the best video up to this height, with the best audio, as '
                      "the browser player's Quality chooses. Best is its Auto. For HLS and DASH streams: the "
                      "variant of the stream's manifest up to this height with the highest bitrate (none that "
                      'low: the lowest); Best is the highest bitrate. A change reopens the video playing '
                      'where it is (a live HLS or DASH stream at its newest part).',
                      'muted')
            for key, (name, _) in QUALITIES.items():
                menu.row(name, checked=self.quality == key,
                         callback=lambda _=False, key=key, name=name: (self.set_quality(key),
                                                                        menu.options('address_quality', name)))
        elif page == 'ytdlp':
            self._fill_ytdlp(menu)
        else:
            self._fill_signin(menu)
        return True

    # -- changes
    def set_quality(self, key):
        if key in QUALITIES:
            changed = key != self.quality
            self.quality = key
            self._save('quality', key)
            self._send_options()
            if changed:
                self._reopen()

    def _reopen(self):
        """Quality changed while an address plays or opens: it opens again at the new quality where it is
        (while it opens: where that open starts), its tracks kept: a page through yt-dlp, an entry of its
        playlist, an HLS or DASH stream; a live stream whose manifest the player read, or a page's live video,
        at its newest part.
        Where no other quality can open (a video file on the web; an HLS stream whose manifest could not be
        read, with one variant, whose variant for that height gives no bandwidth or that plays it already; an
        HLS entry of a list) it plays on and the player says why. True when reopened."""
        from . import local_addresses, manifests
        from .page_playlist import page_playlist_of
        window, backend = self.window, self.backend
        url = getattr(window, 'stream_url', '')
        streams = local_addresses.streams_of(window)
        page = page_playlist_of(window)
        if (not url or not (window.loaded or window.loading) or not backend.connected
                or (streams is not None and streams.waiting is not None)
                or (not window.loaded and window.open_on_its_way())):
            # Nothing plays, or a new address's manifest is still read (`loaded` and the playlist entry are
            # still the last video's then), or its first load gives way to a newer open on its way: the open to
            # come takes the choice. A video that plays opens again at once.
            return False
        name, height = QUALITIES[self.quality]
        # Live as its manifest says, or as its page says (mpv's ytdl hook tags a page's live video: PAGE_LIVE).
        live = local_addresses.is_live(window)
        entry = getattr(backend, 'current_entry', None)
        if entry is not None and entry in getattr(backend, 'expanded', set()):
            # An entry of a page's playlist (or of a plain list), which mpv opened itself: mpv opens it
            # again, and the script gives it the new format and its place.
            address = page.entry_address(entry) if page is not None else ''
            if manifests.is_manifest(address) == 'hls':
                # mpv opens a list's HLS streams itself, without hls-bitrate: their highest variant
                return self._plays_on(f'Quality {name} not used: mpv opens the HLS streams of a list itself, '
                                      'at their highest variant' if height else
                                      "Quality Best: mpv already plays the stream's highest variant")
            if local_addresses.direct(address) and not manifests.is_manifest(address):
                return self._plays_on(ONE_QUALITY)
            if live:
                start = 0.0     # a live entry opens again at its newest part, as it opened
            elif window.loaded:
                start = round(float(window.shown_position() or 0.0), 3)     # where the viewer is going
            else:   # still opening: from where that open starts (its start, or the place a change gave it)
                start = self.reopened[1] if self.reopened and self.reopened[0] == entry else 0.0
            self.reopened = (entry, start)
            self._send_resume(entry, start)
            window._tier_reopen = True              # the same play for Fit to this GPU (_tier_play)
            page.play_again(entry, 'Changing quality…')
            return True
        if local_addresses.direct(url) and not manifests.is_manifest(url):
            return self._plays_on(ONE_QUALITY)
        if streams is not None and url == streams.stream_url and manifests.is_manifest(url):
            why = streams.requality()
            if why:
                return self._plays_on(why)
        if live:
            window.position = 0.0       # a live stream opens again at its newest part, as it opened
        window.url.setText(url)
        if window.loaded or getattr(window, '_kept_open', None) == window._open_count:
            # This video's own tracks are kept (LocalPlayerWindow.open_source), also while it reopens with
            # them (a Quality change's, a renderer restart's)
            window.open_source(resume=True, status='Changing quality…')
        else:
            # Its first open, still under way: made again as it was made (_open_stream_now), from its start;
            # the subtitle box still holds the last video's, and the subtitle mode has not chosen yet.
            from .app import PlayerWindow
            PlayerWindow.open_source(window, start_position=window.position, status='Changing quality…')
        return True

    def _plays_on(self, why):
        """A Quality change that cannot open another quality (off means off): said on the picture and in
        the Playback log."""
        self.window.show_text(why, 4000)
        self.window._player_note(f'quality change: {why}')
        return False

    def set_user_config(self, on):
        self._save('user_config', bool(on))
        self._send_options()

    def edit_extra(self, menu=None):
        text = self.ask_text('Extra arguments', 'yt-dlp options for every page, such as '
                             '--extractor-args "youtube:player_client=web":', self.extra_text)
        if text is not None:
            try:
                check_extra(text)
            except ExtraError as error:
                self.refused = str(error)
                self.window.show_text(f'Extra arguments not saved: {error}', 4000)
            else:
                self.refused = ''
                self._set_extra(text)
        if menu is not None:
            menu.options('addresses', 'Extra arguments')

    # -- the page drawn again
    def _refresh(self):
        """Show what changed: the open page of these, else the Video page's row (live values)."""
        menu = getattr(self.window, 'settings_menu', None)
        if menu is None or getattr(self.window, '_closing', False):
            return
        if menu.page in self.PAGES and menu.body is not None:
            menu.options(menu.page, menu._focused_title())
        else:
            menu.refresh_status()

    # -- a page opened
    def load_options(self, entry):
        url = self.window.stream_url
        if not url:
            self.used = None
            return {}
        copy, found = self._prepare()   # before the loadfile: mpv's own options, the path
        browser = self.browser_for(url)
        self._opening(url, browser, copy, found)
        # mpv's own options are the player's; a listed site's address adds Browser sign-in as its own.
        return {'ytdl-raw-options': self.raw(browser, copy, found)} if browser else {}

    def entry_options(self, address):
        """The options of ``address``, an entry of a page's playlist of the load in force, as mpv starts it
        (page_playlist.PagePlaylistFeature: the player never loads it): decided now, its Browser sign-in by its own
        host and the choice of now, the copy in use and its path for mpv's hook, the Deno found; with the record
        entry_applied keeps."""
        copy, found = self.copy(), ytdlp.deno()
        browser = self.browser_for(address)
        options = {'ytdl-format': self.format(), 'ytdl-raw-options': self.raw(browser, copy, found)}
        return {'options': options, 'path': copy.hook_path}, (browser, copy, found)

    def entry_applied(self, address, record):
        """mpv took the options entry_options gave ``address``: its path is mpv's hook's, and an entry of the page
        open (not of a file's list) is said in the Playback log, and its failure explained, as a page's (_opening)."""
        browser, copy, found = record
        self.sent_path = copy.hook_path
        if not self.window.stream_url:
            return
        self._opening(address, browser, copy, found)
        self.backend.note(self._opening_note(entry=True))

    def _opening(self, url, browser, copy, found):
        """The page or entry now opening: its address and Browser sign-in, with the copy and the Deno it was given
        (_prepare, entry_options) and whether that Deno is named to it, kept for its failure (a failure's try again:
        ytdlp.failure). The backend's own message for its failure (the Playback log's line before this feature's)
        reads the same record (MpvBackend.failure_message)."""
        names = self.names_runtime(copy)
        self.used = (url, copy, browser, found.path, names)
        backend = self.backend
        backend.opened_copy, backend.opened_deno, backend.runtime_names = copy, found.path, names

    def _opening_note(self, entry=False):
        url, copy, browser, _, _ = self.used
        if copy.path:
            version, _ = self.version_of(copy)
            parts = [f"yt-dlp {version or '(version unknown)'} · {ytdlp.ORIGINS.get(copy.origin, copy.origin)}"]
        elif ytdlp.override_missing(copy):
            parts = [f'yt-dlp not used: {copy.reason}']
        else:
            parts = [f'yt-dlp not installed ({copy.reason})']
        parts.append('your config and plugins' if self.user_config else 'config and plugins off')
        parts.append(f'quality {QUALITIES[self.quality][0]}')
        if browser:
            parts.append(f'Browser sign-in: {ytdlp.browser_label(browser)} for {ytdlp.site_of(url, self.sites)}')
        if self.extra:
            parts.append('extra arguments ' + ' '.join(f'--{name}' for name, _ in self.extra))
        elif self.extra_error:
            parts.append(f'extra arguments not used: {self.extra_error}')
        return ('Player: playlist entry: ' if entry else 'Player: address: ') + ' · '.join(parts)

    def entry_failure_words(self):
        """Why the entry of a page's playlist mpv opened could not open (LocalPlayerWindow.entry_failure_words):
        yt-dlp's reason as the addresses say it, read with what the entry ran (its yt-dlp, Browser sign-in, Deno)."""
        found = None
        if self.used is not None:
            url, copy, browser, opened_deno, names = self.used
            found = ytdlp.failure(self.backend.failure_log(), copy, browser, getattr(self.backend, 'deno_path', None),
                                  opened_deno, names)
        return found[1] if found is not None else 'it could not be loaded'

    def file_loaded(self):
        self.reopened = None

    def file_closed(self):
        self.reopened = None

    def event(self, message):
        event = message.get('event')
        if self.reopened and ((event == 'start-file' and message.get('playlist_entry_id') != self.reopened[0])
                              or (event == 'end-file' and message.get('reason') == 'error')):
            self.reopened = None     # another entry opens, or this one failed: its place is not kept
        if event == 'start-file' and self.used is not None:
            self.backend.note(self._opening_note())
        elif event == 'idle' and self.used is None:
            # Only while no address is open: an idle read after a page's loadfile (a new mpv's first, from
            # before it) would put mpv's own options over the page's file-local ones while yt-dlp is still
            # to run, and Browser sign-in would be lost for it (it happens every time a page is the first thing opened).
            self._prepare()
        elif event == 'end-file':
            used, self.used = self.used, None
            self._prepare()
            if used is not None and message.get('reason') == 'error':
                url, copy, browser, opened_deno, names = used
                found = ytdlp.failure(self.backend.failure_log(), copy, browser,
                                      getattr(self.backend, 'deno_path', None), opened_deno, names)
                from .page_playlist import page_playlist_of
                page = page_playlist_of(self.window)
                # (an entry of a page's playlist that another follows: the page said why, entry_failure_words)
                if found is not None and not (page is not None and page.entry_goes_on(message)):
                    self.window._error(f'Could not open the address: {found[1]}')


FEATURES = (AddressesFeature,)


class WindowSigninFeature(Feature, SigninPage):
    """Video ▸ Browser sign-in in the YouTube player's own window: the local player's page and choice (SigninPage),
    for the addresses the window opens itself and the entries of their playlists, each by its own host as there; never
    for a video a page hands over, which runs with that page's sign-in alone (player_source.SourceMixin._signin_for,
    which reads the choice as each video and entry loads)."""
    PAGES = {SIGNIN_PAGE: SIGNIN_TITLE}
    PARENTS = {SIGNIN_PAGE: 'video'}
    SIGNIN_SHARED_NOTE = (f'One setting for both players: the local player uses it too ({ytdlp.SIGNIN_PLACE}). Here '
                          'it is for the addresses you open in this window. A video moved here from YouTube\'s page '
                          "uses that page's own sign-in instead (Quality ▸ Use my browser sign-in), which an address "
                          'you open here on a site not listed uses too, while the player keeps it.')
    CONFIG_SHARED_NOTE = f'One setting for both players: the local player uses it too ({ytdlp.PLACE}).'

    def __init__(self, window):
        super().__init__(window)
        self.refused = ''           # the last Sites typed and refused (the page says why)

    def main_rows(self):
        return [('video', (SIGNIN_TITLE, self.signin_value(), 'web', SIGNIN_PAGE))]

    def fill(self, menu, page):
        """Its page, Browser sign-in (the window's menu asks it for no other), and under yt-dlp the local player's Use
        my yt-dlp config and plugins, which this player's videos follow too (fill_config)."""
        self._fill_signin(menu)
        menu.section('yt-dlp')
        fill_config(menu, SIGNIN_PAGE, config_chosen(self.settings), lambda on: self._save('user_config', on),
                    self.CONFIG_SHARED_NOTE)
        return True

    def _prepare(self):
        """A change here: nothing to send, each video and entry reads the choice as it loads (entry_options)."""


def signin_of(window):
    """The YouTube window's Browser sign-in (WindowSigninFeature), or None."""
    return next((f for f in getattr(window, 'features', ()) if isinstance(f, WindowSigninFeature)), None)
