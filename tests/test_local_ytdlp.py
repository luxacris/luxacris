# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Addresses and yt-dlp in the local player (design 11.30), with a fake mpv: the Video page's
Addresses row and its pages, what each page address tells yt-dlp, the copy that runs, updates
from the player (stubbed: nothing reaches the network) and a failed page's reason."""
import dataclasses
import json
import os

import pytest
from PySide6.QtWidgets import QPushButton

from luxacris import component_updates as updates
from luxacris import local_ytdlp, ytdlp
from luxacris.ytdlp import Copy
from test_local_player import load, loadfile, make_window, media, qapp  # noqa: F401 (media: a fixture)
from test_ytdlp import options_of

PAGE = 'https://www.youtube.com/watch?v=abc'
OTHER = 'https://vimeo.com/123'


@pytest.fixture(autouse=True)
def copies(tmp_path, monkeypatch):
    """A development checkout's copy next to the player (its .tools) is a file of the test's; no
    LUXACRIS_YT_DLP, nothing on PATH."""
    monkeypatch.delenv('LUXACRIS_YT_DLP', raising=False)
    root = tmp_path / 'root'
    beside = root / '.tools' / 'yt-dlp' / 'yt-dlp.exe'
    beside.parent.mkdir(parents=True)
    beside.write_bytes(b'beside')
    monkeypatch.setattr(ytdlp, 'ROOT', root)
    monkeypatch.setattr(ytdlp, 'RUNTIME', tmp_path / 'runtime')
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: None)
    monkeypatch.delenv('LUXACRIS_DENO', raising=False)
    return beside


def feature(window):
    return local_ytdlp.feature_of(window)


def rows(menu):
    return {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}


def values(menu):
    return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]


def all_text(menu):
    from PySide6.QtWidgets import QLabel
    return ' '.join(label.text() for label in menu.body.findChildren(QLabel))


def answered(fake):
    """The player's last answer to mpv's script for an entry: its options and yt-dlp's path."""
    return json.loads([a[3] for a in fake.calls if a[:2] == ('script-message', 'luxacris-entry-options')][-1])


def entry_answer(window, fake, url=PAGE, entry=7, request='r1'):
    """What the player answers mpv's script for ``url``, an entry of the page's playlist starting (an entry of the
    load in force: the backend's expansion), once the script took it (mpv_scripts/ytdlp_addresses.lua, which runs
    against a real mpv in test_local_ytdlp_mpv): the entry's options."""
    window.backend.expanded.add(entry)
    window._event({'event': 'client-message', 'args': ['luxacris-entry', request, str(entry), url]})
    answer = [a[3] for a in fake.calls if a[:3] == ('script-message', 'luxacris-entry-options', request)][-1]
    window._event({'event': 'client-message', 'args': ['luxacris-entry-applied', request]})
    return json.loads(answer)['options']


def opened(window, fake, url=PAGE):
    """The ytdl options ``url`` runs with: mpv's own, given before its loadfile, and loadfile's own (a listed site's
    Browser sign-in)."""
    start = len(fake.calls)
    window.open_stream(url)
    calls = fake.calls[start:]
    command = loadfile(fake)
    own = {a[1]: a[2] for a in calls[:calls.index(command)]
           if a[0] == 'set_property' and a[1] in ('ytdl-format', 'ytdl-raw-options')}
    window._event({'event': 'start-file'})
    assert set(command[4]) & {'ytdl-format', 'ytdl-raw-options'} <= {'ytdl-raw-options'}
    return {**own, **{name: value for name, value in command[4].items() if name == 'ytdl-raw-options'}}


def mpvs_own(window, fake):
    """mpv's own ytdl-format and ytdl-raw-options: the start arguments, then the last set."""
    found = dict(arg[2:].split('=', 1) for arg in feature(window).arguments())
    found.update((name, value) for name, value in fake.sets() if name in ('ytdl-format', 'ytdl-raw-options'))
    return found


def test_while_a_job_runs_every_action_it_holds_says_so(tmp_path, monkeypatch, copies):
    """While a job of the page runs (a check, a download), every action it greys says why on its own row (design 10
    R6): the job's own row its own word, every other the job, the whole as the tip. A row that cannot run at all (a
    checkout: only in the installed player) has its reason as its tip too."""
    window, fake = make_window(tmp_path, monkeypatch)
    f, menu = feature(window), window.settings_menu

    def said(title):
        row = rows(menu)[title]
        return row.isEnabled(), row.accessibleName().removeprefix(title).strip(), row.toolTip()
    try:
        menu.options('ytdlp')
        assert said('Check for updates')[0] and said('Download yt-dlp…') == (
            False, 'only in the installed player', 'only in the installed player')
        for job, check, deno in (('deno', 'Downloading Deno…', 'Downloading…'),
                                 ('check', 'Checking…', 'Checking for updates…'),
                                 ('update', 'Downloading yt-dlp…', 'Downloading yt-dlp…')):
            f.busy = job
            menu.options('ytdlp')
            reason = local_ytdlp.JOBS[job]
            assert [said('Check for updates'), said(ytdlp.DENO_TITLE + '…')] == [(False, check, reason),
                                                                                (False, deno, reason)], job
    finally:
        f.busy = ''
        menu.hide()
        window.close()


def test_the_video_page_has_addresses_with_the_copy_in_use(tmp_path, monkeypatch, copies):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.options('video')
        assert 'Addresses yt-dlp 2026.08.19' in values(menu)
        rows(menu)['Addresses'].click()
        assert menu.page == 'addresses'
        assert {'Quality Best', 'yt-dlp 2026.08.19 · next to the player', 'Browser sign-in Off',
                'Use my yt-dlp config and plugins off', 'Extra arguments None'} <= set(values(menu))
        assert '--ignore-config and --no-plugin-dirs' in all_text(menu)
        # yt-dlp is named as the separate program it is, and the user's part is said where web videos are offered.
        assert 'a separate open-source program' in all_text(menu) and ytdlp.TERMS_NOTE in all_text(menu)
        menu.go_back()
        assert menu.page == 'video'
    finally:
        window.close()


def test_a_page_runs_the_chosen_yt_dlp_with_the_players_options_and_says_so(tmp_path, monkeypatch, media, copies):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        options = opened(window, fake)
        assert options['ytdl-format'] == 'bestvideo+bestaudio/best'
        raw = options_of(options['ytdl-raw-options'])
        assert {'ignore-config', 'no-plugin-dirs', 'no-update'} <= set(raw) and 'cookies-from-browser' not in raw
        assert ('Player: address: yt-dlp 2026.08.19 · next to the player · config and plugins off · quality Best'
                in window.log_window.text())
        # mpv's hook was given the copy at start (the fake backend's start is the window's call).
        assert local_ytdlp.hook_path() == str(copies)
        # A local file never gets any of it.
        fake.clear()
        folder, files = media
        window.open_path(files['Ep 1.mkv'])
        assert not {'ytdl-format', 'ytdl-raw-options'} & set(loadfile(fake)[4])
    finally:
        window.close()


def test_mpvs_hook_and_open_urls_note_name_the_chosen_copy_not_automatics(copies):
    """The copy both players run: what mpv's hook gets at the player's start and what Open URL… says, also while the
    chosen copy is not there (Automatic would find the one next to the player: nothing stands in for it)."""
    ytdlp.choose('path', '')
    assert local_ytdlp.hook_path() == ytdlp.NO_COPY
    assert local_ytdlp.url_note().startswith('yt-dlp is not installed, so pages cannot open')
    ytdlp.choose('auto', '')
    assert local_ytdlp.hook_path() == str(copies)
    assert local_ytdlp.url_note().startswith('Pages of sites yt-dlp supports open through yt-dlp')


