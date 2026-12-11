# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""yt-dlp for the local player's addresses (design 11.30): which copy runs, what it is told, and
what its failures mean.

- **The copy** (``resolve``): the player ships none. Automatic (the default)
  runs the first of: the copy the player downloaded at the user's request (luxacris.component_updates),
  a yt-dlp.exe next to the player, the one on PATH; the user can also pick one of them, or their
  own file, one choice both players run (``choice``, ``chosen``: the local player's yt-dlp page and Browser
  setup show and change it). A chosen copy that is not there is never replaced by another, and with none found
  mpv's hook gets a path that does not exist (``NO_COPY``), so a page fails and says yt-dlp is not
  installed (off means off).
- **What it is told** (``raw_options``): the player's subtitle options, ``--no-update``, and unless
  the user opted in, ``--ignore-config`` and ``--no-plugin-dirs``; the quality's format
  (``format_for``); Browser sign-in's ``--cookies-from-browser`` only for the listed sites
  (``site_of``); the user's Extra arguments after ``check_extra`` accepted them.
- **Its failures** (``failure``): a short reason from yt-dlp's own messages in the log.
"""
import configparser
from dataclasses import dataclass
import glob
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from urllib.parse import urlsplit

from .config import ROOT, format_selector, missing_override
from . import ytdlp_options

SOURCES = {'auto': 'Automatic', 'downloaded': 'Downloaded by the player', 'beside': 'Next to the player',
           'own': 'Your own copy', 'path': 'On PATH'}
ORIGINS = {'downloaded': 'downloaded by the player', 'beside': 'next to the player', 'own': 'your own copy',
           'path': 'on PATH', 'override': 'LUXACRIS_YT_DLP'}
# Download yt-dlp's confirmation (both players: the local player's yt-dlp page, Browser setup).
DOWNLOAD_TITLE = 'Download yt-dlp'
DOWNLOAD_NOTE = ('yt-dlp is a separate open-source project; the player does not include it. Download '
                 "fetches the latest yt-dlp.exe from yt-dlp's official release on GitHub and uses it only "
                 "after its checksum verifies against yt-dlp's signed release checksums (its release key). "
                 'It goes to your user folder, and the player can keep this copy up to date.')
DOWNLOAD_QUESTION = DOWNLOAD_NOTE + '\n\nDownload yt-dlp now?'
# Download Deno's confirmation (both players), with the version this player pins (luxacris.deno_runtime).
DENO_TITLE = 'Download Deno'
DENO_NOTE = ('Deno is a separate open-source JavaScript runtime, which yt-dlp needs for some sites; the '
             "player does not include it. Download fetches Deno {version} for Windows from Deno's official "
             'release on GitHub and uses it only after the archive and deno.exe match the SHA-256 '
             'checksums this version of the player pins (Deno publishes no signature). It goes to your '
             'user folder, next to the downloaded yt-dlp. The next page or video uses it when it runs that '
             'yt-dlp (in the local player, without your yt-dlp config or a runtime chosen in Extra arguments); '
             'otherwise the next start of the player does. '
             "While the player's updates switch is on, the player keeps this copy up to date: when an "
             'update of the player names a newer Deno, it downloads that one the same way.')
DENO_QUESTION = DENO_NOTE + '\n\nDownload Deno now?'
DENO_ORIGINS = {'downloaded': 'downloaded by the player', 'beside': 'next to the player', 'path': 'on PATH',
                'override': 'LUXACRIS_DENO'}
DENO_NOT_FOUND = 'no deno.exe is on PATH, and the player has not downloaded one'
# Where web videos are offered: the user's part.
TERMS_NOTE = 'Follow the terms of each site whose videos you open.'
# What mpv's hook runs when the chosen copy is not there: a file that does not exist, so the page
# fails ("not found") and no other yt-dlp is ever found in its place (the hook's own search would
# try PATH and mpv's folder).
NO_COPY = str(ROOT / '.tools' / 'yt-dlp' / 'not-installed' / 'yt-dlp.exe')
# Next to the player: an installed player's folder (yt-dlp.exe beside LuxAcris.exe); in a development
# checkout .tools\yt-dlp, else the one beside its Python (pip's).
RUNTIME = Path(sys.executable).parent
VERSION = re.compile(r'\d{4}\.\d{2}\.\d{2}(?:\.\d+)?')

# Quality for addresses: the YouTube player's format choice for a height (config.format_selector);
# Best is its Auto (the best video and audio).
QUALITIES = {'best': ('Best', 0), '2160': ('2160p', 2160), '1440': ('1440p', 1440),
             '1080': ('1080p', 1080), '720': ('720p', 720)}

# Browser sign-in's browsers on Windows (yt-dlp's list without Safari).
BROWSERS = {name: label for name, label in (
    ('brave', 'Brave'), ('chrome', 'Chrome'), ('chromium', 'Chromium'), ('edge', 'Edge'),
    ('firefox', 'Firefox'), ('opera', 'Opera'), ('vivaldi', 'Vivaldi'), ('whale', 'Whale'))
    if name in ytdlp_options.BROWSERS}

# Browser sign-in's profiles (yt-dlp's BROWSER:PROFILE): where each browser keeps them on Windows, as yt-dlp
# looks for them (its cookies.py: the Chromium browsers' user data folder, Firefox's Profiles folders). Opera
# has none to choose. BROWSER_ROOTS replaces the environment's folders (the tests' own).
PROFILE_HOMES = {
    'brave': ('LOCALAPPDATA', r'BraveSoftware\Brave-Browser\User Data'),
    'chrome': ('LOCALAPPDATA', r'Google\Chrome\User Data'),
    'chromium': ('LOCALAPPDATA', r'Chromium\User Data'),
    'edge': ('LOCALAPPDATA', r'Microsoft\Edge\User Data'),
    'vivaldi': ('LOCALAPPDATA', r'Vivaldi\User Data'),
    'whale': ('LOCALAPPDATA', r'Naver\Naver Whale\User Data'),
}
FIREFOX_HOMES = (('APPDATA', r'Mozilla\Firefox'),
                 ('LOCALAPPDATA', r'Packages\Mozilla.Firefox_n80bbvh6b1yt2\LocalCache\Roaming\Mozilla\Firefox'))
BROWSER_ROOTS = None
_CHROMIUM_FOLDER = re.compile(r'Default|Profile \d+')

# The player's own options for every page (config.YTDL_RAW_OPTIONS's subtitles, and never an
# update of the copy that runs: a user's config with --update must not change their yt-dlp).
BASE_OPTIONS = {'write-subs': '', 'write-auto-subs': '', 'sub-langs': 'all',
                'extractor-args': 'youtube:skip=translated_subs', 'no-update': ''}
CLEAN_OPTIONS = {'ignore-config': '', 'no-plugin-dirs': ''}
# While LUXACRIS_DENO names no file: yt-dlp enables no JavaScript runtime (its own default is a Deno
# it finds on PATH), so a page that needs one fails and says why (runtime_options).
NO_RUNTIME = {'no-js-runtimes': ''}


@dataclass(frozen=True)
class Copy:
    """The yt-dlp a choice of source runs: ``path`` ('' when there is none, then ``reason`` says
    why), ``origin`` (ORIGINS), ``version`` when known without running it, ``updated`` the time a
    verified update or install was staged (0 for none). ``reason_kind``: the reason by the copy's kind where
    ``reason`` names its path ('' where it names none): what a web page may read (``unnamed_reason``)."""
    source: str
    path: str = ''
    origin: str = ''
    version: str = ''
    reason: str = ''
    updated: float = 0.0
    reason_kind: str = ''

    @property
    def hook_path(self):
        """The path mpv's hook runs (``NO_COPY`` when there is none)."""
        return self.path or NO_COPY

    @property
    def unnamed_reason(self):
        """Why there is none, without a path: the YouTube player's words, which YouTube's page shows (the path
        stays in the player's own windows)."""
        return self.reason_kind or self.reason


