# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris.ytdlp (design 11.30): which yt-dlp runs, what it is told, Extra arguments' rules and what a
failed page's yt-dlp output means. Nothing here reaches the network or runs a real yt-dlp: a
stub stands in for one."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from luxacris import component_updates as updates
from luxacris import ytdlp, ytdlp_options
from luxacris.ytdlp import Copy, ExtraError, check_extra, check_sites, failure, raw_options, resolve, site_of


def options_of(raw):
    """mpv's ytdl-raw-options text as a dict (the %bytes% quoting undone)."""
    found, at = {}, 0
    while at < len(raw):
        name, _, rest = raw[at:].partition('=')
        at += len(name) + 1
        if raw[at:at + 1] == '%':
            size, _, rest = raw[at + 1:].partition('%')
            start = at + 1 + len(size) + 1
            value = raw[start:start + int(size)]
            at = start + int(size) + 1
        else:
            value = ''
            at += 1
        found[name] = value
    return found


def test_the_player_tells_yt_dlp_to_leave_the_users_config_and_plugins_alone_by_default():
    assert options_of(raw_options()) == {
        'write-subs': '', 'write-auto-subs': '', 'sub-langs': 'all', 'extractor-args': 'youtube:skip=translated_subs',
        'no-update': '', 'ignore-config': '', 'no-plugin-dirs': ''}
    opted_in = options_of(raw_options(user_config=True))
    assert 'ignore-config' not in opted_in and 'no-plugin-dirs' not in opted_in and 'no-update' in opted_in


def test_browser_sign_in_and_extra_arguments_join_the_options():
    extra = check_extra('--extractor-args "youtube:player_client=web,mweb" --geo-bypass --impersonate=chrome')
    found = options_of(raw_options(extra=extra, browser='firefox'))
    assert found['cookies-from-browser'] == 'firefox'
    # The user's option of the same name takes the player's place; commas survive mpv's list syntax.
    assert found['extractor-args'] == 'youtube:player_client=web,mweb'
    assert found['geo-bypass'] == '' and found['impersonate'] == 'chrome'


def test_quality_for_addresses_is_the_youtube_players_format_choice():
    from luxacris.config import format_selector
    assert ytdlp.format_for('best') == format_selector(0) == 'bestvideo+bestaudio/best'
    assert ytdlp.format_for('1080') == format_selector(1080)
    assert ytdlp.format_for('nonsense') == format_selector(0)
    assert [name for name, _ in ytdlp.QUALITIES.values()] == ['Best', '2160p', '1440p', '1080p', '720p']


@pytest.mark.parametrize('text, expected', [
    ('', []),
    ('--geo-bypass', [('geo-bypass', '')]),
    ('--proxy socks5://127.0.0.1:1080 --socket-timeout=15', [('proxy', 'socks5://127.0.0.1:1080'), ('socket-timeout', '15')]),
    ('-4', [('force-ipv4', '')]),
    ('--sub-langs "en.*,ja"', [('sub-langs', 'en.*,ja')]),
    ('--geo-bypass-c DE', [('geo-bypass-country', 'DE')]),         # a unique prefix, as yt-dlp reads it
    ('--ies youtube', [('use-extractors', 'youtube')]),                # an alias, by the option's own name
])
def test_extra_arguments_are_read_as_yt_dlp_reads_them(text, expected):
    assert check_extra(text) == expected


@pytest.mark.parametrize('text, reason', [
    ('--exec "calc.exe"', '--exec is refused: runs another program'),
    ('--exec-before-download x', 'runs another program'),
    ('--netrc-cmd x', 'runs another program'),
    ('--ffmpeg-location C:/x', 'runs another program'),
    ('--use-postprocessor X', 'runs another program'),
    ('--exe calc', 'could be one of several options'),
    ('-o "%(title)s.%(ext)s"', '--output is refused: writes or deletes files'),
    ('--output=x', 'writes or deletes files'),
    ('--paths home:C:/x', 'writes or deletes files'),
    ('--print-to-file title x.txt', 'writes or deletes files'),
    ('--write-info-json', 'writes or deletes files'),
    ('--download-archive a.txt', 'writes or deletes files'),
    ('--rm-cache-dir', 'writes or deletes files'),
    ('--cookies c.txt', 'writes the cookie file back'),
    ('--no-simulate', 'downloads the video'),
    ('--batch-file a.txt', 'reads files on this PC'),
    ('--enable-file-urls', 'open files on this PC'),
    ('-j', "changes what yt-dlp tells the player"),
    ('--print title', "changes what yt-dlp tells the player"),
    ('-f best', 'Quality on this page sets the format'),
    ('--config-locations x.conf', 'Use my yt-dlp config and plugins sets it'),
    ('--plugin-dirs C:/p', 'Use my yt-dlp config and plugins sets it'),
    ('-U', 'never updates a copy this way'),
    ('--cookies-from-browser chrome', 'Browser sign-in sets it'),
    ('--password hunter2', 'plain text'),
    ('--alias a b', 'defines new options'),
    ('-t mp4', 'a preset sets download and output options'),
    ('--replace-in-metadata title a b', 'takes 3 values'),
    ('--geo-bypass=yes', 'takes no value'),
    ('--proxy', 'needs a value'),
    ('--proxy=', 'needs a value'),
    ('--proxy a --proxy b', 'given twice'),
    ('https://example.com/v', 'addresses are opened with Open URL'),
    ('--geo-bypass extra', 'is not an option'),
    ('--', '-- would end the options'),
    ('-xv', 'one at a time'),
    ('--frobnicate', f'not an option of yt-dlp {ytdlp_options.VERSION}'),
    ('--Proxy x', 'is not an option'),
    ('--proxy "unclosed', 'could not be read'),
    ('--netrc', 'reads files on this PC'),
    ('--netrc-location C:/n', 'reads files on this PC'),
    ('--client-certificate C:/c.pem', 'reads files on this PC'),
    ('--client-certificate-key C:/k.pem', 'reads files on this PC'),
    ('--no-check-certificates', 'connections that are not verified'),
    ('--no-check-certificate', 'connections that are not verified'),
    ('--prefer-insecure', 'connections that are not verified'),
    ('--legacy-server-connect', 'connections that are not verified'),
    ('--bidi-workaround', 'it stops yt-dlp on Windows'),
    ('--add-headers "Cookie: SID=1"', '--add-headers Cookie: is refused: a cookie or a sign-in token'),
    ('--add-headers authorization:Bearer', 'a cookie or a sign-in token'),
    ('--add-headers=Proxy-Authorization:x', 'a cookie or a sign-in token'),
    ('--geo-bypass ' * 200, 'limited to 2000 characters'),
])
def test_extra_arguments_refuse_what_is_dangerous_or_owned_with_a_reason(text, reason):
    with pytest.raises(ExtraError, match=reason.replace('(', r'\(').replace(')', r'\)').replace('.', r'\.')):
        check_extra(text)


def test_a_harmless_header_passes():
    assert check_extra('--add-headers "Referer: https://example.com/"') == [
        ('add-headers', 'Referer: https://example.com/')]


@pytest.mark.parametrize('text', [
    '--pasword=hunter2', '--unknown-flag=hunter2', '--Proxy=hunter2', '-phunter2', 'hunter2',
    '--geo-bypass hunter2', '--add-headers "Cookie: hunter2"',
])
def test_a_refusal_never_shows_a_value(text):
    with pytest.raises(ExtraError) as refused:
        check_extra(text)
    assert 'hunter2' not in str(refused.value)


def test_every_refused_option_exists_in_the_tables_yt_dlp(monkeypatch):
    known = {canonical for canonical, _ in ytdlp_options.LONG.values()}
    assert set(ytdlp.REFUSED) <= known
    # The table is the pinned release's (scripts/ytdlp_option_table.py checks the version it writes).
    # scripts/ on the path for this test only: it has a golden_frames.py of its own.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    from ytdlp_option_table import TABLE_VERSION
    assert ytdlp_options.VERSION == TABLE_VERSION