def test_quality_and_the_users_config_are_remembered_and_used(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.options('address_quality')
        assert [name for name in values(menu) if name.endswith('p') or name == 'Best'][:5] == \
            ['Best', '2160p', '1440p', '1080p', '720p']
        rows(menu)['1080p'].click()
        menu.options('addresses')
        rows(menu)['Use my yt-dlp config and plugins'].click()
        options = opened(window, fake)
        from luxacris.config import format_selector
        assert options['ytdl-format'] == format_selector(1080)
        raw = options_of(options['ytdl-raw-options'])
        assert 'ignore-config' not in raw and 'no-plugin-dirs' not in raw
        assert 'your config and plugins · quality 1080p' in window.log_window.text()
        settings = window.settings
    finally:
        window.close()
    assert settings.value('ytdlp/quality') == '1080' and settings.value('ytdlp/user_config', type=bool) is True


def test_browser_sign_in_is_off_by_default_and_only_for_the_listed_sites(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        menu = window.settings_menu
        menu.options('ytdlp_signin')
        # The privacy note comes before the switch, which is off.
        text = all_text(menu)
        assert "reads the chosen browser's cookie store" in text and 'Addresses you open on other sites never use it' in text
        assert 'the sites the page redirects to or embeds' in text
        assert 'Browser sign-in off' in values(menu)
        rows(menu)['Browser sign-in'].click()
        assert f.signin and f.signin_value() == 'On · choose a browser'
        assert 'cookies-from-browser' not in options_of(opened(window, fake)['ytdl-raw-options'])
        menu.options('ytdlp_signin')
        rows(menu)['Firefox'].click()
        assert f.signin_value() == 'On · no sites listed'
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_text', lambda self, title, label, text: 'youtube.com')
        rows(menu)['Sites…'].click()
        assert f.signin_value() == 'On · Firefox · 1 site'
        fake.clear()
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'firefox'
        assert 'Browser sign-in: Firefox for youtube.com' in window.log_window.text()
        fake.clear()
        assert 'cookies-from-browser' not in options_of(opened(window, fake, OTHER)['ytdl-raw-options'])
        f.set_signin(False)
        fake.clear()
        assert 'cookies-from-browser' not in options_of(opened(window, fake)['ytdl-raw-options'])
        # A list that is not one is refused and said; the old one stays.
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_text', lambda self, title, label, text: 'not a site')
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        f.edit_sites()
        assert f.sites == ['youtube.com'] and shown == ['Sites not saved: not is not a site name such as youtube.com']
    finally:
        window.close()


def chrome_profiles(tmp_path, monkeypatch):
    """Two Chrome profiles in the test's own LOCALAPPDATA (ytdlp.BROWSER_ROOTS): Person 1 and Work."""
    home = tmp_path / 'local' / 'Google' / 'Chrome' / 'User Data'
    for folder in ('Default', 'Profile 1'):
        (home / folder).mkdir(parents=True)
    (home / 'Local State').write_text(json.dumps({'profile': {'info_cache': {
        'Default': {'name': 'Person 1'}, 'Profile 1': {'name': 'Work'}}}}), encoding='utf-8')
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {'LOCALAPPDATA': str(tmp_path / 'local')})


def marked(menu):
    return [b.property('title') for b in menu.body.findChildren(QPushButton) if b.property('marked')]


SIGNED_CHROME = {'ytdlp/signin': True, 'ytdlp/browser': 'chrome', 'ytdlp/sites': 'youtube.com'}


def test_browser_sign_in_uses_the_chosen_profile_and_never_names_it_in_the_log(tmp_path, monkeypatch):
    chrome_profiles(tmp_path, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings=SIGNED_CHROME)
    try:
        f = feature(window)
        menu = window.settings_menu
        menu.options('ytdlp_signin')
        # Most recently used (yt-dlp's own choice) until one is chosen; the profiles by the browser's names.
        assert 'Most recently used' in marked(menu) and 'Work' not in marked(menu)
        assert {'Person 1 Default', 'Work Profile 1'} <= set(values(menu))
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'chrome'
        fake.clear()
        rows(menu)['Work'].click()
        assert f.profile == 'Profile 1' and window.settings.value('ytdlp/profile') == 'Profile 1'
        # And for the next entry of a page's playlist, as it starts.
        assert 'cookies-from-browser=%16%chrome:Profile 1' in entry_answer(window, fake)['ytdl-raw-options']
        assert menu.page == 'ytdlp_signin' and 'Work' in marked(menu) and 'Most recently used' not in marked(menu)
        assert not any('Not there' in value for value in values(menu))
        assert f.signin_value() == 'On · Chrome · Work · 1 site'
        fake.clear()
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'chrome:Profile 1'
        assert 'cookies-from-browser=%16%chrome:Profile 1' in entry_answer(window, fake)['ytdl-raw-options']
        log = window.log_window.text()
        assert 'Browser sign-in: the chosen Chrome profile for youtube.com' in log
        assert 'Work' not in log and 'Profile 1' not in log
        fake.clear()
        assert 'cookies-from-browser' not in options_of(opened(window, fake, OTHER)['ytdl-raw-options'])
        # Back to Most recently used.
        menu.options('ytdlp_signin')
        rows(menu)['Most recently used'].click()
        assert f.profile == '' and window.settings.value('ytdlp/profile') == ''
        fake.clear()
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'chrome'
        # A profile is its browser's: the same browser keeps it, another starts at Most recently used.
        menu.options('ytdlp_signin')
        rows(menu)['Work'].click()
        rows(menu)['Chrome'].click()
        assert f.profile == 'Profile 1'
        rows(menu)['Firefox'].click()
        assert f.profile == '' and window.settings.value('ytdlp/profile') == ''
        assert 'No Firefox profile found on this PC.' in all_text(menu) and 'Most recently used' in marked(menu)
        rows(menu)['Opera'].click()
        assert 'Most recently used' not in rows(menu) and 'profile found' not in all_text(menu)
    finally:
        window.close()


def test_a_saved_profile_is_used_as_saved_and_one_no_longer_there_says_so(tmp_path, monkeypatch):
    chrome_profiles(tmp_path, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings={**SIGNED_CHROME, 'ytdlp/profile': 'Profile 7'})
    try:
        f = feature(window)
        assert f.profile == 'Profile 7' and f.signin_value() == 'On · Chrome · Profile 7 · 1 site'
        menu = window.settings_menu
        menu.options('ytdlp_signin')
        assert 'Profile 7 Not there' in values(menu) and 'Profile 7' in marked(menu)
        assert 'Most recently used' not in marked(menu)
        # No other profile in its place: yt-dlp is asked for that one (and fails with the cookies reason).
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'chrome:Profile 7'
    finally:
        window.close()
    # A saved profile that is not a folder name, or one for a browser without profiles, is not used.
    for n, settings in enumerate(({**SIGNED_CHROME, 'ytdlp/profile': '..\\Default'},
                                  {**SIGNED_CHROME, 'ytdlp/profile': 'Default:x'},
                                  {**SIGNED_CHROME, 'ytdlp/browser': 'opera', 'ytdlp/profile': 'Default'},
                                  {**SIGNED_CHROME, 'ytdlp/browser': '', 'ytdlp/profile': 'Default'})):
        folder = tmp_path / f'w{n}'
        folder.mkdir()
        window, fake = make_window(folder, monkeypatch, settings=settings)
        try:
            assert feature(window).profile == '', settings
            assert feature(window).set_profile('Default') is None and feature(window).profile == (
                '' if settings['ytdlp/browser'] in ('opera', '') else 'Default')
        finally:
            window.close()


def firefox_containers(tmp_path, monkeypatch):
    """Two Firefox profiles in the test's own APPDATA, each with containers: k3x9.default (used last: Personal and
    Ann news) and m2p1.work (Personal and Bank)."""
    roaming = tmp_path / 'roaming'
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {'APPDATA': str(roaming)})
    for folder, name, used in (('k3x9.default', 'Ann news', 1.9e9), ('m2p1.work', 'Bank', 1.8e9)):
        profile = roaming / 'Mozilla' / 'Firefox' / 'Profiles' / folder
        profile.mkdir(parents=True)
        (profile / 'cookies.sqlite').write_bytes(b'')
        os.utime(profile / 'cookies.sqlite', (used, used))
        (profile / 'containers.json').write_text(json.dumps({'identities': [
            {'userContextId': 1, 'public': True, 'l10nID': 'userContextPersonal.label'},
            {'userContextId': 5, 'public': True, 'name': name}]}), encoding='utf-8')


SIGNED_FIREFOX = {**SIGNED_CHROME, 'ytdlp/browser': 'firefox'}


def test_browser_sign_in_chooses_a_firefox_container_and_never_names_it_in_the_log(tmp_path, monkeypatch):
    from luxacris import player_log
    monkeypatch.setattr(player_log, '_hidden', set())
    firefox_containers(tmp_path, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings=SIGNED_FIREFOX)
    try:
        f = feature(window)
        menu = window.settings_menu
        menu.options('ytdlp_signin')
        # All containers (yt-dlp's own) until one is chosen; those of the profile used last, by Firefox's names.
        assert 'All containers' in marked(menu) and {'No container', 'Personal', 'Ann news'} <= set(rows(menu))
        assert 'Bank' not in rows(menu)
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'firefox'
        fake.clear()
        rows(menu)['Ann news'].click()
        assert f.container == 'Ann news' and window.settings.value('ytdlp/container') == 'Ann news'
        assert menu.focusWidget().accessibleName() == 'Ann news'                 # the chosen row keeps the focus
        assert 'cookies-from-browser=%17%firefox::Ann news' in entry_answer(window, fake)['ytdl-raw-options']
        assert menu.page == 'ytdlp_signin' and 'Ann news' in marked(menu) and 'All containers' not in marked(menu)
        assert f.signin_value() == 'On · Firefox · Ann news · 1 site'
        fake.clear()
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'firefox::Ann news'
        log = window.log_window.text()
        assert 'Browser sign-in: the chosen Firefox container for youtube.com' in log and 'Ann news' not in log
        line = 'ERROR: could not find firefox container "Ann news" in containers.json'
        assert player_log.scrub(line) == 'ERROR: could not find firefox <hidden> in containers.json'
        assert player_log.scrub("'--cookies-from-browser', 'firefox::Ann news'") == "'--cookies-from-browser', '<hidden>'"
        # A built-in one by its word, passed as its l10nID; No container as yt-dlp's none.
        menu.options('ytdlp_signin')
        rows(menu)['Personal'].click()
        assert f.signin_value() == 'On · Firefox · Personal · 1 site'
        fake.clear()
        assert (options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser']
                == 'firefox::userContextPersonal.label')
        rows(menu)['No container'].click()
        assert f.container == 'none' and f.signin_value() == 'On · Firefox · No container · 1 site'
        assert 'No container' in marked(menu) and not any('Not there' in v for v in values(menu))
        f.cookie_source()
        assert player_log.scrub("'firefox::none'") == "'firefox::none'"           # yt-dlp's word, no one's
        fake.clear()
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'firefox::none'
        # A container is its profile's: another profile starts at All containers, with its own containers.
        menu.options('ytdlp_signin')
        rows(menu)['Ann news'].click()
        rows(menu)['m2p1.work'].click()
        assert f.container == '' and window.settings.value('ytdlp/container') == ''
        assert 'Bank' in rows(menu) and 'Ann news' not in rows(menu) and 'All containers' in marked(menu)
        rows(menu)['Bank'].click()
        assert f.signin_value() == 'On · Firefox · m2p1.work · Bank · 1 site'
        fake.clear()
        assert (options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser']
                == 'firefox:m2p1.work::Bank')
        # The same profile chosen again keeps it; another browser drops it, and has no containers.
        rows(menu)['m2p1.work'].click()
        assert f.container == 'Bank'
        rows(menu)['Chrome'].click()
        assert f.container == '' and window.settings.value('ytdlp/container') == ''
        assert 'All containers' not in rows(menu) and 'Container' not in all_text(menu)
        assert f.set_container('Bank') is None and f.container == ''
        fake.clear()
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'chrome'
    finally:
        window.close()


def test_a_container_of_any_name_is_hidden_where_the_lines_name_it_and_nowhere_else(tmp_path, monkeypatch):
    """A container's name hidden in the forms the lines name it in (the whole value, yt-dlp's `container "<name>"`):
    one of a single character too, and one that is a word of an address leaves the address to be scrubbed whole;
    yt-dlp's verbose argument list, which escapes a backslash or a quote, hides it too."""
    from luxacris import player_log
    firefox_containers(tmp_path, monkeypatch)
    for i, name in enumerate(('A', 'Me', 'youtube', 'x\\y', 'q\'"q')):
        monkeypatch.setattr(player_log, '_hidden', set())
        folder = tmp_path / f'n{i}'
        folder.mkdir()
        window, fake = make_window(folder, monkeypatch, settings=SIGNED_FIREFOX)
        try:
            f = feature(window)
            f.set_container(name)
            assert f.cookie_source() == f'firefox::{name}'
            line = f'[ytdl_hook] ERROR: could not find firefox container "{name}" in containers.json'
            assert player_log.scrub(line) == '[ytdl_hook] ERROR: could not find firefox <hidden> in containers.json'
            line = f'[ytdl_hook] Only loading cookies from firefox container "{name}", ID 5'
            assert player_log.scrub(line) == '[ytdl_hook] Only loading cookies from firefox <hidden>, ID 5'
            assert player_log.scrub(f'cookies-from-browser=%{len(name) + 9}%firefox::{name},sub-langs=en') == (
                f'cookies-from-browser=%{len(name) + 9}%<hidden>,sub-langs=en')
            assert player_log.scrub(f'--cookies-from-browser=firefox::{name}') == '--cookies-from-browser=<hidden>'
            line = f"[debug] Command-line config: ['--cookies-from-browser', {f'firefox::{name}'!r}, '--verbose']"
            assert player_log.scrub(line) == (
                "[debug] Command-line config: ['--cookies-from-browser', '<hidden>', '--verbose']")
            line = 'Playing https://www.youtube.com/watch?v=abcdefghijk&list=PLsecret123&si=token'
            assert 'PLsecret123' not in player_log.scrub(line) and 'si=token' not in player_log.scrub(line)
            assert player_log.scrub('A, Me and youtube, ytdl_hook') == 'A, Me and youtube, ytdl_hook'
        finally:
            window.close()