def _switch_names_none(variable, name, what='a file'):
    """A switch's reason (config.missing_override) without the path it names."""
    return (f'{variable} names no {what.removeprefix("a ")}. Correct {variable} or unset it; no other {name} is '
            'used in its place.')


def installed():
    """True in an installed (frozen) build: only there updates and installs are used."""
    return bool(getattr(sys, 'frozen', False))


def _override():
    """LUXACRIS_YT_DLP's copy, or None when it is not set. One that names no file is a Copy without a
    path whose reason names the switch (off means off: no other yt-dlp runs in its place)."""
    override = os.environ.get('LUXACRIS_YT_DLP')
    if not override:
        return None
    if Path(override).is_file():
        return Copy('auto', str(Path(override).resolve()), 'override')
    return Copy('auto', origin='override', reason=missing_override('LUXACRIS_YT_DLP', override, 'yt-dlp'),
                reason_kind=_switch_names_none('LUXACRIS_YT_DLP', 'yt-dlp'))


def override_missing(copy):
    """True for the Copy of a LUXACRIS_YT_DLP or LUXACRIS_DENO that names no file (its reason names
    the switch): nothing is offered or downloaded in its place."""
    return copy.origin == 'override' and not copy.path


def _downloaded(source='downloaded'):
    if not installed():
        return Copy(source, reason='only the installed player downloads yt-dlp')
    from . import component_updates as updates
    path = updates.selected_extractor()
    if not path:
        return Copy(source, reason=updates.selected_why() or 'the player has not downloaded it')
    record = updates.downloaded_record()
    try:
        staged = float(record.get('staged') or 0)
    except (TypeError, ValueError):
        staged = 0.0
    return Copy(source, path, 'downloaded', str(record.get('version') or ''), updated=staged)


def beside_player():
    """yt-dlp.exe next to the player (RUNTIME's folder; in a checkout .tools\\yt-dlp first), or None.
    Never an installed build's .tools\\yt-dlp (.tools is a checkout's)."""
    places = [RUNTIME / 'yt-dlp.exe'] if installed() else [ROOT / '.tools' / 'yt-dlp' / 'yt-dlp.exe',
                                                           RUNTIME / 'yt-dlp.exe']
    return next((path for path in places if path.is_file()), None)


def deno(downloaded=True):
    """The JavaScript runtime yt-dlp finds for mpv's pages, as a Copy (source 'deno'; ``version``
    known only for the downloaded one), or one with the reason there is none. In its order:
    LUXACRIS_DENO (an absolute path), the Deno the player downloaded at the user's request (installed
    builds; luxacris.deno_runtime), a checkout's .tools\\deno (setup.ps1), deno.exe on PATH. Never an
    installed build's .tools\\deno (.tools is a checkout's), never the current
    folder or a relative PATH entry. downloaded=False: the one found once the downloaded copy is
    removed (Remove downloaded Deno's question)."""
    override = os.environ.get('LUXACRIS_DENO', '')
    if override:
        path = Path(override)
        if path.is_absolute() and path.is_file():
            return Copy('deno', str(path), 'override')
        # Off means off: no other Deno, and yt-dlp is told to use none (raw_options' NO_RUNTIME).
        what = 'a full path to a file' if not path.is_absolute() else 'a file'
        return Copy('deno', origin='override', reason=missing_override('LUXACRIS_DENO', override, 'Deno', what),
                    reason_kind=_switch_names_none('LUXACRIS_DENO', 'Deno', what))
    if installed():
        from . import deno_runtime
        found = deno_runtime.selected_deno() if downloaded else None
        if found:
            return Copy('deno', found, 'downloaded', Path(found).parent.name)
    else:
        path = ROOT / '.tools' / 'deno' / 'deno.exe'
        if path.is_file():
            return Copy('deno', str(path), 'beside')
    path = on_path('deno.exe')
    return Copy('deno', str(path), 'path') if path else Copy('deno', reason=DENO_NOT_FOUND)


# The Deno copies the player names to mpv's yt-dlp itself (its folder first on mpv's PATH at mpv's start, or
# ``js-runtimes`` for a page): LUXACRIS_DENO's, the downloaded one, a checkout's. One on PATH yt-dlp finds itself.
NAMED = ('override', 'downloaded', 'beside')
# Extra arguments that choose yt-dlp's runtimes themselves: with one, no Deno is named for a page.
RUNTIME_EXTRAS = ('js-runtimes', 'no-js-runtimes')