def test_the_option_table_matches_the_yt_dlp_it_was_made_from(monkeypatch):
    yt_dlp = pytest.importorskip('yt_dlp')
    if yt_dlp.version.__version__ != ytdlp_options.VERSION:
        pytest.skip('another yt-dlp in this Python')
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))
    import ytdlp_option_table
    assert ytdlp_option_table.source(*ytdlp_option_table.table()) == \
        Path(ytdlp_options.__file__).read_text(encoding='utf-8')


def test_sites_are_host_names_and_match_their_subdomains():
    assert check_sites('YouTube.com, https://www.vimeo.com/123\n*.twitch.tv; youtube.com') == \
        ['youtube.com', 'vimeo.com', 'twitch.tv']
    for bad in ('youtube', 'you tube.com', 'exa_mple.com', '-x.com', 'http://', '..', 'https://[abc'):
        with pytest.raises(ExtraError, match='is not a site name'):
            check_sites(bad)
    # A name many sites share would sign in on all of them: refused, the site itself is not.
    for shared in ('co.uk', '*.com.au', 'https://ne.jp/', 'github.io', 'www.blogspot.com'):
        with pytest.raises(ExtraError, match='is shared by many sites'):
            check_sites(shared)
    assert check_sites('bbc.co.uk, someone.github.io, abc.net.au') == ['bbc.co.uk', 'someone.github.io', 'abc.net.au']
    sites = ['youtube.com', 'vimeo.com']
    assert site_of('https://www.youtube.com/watch?v=x', sites) == 'youtube.com'
    assert site_of('https://music.YOUTUBE.com./x', sites) == 'youtube.com'
    assert site_of('https://player.vimeo.com/video/1', sites) == 'vimeo.com'
    assert site_of('https://notyoutube.com/x', sites) is None
    assert site_of('https://youtube.com.evil.example/x', sites) is None
    assert site_of('https://[::1/x', sites) is None


# What yt-dlp says (through mpv's hook) for each kind of failure, and the reason the player gives.
FAILURES = [
    ('missing', '[ytdl_hook] youtube-dl failed: not found or not enough permissions', 'yt-dlp is not installed'),
    # The player ships no JavaScript runtime for yt-dlp.
    ('runtime', '[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found. Only deno is '
     'enabled by default\n[ytdl_hook] ERROR: [youtube] abc: Requested format is not available',
     'needs a JavaScript runtime'),
    ('old', '[ytdl_hook] Usage: yt-dlp [OPTIONS] URL\n[ytdl_hook] yt-dlp: error: no such option: --no-plugin-dirs',
     'yt-dlp may be too old'),
    ('old', '[ytdl_hook] ERROR: [youtube] abc: Unable to extract yt initial data; please report this issue on '
            'https://github.com/yt-dlp/yt-dlp/issues . Confirm you are on the latest version using yt-dlp -U',
     'yt-dlp may be too old'),
    ('drm', '[ytdl_hook] ERROR: [Foo] 123: This video is DRM protected', 'protected by DRM'),
    ('cookies', '[ytdl_hook] ERROR: Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271',
     "could not read Firefox's cookies"),
    ('cookies', '[ytdl_hook] ERROR: Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927',
     'Browser sign-in could not read'),
    ('private', "[ytdl_hook] ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video",
     'The video is private.'),
    ('geo', '[ytdl_hook] ERROR: [youtube] abc: The uploader has not made this video available in your country',
     'not available in your country'),
    ('geo', '[ytdl_hook] ERROR: [Vimeo] 1: This video is not available from your location due to geo restriction',
     'not available in your country'),
    ('signin', "[ytdl_hook] ERROR: [youtube] abc: Sign in to confirm you're not a bot. Use --cookies-from-browser",
     'The site wants you to sign in. Browser sign-in can'),
    ('signin', '[ytdl_hook] ERROR: [Patreon] 1: This video is only available for registered users',
     'wants you to sign in'),
    ('removed', '[ytdl_hook] ERROR: [youtube] abc: Video unavailable. This video has been removed by the uploader',
     'removed or does not exist'),
    ('removed', '[ytdl_hook] ERROR: [generic] Unable to download webpage: HTTP Error 404: Not Found',
     'removed or does not exist'),
    ('unsupported', '[ytdl_hook] ERROR: Unsupported URL: https://example.com/page', 'does not support this site'),
    ('network', '[ytdl_hook] ERROR: [generic] Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>',
     'could not be reached'),
    ('network', '[ytdl_hook] ERROR: [generic] Unable to download webpage: The read operation timed out',
     'could not be reached'),
]


@pytest.fixture
def no_runtime(monkeypatch):
    """No JavaScript runtime anywhere (a checkout's .tools\\deno, PATH): the runtime reason is the one
    for none."""
    monkeypatch.setattr(ytdlp, 'deno', lambda: Copy('deno', reason=ytdlp.DENO_NOT_FOUND))


@pytest.mark.parametrize('kind, log, text', FAILURES)
def test_a_failed_page_gets_a_short_reason(kind, log, text, no_runtime):
    copy = Copy('auto', 'C:/yt-dlp.exe', 'path', '2026.08.19')
    browser = 'firefox' if kind == 'cookies' else ''
    found = failure('[ffmpeg] something\n' + log + '\nPlayer: address: yt-dlp · sign in', copy, browser)
    assert found is not None and found[0] == kind and text in found[1], found


def test_sign_in_used_and_still_refused_says_so():
    log = "[ytdl_hook] ERROR: [youtube] abc: Sign in to confirm your age"
    assert failure(log, Copy('auto', 'x', 'path'), 'edge') == (
        'signin_used', "The site wants you to sign in, and Edge's sign-in did not give access: sign in there, "
        'or choose the browser or profile you are signed in with.')


def browser_roots(tmp_path, monkeypatch):
    """The test's own LOCALAPPDATA and APPDATA for Browser sign-in's profiles (ytdlp.BROWSER_ROOTS)."""
    local, roaming = tmp_path / 'local', tmp_path / 'roaming'
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {'LOCALAPPDATA': str(local), 'APPDATA': str(roaming)})
    return local, roaming