def test_a_built_in_container_named_as_the_users_says_it_is_firefoxs_own(tmp_path, monkeypatch):
    roaming = tmp_path / 'roaming'
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {'APPDATA': str(roaming)})
    profile = roaming / 'Mozilla' / 'Firefox' / 'Profiles' / 'k3x9.default'
    profile.mkdir(parents=True)
    (profile / 'cookies.sqlite').write_bytes(b'')
    (profile / 'containers.json').write_text(json.dumps({'identities': [
        {'userContextId': 1, 'public': True, 'name': 'Work'},
        {'userContextId': 2, 'public': True, 'l10nID': 'userContextWork.label'},
        {'userContextId': 3, 'public': True, 'l10nID': 'userContextPersonal.label'}]}), encoding='utf-8')
    window, fake = make_window(tmp_path, monkeypatch, settings=SIGNED_FIREFOX)
    try:
        f = feature(window)
        menu = window.settings_menu
        menu.options('ytdlp_signin')
        shown = values(menu)
        assert "Work Firefox's own" in shown and 'Work' in shown and 'Personal' in shown
        assert "Personal Firefox's own" not in shown and "All containers Firefox's own" not in shown
        [own] = [b for b in menu.body.findChildren(QPushButton) if b.accessibleName() == "Work Firefox's own"]
        own.click()
        assert f.container == 'userContextWork.label'
    finally:
        window.close()


def test_a_saved_container_is_used_as_saved_and_one_no_longer_there_says_so(tmp_path, monkeypatch):
    firefox_containers(tmp_path, monkeypatch)
    saved = {**SIGNED_FIREFOX, 'ytdlp/profile': 'k3x9.default', 'ytdlp/container': 'Old one'}
    window, fake = make_window(tmp_path, monkeypatch, settings=saved)
    try:
        f = feature(window)
        assert f.container == 'Old one' and f.signin_value() == 'On · Firefox · k3x9.default · Old one · 1 site'
        menu = window.settings_menu
        menu.options('ytdlp_signin')
        assert 'Old one Not there' in values(menu) and 'Old one' in marked(menu)
        assert 'All containers' not in marked(menu)
        # No other container in its place: yt-dlp is asked for that one (and fails with the container reason).
        assert (options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser']
                == 'firefox:k3x9.default::Old one')
    finally:
        window.close()
    # Saved as No container; never used: a value yt-dlp would read otherwise, or another browser's.
    for n, (settings, expected) in enumerate((({**SIGNED_FIREFOX, 'ytdlp/container': 'none'}, 'none'),
                                              ({**SIGNED_FIREFOX, 'ytdlp/container': ' Bank'}, ''),
                                              # its profile no longer taken: Most recently used, no container
                                              ({**SIGNED_FIREFOX, 'ytdlp/profile': ' bad',
                                                'ytdlp/container': 'Bank'}, ''),
                                              ({**SIGNED_FIREFOX, 'ytdlp/profile': 'k3x9.default',
                                                'ytdlp/container': 'Bank'}, 'Bank'),
                                              ({**SIGNED_CHROME, 'ytdlp/container': 'Bank'}, ''))):
        folder = tmp_path / f'w{n}'
        folder.mkdir()
        window, fake = make_window(folder, monkeypatch, settings=settings)
        try:
            assert feature(window).container == expected, settings
        finally:
            window.close()


def test_a_container_chosen_where_the_saved_profile_is_not_taken_goes_with_the_profile_in_use(tmp_path, monkeypatch):
    """A saved profile this version does not take reads as Most recently used: a container chosen then is that
    profile's, and is used."""
    firefox_containers(tmp_path, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings={**SIGNED_FIREFOX, 'ytdlp/profile': ' bad'})
    try:
        f = feature(window)
        assert (f.profile, f.container) == ('', '')
        f.set_container('Ann news')
        assert f.container == 'Ann news' and window.settings.value('ytdlp/profile') == ''
    finally:
        window.close()


def test_browser_sign_in_is_one_setting_for_both_players_read_as_each_address_opens(tmp_path, monkeypatch):
    """Browser sign-in and Use my yt-dlp config and plugins are one setting for both players, read where used: a
    choice the other player saved (in the store both read) is the next address's, Off too, and a switch saves the
    state opposite to the one drawn; the page says it is shared and where the other player has it."""
    window, fake = make_window(tmp_path, monkeypatch, settings=SIGNED_CHROME)
    try:
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'chrome'
        window.settings.setValue('ytdlp/browser', 'firefox')        # the YouTube player's choice
        fake.clear()
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'firefox'
        window.settings.setValue('ytdlp/signin', False)
        fake.clear()
        assert 'cookies-from-browser' not in options_of(opened(window, fake)['ytdl-raw-options'])
        # and the entry of a page's playlist that starts next, which mpv opens itself
        assert 'cookies-from-browser' not in options_of(entry_answer(window, fake)['ytdl-raw-options'])
        menu = window.settings_menu
        menu.options('ytdlp_signin')
        assert local_ytdlp.AddressesFeature.SIGNIN_SHARED_NOTE in all_text(menu)
        assert 'its own window (Video ▸ Browser sign-in)' in all_text(menu)
        menu.options('addresses')
        window.settings.setValue('ytdlp/user_config', True)        # the YouTube player's, after the page was drawn
        fake.clear()
        assert 'ignore-config' not in options_of(opened(window, fake)['ytdl-raw-options'])
        rows(menu)[local_ytdlp.CONFIG_TITLE].click()                # drawn off: on asked
        assert window.settings.value('ytdlp/user_config', False, type=bool) is True
    finally:
        window.close()


def test_a_firefox_profiles_folder_is_hidden_in_what_the_playback_log_copies_and_keeps(tmp_path, monkeypatch):
    """A Firefox profile's folder holds its name (<salt>.<name>): yt-dlp's own lines that name it reach the
    Playback log's Copy and Save, the log the player keeps and diagnostics without it (player_log.scrub). A
    Chrome profile's folder (Default, Profile <n>) is no name, and stays."""
    from luxacris import player_log
    monkeypatch.setattr(player_log, '_hidden', set())
    roaming = tmp_path / 'roaming' / 'Mozilla' / 'Firefox' / 'Profiles' / 'k3x9.Ann work'
    roaming.mkdir(parents=True)
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {'APPDATA': str(tmp_path / 'roaming')})
    window, fake = make_window(tmp_path, monkeypatch, settings={**SIGNED_CHROME, 'ytdlp/browser': 'firefox',
                                                                'ytdlp/profile': 'k3x9.Ann work'})
    try:
        line = 'ERROR: could not find firefox cookies database in X:\\Profiles\\k3x9.Ann work'
        assert options_of(opened(window, fake)['ytdl-raw-options'])['cookies-from-browser'] == 'firefox:k3x9.Ann work'
        assert player_log.scrub(line) == 'ERROR: could not find firefox cookies database in X:\\Profiles\\<hidden>'
        feature(window).set_browser('chrome')
        feature(window).set_profile('Profile 1')
        opened(window, fake)
        assert player_log.scrub('in X:\\Profile 1') == 'in X:\\Profile 1'
    finally:
        window.close()


def test_mpvs_own_options_are_the_players_from_the_start_and_after_each_change(tmp_path, monkeypatch):
    from luxacris.config import format_selector
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '720', 'ytdlp/signin': True,
                                                                'ytdlp/browser': 'firefox', 'ytdlp/sites': 'youtube.com'})
    try:
        f = feature(window)
        # At start (after the backend's own, so they win): Quality's format and the player's options,
        # never Browser sign-in (mpv's own options are every address's).
        arguments = window.mpv_arguments()
        assert arguments[arguments.index(f.arguments()[0]):][:3] == f.arguments()
        own = mpvs_own(window, fake)
        assert own['ytdl-format'] == format_selector(720)
        raw = options_of(own['ytdl-raw-options'])
        assert {'ignore-config', 'no-plugin-dirs', 'no-update'} <= set(raw) and 'cookies-from-browser' not in raw
        # Each change is mpv's at once.
        f.set_quality('1080')
        f.set_user_config(True)
        f._set_extra('--geo-bypass')
        own = mpvs_own(window, fake)
        raw = options_of(own['ytdl-raw-options'])
        assert own['ytdl-format'] == format_selector(1080)
        assert 'ignore-config' not in raw and raw['geo-bypass'] == '' and 'no-update' in raw
        # Each entry of a page's playlist gets the same as it starts, with Browser sign-in for a listed site's.
        answer = entry_answer(window, fake)
        assert answer['ytdl-format'] == own['ytdl-format']
        assert options_of(answer['ytdl-raw-options']) == {**options_of(own['ytdl-raw-options']), 'no-cookies': '',
                                                          'cookies-from-browser': 'firefox'}
        # A change while a playlist entry plays with its own options (the script's): when it ends, mpv
        # puts back the options it replaced, so mpv's own are sent again at every end-file and idle,
        # after it, and hold the new choice once the file has closed.
        opened(window, fake, 'https://www.youtube.com/playlist?list=pl')
        window._event({'event': 'end-file', 'reason': 'redirect'})
        window._event({'event': 'start-file'})
        f.set_quality('best')
        f._set_extra('--geo-bypass --force-ipv4')
        fake.clear()
        window._event({'event': 'end-file', 'reason': 'eof'})
        after_end = dict(fake.sets())
        assert after_end['ytdl-format'] == format_selector(0)
        assert options_of(after_end['ytdl-raw-options'])['force-ipv4'] == ''
        fake.clear()
        window._event({'event': 'idle'})
        assert dict(fake.sets()) == after_end
        # Without any change, the same is sent: what mpv holds is always the choice in effect.
        fake.clear()
        window._event({'event': 'end-file', 'reason': 'stop'})
        assert dict(fake.sets()) == after_end
    finally:
        window.close()