def names_runtime(copy, user_config=False, extra=()):
    """True when a page's options may name a Deno to its yt-dlp (runtime_options): ``copy``, the yt-dlp the
    page runs, is the one the player downloaded (its versions take js-runtimes; another copy may be older and
    would fail every page on the unknown option), the user's yt-dlp config is not read (it may choose runtimes
    itself) and no Extra argument chooses runtimes (``extra``, check_extra's). Otherwise a Deno found since mpv
    started is used from mpv's next start, on its PATH."""
    return (copy is not None and copy.origin == 'downloaded' and not user_config
            and not any(name in RUNTIME_EXTRAS for name, _ in extra))


def runtime_options(started=None, found=None):
    """yt-dlp options for its JavaScript runtime. While LUXACRIS_DENO names no file: NO_RUNTIME, so yt-dlp
    does not find another Deno itself (on PATH) in its place. ``started``: the Deno mpv started with
    (MpvBackend.deno_path, '' for none; None when not known, or when names_runtime says no Deno may be named).
    A copy the player names (NAMED) found now that mpv did not start with (downloaded since, or updated with
    Update Deno) is named to yt-dlp, ``js-runtimes deno:<path>``, so the next page uses it without mpv's next
    start. Otherwise none: yt-dlp finds the one on mpv's PATH. ``found``: the Deno an attempt found (deno()), read
    once with what it runs with; None: found now."""
    copy = deno() if found is None else found
    if override_missing(copy):
        return dict(NO_RUNTIME)
    if started is not None and copy.path and copy.path != started and copy.origin in NAMED:
        return {'js-runtimes': f'deno:{copy.path}'}
    return {}


def deno_folder(copy=None):
    """The folder put first on mpv's PATH for yt-dlp's JavaScript runtime, or None: the folder of
    deno()'s copy (or ``copy``, one deno() gave) when it is LUXACRIS_DENO's, the downloaded one or a checkout's
    (NAMED); nothing for one on PATH (mpv inherits PATH) or for none. Never the current folder or a relative
    entry."""
    copy = deno() if copy is None else copy
    return Path(copy.path).parent if copy.path and copy.origin in NAMED else None


def on_path(name='yt-dlp.exe', path=None):
    """The full path of the program ``name`` in PATH's folders, or None. Only PATH itself counts:
    never the current folder (which Windows' own search tries first) and never a relative PATH
    entry, whose meaning depends on the folder mpv starts in (and which mpv's hook would also look
    up in its config folders). Only the .exe: a yt-dlp.cmd or .bat would run through cmd.exe,
    which expands %…% in the page's address (PATHEXT is not used)."""
    path = os.environ.get('PATH', '') if path is None else path
    for folder in path.split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder or not Path(folder).is_absolute():
            continue
        candidate = Path(folder) / name
        if candidate.is_file():
            return candidate.resolve()
    return None


def _found(source, path, origin):
    if ';' in str(path):
        # mpv's hook splits its path at ';' (a list of names to try).
        return Copy(source, reason='its path has a ; which the video renderer cannot pass on')
    return Copy(source, str(path), origin)


NOT_FOUND = 'none was found next to the player or on PATH, and the player has not downloaded one'


def resolve(source, own='', downloaded=True):
    """The Copy ``source`` (SOURCES) runs; ``own``: the
    user's own file, a full path to a program (.exe). ``LUXACRIS_YT_DLP`` (tests, development) takes
    Automatic's place; one that names no file leaves Automatic without a copy, with its reason
    (``override_missing``), never with another one. ``downloaded`` False: as it would be without the copy the
    player downloaded (Remove downloaded yt-dlp's question). Your own copy's reasons name its file; each has its
    kind's form too (``Copy.reason_kind``)."""
    if source == 'own':
        own = str(own or '').strip()
        if not own:
            return Copy('own', reason='no file chosen', reason_kind='your own copy has no file chosen')
        if ';' in own:
            return Copy('own', reason='its path has a ; which the video renderer cannot pass on',
                        reason_kind="your own copy's path has a ; which the video renderer cannot pass on")
        if not Path(own).is_absolute():
            # A relative path would depend on the folder mpv starts in (and mpv's config folders).
            return Copy('own', reason=f'{own} is not a full path', reason_kind='your own copy is not a full path')
        if Path(own).suffix.lower() != '.exe':
            return Copy('own', reason=f'{own} is not a program (.exe)',
                        reason_kind='your own copy is not a program (.exe)')
        if not Path(own).is_file():
            return Copy('own', reason=f'{own} is not there', reason_kind='your own copy is not there')
        return Copy('own', str(Path(own).resolve()), 'own')
    if source == 'path':
        found = on_path()
        return _found('path', found, 'path') if found else Copy('path', reason='there is no yt-dlp on PATH')
    if source == 'beside':
        found = beside_player()
        return _found('beside', found, 'beside') if found else Copy(
            'beside', reason='there is no yt-dlp.exe next to the player')
    if source == 'downloaded':
        return _downloaded() if downloaded else Copy('downloaded', reason='the player has not downloaded it')
    override = _override()
    if override:
        return override
    found = _downloaded('auto') if downloaded else Copy('auto')
    if found.path:
        return found
    for source_of, origin in ((beside_player, 'beside'), (on_path, 'path')):
        path = source_of()
        if path:
            return _found('auto', path, origin)
    return Copy('auto', reason=NOT_FOUND)


# The copy both players run is one choice (a SOURCES key and Your own copy's file), kept where the local player
# has always kept it (HKCU\Software\LuxAcris\LocalPlayer): the local player, the YouTube player and Browser setup
# each open that store themselves, so a choice saved by an earlier version is every process's from its first start.
CHOICE = ('ytdlp/source', 'ytdlp/own')


def choice_store():
    """The store of the copy both players run, the local player's (tests: a file of their own)."""
    from . import app_ids
    from .settings_check import open_store
    return open_store(app_ids.LOCAL_SCOPE)