def test_browser_sign_in_lists_a_chromium_browsers_profiles_by_their_names(tmp_path, monkeypatch):
    assert ytdlp.BROWSER_ROOTS == {}            # conftest: no test reads the browsers of this PC
    local, _ = browser_roots(tmp_path, monkeypatch)
    home = local / 'Google' / 'Chrome' / 'User Data'
    for folder in ('Default', 'Profile 3', 'Profile 12', 'Profile 2', 'Profile 6', 'Profile 7', 'System Profile',
                   'Guest Profile', 'Default.old', 'Profile 5 copy'):
        (home / folder).mkdir(parents=True)
    (home / 'Profile 4').write_bytes(b'')        # a file, not a profile
    state = home / 'Local State'
    state.write_text(json.dumps({'profile': {'info_cache': {
        'Profile 12': {'name': 'Work', 'gaia_given_name': 'Ann', 'is_using_default_name': False},
        'Default': {'name': 'Person 1'}, 'Profile 3': {'name': 'Home'}, 'Profile 2': {'name': 'Person 2',
        'is_using_default_name': True, 'gaia_name': 'Ann Lee', 'gaia_given_name': 'Ann'},
        'Profile 6': {'name': 'Person 3', 'is_using_default_name': True, 'gaia_name': 'Bo Ek'},
        'Profile 7': {'is_using_default_name': True},
        'Profile 9': {'name': 'Gone'}, '..': {'name': 'Up'}}}}), encoding='utf-8')
    # The browser's own list, Default first and then by number, of the folders that are there and are
    # names (never "..", a path); a folder the list does not name (a removed profile's) is not offered. A
    # signed-in profile on its default name shows the account's given name (its full name when it has no given
    # name); one named by the user, its name; an entry with no name at all, its folder.
    assert ytdlp.browser_profiles('chrome') == [('Default', 'Person 1'), ('Profile 2', 'Ann'), ('Profile 3', 'Home'),
                                                ('Profile 6', 'Bo Ek'), ('Profile 7', 'Profile 7'),
                                                ('Profile 12', 'Work')]
    # No list, or one that cannot be read: the folders named as Chromium names its profiles.
    folders = [('Default', 'Default'), ('Profile 2', 'Profile 2'), ('Profile 3', 'Profile 3'),
               ('Profile 6', 'Profile 6'), ('Profile 7', 'Profile 7'), ('Profile 12', 'Profile 12')]
    for text in ('{not json', json.dumps({'profile': {'info_cache': []}}), json.dumps({'profile': {}}),
                 json.dumps({'profile': {'info_cache': {}}}), None):
        if text is None:
            state.unlink()
        else:
            state.write_text(text, encoding='utf-8')
        assert ytdlp.browser_profiles('chrome') == folders, text
    # The same rule for each Chromium browser, at yt-dlp's folder for it; one not on this PC has none.
    assert ytdlp.browser_profiles('edge') == []
    (local / 'Microsoft' / 'Edge' / 'User Data' / 'Default').mkdir(parents=True)
    assert ytdlp.browser_profiles('edge') == [('Default', 'Default')]
    # A folder that cannot be read lists none (the page still opens).
    def refused(self):
        raise PermissionError(13, 'Access is denied')
    with monkeypatch.context() as m:
        m.setattr(type(home), 'iterdir', refused)
        assert ytdlp.browser_profiles('chrome') == [] and ytdlp.browser_profiles('firefox') == []
    # Without the test's roots, the environment's (here the test's folder too).
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', None)
    monkeypatch.setenv('LOCALAPPDATA', str(local))
    assert ytdlp.browser_profiles('edge') == [('Default', 'Default')]
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {})
    assert ytdlp.browser_profiles('chrome') == []


def test_browser_sign_in_lists_firefoxs_profiles_from_both_its_homes(tmp_path, monkeypatch):
    local, roaming = browser_roots(tmp_path, monkeypatch)
    home = roaming / 'Mozilla' / 'Firefox'
    for folder in ('abcd.default-release', 'xyz.work', 'old.gone', 'abcd.Work [old]', 'abcd.w$ZZ', 'aaaa.zed'):
        (home / 'Profiles' / folder).mkdir(parents=True)
    (home / 'Profiles' / 'times.json').write_bytes(b'')         # a file, not a profile
    (home / 'profiles.ini').write_text(
        '[Install308046B0AF4A39CB]\nDefault=Profiles/abcd.default-release\n\n'
        '[Profile1]\nName=Work 100%\nIsRelative=1\nPath=Profiles/xyz.work\n\n'
        '[Profile0]\nName=default-release\nIsRelative=1\nPath=Profiles\\abcd.default-release\n\n'
        '[Profile2]\nName=Elsewhere\nIsRelative=0\nPath=E:\\ff\\old.gone\n\n'
        '[Profile3]\nName=Zed\nIsRelative=1\nPath=Profiles/aaaa.zed\n\n[General]\nVersion=2\n',
        encoding='utf-8-sig')         # a byte order mark, as older editors save it
    store = local / 'Packages' / 'Mozilla.Firefox_n80bbvh6b1yt2' / 'LocalCache' / 'Roaming' / 'Mozilla' / 'Firefox'
    for folder in ('q1.default', 'xyz.work'):
        (store / 'Profiles' / folder).mkdir(parents=True)
    # Each Profiles folder by the name profiles.ini gives it (a % in a name is the name's), its folder name
    # when the ini names it elsewhere or not at all, in the order of the names; a folder in both homes once
    # (yt-dlp reads the newer); never a folder name yt-dlp would read as a variable or a pattern.
    assert ytdlp.browser_profiles('firefox') == [
        ('abcd.default-release', 'default-release'), ('old.gone', 'old.gone'), ('q1.default', 'q1.default'),
        ('xyz.work', 'Work 100%'), ('aaaa.zed', 'Zed')]
    (home / 'profiles.ini').write_bytes(b'not an ini')
    assert ('abcd.default-release', 'abcd.default-release') in ytdlp.browser_profiles('firefox')
    # Opera has none to choose.
    assert not ytdlp.has_profiles('opera') and ytdlp.has_profiles('firefox') and ytdlp.has_profiles('whale')
    assert ytdlp.browser_profiles('opera') == [] and ytdlp.browser_profiles('') == []


def firefox_profile(roaming, folder, identities=None, used=None, home=('Mozilla', 'Firefox')):
    """A Firefox profile folder with its cookies.sqlite (changed at ``used``) and containers.json."""
    profile = roaming.joinpath(*home, 'Profiles', folder)
    profile.mkdir(parents=True, exist_ok=True)
    (profile / 'cookies.sqlite').write_bytes(b'')
    if used is not None:
        os.utime(profile / 'cookies.sqlite', (used, used))
    if identities is not None:
        text = identities if isinstance(identities, str) else json.dumps({'version': 5, 'identities': identities})
        (profile / 'containers.json').write_text(text, encoding='utf-8')
    return profile


def test_browser_sign_in_lists_firefoxs_containers_as_yt_dlp_matches_them(tmp_path, monkeypatch):
    local, roaming = browser_roots(tmp_path, monkeypatch)
    firefox_profile(roaming, 'abcd.default', [
        {'userContextId': 1, 'public': True, 'icon': 'fingerprint', 'l10nID': 'userContextPersonal.label'},
        {'userContextId': 2, 'public': True, 'l10nID': 'userContextWork.label'},
        {'userContextId': 5, 'public': True, 'name': 'Ann news'},
        {'userContextId': 6, 'public': True, 'name': 'none'},            # yt-dlp's word for no container
        {'userContextId': 7, 'public': True, 'name': ' Spaced'},         # yt-dlp would trim it
        {'userContextId': 8, 'public': True, 'name': 'Ann news'},        # yt-dlp takes the first of a name
        {'userContextId': 9, 'public': False, 'name': 'Shadow'},         # Firefox's own, not shown
        {'userContextId': 10, 'public': True, 'name': 'Shadow'},         # yt-dlp would take the one above
        {'userContextId': 4294967295, 'public': False, 'name': 'userContextIdInternal.thumbnail'},
        {'userContextId': True, 'public': True, 'name': 'Not an id'}, {'public': True, 'name': 'No id'},
        {'userContextId': 11, 'public': 1, 'name': 'Not shown'}, 'not an identity'], used=1.7e9)
    # The built-in ones by their word, passed as their whole l10nID; the others by their name.
    assert ytdlp.firefox_containers('abcd.default') == [
        ('userContextPersonal.label', 'Personal'), ('userContextWork.label', 'Work'), ('Ann news', 'Ann news')]
    # Most recently used: the profile whose cookies changed last, in either home (yt-dlp's choice).
    firefox_profile(roaming, 'efgh.work', [{'userContextId': 3, 'public': True, 'name': 'Bank'}], used=1.8e9)
    assert ytdlp.firefox_containers('') == [('Bank', 'Bank')]
    store = local / 'Packages' / 'Mozilla.Firefox_n80bbvh6b1yt2' / 'LocalCache' / 'Roaming'
    firefox_profile(store, 'q1.store', [{'userContextId': 4, 'public': True, 'name': 'Shop'}], used=1.9e9)
    assert ytdlp.firefox_containers('') == [('Shop', 'Shop')]
    assert ytdlp.firefox_containers('abcd.default')[2] == ('Ann news', 'Ann news')
    # None to choose: no such profile, no containers.json, one that does not read.
    firefox_profile(roaming, 'none.file')
    firefox_profile(roaming, 'bad.json', '{not json')
    firefox_profile(roaming, 'odd.json', '[1, 2]')
    for profile in ('gone.profile', 'none.file', 'bad.json', 'odd.json'):
        assert ytdlp.firefox_containers(profile) == [], profile
    # An identity with a name and a built-in's l10nID goes to yt-dlp by its name, and takes both: the built-in
    # after it is yt-dlp's match for neither.
    firefox_profile(roaming, 'both.names', [
        {'userContextId': 1, 'public': True, 'name': 'Team', 'l10nID': 'userContextWork.label'},
        {'userContextId': 2, 'public': True, 'l10nID': 'userContextWork.label'},
        {'userContextId': 3, 'public': True, 'name': 'Team'}])
    assert ytdlp.firefox_containers('both.names') == [('Team', 'Team')]
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {})
    assert ytdlp.firefox_containers('') == []