def test_a_youtube_video_of_a_playlist_opens_as_given(tmp_path, monkeypatch):
    """The local player opens a YouTube address that names a video of a playlist as the viewer gave it (its options
    decide whether yt-dlp lists the playlist, and Browser sign-in chooses cookies by the address's host)."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        for url in ('https://youtu.be/aqz-KE-bpKQ?list=PLx&t=30', 'https://m.youtube.com/watch?v=aqz-KE-bpKQ&list=PLx'):
            window.open_stream(url)
            assert loadfile(fake)[1] == url
    finally:
        window.close()


def test_a_pages_playlist_entries_get_the_players_options_and_sign_in_by_their_own_host(tmp_path, monkeypatch):
    from luxacris.config import format_selector
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/quality': '720', 'ytdlp/signin': True,
                                                                'ytdlp/browser': 'firefox', 'ytdlp/sites': 'youtube.com',
                                                                'ytdlp/extra': '--geo-bypass'})
    try:
        f = feature(window)
        assert f'--script={local_ytdlp.SCRIPT}' in window.mpv_arguments() and local_ytdlp.SCRIPT.is_file()
        options = opened(window, fake, 'https://www.youtube.com/playlist?list=pl')
        assert options_of(options['ytdl-raw-options'])['cookies-from-browser'] == 'firefox'
        # mpv opens the entries itself (no loadfile of the player's): each asks as it starts and gets the player's
        # options, Browser sign-in only when its own host is listed; once mpv took them it is said in the Playback
        # log, with Browser sign-in by its own host, and its failure explained, as a page's.
        window._event({'event': 'end-file', 'reason': 'redirect'})
        window._event({'event': 'start-file', 'playlist_entry_id': 2})
        window._event({'event': 'client-message', 'args': ['other', 'https://x.example/v']})    # another script's
        listed = entry_answer(window, fake, 'https://www.youtube.com/watch?v=e1', 2, 'r1')
        raw = options_of(listed['ytdl-raw-options'])
        assert listed['ytdl-format'] == format_selector(720)
        assert {'ignore-config', 'no-plugin-dirs', 'no-update', 'geo-bypass'} <= set(raw)
        assert raw['cookies-from-browser'] == 'firefox'
        window._event({'event': 'end-file', 'reason': 'eof', 'playlist_entry_id': 2})
        window._event({'event': 'start-file', 'playlist_entry_id': 3})
        other = options_of(entry_answer(window, fake, 'https://cdn.example/watch?v=e2', 3, 'r2')['ytdl-raw-options'])
        assert {'ignore-config', 'no-plugin-dirs', 'no-update', 'geo-bypass'} <= set(other)
        assert 'cookies-from-browser' not in other
        said = [line for line in window.log_window.text().splitlines() if 'Player: playlist entry: ' in line]
        entry = 'Player: playlist entry: yt-dlp 2026.08.19 · next to the player · config and plugins off · quality 720p'
        assert said == [f'{entry} · Browser sign-in: Firefox for youtube.com · extra arguments --geo-bypass',
                        f'{entry} · extra arguments --geo-bypass']
        window.backend.last_log = '[ytdl_hook] ERROR: [Site] e2: Private video'
        window._event({'event': 'end-file', 'reason': 'error', 'playlist_entry_id': 3})
        assert window.error_banner.label.text() == 'Error: Could not open the address: The video is private.'
        # Browser sign-in turned off: the next entry names no browser.
        f.set_signin(False)
        assert 'cookies-from-browser' not in entry_answer(window, fake, 'https://www.youtube.com/watch?v=e1', 4,
                                                          'r3')['ytdl-raw-options']
    finally:
        window.close()


def test_a_page_playlist_entry_runs_the_copy_chosen_since_the_page_opened(tmp_path, monkeypatch, copies):
    """Another copy chosen while a page's playlist plays (in Browser setup, the other player): the next entry the
    player opens (Next, Previous, a row, Up next) runs it, mpv's hook given it with the entry's options; an entry mpv
    opens itself after an end-file too. The path an entry took is mpv's hook's: the copy chosen back after it is given
    to the next address."""
    from test_local_addresses import ENTRIES, PAGE, expanded
    on_path = tmp_path / 'bin' / 'yt-dlp.exe'
    on_path.parent.mkdir()
    on_path.write_bytes(b'path')
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: on_path if name == 'yt-dlp.exe' else None)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_stream(PAGE)
        expanded(window)
        ytdlp.choose('path', '')
        fake.clear()
        window.play_neighbor(1)
        assert ('playlist-play-index', 1) in fake.calls
        entry_answer(window, fake, ENTRIES[1]['filename'], ENTRIES[1]['id'], 'r1')
        assert answered(fake)['path'] == str(on_path)
        ytdlp.choose('auto', '')
        fake.clear()
        window.open_stream(PAGE)
        assert ('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={copies}') in fake.calls
        expanded(window)
        window._event({'event': 'end-file', 'reason': 'eof', 'playlist_entry_id': 4})
        entry_answer(window, fake, ENTRIES[2]['filename'], ENTRIES[2]['id'], 'r2')
        assert answered(fake)['path'] == str(copies)
    finally:
        window.close()


DENO_COPY = Copy('deno', r'C:\u\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')


def test_each_attempt_gets_its_copys_path_and_options_in_one_step(tmp_path, monkeypatch, installed):
    """One preparation per attempt: another copy chosen while a page's playlist plays (Your own copy, which may be
    older than the one the player downloaded and refuse the option that names a Deno found since mpv started): the
    next entry the player asks for gets its path and its options together in its answer as it starts, neither naming
    that Deno; the entry's record is the copy given to it, not one chosen since; a Quality reopen of the entry playing
    gets the copy chosen then, with its options."""
    from test_local_addresses import ENTRIES, PAGE, expanded
    own = tmp_path / 'mine' / 'yt-dlp.exe'
    own.parent.mkdir()
    own.write_bytes(b'mine')
    downloaded = DOWNLOADED.format('2026.08.19')
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: DENO_COPY)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        window.backend.deno_path = ''               # mpv started with no Deno: the downloaded one is named
        window.open_stream(PAGE)
        expanded(window)
        assert 'js-runtimes' in entry_answer(window, fake, ENTRIES[0]['filename'], ENTRIES[0]['id'])['ytdl-raw-options']
        ytdlp.choose('own', str(own))               # in Browser setup
        window.play_neighbor(1)
        window._event({'event': 'end-file', 'reason': 'stop', 'playlist_entry_id': ENTRIES[0]['id']})
        window._event({'event': 'client-message', 'args': ['luxacris-entry', 'r2', str(ENTRIES[1]['id']),
                                                           ENTRIES[1]['filename']]})
        answer = answered(fake)
        assert answer['path'] == str(own) and 'js-runtimes' not in answer['options']['ytdl-raw-options']
        ytdlp.choose('auto', '')                    # chosen again before mpv took it: its record is what it got
        window._event({'event': 'client-message', 'args': ['luxacris-entry-applied', 'r2']})
        assert window.backend.opened_copy == Copy('own', str(own), 'own') and window.backend.runtime_names is False
        expanded(window, 1)
        f.set_quality('720')                        # a Quality reopen: the copy chosen now, with its options
        assert ('playlist-play-index', 'current') in fake.calls
        entry_answer(window, fake, ENTRIES[1]['filename'], ENTRIES[1]['id'], 'r3')
        answer = answered(fake)
        assert answer['path'] == downloaded and 'js-runtimes' in answer['options']['ytdl-raw-options']
    finally:
        window.close()


def test_a_failure_says_what_comes_next_by_the_rule_its_open_ran_with(tmp_path, monkeypatch, installed):
    """A page that wanted a JavaScript runtime and failed says what comes next by the naming rule its open ran with
    (a Deno found since mpv started named to the copy the player downloaded: try again), also after another copy is
    chosen before the failure comes (which would wait for the player's next start)."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: DENO_COPY)
        window.backend.deno_path = ''
        opened(window, fake)
        window.backend.opened_deno = ''         # the Deno came while it opened
        feature(window).used = (*feature(window).used[:3], '', feature(window).used[4])
        ytdlp.choose('beside', '')
        (ytdlp.RUNTIME).mkdir(exist_ok=True)
        (ytdlp.RUNTIME / 'yt-dlp.exe').write_bytes(b'beside')
        window.backend.last_log += ('\n[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found'
                                    '\n[ytdl_hook] ERROR: [youtube] abc: Requested format is not available')
        # an entry of a page's playlist: its row's words
        assert feature(window).entry_failure_words() == ('yt-dlp needs a JavaScript runtime for this page: Deno is '
                                                         'there now; try again.')
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert window.error_banner.label.text() == ('Error: Could not open the address: yt-dlp needs a JavaScript '
                                                    'runtime for this page: Deno is there now; try again.')
    finally:
        window.close()


def test_an_attempts_deno_is_read_once(tmp_path, monkeypatch, installed):
    """The Deno found as an attempt is prepared is read once: the options name it, and the record keeps it, even
    when another is found a moment later."""
    found = iter([DENO_COPY, Copy('deno', reason=ytdlp.DENO_NOT_FOUND)])
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        window.backend.deno_path = ''
        monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: next(found))
        copy, deno = f._prepare()
        assert deno == DENO_COPY and 'js-runtimes' in mpvs_own(window, fake)['ytdl-raw-options']
        f._opening(PAGE, '', copy, deno)
        assert window.backend.opened_deno == DENO_COPY.path
    finally:
        window.close()


def test_a_local_file_gets_no_ytdl_options_of_its_own(tmp_path, monkeypatch, media):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        folder, files = media
        window.open_path(files['Ep 1.mkv'])
        assert not {'ytdl-format', 'ytdl-raw-options'} & set(loadfile(fake)[4])
        # An address a local file lists (mpv's expansion of it) gets the player's options as it starts, and is not
        # said as a page's entry.
        window._event({'event': 'start-file', 'playlist_entry_id': 2})
        assert entry_answer(window, fake, 'https://www.youtube.com/watch?v=e1', 2)['ytdl-format']
        assert 'Player: playlist entry: ' not in window.log_window.text()
    finally:
        window.close()