def choice():
    """(source, own) both players run, as the viewer chose it: Automatic until a choice is saved, and for a source
    this version does not know."""
    store = choice_store()
    source = str(store.value(CHOICE[0], 'auto') or 'auto')
    return source if source in SOURCES else 'auto', str(store.value(CHOICE[1], '') or '')


def chosen():
    """The Copy both players run (``resolve`` of the viewer's choice)."""
    return resolve(*choice())


def choose(source, own, check=None):
    """Save the copy both players run. ``check``: a player's settings check, which says a write not kept."""
    store = choice_store()
    store.setValue(CHOICE[0], source)
    store.setValue(CHOICE[1], own)
    store.sync()
    if check is not None:
        check.check(store)



def probe_version(path, timeout=30):
    """(version, '') of the yt-dlp at ``path`` from its --version (with --ignore-config, so a
    config can never make it do more), or ('', why). Runs it hidden; never changes it."""
    try:
        result = subprocess.run([str(path), '--ignore-config', '--version'], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL, timeout=timeout,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        return '', 'it did not answer within %d s' % timeout
    except OSError as error:
        return '', f'it could not be started ({error.strerror or error})'
    match = VERSION.search(result.stdout or '')
    if result.returncode or not match:
        return '', 'it did not report a version'
    return match[0], ''


def format_for(quality):
    """The ytdl-format of a Quality for addresses (QUALITIES key; unknown: Best)."""
    return format_selector(QUALITIES.get(quality, QUALITIES['best'])[1])


def _quote(value):
    return f'%{len(value.encode("utf-8"))}%{value}' if value else ''


def has_profiles(browser):
    """True when Browser sign-in can choose one of ``browser``'s profiles (all but Opera)."""
    return browser in PROFILE_HOMES or browser == 'firefox'


def plain_profile(folder):
    """True for a profile's folder name the player passes to yt-dlp: a name, never a path, a colon (yt-dlp's
    BROWSER:PROFILE::CONTAINER), a variable (% or $) or ~ (yt-dlp expands them), [ or ] (yt-dlp finds Firefox's
    cookies by a pattern, where they would be one), or spaces at its ends (it trims them)."""
    folder = str(folder or '')
    return (0 < len(folder) <= 255 and folder not in ('.', '..') and folder == folder.strip() and folder.isprintable()
            and not any(c in folder for c in '\\/:%$[]') and not folder.startswith('~'))


def _home(var, rel):
    roots = BROWSER_ROOTS if BROWSER_ROOTS is not None else os.environ
    root = roots.get(var, '')
    return Path(root) / rel if root else None


def _chromium_order(folder):
    number = folder[8:] if folder.startswith('Profile ') else ''
    return (folder != 'Default', int(number) if number.isdigit() else 0, folder.lower())


def _chromium_name(folder, entry):
    """The name a Chromium browser shows for a profile (its Local State's entry): the name given to it, or for a
    profile still on its default name ('Person 1') that is signed in, the account's (given) name."""
    account = (entry.get('gaia_given_name') or entry.get('gaia_name')) if entry.get('is_using_default_name') else ''
    return str(account or entry.get('name') or folder)


def _firefox_names(ini):
    """{folder under Profiles: the name Firefox shows} from profiles.ini ({} when it cannot be read)."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(ini.read_text(encoding='utf-8-sig', errors='replace'))
    except (OSError, configparser.Error):
        return {}
    names = {}
    for section in parser.sections():
        path, name = parser.get(section, 'Path', fallback=''), parser.get(section, 'Name', fallback='')
        head, _, folder = path.replace('\\', '/').rpartition('/')
        if section.startswith('Profile') and head == 'Profiles' and folder and name:     # one in Profiles
            names[folder] = name
    return names


def browser_profiles(browser):
    """[(folder, name)] of ``browser``'s profiles on this PC, for Browser sign-in's choice: the folder is what
    yt-dlp takes after the browser (BROWSER:PROFILE, a folder of its user data or Profiles folder), the name what
    the browser shows. A Chromium browser's come from its Local State's profile list (folders that are there),
    else its folders named Default or Profile <n>, Default first; Firefox's are its Profiles folders, named by
    profiles.ini, by name. Reads no cookies; [] for Opera, a browser not on this PC or one with no profile found
    (or a folder it cannot read)."""
    try:
        return _profiles(browser)
    except OSError:
        return []


def _profiles(browser):
    if browser in PROFILE_HOMES:
        home = _home(*PROFILE_HOMES[browser])
        if home is None or not home.is_dir():
            return []
        try:
            state = json.loads((home / 'Local State').read_text(encoding='utf-8'))
            cache = state['profile']['info_cache']
            names = {str(k): _chromium_name(str(k), v) for k, v in cache.items() if isinstance(v, dict)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            names = {}
        if names:
            folders = [f for f in names if plain_profile(f) and (home / f).is_dir()]
        else:
            folders = [p.name for p in home.iterdir() if _CHROMIUM_FOLDER.fullmatch(p.name) and p.is_dir()]
        return [(f, names.get(f, f)) for f in sorted(folders, key=_chromium_order)]
    if browser == 'firefox':
        found, seen = [], set()
        for var, rel in FIREFOX_HOMES:
            home = _home(var, rel)
            profiles = home / 'Profiles' if home is not None else None
            if profiles is None or not profiles.is_dir():
                continue
            names = _firefox_names(home / 'profiles.ini')
            for p in sorted(profiles.iterdir(), key=lambda p: p.name.lower()):
                if p.is_dir() and plain_profile(p.name) and p.name not in seen:
                    seen.add(p.name)
                    found.append((p.name, names.get(p.name, p.name)))
        return sorted(found, key=lambda f: (f[1].lower(), f[0].lower()))
    return []


def cookie_source(browser, profile='', container=''):
    """yt-dlp's --cookies-from-browser value: BROWSER, or BROWSER:PROFILE for a chosen profile; for Firefox
    with a chosen container ::CONTAINER after them ('none': only the cookies outside every container)."""
    if not browser:
        return ''
    source = f'{browser}:{profile}' if profile else browser
    return f'{source}::{container}' if browser == 'firefox' and container else source


def plain_container(value):
    """True for a Firefox container's value the player passes to yt-dlp after BROWSER:PROFILE::: printable,
    never 'none' (yt-dlp's word for the cookies outside every container) nor with spaces at its ends (yt-dlp
    trims its start)."""
    value = str(value or '')
    return 0 < len(value) <= 255 and value == value.strip() and value.isprintable() and value != 'none'


_BUILT_IN = re.compile(r'userContext([^.]+)\.label')


def container_name(value):
    """A container's value as Firefox shows it: a built-in one's l10nID (userContextWork.label) by its own
    word (Work), any other as it is."""
    built_in = _BUILT_IN.fullmatch(str(value or ''))
    return built_in.group(1) if built_in else str(value or '')


def _firefox_cookies(profile=''):
    """The cookies.sqlite yt-dlp reads for Firefox (yt-dlp 2026.08.19's _firefox_cookie_dbs): under each home's
    Profiles folder, or the chosen profile's folder in it (``profile``), the file in that folder, in a folder
    below it or in Profiles\\<folder> below it, as glob finds them (never in a folder whose name starts with a
    dot); the one changed last (yt-dlp's choice: the newest by time)."""
    found = []
    for var, rel in FIREFOX_HOMES:
        home = _home(var, rel)
        if home is None:
            continue
        root = os.path.abspath(home / 'Profiles' / profile if profile else home / 'Profiles')
        for pattern in ('', '*/', 'Profiles/*/'):
            found += glob.glob(os.path.join(root, pattern, 'cookies.sqlite'))
    return max(map(Path, found), key=lambda f: f.lstat().st_mtime, default=None)


def firefox_containers(profile=''):
    """[(value, name)] of the Firefox containers Browser sign-in can choose, from the containers.json beside
    the cookies yt-dlp reads (``profile``'s, or for '' the profile used last). ``value`` is what yt-dlp
    matches after BROWSER:PROFILE:: (yt-dlp 2026.08.19): a container's own name, or for Firefox's built-in
    ones that have none (Personal, Work, Banking, Shopping) their whole l10nID (``userContextWork.label``);
    ``name`` is what Firefox shows (a built-in one by its English word). Only the containers Firefox shows
    (public), a value once (yt-dlp takes the first that has it), never one plain_container refuses (a name
    with spaces at its ends is left out without a note, as a profile's folder is). Reads no cookies; [] when there is no such
    file or it does not read."""
    try:
        cookies = _firefox_cookies(profile)
        data = json.loads((cookies.parent / 'containers.json').read_text(encoding='utf-8')) if cookies else {}
    except (OSError, ValueError):
        return []
    identities = data.get('identities') if isinstance(data, dict) else None
    found, seen = [], set()
    for identity in identities if isinstance(identities, list) else []:
        if not isinstance(identity, dict):
            continue
        name, built_in = identity.get('name'), _BUILT_IN.fullmatch(str(identity.get('l10nID') or ''))
        values = [v for v in (name, built_in.group() if built_in else None) if isinstance(v, str) and v]
        value = values[0] if values else ''
        first = value not in seen
        seen.update(values)
        if (first and identity.get('public') is True and type(identity.get('userContextId')) is int
                and plain_container(value)):
            found.append((value, container_name(value)))
    return found


def browser_label(source):
    """Browser sign-in's browser as the player's messages and the Playback log name it: 'Chrome', or for a
    chosen profile (BROWSER:PROFILE) 'the chosen Chrome profile' (never the profile's name: it can be a
    person's); for a chosen Firefox container (BROWSER:PROFILE::CONTAINER) 'the chosen Firefox container'
    (and profile), never its name either."""
    head, _, container = str(source or '').partition('::')
    browser, _, profile = head.partition(':')
    name = BROWSERS.get(browser, browser or 'the browser')
    if container and container != 'none':
        return f'the chosen {name} profile and container' if profile else f'the chosen {name} container'
    return f'the chosen {name} profile' if profile else name


def raw_options(user_config=False, extra=(), browser='', started=None, copy=None, found=None):
    """mpv's ytdl-raw-options for a page: BASE_OPTIONS, CLEAN_OPTIONS unless ``user_config``,
    runtime_options (NO_RUNTIME while LUXACRIS_DENO names no file; a Deno mpv did not start with, ``started``,
    when names_runtime allows it for ``copy``, the page's yt-dlp; ``found``: the Deno the attempt found),
    ``--cookies-from-browser <browser>`` when ``browser`` (cookie_source's) with ``--no-cookies`` (the last word on
    yt-dlp's command line, after the user's configuration: no cookie file of theirs beside it), then ``extra``
    [(option, value)] (check_extra's), which replace an own option of the same name. Values keep their commas
    (mpv's %bytes% quoting)."""
    pairs = dict(BASE_OPTIONS)
    if not user_config:
        pairs.update(CLEAN_OPTIONS)
    pairs.update(runtime_options(started if names_runtime(copy, user_config, extra) else None, found))
    if browser:
        pairs.update({'no-cookies': '', 'cookies-from-browser': browser})
    for name, value in extra:
        pairs[name] = value or ''
    return ','.join(f'{name}={_quote(value)}' for name, value in pairs.items())


# -- Extra arguments ---------------------------------------------------------------------------
RUNS = 'runs another program'
WRITES = 'writes or deletes files'
READS = 'reads files on this PC'
OUTPUT = "changes what yt-dlp tells the player"
REFUSED = {
    **dict.fromkeys(('exec', 'exec-before-download', 'netrc-cmd', 'ffmpeg-location', 'downloader',
                     'downloader-args', 'postprocessor-args', 'use-postprocessor', 'sponskrub-location',
                     'sponskrub-args', 'js-runtimes'), RUNS),
    'remote-components': 'fetches code from the web to run',
    **dict.fromkeys(('output', 'paths', 'print-to-file', 'write-annotations', 'write-comments',
                     'write-description', 'write-info-json', 'write-playlist-metafiles', 'write-thumbnail',
                     'write-all-thumbnails', 'write-link', 'write-url-link', 'write-webloc-link',
                     'write-desktop-link', 'write-pages', 'download-archive', 'force-write-archive',
                     'cache-dir', 'rm-cache-dir', 'split-chapters', 'xattrs', 'xattr-set-filesize'), WRITES),
    'cookies': 'writes the cookie file back (use Browser sign-in)',
    'no-simulate': 'downloads the video to a file',
    **dict.fromkeys(('batch-file', 'load-info-json', 'load-pages', 'netrc', 'netrc-location', 'client-certificate',
                     'client-certificate-key'), READS),
    'enable-file-urls': 'lets yt-dlp open files on this PC',
    **dict.fromkeys(('dump-json', 'dump-single-json', 'print', 'print-json', 'get-description', 'get-duration',
                     'get-filename', 'get-format', 'get-id', 'get-thumbnail', 'get-title', 'get-url',
                     'list-formats', 'list-formats-as-table', 'list-formats-old', 'list-subs', 'list-thumbnails',
                     'list-extractors', 'extractor-descriptions', 'list-impersonate-targets', 'dump-user-agent',
                     'help', 'version', 'flat-playlist', 'no-flat-playlist', 'simulate', 'skip-download',
                     'dump-pages', 'youtube-print-sig-code', 'print-traffic', 'quiet', 'no-quiet'), OUTPUT),
    'format': 'Quality on this page sets the format',
    **dict.fromkeys(('ignore-config', 'config-locations', 'no-config-locations', 'plugin-dirs',
                     'no-plugin-dirs'), 'Use my yt-dlp config and plugins sets it'),
    **dict.fromkeys(('update', 'update-to'), 'the player never updates a copy this way (use Update)'),
    **dict.fromkeys(('cookies-from-browser', 'no-cookies-from-browser'),
                    'Browser sign-in sets it, only for the sites you list'),
    **dict.fromkeys(('username', 'password', 'video-password', 'twofactor', 'ap-username', 'ap-password',
                     'client-certificate-password'),
                    "a sign-in name or password would be kept in plain text in the player's settings"),
    # Browser sign-in's cookies (and a page's own) travel only over verified connections.
    **dict.fromkeys(('no-check-certificates', 'prefer-insecure', 'legacy-server-connect'),
                    'it would send pages, and Browser sign-in, over connections that are not verified'),
    'alias': 'it defines new options',
    'bidi-workaround': 'it stops yt-dlp on Windows',
    'preset-alias': 'a preset sets download and output options',
}
EXTRA_LIMIT = 2000
# --add-headers FIELD:VALUE with one of these fields is a secret kept in plain text.
SECRET_HEADERS = ('cookie', 'authorization', 'proxy-authorization')
# A proxy given with user:password@ keeps a password in plain text too.
PROXY_OPTIONS = ('proxy', 'geo-verification-proxy', 'cn-verification-proxy')


class ExtraError(ValueError):
    """Extra arguments refused; the message says which and why."""


def _shown(name):
    """An option's name as typed, cut short (messages and the Playback log never show a value)."""
    return name if len(name) <= 40 else name[:40] + '…'


def _long_option(name):
    """(the option ``name`` is, as yt-dlp would read it: a unique prefix counts, and its values)."""
    if name in ytdlp_options.LONG:
        return ytdlp_options.LONG[name]
    matches = {value for key, value in ytdlp_options.LONG.items() if key.startswith(name)}
    if len(matches) == 1:
        return matches.pop()
    if matches:
        raise ExtraError(f'--{_shown(name)} could be one of several options: write it in full')
    raise ExtraError(f'--{_shown(name)} is not an option of yt-dlp {ytdlp_options.VERSION}')


def check_extra(text):
    """[(option, value)] of Extra arguments ``text`` (yt-dlp's own syntax: ``--option value``,
    ``--option=value``, ``-x``); ExtraError for anything the player refuses, with the reason."""
    text = str(text or '').strip()
    if not text:
        return []
    if len(text) > EXTRA_LIMIT:
        raise ExtraError(f'Extra arguments are limited to {EXTRA_LIMIT} characters')
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError as error:
        raise ExtraError(f'Extra arguments could not be read: {error}') from None
    found, seen, at = [], set(), 0
    while at < len(tokens):
        token = tokens[at]
        at += 1
        value = None
        if token == '--':
            raise ExtraError('-- would end the options: addresses are opened with Open URL…')
        if token.startswith('--'):
            name, equals, value = token[2:].partition('=')
            if not equals:
                value = None
            if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', name):
                raise ExtraError(f'--{_shown(name)} is not an option')
        elif token.startswith('-') and len(token) > 1:
            if len(token) != 2:
                raise ExtraError(f'{token[:2]}…: write short options one at a time, or the long name')
            name = ytdlp_options.SHORT.get(token[1])
            if name is None:
                raise ExtraError(f'{token} is not an option of yt-dlp {ytdlp_options.VERSION}')
        else:
            # The word itself is not shown: it could be a value (a password).
            raise ExtraError('a word that is not an option was given: addresses are opened with Open URL…, '
                             'and each value follows its option')
        option, count = _long_option(name)
        shown = f'--{option}'
        reason = REFUSED.get(option)
        if reason:
            raise ExtraError(f'{shown} is refused: {reason}')
        if count > 1:
            raise ExtraError(f'{shown} takes {count} values; the player can pass one per option')
        if count == 0 and value is not None:
            raise ExtraError(f'{shown} takes no value')
        if count == 1 and value is None:
            if at >= len(tokens):
                raise ExtraError(f'{shown} needs a value')
            value = tokens[at]
            at += 1
        if count == 1 and not value:
            raise ExtraError(f'{shown} needs a value')
        if option == 'add-headers' and value.partition(':')[0].strip().lower() in SECRET_HEADERS:
            raise ExtraError(f"{shown} {value.partition(':')[0].strip()}: is refused: a cookie or a sign-in token "
                             "would be kept in plain text in the player's settings (use Browser sign-in)")
        # Any '@': where an address's sign-in ends is read differently by each reader (a '?', '#' or '\\'
        # before it, leading spaces or control characters), so none is passed.
        if option in PROXY_OPTIONS and '@' in value:
            raise ExtraError(f"{shown} with an '@' in it is refused: it could carry a sign-in name or password, "
                             "which would be kept in plain text in the player's settings")
        if option in seen:
            raise ExtraError(f'{shown} is given twice')
        seen.add(option)
        found.append((option, value or ''))
    return found


# -- Browser sign-in's sites ---------------------------------------------------------------------
# Names under which anyone can have a site (a listed one would match all of them): the usual
# second-level names of country domains (co.uk, com.au, ne.jp: SECOND_LEVEL under a two-letter
# domain) and the shared hosting domains video sites are often found on. Not the whole public
# suffix list: a short list that refuses the names a user is likely to type.
SECOND_LEVEL = frozenset(('ac', 'co', 'com', 'edu', 'go', 'gob', 'gov', 'gv', 'ltd', 'me', 'mil', 'ne', 'net',
                          'nic', 'nom', 'or', 'org', 'plc', 'sch'))
SHARED_HOSTS = frozenset((
    'appspot.com', 'azurewebsites.net', 'blogspot.com', 'cloudfront.net', 'firebaseapp.com', 'fly.dev',
    'github.io', 'gitlab.io', 'glitch.me', 'herokuapp.com', 'neocities.org', 'netlify.app', 'ngrok.io',
    'onrender.com', 'pages.dev', 'r2.dev', 's3.amazonaws.com', 'vercel.app', 'web.app', 'workers.dev',
    'wordpress.com'))


def public_suffix(host):
    """True when ``host`` is a name many unrelated sites share (co.uk, github.io)."""
    labels = host.split('.')
    if len(labels) == 2 and len(labels[1]) == 2 and labels[0] in SECOND_LEVEL:
        return True
    return host in SHARED_HOSTS


def check_sites(text):
    """The sites of a typed list (commas, spaces or lines; an address counts by its host; a
    leading www. or *. is dropped), lower case and in order; ExtraError for one that is not a
    host name."""
    sites = []
    for item in re.split(r'[\s,;]+', str(text or '').strip()):
        if not item:
            continue
        try:
            host = urlsplit(item).hostname if '://' in item else item.split('/')[0]
        except ValueError:          # an address urlsplit cannot read (https://[abc)
            host = ''
        host = (host or '').lower().rstrip('.')
        for prefix in ('*.', 'www.'):
            if host.startswith(prefix):
                host = host[len(prefix):]
        if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]', host):
            raise ExtraError(f'{item} is not a site name such as youtube.com')
        if public_suffix(host):
            raise ExtraError(f'{host} is shared by many sites: name the site itself, such as bbc.co.uk')
        if host not in sites:
            sites.append(host)
    return sites


def site_of(url, sites):
    """The listed site ``url`` belongs to (its host, or a subdomain of it), or None."""
    try:
        host = (urlsplit(url).hostname or '').lower().rstrip('.')
    except ValueError:
        return None
    return next((site for site in sites if host == site or host.endswith('.' + site)), None)


# -- Failures ------------------------------------------------------------------------------------
# (kind, what yt-dlp or mpv says, lower case), in the order they are tried: the first that matches
# names the reason. Only mpv's own lines count, never the player's ("Player: ...").
FAILURES = (
    # an entry of a page's playlist its player gave no options (mpv_scripts/ytdlp_addresses.lua says it)
    ('unanswered', ('gave this playlist entry no options',)),
    ('missing', ('youtube-dl failed: not found or not enough permissions',)),
    ('old', ('no such option', 'unsupported option', 'is no longer supported; please update',
             'yt-dlp is out of date', 'nsig extraction failed', 'signature extraction failed')),
    ('drm', ('drm protected', 'drm-protected', 'is drm protected')),
    ('cookies', ('cookie database', 'cookies database', 'decrypt with dpapi', 'failed to decrypt',
                 'unsupported browser specified for cookies', 'could not find firefox',
                 'could not find chrome', 'could not find edge')),
    ('private', ('private video', 'this video is private', 'video is private', 'is a private video')),
    ('geo', ('not available in your country', 'not available from your location', 'in your region',
             'geo restrict', 'geo-restrict', 'georestrict', 'blocked it in your country',
             'available in your country')),
    ('signin', ('sign in', 'sign-in', 'log in', 'login required', 'members-only', 'members only',
                'join this channel', 'registered users', 'use --cookies', 'authentication')),
    ('removed', ('video unavailable', 'has been removed', 'no longer available', 'does not exist',
                 'http error 404', 'http error 410', 'has been terminated', 'was deleted', 'has been deleted')),
    ('unsupported', ('unsupported url',)),
    ('network', ('unable to download webpage', 'unable to download api', 'urlopen error', 'getaddrinfo failed',
                 'name or service not known', 'temporary failure in name resolution', 'failed to resolve',
                 'timed out', 'connection refused', 'connection reset', 'connection aborted',
                 'no connection could be made', 'network is unreachable', 'errno 11001', 'unable to connect',
                 'certificate verify failed', 'http error 5', 'remote end closed connection')),
    ('old', ('confirm you are on the latest version', 'unable to extract')),
)
# yt-dlp's warning that a site needs a JavaScript runtime (Deno by default), which the player does not
# ship. yt-dlp prints it for every such page without one, also when the page
# then fails for another reason, so it names the reason only when no kind above matches and yt-dlp's
# error, if any, is one a missing runtime leads to (the formats it could not unlock).
JS_RUNTIME = ('no supported javascript runtime', 'supported javascript runtime')
JS_RUNTIME_ERRORS = ('requested format is not available', 'only images are available',
                  'no video formats found', 'n challenge', 'challenge solving failed')
PLACE = 'Video ▸ Addresses'
# Where Browser sign-in's page is, which its failures name: the local player's, and the YouTube player's own window's.
SIGNIN_PLACE, WINDOW_SIGNIN_PLACE = f'{PLACE} ▸ Browser sign-in', 'Video ▸ Browser sign-in'
REASONS = {
    'missing': "yt-dlp is not installed{why}, so pages cannot open. Download it or choose another copy: "
               f"{PLACE} ▸ yt-dlp.",
    'old': f'yt-dlp may be too old for this page: update it or choose a newer copy ({PLACE} ▸ yt-dlp).',
    'runtime': ('yt-dlp needs a JavaScript runtime for this page and found none: download Deno '
                f'({PLACE} ▸ yt-dlp ▸ Download Deno…) or put your own deno.exe on PATH, then try again.'),
    'runtime_later': 'yt-dlp needs a JavaScript runtime for this page: Deno is there now; try again.',
    'runtime_restart': ('yt-dlp needs a JavaScript runtime for this page: Deno is there now, and the player '
                        'uses it from its next start.'),
    'runtime_override': 'yt-dlp needs a JavaScript runtime for this page, and none is used: {why}',
    'override': '{why}',
    'unanswered': 'The player did not give this entry its options in time: try it again.',
    'drm': 'The video is protected by DRM and cannot play here.',
    'cookies': "Browser sign-in could not read {browser}'s cookies: close the browser and try again, "
               'or choose another one ({place}).',
    'container': ('Browser sign-in did not find the chosen Firefox container (removed or renamed): choose another '
                  'container ({place}).'),
    'profile': "Browser sign-in found no cookies for {browser} on this PC (removed, or never opened): choose "
               'another profile ({place}).',
    'private': 'The video is private.',
    'geo': 'The video is not available in your country.',
    'signin': 'The site wants you to sign in. Browser sign-in can use your browser\'s sign-in for the '
              'sites you list ({place}).',
    'signin_used': "The site wants you to sign in, and {browser}'s sign-in did not give access: sign in "
                   'there, or choose the browser or profile you are signed in with.',
    'removed': 'The video was removed or does not exist.',
    'unsupported': 'yt-dlp does not support this site, and the address is not a stream mpv can open.',
    'network': 'The site could not be reached: check the connection, or try again later.',
}
_URL = re.compile(r'https?://\S+', re.I)
_MODULE = re.compile(r'\[[\w/.-]+\] ')     # the start of an mpv module's line: "[ffmpeg] ", "[vo/gpu-next] "


def _hooked(log):
    """mpv's lines of ``log`` that count for a page: once the hook ran, only what it said (its lines, and the lines
    that continue one; mpv's own first try at a page can fail in its own words: an HTTP 404 of a page that is not
    one), and those lines of the hook. The hook's lines are mpv's ytdl hook's and those of the player's script that
    runs before it for each entry of a page's playlist (mpv_scripts/ytdlp_addresses.lua)."""
    lines = [line for line in str(log or '').splitlines() if not line.startswith('Player:')]
    hooked, inside = [], False
    for line in lines:
        inside = line.startswith(('[ytdl_hook]', '[ytdlp_addresses]')) or (inside and not _MODULE.match(line))
        if inside:
            hooked.append(line)
    return hooked or lines, hooked


def said(log):
    """yt-dlp's own words for a page it could not open (its first error, the address left out), as the player
    quotes them, or None when yt-dlp said no error."""
    errors = [line for line in _hooked(log)[1] if 'error:' in line.lower()]
    if not errors:
        return None
    words = _URL.sub('<address>', errors[0].split('ERROR:', 1)[-1].split('error:', 1)[-1]).strip()
    return f'yt-dlp could not open the page: {words[:200]}'


def failure(log, copy=None, browser='', started_deno=None, opened_deno=None, names=False, unnamed=False,
            place=SIGNIN_PLACE):
    """(kind, text) of a page that failed, from mpv's ``log`` of the address (the backend's
    last_log), or None when yt-dlp said nothing the player knows. ``copy``: the Copy that ran
    (one that is not there is 'missing' whatever the log says); ``browser``: Browser sign-in's,
    when it was used for this address (cookie_source's); ``started_deno``: the Deno mpv started with (the backend's
    ``deno_path``, '' for none; None when not known); ``opened_deno``: the Deno found when the page
    opened (None: the one mpv started with); ``names``: whether a page names a Deno now (names_runtime).
    For want of a runtime, with a Deno the player names found now: one that came while the page opened
    and that the next page has (named, or the one mpv started with) says try again ('runtime_later'); one
    the page's yt-dlp is not told of, mpv's next start ('runtime_restart'); the Deno the page opened with,
    named and failing, the reason for none, so neither repeats. ``unnamed``: a copy's reason without its path
    (Copy.unnamed_reason), for words a web page shows. ``place``: where the player's Browser sign-in page is."""
    lines, hooked = _hooked(log)
    text = '\n'.join(lines).lower()
    name = browser_label(browser)
    kind = None
    if copy is not None and not copy.path:
        kind = 'override' if override_missing(copy) else 'missing'
    else:
        kind = next((kind for kind, marks in FAILURES if any(mark in text for mark in marks)), None)
    if kind in (None, 'cookies') and '::' in browser and 'containers.json' in text:
        kind = 'container'              # the chosen container is gone, or its profile has none
    errors = [line for line in hooked if 'error:' in line.lower()]
    if kind is None and any(mark in text for mark in JS_RUNTIME):
        told = '\n'.join(errors).lower()
        if not errors or any(mark in told for mark in JS_RUNTIME_ERRORS):
            kind = 'runtime'
    if kind is None:
        words = said(log)
        return ('other', words) if words else None
    runtime = deno() if kind == 'runtime' else None
    if runtime is not None and override_missing(runtime):
        kind, copy = 'runtime_override', runtime     # LUXACRIS_DENO names no file: its reason
    elif kind == 'runtime' and started_deno is not None and runtime.path:
        opened = started_deno if opened_deno is None else opened_deno
        if runtime.path != opened and (runtime.path == started_deno or names and runtime.origin in NAMED):
            kind = 'runtime_later'      # came while the page opened, and the next page has it
        elif runtime.path != started_deno and runtime.origin in NAMED and not names:
            kind = 'runtime_restart'    # not named to this yt-dlp (names_runtime): mpv's next start has it
    if kind == 'signin' and browser:
        kind = 'signin_used'
    if (kind == 'cookies' and browser.partition('::')[0].partition(':')[2] and 'could not find' in text
            and 'cookies database' in text):
        kind = 'profile'                # the chosen profile's folder is gone
    reason = (copy.unnamed_reason if unnamed else copy.reason) if copy is not None else ''
    if kind in ('override', 'runtime_override'):
        why = reason
    else:
        why = f': {reason}' if kind == 'missing' and reason else ''
    return kind, REASONS[kind].format(why=why, browser=name, place=place)