def test_containers_come_from_the_cookies_yt_dlp_reads_in_its_folders(tmp_path, monkeypatch):
    """yt-dlp's places for Firefox's cookies (its _firefox_cookie_dbs): the Profiles folder itself, a folder below
    it and Profiles\\<folder> below that, the newest; a folder whose name starts with a dot is never read."""
    local, roaming = browser_roots(tmp_path, monkeypatch)
    profiles = roaming / 'Mozilla' / 'Firefox' / 'Profiles'
    firefox_profile(roaming, 'abcd.default', [{'userContextId': 1, 'public': True, 'name': 'Old'}], used=1.5e9)
    assert ytdlp.firefox_containers('') == [('Old', 'Old')]
    for where, name, used in (('', 'Top', 1.6e9), ('Profiles/deep.x', 'Deep', 1.7e9), ('.dotted', 'Dotted', 1.9e9)):
        folder = profiles / where
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'cookies.sqlite').write_bytes(b'')
        os.utime(folder / 'cookies.sqlite', (used, used))
        (folder / 'containers.json').write_text(json.dumps({'identities': [
            {'userContextId': 1, 'public': True, 'name': name}]}), encoding='utf-8')
        if name == 'Top':
            assert ytdlp.firefox_containers('') == [('Top', 'Top')]
    assert ytdlp.firefox_containers('') == [('Deep', 'Deep')]
    # A chosen profile: its folder, then a folder below it (the newest).
    sub = profiles / 'abcd.default' / 'sub'
    sub.mkdir()
    (sub / 'cookies.sqlite').write_bytes(b'')
    os.utime(sub / 'cookies.sqlite', (1.8e9, 1.8e9))
    (sub / 'containers.json').write_text(json.dumps({'identities': [
        {'userContextId': 1, 'public': True, 'name': 'Below'}]}), encoding='utf-8')
    assert ytdlp.firefox_containers('abcd.default') == [('Below', 'Below')]


def test_a_container_goes_to_yt_dlp_after_the_profile_and_the_messages_never_name_it():
    assert ytdlp.cookie_source('firefox', 'abcd.x', 'userContextWork.label') == 'firefox:abcd.x::userContextWork.label'
    assert ytdlp.cookie_source('firefox', '', 'Ann news') == 'firefox::Ann news'
    assert ytdlp.cookie_source('firefox', '', 'none') == 'firefox::none'
    assert ytdlp.cookie_source('chrome', 'Default', 'Work') == 'chrome:Default'      # Firefox's only
    assert ytdlp.cookie_source('', '', 'Work') == ''
    assert options_of(raw_options(browser='firefox::Ann news'))['cookies-from-browser'] == 'firefox::Ann news'
    for value in ('Ann news', 'userContextWork.label', 'a:b', 'None', 'x' * 255):
        assert ytdlp.plain_container(value), value
    for value in ('', 'none', ' x', 'x ', 'a\tb', 'x' * 256, None):
        assert not ytdlp.plain_container(value), value
    assert ytdlp.container_name('userContextBanking.label') == 'Banking' and ytdlp.container_name('Bank') == 'Bank'
    assert ytdlp.browser_label('firefox::Ann news') == 'the chosen Firefox container'
    assert ytdlp.browser_label('firefox:abcd.x::Ann news') == 'the chosen Firefox profile and container'
    assert ytdlp.browser_label('firefox::none') == 'Firefox'
    assert ytdlp.browser_label('firefox:abcd.x::none') == 'the chosen Firefox profile'
    # yt-dlp reads the value as the player means it (its own parser, where the routine environment has it).
    yt_dlp = pytest.importorskip('yt_dlp')
    for source, parsed in (('firefox:abcd.x::userContextWork.label', ('abcd.x', 'userContextWork.label')),
                           ('firefox::Ann news', (None, 'Ann news')), ('firefox::none', (None, 'none'))):
        options = yt_dlp.parse_options(['--cookies-from-browser', source]).ydl_opts['cookiesfrombrowser']
        assert (options[0], options[1], options[3]) == ('firefox',) + parsed, source
    # A chosen container gone, or a profile without containers: its own reason, which never names it.
    reason = ('container', 'Browser sign-in did not find the chosen Firefox container (removed or renamed): '
                           'choose another container (Video ▸ Addresses ▸ Browser sign-in).')
    log = '[ytdl_hook] ERROR: could not find firefox container "Ann news" in containers.json'
    assert failure(log, Copy('auto', 'x', 'path'), 'firefox::Ann news') == reason
    log = "[ytdl_hook] ERROR: could not read containers.json in 'X:\\Profiles\\abcd.x'"
    assert failure(log, Copy('auto', 'x', 'path'), 'firefox:abcd.x::Ann news') == reason
    # A cookie store not found is the profile's when one is chosen, else the browser's (with a container too).
    log = '[ytdl_hook] ERROR: could not find firefox cookies database in X:\\Profiles'
    assert failure(log, Copy('auto', 'x', 'path'), 'firefox::Ann news')[0] == 'cookies'
    assert failure(log, Copy('auto', 'x', 'path'), 'firefox:abcd.x::Ann news')[0] == 'profile'
    # a profile's folder named with the word is no container's failure
    log = "[ytdl_hook] ERROR: could not find firefox cookies database in 'X:\\Profiles\\container.x'"
    assert failure(log, Copy('auto', 'x', 'path'), 'firefox:container.x::Ann news')[0] == 'profile'


def test_a_profile_goes_to_yt_dlp_as_a_folder_name_and_the_messages_never_name_it():
    for folder in ('Default', 'Profile 1', 'abcd.default-release', 'Work 100'):
        assert ytdlp.plain_profile(folder), folder
    for folder in ('', '.', '..', 'a/b', 'a\\b', 'C:x', 'a:b', '%APPDATA%', '~', '~x', ' Default', 'Default ',
                   'a\tb', 'x' * 256, None, 'abcd.w$ZZ', 'a.${X}', 'abcd.Work [old]', 'a]b', 'a[b'):
        assert not ytdlp.plain_profile(folder), folder
    assert ytdlp.cookie_source('chrome', 'Profile 1') == 'chrome:Profile 1'
    assert ytdlp.cookie_source('chrome') == 'chrome' and ytdlp.cookie_source('', 'Profile 1') == ''
    source = ytdlp.cookie_source('chrome', 'Profile 1')
    assert options_of(raw_options(browser=source))['cookies-from-browser'] == 'chrome:Profile 1'
    assert ytdlp.browser_label(source) == 'the chosen Chrome profile'
    assert ytdlp.browser_label('firefox') == 'Firefox' and ytdlp.browser_label('') == 'the browser'
    log = "[ytdl_hook] ERROR: [youtube] abc: Sign in to confirm your age"
    assert failure(log, Copy('auto', 'x', 'path'), 'edge:Profile 2') == (
        'signin_used', "The site wants you to sign in, and the chosen Edge profile's sign-in did not give access: "
        'sign in there, or choose the browser or profile you are signed in with.')
    # A chosen profile that is gone or was never opened says so (not "close the browser"); one whose cookies
    # cannot be read, the cookies reason; without a profile, a browser not found is the cookies reason too.
    log = '[ytdl_hook] ERROR: could not find chrome cookies database in "X:\\data\\Profile 9"'
    assert failure(log, Copy('auto', 'x', 'path'), 'chrome:Profile 9') == (
        'profile', 'Browser sign-in found no cookies for the chosen Chrome profile on this PC (removed, or never '
        'opened): choose another profile (Video ▸ Addresses ▸ Browser sign-in).')
    assert failure(log, Copy('auto', 'x', 'path'), 'chrome')[0] == 'cookies'
    log = '[ytdl_hook] ERROR: Failed to decrypt with DPAPI'
    kind, text = failure(log, Copy('auto', 'x', 'path'), 'chrome:Profile 9')
    assert kind == 'cookies' and "could not read the chosen Chrome profile's cookies" in text
    assert 'Profile 9' not in text