def test_extra_arguments_are_checked_and_refused_with_the_reason(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        menu = window.settings_menu
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        answers = iter(['--exec calc.exe', '--geo-bypass --impersonate chrome'])
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_text', lambda self, title, label, text: next(answers))
        menu.options('addresses')
        rows(menu)['Extra arguments'].click()
        assert shown == ['Extra arguments not saved: --exec is refused: runs another program']
        assert 'Not saved: --exec is refused: runs another program.' in all_text(menu)
        assert f.extra_text == '' and window.settings.value('ytdlp/extra', '') == ''
        rows(menu)['Extra arguments'].click()
        assert 'Extra arguments --geo-bypass --impersonate chrome' in values(menu)
        raw = options_of(opened(window, fake)['ytdl-raw-options'])
        assert raw['geo-bypass'] == '' and raw['impersonate'] == 'chrome'
        assert 'extra arguments --geo-bypass --impersonate' in window.log_window.text()
    finally:
        window.close()


def test_saved_extra_arguments_the_check_refuses_are_not_used_and_say_why(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/extra': '--output x.mp4'})
    try:
        menu = window.settings_menu
        menu.options('addresses')
        assert 'Extra arguments Not used · refused' in values(menu)
        assert 'Saved Extra arguments not used: --output is refused: writes or deletes files.' in all_text(menu)
        assert 'output' not in options_of(opened(window, fake)['ytdl-raw-options'])
        assert 'extra arguments not used: --output is refused' in window.log_window.text()
    finally:
        window.close()


@pytest.mark.parametrize('log, reason', [
    ("[ytdl_hook] ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video",
     'The video is private.'),
    ('[ytdl_hook] ERROR: [generic] Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>',
     'The site could not be reached: check the connection, or try again later.'),
])
def test_a_failed_page_says_why_in_the_banner_and_the_playback_log(tmp_path, monkeypatch, log, reason):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        opened(window, fake)
        window.backend.last_log += '\n' + log + '\n[ytdl_hook] youtube-dl failed: unexpected error occurred'
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        text = f'Could not open the address: {reason}'
        assert window.error_banner.label.text() == f'Error: {text}'
        assert text in window.log_window.text()
        assert window.stack.currentWidget() is window.home
    finally:
        window.close()


def test_a_page_that_wanted_a_runtime_says_try_again_only_for_a_deno_that_came_while_it_opened(
        tmp_path, monkeypatch, installed):
    """The page keeps the Deno found as it opened: one that came meanwhile, named to the downloaded yt-dlp for the
    next page, says try again; the next page, which had it named and still fails, gives the reason for none, so
    try again never repeats; an entry of a page's playlist likewise. With the user's yt-dlp config nothing is
    named: the player's next start has it. The Playback log's line before the address's reads the same."""
    found = {'copy': Copy('deno', reason=ytdlp.DENO_NOT_FOUND)}
    monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: found['copy'])
    log = ('\n[ytdl_hook] WARNING: [youtube] No supported JavaScript runtime could be found.\n'
           '[ytdl_hook] ERROR: [youtube] abc: Requested format is not available')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.backend.deno_path = ''
        opened(window, fake)
        found['copy'] = Copy('deno', DOWNLOADED_DENO, 'downloaded', '2.9.7')     # came while the page opened
        window.backend.last_log += log
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert window.error_banner.label.text().endswith('Deno is there now; try again.')
        assert 'js-runtimes' in opened(window, fake)['ytdl-raw-options']
        window.backend.last_log += log
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert 'and found none' in window.error_banner.label.text()
        notes = []
        monkeypatch.setattr(window.backend, 'note', notes.append)
        monkeypatch.setattr(window, 'show_text', lambda text, *a: notes.append(text))
        # An entry mpv opens from a page's playlist, with the Deno named, and still failing: no try again.
        opened(window, fake, 'https://www.youtube.com/playlist?list=pl')
        window._event({'event': 'end-file', 'reason': 'redirect'})
        window.backend.opened_deno = window.backend.runtime_names = None      # the entry records its own
        window._event({'event': 'start-file', 'playlist_entry_id': 2})
        entry_answer(window, fake, 'https://www.youtube.com/watch?v=e1', 2)
        assert window.backend.opened_deno == DOWNLOADED_DENO and window.backend.runtime_names is True
        window.backend.last_log += log
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        said = ' '.join(notes) + ' ' + window.error_banner.label.text()
        assert 'and found none' in said and 'Deno is there now' not in said, said
        f = feature(window)
        window.settings.setValue('ytdlp/user_config', True)
        found['copy'] = Copy('deno', reason=ytdlp.DENO_NOT_FOUND)
        assert 'js-runtimes' not in opened(window, fake)['ytdl-raw-options']
        found['copy'] = Copy('deno', DOWNLOADED_DENO, 'downloaded', '2.9.7')
        window.backend.last_log += log
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert window.error_banner.label.text().endswith('Deno is there now, and the player uses it from its next '
                                                         'start.')
        assert window.backend.runtime_names is False
        assert window.backend.failure_message('loading failed').endswith('Deno is there now; restart the player.')
        window.settings.setValue('ytdlp/user_config', False)
    finally:
        window.close()


def test_a_stream_that_ends_or_a_failure_yt_dlp_did_not_explain_keeps_mpvs_message(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        opened(window, fake, 'https://example.com/live.m3u8')
        window.backend.last_log += '\n[ffmpeg] https: HTTP error 403 Forbidden'
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert 'Could not open the address' not in window.log_window.text()
        assert 'loading failed' in window.error_banner.label.text()
    finally:
        window.close()


def test_the_copy_choice_never_falls_back_and_reaches_mpvs_hook(tmp_path, monkeypatch, copies):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        menu = window.settings_menu
        menu.options('ytdlp')
        assert {'Automatic Next to the player', 'Downloaded by the player Not there', 'Next to the player',
                'Your own copy Not there', 'On PATH Not there'} <= set(values(menu))
        assert 'Included with the player' not in all_text(menu) + ' '.join(values(menu))
        own = tmp_path / 'mine' / 'yt-dlp.exe'
        own.parent.mkdir()
        own.write_bytes(b'mine')
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_file', lambda self: str(own))
        fake.clear()
        rows(menu)['Your own copy'].click()           # no file yet: it asks for one
        assert f.source == 'own' and f.copy() == Copy('own', str(own), 'own')
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={own}')]
        assert f'yt-dlp 2026.08.19 · your own copy\n{own}' in all_text(menu)
        # Gone: the hook gets a path that is not there, never the player's copy or PATH's.
        own.unlink()
        fake.clear()
        opened(window, fake)
        assert fake.named('change-list')[0][3] == f'ytdl_hook-ytdl_path={ytdlp.NO_COPY}'
        assert f'yt-dlp not installed ({own} is not there)' in window.log_window.text()
        window.backend.last_log += '\n[ytdl_hook] youtube-dl failed: not found or not enough permissions'
        ytdlp.choose('downloaded', '')          # another copy chosen before the failure comes: the open's own stays
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert (f'Could not open the address: yt-dlp is not installed: {own} is not there, so pages cannot open. '
                'Download it or choose another copy: Video ▸ Addresses ▸ yt-dlp.') in window.log_window.text()
        # mpv's own failure line before it (MpvBackend.failure_message) reads the same open's copy
        assert 'yt-dlp is not installed: your own copy is not there, so' in window.log_window.text()
        ytdlp.choose('own', str(own))
        # PATH's copy, once there is one.
        monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: copies if name == 'yt-dlp.exe' else None)
        menu.options('ytdlp')
        fake.clear()
        rows(menu)['On PATH'].click()
        assert f.copy().origin == 'path'
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={copies}')]
    finally:
        window.close()


def test_updates_in_a_development_checkout_say_why_not(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.options('ytdlp')
        download = rows(menu)['Download yt-dlp…']
        assert not download.isEnabled() and download.accessibleName() == 'Download yt-dlp… only in the installed player'
        assert 'Update' not in rows(menu) and 'Use updates' not in rows(menu)
        assert "signed with its release key" in all_text(menu)
    finally:
        window.close()


def test_check_for_updates_asks_only_when_pressed_and_says_what_it_found(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        answers = iter(['2026.09.29', '2026.08.19', OSError('offline')])

        def latest():
            answer = next(answers)
            if isinstance(answer, Exception):
                raise updates.urllib.error.URLError('getaddrinfo failed')
            return answer
        monkeypatch.setattr(updates, 'latest_release', latest)
        menu.options('ytdlp')
        assert rows(menu)['Check for updates'].accessibleName() == 'Check for updates'
        rows(menu)['Check for updates'].click()
        # The copy next to the player is the user's: the player never updates it.
        assert 'Check for updates 2026.09.29 is out · update your copy yourself' in values(menu)
        rows(menu)['Check for updates'].click()
        assert 'Check for updates Up to date · 2026.08.19' in values(menu)
        rows(menu)['Check for updates'].click()
        assert 'Check for updates Could not check: GitHub could not be reached (offline?)' in values(menu)
    finally:
        window.close()


DOWNLOADED = r'C:\Users\u\AppData\Local\LuxAcris\Updates\{}\yt-dlp.exe'


@pytest.fixture
def installed(monkeypatch, copies):
    """An installed player; the copy it downloaded at the user's request is the test's (state['copy'],
    None for none). Nothing next to it (its own folder) or on PATH."""
    state = {'copy': Copy('downloaded', DOWNLOADED.format('2026.08.19'), 'downloaded', '2026.08.19', updated=1.78e9)}
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)

    def downloaded(source='downloaded'):
        copy = state['copy']
        if copy is None:
            return Copy(source, reason='the player has not downloaded it')
        return dataclasses.replace(copy, source=source)
    monkeypatch.setattr(ytdlp, '_downloaded', downloaded)
    monkeypatch.setattr(updates, 'enabled', lambda: True)
    return state


def test_update_verifies_installs_and_the_next_address_uses_it(tmp_path, monkeypatch, installed):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        new = Copy('downloaded', DOWNLOADED.format('2026.09.29'), 'downloaded', '2026.09.29', updated=1.79e9)
        calls = []

        def check(folder, now=None, force=False):
            calls.append(force)
            return {'pending': {'version': '2026.09.29'}, 'status': 'yt-dlp 2026.09.29 is ready'}

        phase, phases = [''], []

        def activate():
            phases.append(phase[0])
            installed['copy'] = new
            return new.path

        def run_async(work, done):
            # The thread's part and the GUI thread's, one after the other (as conftest's, with the phase).
            phase[0] = 'thread'
            value = work()
            phase[0] = 'gui'
            done(value)
        monkeypatch.setattr(updates, 'check_for_update', check)
        monkeypatch.setattr(updates, 'activate', activate)
        monkeypatch.setattr(local_ytdlp, 'run_async', run_async)
        menu.options('ytdlp')
        assert 'Use updates on' in values(menu) and 'Download yt-dlp…' not in rows(menu)
        fake.clear()
        rows(menu)['Update'].click()
        assert calls == [True]
        # Promoted and start-checked on the update's thread, never on the GUI thread.
        assert phases == ['thread']
        assert shown == ['yt-dlp 2026.09.29 installed · the next address uses it']
        assert 'Update 2026.09.29 installed' in values(menu)
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={new.path}')]
        assert menu.status_note.text().startswith('yt-dlp 2026.09.29 · downloaded by the player on ')
    finally:
        window.close()


def test_a_failed_update_keeps_the_copy_in_use_and_says_so(tmp_path, monkeypatch, installed):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(updates, 'check_for_update', lambda folder, now=None, force=False: {
            'status': "Update deferred: the checksums are not signed by yt-dlp's release key: not signed by the pinned key"})
        monkeypatch.setattr(updates, 'activate', lambda: pytest.fail('nothing to activate'))
        feature(window).update_now()
        assert shown == ["yt-dlp not updated: the checksums are not signed by yt-dlp's release key: not signed by the "
                         'pinned key · yt-dlp 2026.08.19 stays in use']
        assert 'Player: yt-dlp not updated: the checksums are not signed' in window.log_window.text()
        assert feature(window).copy() == dataclasses.replace(installed['copy'], source='auto')
    finally:
        window.close()


def test_without_a_copy_pages_stay_off_and_download_asks_before_it_fetches_one(tmp_path, monkeypatch, installed):
    """Off means off: no copy found, pages cannot open and every place says so; Download yt-dlp says what it
    fetches and from where, and downloads only after the user confirms."""
    installed['copy'] = None
    ytdlp.choose('path', '')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        assert f.copy().hook_path == ytdlp.NO_COPY
        assert window.mpv_arguments() is not None
        menu = window.settings_menu
        menu.options('video')
        assert 'Addresses yt-dlp Not installed' in values(menu) or 'Addresses Not installed' in values(menu)
        menu.options('ytdlp')
        assert menu.status_note.text().startswith('yt-dlp is not installed: there is no yt-dlp on PATH.')
        assert 'Download yt-dlp below, or choose your own copy.' in menu.status_note.text()
        assert rows(menu)['Download yt-dlp…'].isEnabled() and 'Update' not in rows(menu)
        assert 'Use updates' not in rows(menu)
        text = all_text(menu)
        assert 'separate open-source project' in text and "official release on GitHub" in text and 'release key' in text
        # Open URL… says it too, with the user's part.
        assert local_ytdlp.url_note().startswith('yt-dlp is not installed, so pages cannot open')
        assert local_ytdlp.url_note().endswith(ytdlp.TERMS_NOTE)
        checks = []
        monkeypatch.setattr(updates, 'check_for_update', lambda folder, now=None, force=False: checks.append(force) or {
            'pending': {'version': '2026.09.29'}, 'status': 'ready'})

        def activate():
            installed['copy'] = Copy('downloaded', DOWNLOADED.format('2026.09.29'), 'downloaded', '2026.09.29')
            return installed['copy'].path
        monkeypatch.setattr(updates, 'activate', activate)
        asked = []
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_download', lambda self: asked.append(1) or False)
        rows(menu)['Download yt-dlp…'].click()
        assert asked == [1] and checks == [] and installed['copy'] is None      # declined: nothing fetched
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_download', lambda self: asked.append(2) or True)
        fake.clear()
        rows(menu)['Download yt-dlp…'].click()
        assert asked == [1, 2] and checks == [True]
        # The user asked for it: the downloaded copy is the one chosen now, and mpv's hook runs it.
        assert f.source == 'downloaded' and ytdlp.choice_store().value('ytdlp/source') == 'downloaded'
        assert f.copy().path == DOWNLOADED.format('2026.09.29')
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append',
                                              f'ytdl_hook-ytdl_path={DOWNLOADED.format("2026.09.29")}')]
        menu.options('ytdlp')
        assert 'Download yt-dlp…' not in rows(menu) and rows(menu)['Update'].isEnabled()
        assert local_ytdlp.url_note().startswith('Pages of sites yt-dlp supports open through yt-dlp')
    finally:
        window.close()