def test_the_browser_player_says_why_there_is_no_yt_dlp_by_its_kind_never_its_path(monkeypatch, tmp_path):
    """The YouTube player's words for a video whose yt-dlp is not there, which YouTube's page shows: the reason of
    the copy the video ran with, Your own copy's by its kind and never its file's path (the Windows account's name
    in it), and where to download one or choose another; the yt-dlp page keeps the path (Copy.reason)."""
    from luxacris.backend import playback_error
    monkeypatch.delenv('LUXACRIS_YT_DLP', raising=False)
    monkeypatch.setattr(ytdlp, 'ROOT', tmp_path)
    monkeypatch.setattr(ytdlp, 'RUNTIME', tmp_path)
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: None)
    log = '[ytdl_hook] youtube-dl failed: not found or not enough permissions'
    said = ('yt-dlp is not installed: {}, so this video cannot play here. Download it or choose another copy in '
            'Browser setup.')
    assert playback_error(log, 'loading failed', copy=resolve('auto')) == said.format(ytdlp.NOT_FOUND)
    home = tmp_path / 'Users' / 'someone'
    for own, kind in ((home / 'yt-dlp.exe', 'your own copy is not there'),
                      (home / 'yt-dlp.txt', 'your own copy is not a program (.exe)'),
                      ('someone\\yt-dlp.exe', 'your own copy is not a full path'),
                      (home / 'a;b' / 'yt-dlp.exe', "your own copy's path has a ; which the video renderer cannot pass on"),
                      ('', 'your own copy has no file chosen')):
        copy = resolve('own', str(own))
        assert playback_error(log, 'loading failed', copy=copy) == said.format(kind)
        assert copy.unnamed_reason == kind and ('someone' in copy.reason) is (own != '' and ';' not in str(own))
    # No open yet (an error before the first video went to mpv): no reason to give.
    assert playback_error(log, 'loading failed') == said.replace(': {}', '')


def test_extract_audio_and_download_options_change_nothing_on_disk():
    """Pages only play: options that write or download are refused (they do not reach yt-dlp)."""
    for text in ('-o out.mp4', '--no-simulate', '-P C:/x', '--download-archive a.txt'):
        with pytest.raises(ExtraError):
            check_extra(text)


def test_a_copy_that_is_not_there_is_named_whatever_the_log_says():
    copy = resolve('own', r'C:\nowhere\yt-dlp.exe')
    assert copy.path == '' and copy.hook_path == ytdlp.NO_COPY
    kind, text = failure('[ytdl_hook] ERROR: anything', copy)
    assert kind == 'missing' and text.startswith(r'yt-dlp is not installed: C:\nowhere\yt-dlp.exe is not there, ')


def test_once_the_hook_ran_only_what_it_said_counts():
    # mpv's own first try at a page fails in its own words; the hook's lines (and the lines that
    # continue one) decide.
    log = ('[ffmpeg] http: HTTP error 404 Not Found\n[ytdl_hook] ERROR: [Site] 1: This video is private\n'
           'and more of the same message\n[ffmpeg] tcp: timed out')
    assert failure(log, Copy('b', 'x'))[0] == 'private'
    log = '[ffmpeg] http: HTTP error 404 Not Found\n[ytdl_hook] ERROR: [Site] 1: odd'
    assert failure(log, Copy('b', 'x')) == ('other', 'yt-dlp could not open the page: [Site] 1: odd')
    # Without the hook (a stream mpv opened itself), mpv's own words are all there is.
    assert failure('[ffmpeg] http: HTTP error 404 Not Found', Copy('b', 'x'))[0] == 'removed'


def test_an_entry_its_player_gave_no_options_says_so():
    """An entry of a page's playlist its player did not answer in time: mpv_scripts/ytdlp_addresses.lua releases it,
    saying so in mpv's log, and that is its reason, beside what mpv's ytdl hook says of it (its lines count for a
    page as the hook's) and mpv's own failure to open it (mpv's log of such an entry)."""
    log = ('[ytdlp_addresses] The player gave this playlist entry no options, so it did not open.\n'
           '[ytdl_hook] playlist hook\n'
           '[stream] No protocol handler found to open URL luxacris-unanswered://')
    assert failure(log) == ('unanswered', 'The player did not give this entry its options in time: try it again.')


def test_unknown_failures_quote_yt_dlp_without_addresses_and_nothing_known_is_none():
    kind, text = failure('[ytdl_hook] ERROR: [Site] 5: Something odd at https://site.example/v?token=1', Copy('b', 'x'))
    assert kind == 'other' and text == 'yt-dlp could not open the page: [Site] 5: Something odd at <address>'
    assert failure('[ffmpeg] tcp: connection lost\nPlayer: Sign in please', Copy('b', 'x')) is None
    assert failure('', Copy('b', 'x')) is None


def test_the_users_own_copy_or_path_never_falls_back_to_another(tmp_path, monkeypatch):
    own = tmp_path / 'yt-dlp.exe'
    assert resolve('own', '').reason == 'no file chosen'
    assert resolve('own', str(own)).reason == f'{own} is not there'
    own.write_bytes(b'x')
    assert resolve('own', str(own)) == Copy('own', str(own), 'own')
    assert resolve('own', 'C:/a;b/yt-dlp.exe').reason == 'its path has a ; which the video renderer cannot pass on'
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: None)
    assert resolve('path').path == '' and resolve('path').reason == 'there is no yt-dlp on PATH'
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: own if name == 'yt-dlp.exe' else None)
    assert resolve('path') == Copy('path', str(own), 'path')


def test_your_own_copy_is_a_full_path_to_a_program(tmp_path):
    script = tmp_path / 'yt-dlp.cmd'
    script.write_text('@echo 2026.08.19', encoding='ascii')
    assert resolve('own', str(script)).reason == f'{script} is not a program (.exe)'
    assert resolve('own', 'yt-dlp.exe').reason == 'yt-dlp.exe is not a full path'
    assert resolve('own', r'tools\yt-dlp.exe').reason == r'tools\yt-dlp.exe is not a full path'


def test_on_path_never_takes_the_current_folder_or_a_relative_entry(tmp_path, monkeypatch):
    decoy, listed, relative = tmp_path / 'cwd', tmp_path / 'listed', tmp_path / 'cwd' / 'rel'
    for folder in (decoy, listed, relative):
        folder.mkdir(parents=True, exist_ok=True)
    (decoy / 'yt-dlp.exe').write_bytes(b'decoy')
    (relative / 'yt-dlp.exe').write_bytes(b'relative')
    monkeypatch.chdir(decoy)
    monkeypatch.setenv('PATHEXT', '.COM;.EXE;.BAT;.CMD')
    # The current folder's yt-dlp.exe (which Windows' own search tries first) and a relative entry
    # (rel, ., an empty one) are never taken.
    assert ytdlp.on_path(path=os.pathsep.join(['rel', '.', '', str(listed)])) is None
    # A yt-dlp.cmd (or .bat) on PATH is not chosen, whatever PATHEXT says: cmd.exe would expand
    # %…% in the page's address.
    (listed / 'yt-dlp.cmd').write_text('@echo x', encoding='ascii')
    (listed / 'yt-dlp.bat').write_text('@echo x', encoding='ascii')
    assert ytdlp.on_path(path=str(listed)) is None
    monkeypatch.setenv('PATH', os.pathsep.join(['.', str(listed)]))
    assert resolve('path').reason == 'there is no yt-dlp on PATH'
    # The first PATH folder with a yt-dlp.exe wins, by its full path.
    later = tmp_path / 'later'
    later.mkdir()
    (later / 'yt-dlp.exe').write_bytes(b'later')
    (listed / 'yt-dlp.exe').write_bytes(b'x')
    found = ytdlp.on_path(path=os.pathsep.join(['rel', '', f'"{listed}"', str(later)]))
    assert found == (listed / 'yt-dlp.exe').resolve() and found.is_absolute()
    monkeypatch.setenv('PATH', os.pathsep.join(['.', str(listed), str(later)]))
    assert resolve('path') == Copy('path', str((listed / 'yt-dlp.exe').resolve()), 'path')


def test_automatic_finds_a_downloaded_copy_then_one_next_to_the_player_then_path(tmp_path, monkeypatch,
                                                                                  release_handles):
    """The player ships none: Automatic runs the copy the player downloaded at
    the user's request, else yt-dlp.exe next to the player, else the one on PATH; each can be chosen
    alone, and a chosen one that is not there is never replaced."""
    monkeypatch.delenv('LUXACRIS_YT_DLP', raising=False)
    monkeypatch.setattr(ytdlp, 'ROOT', tmp_path)
    monkeypatch.setattr(ytdlp, 'RUNTIME', tmp_path / 'python')
    monkeypatch.setenv('PATH', str(tmp_path / 'nothing'))
    assert resolve('auto') == Copy('auto', reason=ytdlp.NOT_FOUND)
    assert resolve('auto').hook_path == ytdlp.NO_COPY
    assert resolve('downloaded').reason == 'only the installed player downloads yt-dlp'
    assert resolve('beside').reason == 'there is no yt-dlp.exe next to the player'
    # Settings of earlier versions: "Included with the player" is Automatic.
    assert resolve('bundled') == resolve('auto')
    # A development checkout: its .tools\yt-dlp, else the one beside its Python.
    dev = tmp_path / '.tools' / 'yt-dlp' / 'yt-dlp.exe'
    dev.parent.mkdir(parents=True)
    dev.write_bytes(b'dev')
    assert resolve('auto') == Copy('auto', str(dev), 'beside') and resolve('beside') == Copy('beside', str(dev), 'beside')
    listed = tmp_path / 'listed'
    listed.mkdir()
    (listed / 'yt-dlp.exe').write_bytes(b'path')
    monkeypatch.setenv('PATH', str(listed))
    assert resolve('auto').origin == 'beside'
    # Installed: never the .tools\yt-dlp earlier versions shipped; next to the player is its own folder.
    monkeypatch.setattr(updates.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(ytdlp.sys, 'frozen', True, raising=False)
    updates.selected_extractor.cache_clear()
    try:
        assert resolve('auto') == Copy('auto', str((listed / 'yt-dlp.exe').resolve()), 'path')
        assert resolve('downloaded').reason == 'the player has not downloaded it'
        beside = tmp_path / 'python' / 'yt-dlp.exe'
        beside.parent.mkdir()
        beside.write_bytes(b'beside')
        assert resolve('auto') == Copy('auto', str(beside), 'beside')
        folder = updates.cache_root()
        (folder / '2026.09.29').mkdir(parents=True)
        (folder / '2026.09.29' / 'yt-dlp.exe').write_bytes(b'update')
        import hashlib
        record = {'version': '2026.09.29', 'sha256': hashlib.sha256(b'update').hexdigest(), 'staged': 1.79e9}
        # An earlier version's own update (not asked for) is never used.
        updates.save_state(folder, {'active': record})
        updates.selected_extractor.cache_clear()
        assert resolve('auto').origin == 'beside' and not resolve('downloaded').path
        updates.save_state(folder, {'active': {**record, 'requested': True}})
        updates.selected_extractor.cache_clear()
        downloaded = Copy('downloaded', str(folder / '2026.09.29' / 'yt-dlp.exe'), 'downloaded', '2026.09.29',
                          updated=1.79e9)
        assert resolve('downloaded') == downloaded
        assert resolve('auto') == Copy('auto', downloaded.path, 'downloaded', '2026.09.29', updated=1.79e9)
        assert resolve('path').path == str((listed / 'yt-dlp.exe').resolve())
        assert resolve('beside').path == str(beside)
    finally:
        updates.selected_extractor.cache_clear()


@pytest.fixture
def release_handles():
    yield
    while updates._IN_USE:
        updates._IN_USE.pop().close()


def test_the_version_comes_from_the_copy_itself_and_never_its_config(tmp_path):
    stub = tmp_path / 'yt-dlp.cmd'
    record = tmp_path / 'args.txt'
    stub.write_text(f'@echo %* > "{record}"\r\n@echo 2026.07.01.123456\r\n', encoding='ascii')
    assert ytdlp.probe_version(stub) == ('2026.07.01.123456', '')
    assert record.read_text().split() == ['--ignore-config', '--version']
    silent = tmp_path / 'silent.cmd'
    silent.write_text('@exit /b 2\r\n', encoding='ascii')
    assert ytdlp.probe_version(silent) == ('', 'it did not report a version')
    assert ytdlp.probe_version(tmp_path / 'none.exe')[1].startswith('it could not be started')


def test_a_copy_that_prints_utf_8_still_reports_its_version(tmp_path):
    """A yt-dlp whose warning names a folder still gives its version, whether it writes the folder in
    UTF-8 the system's code page cannot read (the Cyrillic letter En is D0 9D, and 0x9D is no Windows-1252
    character) or in that code page, which is no UTF-8 (é alone, E9)."""
    stub = tmp_path / 'yt-dlp.cmd'
    script = ("import sys; sys.stdout.buffer.write(b'WARNING: D:/Films/\\xd0\\x9d\\xd0\\xb8 or D:/Films/Ren\\xe9\\n"
              "2026.07.01\\n')")
    stub.write_text(f'@"{sys.executable}" -c "{script}"\r\n', encoding='ascii')
    assert ytdlp.probe_version(stub) == ('2026.07.01', '')


RUNTIME_WARNING = ('[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found. Only deno is '
                   'enabled by default')


@pytest.mark.parametrize('kind, log, text', [case for case in FAILURES if case[0] not in ('missing', 'runtime')])
def test_the_runtime_warning_never_hides_another_reason(kind, log, text, no_runtime):
    """yt-dlp prints the warning for every page that wants a JavaScript runtime, also one that fails for
    another reason: that reason is the one named."""
    copy = Copy('auto', 'C:/yt-dlp.exe', 'path', '2026.08.19')
    browser = 'firefox' if kind == 'cookies' else ''
    for both in (RUNTIME_WARNING + '\n' + log, log + '\n' + RUNTIME_WARNING):
        found = failure(both, copy, browser)
        assert found is not None and found[0] == kind and text in found[1], found


def test_the_runtime_reason_needs_the_warning_and_no_other_error(no_runtime):
    copy = Copy('auto', 'C:/yt-dlp.exe', 'path', '2026.08.19')
    assert failure(RUNTIME_WARNING, copy)[0] == 'runtime'
    for error in ('Requested format is not available. Use --list-formats', 'Only images are available for download',
                  'No video formats found!'):
        assert failure(f'{RUNTIME_WARNING}\n[ytdl_hook] ERROR: [youtube] abc: {error}', copy)[0] == 'runtime'
    # An error a missing runtime does not lead to is yt-dlp's own words.
    other = failure(f'{RUNTIME_WARNING}\n[ytdl_hook] ERROR: [youtube] abc: Something new went wrong', copy)
    assert other == ('other', 'yt-dlp could not open the page: [youtube] abc: Something new went wrong')
    assert failure('[ytdl_hook] ERROR: [youtube] abc: Requested format is not available', copy)[0] == 'other'


def test_deno_is_put_on_mpvs_path_only_from_a_checkout_or_an_absolute_override(tmp_path, monkeypatch):
    """An installed build adds no folder (the user's Deno is on the PATH mpv inherits; a .tools\\deno there
    is a leftover), never the current folder or a relative path."""
    tools = tmp_path / 'root' / '.tools' / 'deno'
    tools.mkdir(parents=True)
    (tools / 'deno.exe').write_bytes(b'x')
    (tmp_path / 'deno.exe').write_bytes(b'x')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ytdlp, 'ROOT', tmp_path / 'root')
    monkeypatch.delenv('LUXACRIS_DENO', raising=False)
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    assert ytdlp.deno_folder() is None
    monkeypatch.setattr(ytdlp, 'installed', lambda: False)
    assert ytdlp.deno_folder() == tools
    (tools / 'deno.exe').unlink()
    assert ytdlp.deno_folder() is None
    monkeypatch.setenv('LUXACRIS_DENO', 'deno.exe')
    assert ytdlp.deno_folder() is None
    monkeypatch.setenv('LUXACRIS_DENO', str(tmp_path / 'deno.exe'))
    assert ytdlp.deno_folder() == tmp_path