def test_remove_asks_first_and_the_next_address_uses_the_next_copy_found(tmp_path, monkeypatch, installed):
    """Remove downloaded yt-dlp (with a downloaded copy only) asks first, No the default, and removes it on Yes;
    the choice stays Automatic, whose next address uses the next copy it finds (here on PATH), given to mpv's
    hook; Download yt-dlp comes back."""
    on_path = tmp_path / 'bin' / 'yt-dlp.exe'
    on_path.parent.mkdir()
    on_path.write_bytes(b'path')
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: str(on_path) if name == 'yt-dlp.exe' else None)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        assert f.source == 'auto' and f.copy().origin == 'downloaded'
        shown, asked, removed = [], [], []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path / 'Updates')

        def remove(folder):
            # On its own thread: the row says so meanwhile, and nothing else can start.
            removed.append((folder, 'Remove downloaded yt-dlp… Removing…' in values(menu),
                            rows(menu)['Remove downloaded yt-dlp…'].isEnabled(), rows(menu)['Update'].isEnabled()))
            installed['copy'] = None
            return ['2026.08.19'], '', ''
        monkeypatch.setattr(updates, 'remove', remove)
        answers = [local_ytdlp.QMessageBox.StandardButton.No, local_ytdlp.QMessageBox.StandardButton.Yes]

        def question(parent, title, text, buttons, default):
            asked.append((title, text, default))
            return answers.pop(0)
        monkeypatch.setattr(local_ytdlp.QMessageBox, 'question', question)
        menu = window.settings_menu
        menu.options('ytdlp')
        assert rows(menu)['Remove downloaded yt-dlp…'].isEnabled()
        rows(menu)['Remove downloaded yt-dlp…'].click()
        assert removed == [] and installed['copy'] is not None                  # No: nothing removed
        title, text, default = asked[0]
        assert title == 'Remove downloaded yt-dlp' and default == local_ytdlp.QMessageBox.StandardButton.No
        assert text == ('Remove yt-dlp 2026.08.19, the copy the player downloaded? Pages then open with the copy on '
                        'PATH. Your own copy and the copies next to the player and on PATH stay.')
        fake.clear()
        rows(menu)['Remove downloaded yt-dlp…'].click()
        assert removed == [(tmp_path / 'Updates', True, False, False)] and len(asked) == 2
        assert shown == ['yt-dlp 2026.08.19 removed · the next address uses the copy on PATH']
        assert 'Player: yt-dlp 2026.08.19 removed; the next address uses the copy on PATH' in window.log_window.text()
        assert f.source == 'auto' and f.copy().path == str(on_path)
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append',
                                              f'ytdl_hook-ytdl_path={f.copy().hook_path}')]
        menu.options('ytdlp')
        assert 'Remove downloaded yt-dlp…' not in rows(menu) and 'Download yt-dlp…' in rows(menu)
    finally:
        window.close()


def test_remove_says_why_a_copy_stays_and_a_removed_choice_leaves_pages_off(tmp_path, monkeypatch, installed):
    """A copy another player runs, or another player updating, is not removed: the message and the row say so,
    and the copy stays in use. Once removed, Downloaded by the player stays chosen and has no copy: pages cannot
    open until the user downloads yt-dlp again or chooses another copy (off means off)."""
    ytdlp.choose('downloaded', '')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_remove', lambda self, version: True)
        results = [([], '2026.08.19', updates.IN_USE_ELSEWHERE), updates.Busy('held'), ValueError(),
                   (['2026.08.19'], '', '')]

        def remove(folder):
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            if result[0]:
                installed['copy'] = None
            return result
        monkeypatch.setattr(updates, 'remove', remove)
        menu = window.settings_menu
        menu.options('ytdlp')
        f.hook_path()                   # mpv's hook has the copy
        fake.clear()
        rows(menu)['Remove downloaded yt-dlp…'].click()
        assert shown == [f'yt-dlp 2026.08.19 not removed: {updates.IN_USE_ELSEWHERE}']
        assert f'Player: yt-dlp 2026.08.19 not removed: {updates.IN_USE_ELSEWHERE}' in window.log_window.text()
        assert 'Remove downloaded yt-dlp… Not removed' in values(menu)
        assert f.copy().path == DOWNLOADED.format('2026.08.19') and fake.named('change-list') == []
        rows(menu)['Remove downloaded yt-dlp…'].click()
        assert shown[-1] == 'yt-dlp 2026.08.19 not removed: another update is running; try again in a moment'
        rows(menu)['Remove downloaded yt-dlp…'].click()                     # an error of another kind: described
        assert shown[-1] == 'yt-dlp 2026.08.19 not removed: an unexpected error'
        rows(menu)['Remove downloaded yt-dlp…'].click()
        assert shown[-1] == ('yt-dlp 2026.08.19 removed · pages cannot open until you download yt-dlp again or '
                             'choose another copy')
        assert f.remove_text == ''
        assert f.source == 'downloaded' and ytdlp.choice_store().value('ytdlp/source') == 'downloaded'
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={ytdlp.NO_COPY}')]
        menu.options('ytdlp')
        assert 'Remove downloaded yt-dlp…' not in rows(menu) and rows(menu)['Download yt-dlp…'].isEnabled()
        # Nothing downloaded now, or another job running: Remove asks nothing and removes nothing.
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_remove', lambda self, version: pytest.fail('asked'))
        f.remove()
        installed['copy'] = Copy('downloaded', DOWNLOADED.format('2026.08.19'), 'downloaded', '2026.08.19')
        f.busy = 'check'
        f.remove()
        assert results == [] and len(shown) == 4
    finally:
        window.close()


@pytest.mark.parametrize('source, place, then, after', [
    ('auto', 'both', 'Pages then open with the copy next to the player.',
     'removed · the next address uses the copy next to the player'),
    ('auto', None, 'Then pages cannot open until you download yt-dlp again or choose another copy.',
     'removed · pages cannot open until you download yt-dlp again or choose another copy'),
    ('auto', 'semicolon', 'Then pages cannot open until you download yt-dlp again or choose another copy.',
     'removed · pages cannot open until you download yt-dlp again or choose another copy'),
    ('downloaded', 'path', 'Then pages cannot open until you download yt-dlp again or choose another copy.',
     'removed · pages cannot open until you download yt-dlp again or choose another copy'),
    ('own', 'path', 'Pages keep using your own copy, which you chose.', 'removed · the next address uses your own copy'),
    ('own', 'own gone', 'Then pages cannot open until you download yt-dlp again or choose another copy.',
     'removed · pages cannot open until you download yt-dlp again or choose another copy'),
    ('path', 'path', 'Pages keep using the copy on PATH, which you chose.',
     'removed · the next address uses the copy on PATH'),
    ('beside', 'beside', 'Pages keep using the copy next to the player, which you chose.',
     'removed · the next address uses the copy next to the player'),
])
def test_remove_names_what_pages_run_without_the_downloaded_copy(tmp_path, monkeypatch, installed, source, place,
                                                                 then, after):
    """The question and the message name what pages run once the downloaded copy is gone: Automatic's next copy
    (next to the player before PATH; a path mpv cannot pass on is none) or none, none for Downloaded by the
    player, the chosen copy otherwise, none for a chosen copy that is not there."""
    own = tmp_path / 'mine' / 'yt-dlp.exe'
    on_path = tmp_path / ('b;c' if place == 'semicolon' else 'bin') / 'yt-dlp.exe'
    for path in (own, on_path):
        path.parent.mkdir()
        if path != own or place != 'own gone':
            path.write_bytes(b'yt-dlp')
    monkeypatch.setattr(ytdlp, 'on_path', lambda name='yt-dlp.exe', path=None: str(on_path) if place in ('path', 'both', 'semicolon') and name == 'yt-dlp.exe' else None)
    if place in ('beside', 'both'):
        (tmp_path / 'runtime').mkdir()
        (tmp_path / 'runtime' / 'yt-dlp.exe').write_bytes(b'beside')
    ytdlp.choose(source, str(own))
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        shown, asked = [], []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(updates, 'remove', lambda folder: installed.update(copy=None) or (['2026.08.19'], '', ''))
        monkeypatch.setattr(local_ytdlp.QMessageBox, 'question', lambda parent, title, text, buttons, default: (
            asked.append(text) or local_ytdlp.QMessageBox.StandardButton.Yes))
        f.remove()
        assert asked == [f'Remove yt-dlp 2026.08.19, the copy the player downloaded? {then} Your own copy and the '
                         'copies next to the player and on PATH stay.']
        assert shown == [f'yt-dlp 2026.08.19 {after}'] and f.remove_text == ''
    finally:
        window.close()