RUNTIME_LOG = ('[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found.\n'
               '[ytdl_hook] ERROR: [youtube] abc: Requested format is not available')


def test_a_yt_dlp_switch_that_names_no_file_stops_with_its_name_and_no_other_copy_runs(tmp_path, monkeypatch):
    """Off means off: LUXACRIS_YT_DLP naming no file leaves Automatic without a copy, with a reason that
    names the switch, while copies next to the player and on PATH are there; the hook gets NO_COPY, the
    page's failure and the browser player's error say why, and config.executable stops on it too."""
    beside = tmp_path / '.tools' / 'yt-dlp' / 'yt-dlp.exe'
    beside.parent.mkdir(parents=True)
    beside.write_bytes(b'beside')
    listed = tmp_path / 'listed'
    listed.mkdir()
    (listed / 'yt-dlp.exe').write_bytes(b'path')
    monkeypatch.setattr(ytdlp, 'ROOT', tmp_path)
    monkeypatch.setenv('PATH', str(listed))
    gone = tmp_path / 'gone' / 'yt-dlp.exe'
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(gone))
    reason = (f'LUXACRIS_YT_DLP names {gone}, which is not a file. Correct LUXACRIS_YT_DLP or unset it; '
              'no other yt-dlp is used in its place.')
    copy = resolve('auto')
    unnamed = 'LUXACRIS_YT_DLP names no file. Correct LUXACRIS_YT_DLP or unset it; no other yt-dlp is used in its place.'
    assert copy == Copy('auto', origin='override', reason=reason, reason_kind=unnamed)
    assert ytdlp.override_missing(copy)
    assert copy.hook_path == ytdlp.NO_COPY
    from luxacris.config import MissingOverride, executable
    with pytest.raises(MissingOverride, match='^LUXACRIS_YT_DLP names '):
        executable('yt-dlp')
    log = '[ytdl_hook] youtube-dl failed: not found or not enough permissions'
    assert failure(log, copy) == ('override', reason)
    from luxacris.backend import playback_error
    assert playback_error(log, 'loading failed', copy=copy) == f'This video cannot play here: {unnamed}'
    # The user's own explicit choice is theirs: it is not the switch's.
    assert resolve('beside').path == str(beside) and resolve('path').origin == 'path'
    # Back: the switch's file runs.
    gone.parent.mkdir()
    gone.write_bytes(b'x')
    assert resolve('auto') == Copy('auto', str(gone.resolve()), 'override')


def test_a_deno_switch_that_names_no_file_has_yt_dlp_use_no_runtime_and_says_so(tmp_path, monkeypatch):
    """Off means off: LUXACRIS_DENO naming no file (or a relative path) gives no Deno, no folder on mpv's
    PATH, and both players tell yt-dlp to use no JavaScript runtime, so it never finds the one on PATH
    itself; a page that needs one fails with the reason that names the switch."""
    listed = tmp_path / 'listed'
    listed.mkdir()
    (listed / 'deno.exe').write_bytes(b'deno')
    monkeypatch.setattr(ytdlp, 'ROOT', tmp_path / 'root')
    monkeypatch.setattr(ytdlp, 'installed', lambda: False)
    monkeypatch.setenv('PATH', str(listed))
    from luxacris.config import YTDL_RAW_OPTIONS, ytdl_raw_options
    monkeypatch.delenv('LUXACRIS_DENO', raising=False)
    assert ytdlp.deno().origin == 'path' and 'no-js-runtimes' not in raw_options()
    assert ytdl_raw_options() == YTDL_RAW_OPTIONS + WINDOW_CLEAN
    gone = tmp_path / 'gone' / 'deno.exe'
    monkeypatch.setenv('LUXACRIS_DENO', str(gone))
    reason = (f'LUXACRIS_DENO names {gone}, which is not a file. Correct LUXACRIS_DENO or unset it; '
              'no other Deno is used in its place.')
    runtime = ytdlp.deno()
    unnamed = 'LUXACRIS_DENO names no file. Correct LUXACRIS_DENO or unset it; no other Deno is used in its place.'
    assert runtime == Copy('deno', origin='override', reason=reason, reason_kind=unnamed)
    assert ytdlp.override_missing(runtime)
    assert ytdlp.deno_folder() is None
    assert options_of(raw_options())['no-js-runtimes'] == ''
    assert options_of(raw_options(user_config=True))['no-js-runtimes'] == ''
    assert ytdl_raw_options() == YTDL_RAW_OPTIONS + WINDOW_CLEAN + ',no-js-runtimes='
    assert ytdl_raw_options(HANDED_OVER).startswith(YTDL_RAW_OPTIONS + WINDOW_CLEAN + ',no-js-runtimes=,'
                                                    'no-cookies-from-browser=,cookies=')
    copy = Copy('auto', 'C:/yt-dlp.exe', 'path', '2026.08.19')
    text = f'yt-dlp needs a JavaScript runtime for this page, and none is used: {reason}'
    assert failure(RUNTIME_LOG, copy, started_deno='') == ('runtime_override', text)
    from luxacris.backend import playback_error
    # The browser player's words, which YouTube's page shows: without the switch's path.
    assert playback_error(RUNTIME_LOG, started_deno='') == text.replace(reason, unnamed)
    monkeypatch.setenv('LUXACRIS_DENO', 'deno.exe')
    assert ytdlp.deno().reason.startswith('LUXACRIS_DENO names deno.exe, which is not a full path to a file. ')
    assert ytdlp.deno().unnamed_reason.startswith('LUXACRIS_DENO names no full path to a file. ')
    assert 'no-js-runtimes' in raw_options()
    # A switch that names a file: that Deno, and yt-dlp's runtimes as they are.
    monkeypatch.setenv('LUXACRIS_DENO', str(listed / 'deno.exe'))
    assert ytdlp.deno().origin == 'override' and 'no-js-runtimes' not in raw_options()


DOWNLOADED_YTDLP = Copy('auto', r'C:\u\Updates\2026.10.26\yt-dlp.exe', 'downloaded', '2026.10.26')
# The YouTube window's runs read no yt-dlp configuration or plugins (Use my yt-dlp config and plugins off).
WINDOW_CLEAN = ',ignore-config=,no-plugin-dirs=,no-update='
# A page's video with its handed-over sign-in (player_source.OpenSignin's fields).
HANDED_OVER = SimpleNamespace(origin='page', file='C:/c.txt', browser='')


def test_a_deno_mpv_did_not_start_with_is_named_to_yt_dlp_for_the_next_page(monkeypatch):
    """A copy the player names (downloaded, a checkout's, LUXACRIS_DENO's) found now that mpv did not start with
    (MpvBackend.deno_path) goes to the downloaded yt-dlp as js-runtimes deno:<path>, quoted by its UTF-8 bytes (a
    path keeps its commas and its letters), in both players' options: the next page uses it without mpv's next
    start. The one mpv started with, a Deno on PATH (yt-dlp finds it on mpv's PATH itself), none, or a start not
    known: nothing named."""
    from luxacris.config import YTDL_RAW_OPTIONS, ytdl_raw_options
    found = {'now': Copy('deno', r'C:\u\Jörg, b\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')}
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: found['now'])
    path, dl = found['now'].path, DOWNLOADED_YTDLP
    value = f'deno:{path}'
    assert ytdlp.runtime_options('') == {'js-runtimes': value}
    assert ytdlp.runtime_options(r'C:\tools\deno.exe') == {'js-runtimes': value}       # mpv started with another
    assert ytdlp.runtime_options(path) == {} and ytdlp.runtime_options() == {}
    assert options_of(raw_options(started='', copy=dl))['js-runtimes'] == value
    assert 'js-runtimes' not in options_of(raw_options(started=path, copy=dl))
    named = f"js-runtimes=%{len(value.encode('utf-8'))}%{value}"
    assert len(value.encode('utf-8')) == len(value) + 1                                 # ö: two bytes
    assert ytdl_raw_options(started=path, copy=dl) == ytdl_raw_options() == YTDL_RAW_OPTIONS + WINDOW_CLEAN
    assert ytdl_raw_options(started='', copy=dl) == f'{YTDL_RAW_OPTIONS}{WINDOW_CLEAN},{named}'
    assert ytdl_raw_options(HANDED_OVER, started='', copy=dl) == (
        f'{YTDL_RAW_OPTIONS}{WINDOW_CLEAN},{named},no-cookies-from-browser=,cookies=%8%C:/c.txt')
    for origin in ('beside', 'override'):
        found['now'] = Copy('deno', r'C:\x\deno.exe', origin)
        assert ytdlp.runtime_options('') == {'js-runtimes': r'deno:C:\x\deno.exe'}
    found['now'] = Copy('deno', r'C:\tools\deno.exe', 'path')
    assert ytdlp.runtime_options('') == {}
    found['now'] = Copy('deno', reason=ytdlp.DENO_NOT_FOUND)
    assert ytdlp.runtime_options(r'C:\gone\deno.exe') == {}


def test_a_deno_is_named_only_to_the_downloaded_yt_dlp_without_the_users_own_runtime_choice(monkeypatch):
    """A page names a Deno (names_runtime) only when its yt-dlp is the copy the player downloaded (its versions
    take js-runtimes; another copy may be older and would fail every page on the unknown option), the user's
    yt-dlp config is off and no Extra argument chooses runtimes (--no-js-runtimes stays the user's: off means
    off). Otherwise nothing is named, and mpv's next start uses the Deno."""
    from luxacris.config import YTDL_RAW_OPTIONS, ytdl_raw_options
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: Copy('deno', r'C:\u\deno\2.9.7\deno.exe',
                                                                    'downloaded', '2.9.7'))
    dl = DOWNLOADED_YTDLP
    assert ytdlp.names_runtime(dl) and ytdlp.names_runtime(dl, extra=check_extra('--no-mtime'))
    for copy in (Copy('auto', 'C:/yt-dlp.exe', 'path'), Copy('own', 'C:/mine/yt-dlp.exe', 'own'),
                 Copy('auto', 'C:/p/yt-dlp.exe', 'beside'), Copy('auto', 'C:/o/yt-dlp.exe', 'override'),
                 Copy('auto', reason=ytdlp.NOT_FOUND), None):
        assert not ytdlp.names_runtime(copy)
        assert 'js-runtimes' not in options_of(raw_options(started='', copy=copy))
        assert ytdl_raw_options(started='', copy=copy) == YTDL_RAW_OPTIONS + WINDOW_CLEAN
    assert not ytdlp.names_runtime(dl, user_config=True)
    assert ytdl_raw_options(started='', copy=dl, user_config=True) == YTDL_RAW_OPTIONS + ',no-update='   # window's
    assert 'js-runtimes' not in options_of(raw_options(user_config=True, started='', copy=dl))
    extra = check_extra('--no-js-runtimes')
    assert not ytdlp.names_runtime(dl, extra=extra)
    options = options_of(raw_options(extra=extra, started='', copy=dl))
    assert 'js-runtimes' not in options and options['no-js-runtimes'] == ''


def test_a_page_opened_before_a_named_deno_came_says_try_again(monkeypatch):
    """A page that failed for want of a runtime, with a Deno the player names found now that is neither the one
    mpv started with nor the one found as the page opened (it came while the page opened): try again when the
    next page names it (names); without that, mpv's next start has it. The Deno the page opened with (named, and
    still failing): the reason for none, so neither repeats. A Deno on PATH that mpv did not start with is no
    such case (yt-dlp would have found it itself)."""
    copy, now = DOWNLOADED_YTDLP, r'C:\u\deno\2.9.7\deno.exe'
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: Copy('deno', now, 'downloaded', '2.9.7'))
    assert failure(RUNTIME_LOG, copy, started_deno='', names=True) == (
        'runtime_later', 'yt-dlp needs a JavaScript runtime for this page: Deno is there now; try again.')
    assert failure(RUNTIME_LOG, copy, started_deno='', opened_deno='', names=True)[0] == 'runtime_later'
    assert failure(RUNTIME_LOG, copy, started_deno='', opened_deno=now, names=True)[0] == 'runtime'
    assert failure(RUNTIME_LOG, copy, started_deno='') == (
        'runtime_restart', 'yt-dlp needs a JavaScript runtime for this page: Deno is there now, and the player '
                           'uses it from its next start.')
    assert failure(RUNTIME_LOG, copy, started_deno='', opened_deno=now)[0] == 'runtime_restart'
    assert failure(RUNTIME_LOG, copy, started_deno=now, names=True)[0] == 'runtime'
    assert failure(RUNTIME_LOG, copy, names=True)[0] == 'runtime'
    # the one mpv started with, found again while the page opened (a newer copy removed meanwhile): on its PATH
    assert failure(RUNTIME_LOG, copy, started_deno=now, opened_deno=r'C:\v\deno.exe')[0] == 'runtime_later'
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: Copy('deno', r'C:\tools\deno.exe', 'path'))
    assert failure(RUNTIME_LOG, copy, started_deno='', names=True)[0] == 'runtime'
    assert failure(RUNTIME_LOG, copy, started_deno='')[0] == 'runtime'


@pytest.mark.parametrize('text', ['--proxy http://user:' + 'secret@host:8080', '--proxy=socks5://u:p@127.0.0.1:1080',
                                  '--geo-verification-proxy user@host:3128', '--proxy //u:p@host:8080',
                                  '--proxy http:/u:p@host', '--proxy HTTP://u:p@host', "--proxy 'http:\\\\u:p@host'",
                                  '--proxy u:p@host:1080', '--proxy socks5h:///user@host', '--cn-verification-proxy @host',
                                  '--proxy=https://u:p@host/path', '--proxy http://h?u:p@x', '--proxy http://h#u:p@x',
                                  "--proxy 'http://h\\u:p@x'", '--proxy host:3128?user=a@b',
                                  '--proxy http://host:8080/path@x', "--proxy ' http://u:p@h'",
                                  "--proxy '\thttp://u:p@h'", "--proxy '\x01http://u:p@h'",
                                  "--proxy '\x0bhttp://u:p@h'"])
def test_a_proxy_with_a_password_is_refused(text):
    with pytest.raises(ExtraError, match="with an '@' in it is refused"):
        check_extra(text)


def test_a_proxy_without_one_is_passed():
    assert check_extra('--proxy http://host:8080') == [('proxy', 'http://host:8080')]
    assert check_extra('--proxy //host:8080') == [('proxy', '//host:8080')]