def test_a_copy_downloaded_again_meanwhile_is_named_by_its_origin(tmp_path, monkeypatch, installed):
    """Another player downloads a copy again while this one removes it: the message names the copy found then."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_remove', lambda self, version: True)
        monkeypatch.setattr(updates, 'remove', lambda folder: (['2026.08.19'], '', ''))
        f.remove()
        assert shown == ['yt-dlp 2026.08.19 removed · the next address uses yt-dlp downloaded by the player']
    finally:
        window.close()


@pytest.mark.parametrize('case', ['downloaded again', 'staged update stays', 'gone already'])
def test_the_outcome_is_what_the_removal_reports_not_the_copy_found_after_it(tmp_path, monkeypatch, installed, case):
    """The removal's report decides: a deletion whose record could not be saved still says removed (the
    Playback log adds why) where another player has downloaded the same version again; a removal stopped at the
    staged update, which the next lookup takes, says that it stays and why, and the row says Not removed; a copy
    another player removed first (nothing left to delete) is removed."""
    unsaved = updates.FOLDER_ERROR.format('Access is denied')
    then = 'the next address uses yt-dlp downloaded by the player'
    staying = f'yt-dlp 2026.08.19 removed · yt-dlp 2026.09.29 not removed: {updates.IN_USE_ELSEWHERE}'
    staged = Copy('downloaded', DOWNLOADED.format('2026.09.29'), 'downloaded', '2026.09.29')
    found, report, text, row, log = {
        'downloaded again': (installed['copy'], (['2026.08.19'], '', unsaved), f'yt-dlp 2026.08.19 removed · {then}',
                             '', f'Player: yt-dlp 2026.08.19 removed; {then}; afterwards {unsaved}'),
        'staged update stays': (staged, (['2026.08.19'], '2026.09.29', updates.IN_USE_ELSEWHERE),
                                f'{staying} · {then}', 'Not removed', f'Player: {staying}; {then}'),
        'gone already': (None, ([], '', ''), f'yt-dlp 2026.08.19 removed · {local_ytdlp.NO_COPY_LEFT}', '',
                         f'Player: yt-dlp 2026.08.19 removed; {local_ytdlp.NO_COPY_LEFT}'),
    }[case]
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_remove', lambda self, version: True)

        def remove(folder):
            installed['copy'] = found       # what the next lookup finds
            return report
        monkeypatch.setattr(updates, 'remove', remove)
        f.remove()
        assert shown == [text] and f.remove_text == row
        assert log in window.log_window.text()
        assert ('afterwards' in window.log_window.text()) == (case == 'downloaded again')
    finally:
        window.close()


def test_a_removal_that_deleted_the_copy_but_failed_gives_mpv_the_copy_now_found(tmp_path, monkeypatch, installed):
    """A removal that deleted the copy, then could not save its record, says the copy was removed (the Playback
    log adds why), and mpv's hook gets the copy now found (none for Downloaded by the player): the next page
    never runs the deleted file."""
    ytdlp.choose('downloaded', '')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_remove', lambda self, version: True)

        def remove(folder):
            installed['copy'] = None
            return ['2026.08.19'], '', updates.FOLDER_ERROR.format('Access is denied')
        monkeypatch.setattr(updates, 'remove', remove)
        f.hook_path()
        fake.clear()
        f.remove()
        then = 'pages cannot open until you download yt-dlp again or choose another copy'
        assert shown == [f'yt-dlp 2026.08.19 removed · {then}']
        assert (f'Player: yt-dlp 2026.08.19 removed; {then}; afterwards the update folder could not be used '
                '(Access is denied)') in window.log_window.text()
        assert f.remove_text == ''
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={ytdlp.NO_COPY}')]
    finally:
        window.close()


def test_switching_updates_off_is_the_shared_setting(tmp_path, monkeypatch, installed):
    """A change written through the window's check, which says one not saved (settings_check)."""
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        state = {'on': True}
        monkeypatch.setattr(updates, 'enabled', lambda: state['on'])
        monkeypatch.setattr(updates, 'set_enabled', lambda value, check: state.update(on=bool(value), check=check))
        menu = window.settings_menu
        menu.options('ytdlp')
        rows(menu)['Use updates'].click()
        assert state['on'] is False and state['check'] is window.settings_check
        # The switch is the weekly check's; the user's own Update still runs.
        assert 'Use updates off' in values(menu) and rows(menu)['Update'].isEnabled()
    finally:
        window.close()


def test_an_unknown_saved_source_reads_as_automatic(tmp_path, monkeypatch, copies):
    # 'bundled' (Included with the player, of earlier builds) is no source today
    ytdlp.choice_store().setValue('ytdlp/source', 'bundled')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        assert f.source == 'auto'
        assert f.copy() == Copy('auto', str(copies), 'beside')
    finally:
        window.close()


def test_download_activates_a_copy_another_process_downloaded(tmp_path, monkeypatch, installed):
    """Up to date, since Browser setup downloaded it meanwhile: the copy is activated all the same,
    becomes the chosen one, and mpv's hook runs it."""
    installed['copy'] = None
    ytdlp.choose('path', '')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        monkeypatch.setattr(updates, 'check_for_update',
                            lambda folder, now=None, force=False: {'status': updates.UP_TO_DATE})
        activated = []

        def activate():
            activated.append(1)
            installed['copy'] = Copy('downloaded', DOWNLOADED.format('2026.09.29'), 'downloaded', '2026.09.29')
            return installed['copy'].path
        monkeypatch.setattr(updates, 'activate', activate)
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_download', lambda self: True)
        menu = window.settings_menu
        menu.options('ytdlp')
        fake.clear()
        rows(menu)['Download yt-dlp…'].click()
        assert activated == [1] and f.source == 'downloaded'
        assert fake.named('change-list') == [('change-list', 'script-opts', 'append',
                                              f'ytdl_hook-ytdl_path={DOWNLOADED.format("2026.09.29")}')]
    finally:
        window.close()


def test_without_a_runtime_download_deno_asks_first_and_a_runtime_on_path_is_left_alone(tmp_path, monkeypatch,
                                                                                         installed):
    """Off means off: with no JavaScript runtime the page says so and offers Download Deno, which asks
    first (No: nothing is fetched); the user's own Deno on PATH is shown and never changed."""
    from luxacris import deno_runtime
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        found = {'copy': Copy('deno', reason=ytdlp.DENO_NOT_FOUND)}
        monkeypatch.setattr(ytdlp, 'deno', lambda: found['copy'])
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        downloads = []

        def download():
            downloads.append(1)
            found['copy'] = Copy('deno', r'C:\u\Updates\deno\2.9.7\deno.exe', 'downloaded', '2.9.7')
            return {'status': 'Deno 2.9.7 is installed', 'deno': {'version': '2.9.7'}}
        monkeypatch.setattr(deno_runtime, 'download', download)
        monkeypatch.setattr(deno_runtime, 'activate', lambda: found['copy'].path)
        menu = window.settings_menu
        menu.options('ytdlp')
        assert rows(menu)['Deno'].accessibleName() == 'Deno None found'
        assert rows(menu)['Download Deno…'].isEnabled()
        text = all_text(menu)
        assert 'needs a JavaScript runtime for some sites, and none was found' in text
        assert "Deno's official release on GitHub" in text and 'SHA-256' in text
        asked = []
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_deno', lambda self: asked.append(1) or False)
        rows(menu)['Download Deno…'].click()
        assert asked == [1] and downloads == []                 # declined: nothing fetched
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_deno', lambda self: asked.append(2) or True)
        window.backend.deno_path = ''           # mpv started with no Deno
        rows(menu)['Download Deno…'].click()
        assert asked == [1, 2] and downloads == [1]
        assert shown[-1] == 'Deno 2.9.7 installed · the next page uses it'
        assert 'Player: Deno 2.9.7 downloaded; the next page uses it' in window.log_window.text()
        # The next page, and an entry mpv opens itself, get it named (mpv keeps its PATH until its next start).
        value = r'deno:C:\u\Updates\deno\2.9.7\deno.exe'
        named = f'js-runtimes=%{len(value)}%{value}'
        assert named in mpvs_own(window, fake)['ytdl-raw-options']
        assert named in entry_answer(window, fake)['ytdl-raw-options']
        assert named in opened(window, fake)['ytdl-raw-options']
        window.backend.deno_path = found['copy'].path        # a new mpv started with it: on its PATH, not named
        assert 'js-runtimes' not in opened(window, fake)['ytdl-raw-options']
        # With the user's yt-dlp config (it may choose runtimes itself): nothing named; mpv's next start uses it.
        window.backend.deno_path = ''
        window.settings.setValue('ytdlp/user_config', True)
        f._deno_downloaded({'status': 'Deno 2.9.7 is installed', 'deno': {'version': '2.9.7'}})
        assert shown[-1] == 'Deno 2.9.7 installed · used from the next start of the player'
        assert 'js-runtimes' not in entry_answer(window, fake)['ytdl-raw-options']
        assert 'js-runtimes' not in mpvs_own(window, fake)['ytdl-raw-options']
        window.settings.setValue('ytdlp/user_config', False)
        menu.options('ytdlp')
        assert rows(menu)['Deno'].accessibleName() == 'Deno Deno 2.9.7 · downloaded by the player'
        assert 'Download Deno…' not in rows(menu) and 'Update Deno' not in rows(menu)
        # The user's own Deno on PATH: shown, nothing offered.
        found['copy'] = Copy('deno', r'C:\tools\deno.exe', 'path')
        menu.options('ytdlp')
        assert rows(menu)['Deno'].accessibleName() == 'Deno Deno · on PATH'
        assert 'Download Deno…' not in rows(menu) and 'Update Deno' not in rows(menu)
        assert f.deno_downloadable() is None
    finally:
        window.close()


def test_a_deno_that_cannot_be_taken_into_use_says_the_update_folder_could_not_be_used(tmp_path, monkeypatch,
                                                                                         installed):
    """Downloaded, but its state cannot be read to take it into use (another program holds it): the page says the
    update folder could not be used, and the Deno in use stays."""
    from luxacris import deno_runtime
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: Copy('deno', reason=ytdlp.DENO_NOT_FOUND))
        monkeypatch.setattr(deno_runtime, 'download', lambda: {'status': 'Deno 2.9.7 is installed',
                                                               'deno': {'version': '2.9.7'}})

        def held():
            raise PermissionError(13, 'Access is denied', 'state.json')
        monkeypatch.setattr(deno_runtime, 'activate', held)
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_deno', lambda self: True)
        feature(window).download_deno()
        assert shown == ['Deno not installed: the update folder could not be used (Access is denied)']
        assert feature(window).deno_text == 'Failed'
    finally:
        window.close()


def test_an_older_downloaded_deno_is_updated_without_a_question_and_a_checkout_downloads_none(
        tmp_path, monkeypatch, installed):
    from luxacris import deno_runtime
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        monkeypatch.setattr(ytdlp, 'deno', lambda: Copy('deno', r'C:\u\Updates\deno\2.9.6\deno.exe',
                                                        'downloaded', '2.9.6'))
        monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
        downloads = []
        monkeypatch.setattr(deno_runtime, 'download', lambda: downloads.append(1) or {'status': 'Deno not downloaded: '
                                                                                                'GitHub could not be reached (offline?)'})
        menu = window.settings_menu
        menu.options('ytdlp')
        rows(menu)['Update Deno'].click()            # the user's own action on the copy the player downloaded
        assert downloads == [1] and f.deno_text == 'Failed'
        monkeypatch.setattr(ytdlp, 'installed', lambda: False)
        monkeypatch.setattr(ytdlp, 'deno', lambda: Copy('deno', reason=ytdlp.DENO_NOT_FOUND))
        assert f.deno_downloadable() == 'only in the installed player'
        menu.options('ytdlp')
        assert not rows(menu)['Download Deno…'].isEnabled()
    finally:
        window.close()


def test_update_says_another_player_or_the_folder_s_own_error_in_plain_words(monkeypatch):
    """Update (the user's own request): a lock another player holds says so; a file error of the
    update folder is said by its reason alone, without its path or number."""
    from luxacris import local_ytdlp
    for error, text in ((updates.Busy('another player holds the update lock'),
                         'Update deferred: another update is running; try again in a moment'),
                        (PermissionError(13, 'Access is denied', r'C:\Users\someone\Updates\state.json'),
                         'Update deferred: the update folder could not be used (Access is denied)')):
        def fail(folder, now=None, force=False, error=error):
            raise error
        monkeypatch.setattr(updates, 'check_for_update', fail)
        assert local_ytdlp.AddressesFeature._update() == {'status': text}



def test_a_switch_that_names_no_file_is_said_everywhere_and_nothing_stands_in(tmp_path, monkeypatch, installed):
    """LUXACRIS_YT_DLP and LUXACRIS_DENO naming no file (development): the yt-dlp page, Open URL…, the
    Playback log and the failed page name the switch; mpv's hook gets NO_COPY although a copy is next to
    the player, yt-dlp is told to use no JavaScript runtime, and neither Download is offered."""
    installed['copy'] = None
    gone = tmp_path / 'gone' / 'yt-dlp.exe'
    monkeypatch.setenv('LUXACRIS_YT_DLP', str(gone))
    monkeypatch.setenv('LUXACRIS_DENO', str(tmp_path / 'gone' / 'deno.exe'))
    reason = ytdlp.resolve('auto').reason
    assert reason.startswith('LUXACRIS_YT_DLP names ')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        assert f.copy().hook_path == ytdlp.NO_COPY
        assert 'no-js-runtimes=' in mpvs_own(window, fake)['ytdl-raw-options']
        menu = window.settings_menu
        menu.options('ytdlp')
        assert menu.status_note.text().startswith(f'Pages cannot open: {reason} HLS and DASH')
        assert 'Automatic LUXACRIS_YT_DLP: not a file' in values(menu)
        download = rows(menu)['Download yt-dlp…']
        assert not download.isEnabled() and download.accessibleName().endswith('LUXACRIS_YT_DLP chooses the copy')
        assert 'Download Deno…' not in rows(menu) and 'Deno LUXACRIS_DENO: not a file' in values(menu)
        assert 'yt-dlp uses no JavaScript runtime: LUXACRIS_DENO names ' in all_text(menu)
        assert local_ytdlp.url_note().startswith(f'Pages cannot open: {reason}')
        options = opened(window, fake)
        assert 'no-js-runtimes=' in options['ytdl-raw-options']
        assert f'yt-dlp not used: {reason}' in window.log_window.text()
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert f'Could not open the address: {reason}' in window.log_window.text()
    finally:
        window.close()


def test_an_idle_read_after_a_pages_loadfile_keeps_the_pages_own_options(tmp_path, monkeypatch):
    """A new mpv's idle, read after the first page's loadfile, does not put mpv's own options over the page's
    (Browser sign-in for a listed site); once the page ends, idle sends them again."""
    window, fake = make_window(tmp_path, monkeypatch, settings={'ytdlp/signin': True, 'ytdlp/browser': 'firefox',
                                                                'ytdlp/sites': 'youtube.com'})
    try:
        opened(window, fake)
        assert feature(window).used is not None
        fake.clear()
        window._event({'event': 'idle'})
        assert not [name for name, _ in fake.sets() if name in ('ytdl-format', 'ytdl-raw-options')]
        window._event({'event': 'end-file', 'reason': 'eof'})
        fake.clear()
        window._event({'event': 'idle'})
        assert 'ytdl-raw-options' in [name for name, _ in fake.sets()]
    finally:
        window.close()


DOWNLOADED_DENO = r'C:\u\Updates\deno\2.9.7\deno.exe'


def test_remove_deno_asks_first_and_names_the_deno_pages_use_then(tmp_path, monkeypatch, installed):
    """Remove downloaded Deno (with the downloaded copy in use) asks first, No the default, naming the Deno pages
    use without it, or none; Yes removes it and says what the next page uses; Download Deno comes back."""
    from luxacris import deno_runtime
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        found = {'copy': Copy('deno', DOWNLOADED_DENO, 'downloaded', '2.9.7')}
        after = {'copy': Copy('deno', r'C:\tools\deno.exe', 'path')}
        monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: found['copy'] if downloaded else after['copy'])
        shown, asked, removed = [], [], []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(updates, 'cache_root', lambda: tmp_path / 'Updates')

        def remove(root):
            # On its own thread: the row says so meanwhile, and nothing else can start.
            removed.append((root, 'Remove downloaded Deno… Removing…' in values(menu),
                            rows(menu)['Remove downloaded Deno…'].isEnabled(),
                            rows(menu)['Check for updates'].isEnabled()))
            found['copy'] = after['copy']
            return ''
        monkeypatch.setattr(deno_runtime, 'remove', remove)
        no, yes = local_ytdlp.QMessageBox.StandardButton.No, local_ytdlp.QMessageBox.StandardButton.Yes
        answers = [no, yes, yes]

        def question(parent, title, text, buttons, default):
            asked.append((title, text, default))
            return answers.pop(0)
        monkeypatch.setattr(local_ytdlp.QMessageBox, 'question', question)
        menu = window.settings_menu
        window.backend.deno_path = ''       # mpv started with none: pages name the downloaded copy (downloaded since)
        f._send_options()
        assert 'js-runtimes' in mpvs_own(window, fake)['ytdl-raw-options']
        menu.options('ytdlp')
        assert rows(menu)['Remove downloaded Deno…'].isEnabled()
        rows(menu)['Remove downloaded Deno…'].click()
        assert removed == [] and found['copy'].origin == 'downloaded'               # No: nothing removed
        assert asked == [('Remove downloaded Deno', 'Remove Deno 2.9.7, the copy the player downloaded? Pages then '
                          'use the Deno on PATH.', no)]
        rows(menu)['Remove downloaded Deno…'].click()
        assert removed == [(tmp_path / 'Updates', True, False, False)]
        assert shown == ['Deno 2.9.7 removed · the next page uses the Deno on PATH']
        # The removed copy is named no more, in mpv's own options or the script's: yt-dlp finds the one on PATH.
        assert 'js-runtimes' not in mpvs_own(window, fake)['ytdl-raw-options']
        assert 'js-runtimes' not in entry_answer(window, fake)['ytdl-raw-options']
        assert 'Player: Deno 2.9.7 removed; the next page uses the Deno on PATH' in window.log_window.text()
        menu.options('ytdlp')
        assert 'Remove downloaded Deno…' not in rows(menu) and rows(menu)['Deno'].accessibleName() == 'Deno Deno · on PATH'
        # No other Deno: pages that need one cannot open, and Download Deno comes back without the old outcome.
        found['copy'], after['copy'] = Copy('deno', DOWNLOADED_DENO, 'downloaded', '2.9.7'), Copy(
            'deno', reason=ytdlp.DENO_NOT_FOUND)
        f.deno_text = '2.9.7 installed'
        menu.options('ytdlp')
        rows(menu)['Remove downloaded Deno…'].click()
        assert asked[-1][1] == ('Remove Deno 2.9.7, the copy the player downloaded? Then pages that need a '
                                'JavaScript runtime cannot open until you download Deno again or put Deno on PATH.')
        assert shown[-1] == ('Deno 2.9.7 removed · pages that need a JavaScript runtime cannot open until you '
                             'download Deno again or put Deno on PATH')
        menu.options('ytdlp')
        assert rows(menu)['Download Deno…'].isEnabled() and '2.9.7 installed' not in ' '.join(values(menu))
    finally:
        window.close()


def test_remove_deno_says_why_a_copy_stays(tmp_path, monkeypatch, installed):
    """A Deno another player runs, another player updating, or another error: the message and the row say so, and
    the copy stays in use. Without the downloaded copy in use, or with another job running, nothing is asked."""
    from luxacris import deno_runtime
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        f = feature(window)
        found = {'copy': Copy('deno', DOWNLOADED_DENO, 'downloaded', '2.9.7')}
        monkeypatch.setattr(ytdlp, 'deno', lambda downloaded=True: found['copy'] if downloaded else Copy(
            'deno', reason=ytdlp.DENO_NOT_FOUND))
        shown = []
        monkeypatch.setattr(window, 'show_text', lambda text, ms=2000: shown.append(text))
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_remove_deno', lambda self, version: True)
        results = [updates.IN_USE_ELSEWHERE, updates.Busy('held'), ValueError()]

        def remove(root):
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        monkeypatch.setattr(deno_runtime, 'remove', remove)
        menu = window.settings_menu
        menu.options('ytdlp')
        rows(menu)['Remove downloaded Deno…'].click()
        assert shown == [f'Deno 2.9.7 not removed: {updates.IN_USE_ELSEWHERE}']
        assert f'Player: Deno 2.9.7 not removed: {updates.IN_USE_ELSEWHERE}' in window.log_window.text()
        assert 'Remove downloaded Deno… Not removed' in values(menu)
        rows(menu)['Remove downloaded Deno…'].click()
        assert shown[-1] == 'Deno 2.9.7 not removed: another update is running; try again in a moment'
        rows(menu)['Remove downloaded Deno…'].click()                       # an error of another kind: described
        assert shown[-1] == 'Deno 2.9.7 not removed: an unexpected error'
        error = PermissionError(13, 'Access is denied', r'C:\u\Updates\state.json')
        results.append(error)
        rows(menu)['Remove downloaded Deno…'].click()                       # the update folder's error, nothing gone
        assert shown[-1] == f'Deno 2.9.7 not removed: {updates.reason(error, "Deno")}'
        # Download or Update Deno afterwards: the row no longer says Not removed.
        monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
        monkeypatch.setattr(deno_runtime, 'download', lambda: {'status': deno_runtime.UP_TO_DATE})
        monkeypatch.setattr(deno_runtime, 'activate', lambda: None)
        f.download_deno()
        assert 'Remove downloaded Deno… Not removed' not in values(menu) and 'Update Deno Up to date' in values(menu)

        def deleted_then_failed(root):     # the copy deleted, the update folder's state not saved
            found['copy'] = Copy('deno', r'C:\tools\deno.exe', 'path')
            raise error
        monkeypatch.setattr(deno_runtime, 'remove', deleted_then_failed)
        rows(menu)['Remove downloaded Deno…'].click()
        assert shown[-1] == 'Deno 2.9.7 removed · the next page uses the Deno on PATH'
        assert (f'Player: Deno 2.9.7 removed; the next page uses the Deno on PATH; afterwards '
                f'{updates.reason(error, "Deno")}') in window.log_window.text()
        assert 'Remove downloaded Deno…' not in rows(menu)
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_remove_deno', lambda self, version: pytest.fail('asked'))
        found['copy'] = Copy('deno', r'C:\tools\deno.exe', 'path')
        menu.options('ytdlp')
        assert 'Remove downloaded Deno…' not in rows(menu)
        f.remove_deno()
        found['copy'] = Copy('deno', DOWNLOADED_DENO, 'downloaded', '2.9.7')
        f.busy = 'check'
        f.remove_deno()
        assert results == [] and len(shown) == 5
    finally:
        window.close()
