# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Browser sign-in in the YouTube player's own window (local_ytdlp.WindowSigninFeature): the local player's page and
choice, one setting for both players, for the addresses the window opens itself and their playlists' entries on the
sites it lists; never for a video a page hands over, and never beside a hand-over's sign-in in one yt-dlp run. Each
load decides its sign-in from where its video came from and the choices of then (player_source.SourceMixin
._signin_for), an entry of a page's playlist as it starts, and its words and a page's sign-in that ends read what it
ran with. mpv and its ytdl hook are stand-ins here (test_youtube_playlist's); test_youtube_playlist_mpv runs them for
real. No browser is read: the options only name it."""
import pytest

from luxacris import backend as backend_module, local_ytdlp
from luxacris.player_source import OpenSignin
from luxacris.signin import write as WRITE
from test_youtube_playlist import (AGE, BOT, ENTRIES, PAGE, all_text, ask, bridged, entry_raw, expanded,  # noqa: F401
                                   fails, loads, mpv, opened, redirected, rows, said, starts, window)

VIDEO = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
OTHER = 'https://vimeo.com/123'
SIGNED = 'cookies-from-browser=%7%firefox'
# yt-dlp's sign-in options a run can get: the player's sign-in and the routes it closes (its configuration's)
SIGNIN_OPTIONS = ('cookies', 'cookies-from-browser', 'no-cookies', 'no-cookies-from-browser')
ON = {'ytdlp/signin': True, 'ytdlp/browser': 'firefox', 'ytdlp/sites': 'youtube.com'}
UNREAD = 'Could not open the video: loading failed. See Playback log for details.'


def choose(w, values=ON):
    """The choice as either player saves it (the store both read)."""
    for key, value in values.items():
        w.settings.setValue(key, value)


def raw_of_open(w):
    return loads(w)[-1][4]['ytdl-raw-options']


def names(menu):
    return [b.accessibleName() for b in rows(menu).values()]


def options_of(raw):
    """``raw`` (ytdl-raw-options as mpv takes them: name=value, a value %bytes%-quoted where it needs) as a dict."""
    found = {}
    while raw:
        name, _, raw = raw.partition('=')
        if raw.startswith('%'):
            size, _, raw = raw[1:].partition('%')
            value, raw = raw[:int(size)], raw[int(size):].removeprefix(',')
        else:
            value, _, raw = raw.partition(',')
        found[name] = value
    return found


def signin_options(raw):
    """yt-dlp's sign-in options in ``raw`` (ytdl-raw-options), with their values."""
    return {name: value for name, value in options_of(raw).items() if name in SIGNIN_OPTIONS}


def handed_over(bridge, history='auto', cookies=False, monkeypatch=None, tmp_path=None):
    """A page hands its video over (an ordinary window's, or a private one's: ``history`` 'off'), with its sign-in
    (``cookies``, written to the test's folder) or none."""
    from luxacris import signin
    from test_signin import ACCOUNT
    message = {'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ', 'history': history}
    if cookies:
        monkeypatch.setattr(signin, 'write', lambda c: WRITE(c, tmp_path / 'cookies'))
        message['cookies'] = ACCOUNT
    assert bridge.handle(message)['ok']


def test_the_video_page_has_the_local_players_browser_sign_in(window, monkeypatch):
    """Video ▸ Browser sign-in, last on Video as the local player's Addresses: its row and page are the local
    player's (the privacy warning first, the switch off by default, the browsers, Sites…), with the note that it is
    one setting for both players and what it is for here; Back goes to Video. A choice is saved where both players
    read it, and a choice saved by the other player shows when the page is drawn again; the switch saves the state
    opposite to the one drawn."""
    w, menu = window, window.settings_menu
    menu.open_page('video')
    assert list(rows(menu))[-1] == 'Browser sign-in' and 'Browser sign-in Off' in names(menu)
    rows(menu)['Browser sign-in'].click()
    assert menu.page == 'ytdlp_signin'
    text = all_text(menu)
    assert local_ytdlp.SIGNIN_NOTE in text and local_ytdlp.WindowSigninFeature.SIGNIN_SHARED_NOTE in text
    assert 'Video ▸ Addresses ▸ Browser sign-in' in text and 'Browser sign-in off' in names(menu)
    rows(menu)['Browser sign-in'].click()
    rows(menu)['Firefox'].click()
    monkeypatch.setattr(local_ytdlp.WindowSigninFeature, 'ask_text', lambda self, title, label, text: 'youtube.com')
    rows(menu)['Sites…'].click()
    assert w.settings.value('ytdlp/signin', False, bool) is True
    assert (w.settings.value('ytdlp/browser'), w.settings.value('ytdlp/sites')) == ('firefox', 'youtube.com')
    assert 'Browser sign-in on Firefox · 1 site' in names(menu)
    w.settings.setValue('ytdlp/signin', False)          # the other player's Off, after this page was drawn
    rows(menu)['Browser sign-in'].click()               # drawn On: Off asked
    assert w.settings.value('ytdlp/signin', True, bool) is False
    w.settings.setValue('ytdlp/sites', 'vimeo.com, youtube.com')
    menu.options('ytdlp_signin')
    assert 'Sites… vimeo.com, youtube.com' in names(menu)
    menu.go_back()
    assert menu.page == 'video' and 'Browser sign-in Off' in names(menu)


@pytest.mark.parametrize('choice,address,used', [
    (ON, VIDEO, True),
    (ON, OTHER, False),
    ({**ON, 'ytdlp/signin': False}, VIDEO, False),
    ({**ON, 'ytdlp/browser': ''}, VIDEO, False),
    ({**ON, 'ytdlp/browser': 'netscape'}, VIDEO, False),
    ({**ON, 'ytdlp/sites': ''}, VIDEO, False),
], ids=['listed', 'not listed', 'off', 'no browser', 'unknown browser', 'no sites'])
def test_an_address_opened_here_runs_with_browser_sign_in_only_on_a_listed_site(window, choice, address, used):
    """The window's own open of a listed site's address runs yt-dlp with Browser sign-in (its browser named, never
    read here) and keeps that it did; off, without a browser it knows or a site, nothing names a browser."""
    w = window
    choose(w, choice)
    opened(w, address)
    assert (SIGNED in raw_of_open(w)) is used
    assert w.backend.opened_signin == OpenSignin('own', None, 'firefox' if used else '')


def test_the_chosen_profile_and_container_are_used_and_named(window, tmp_path, monkeypatch):
    """The profile and Firefox container chosen are the ones yt-dlp is told; when it cannot read them, the window says
    so in the local player's words, naming its own page."""
    from test_local_ytdlp import firefox_containers
    firefox_containers(tmp_path, monkeypatch)
    w = window
    choose(w, {**ON, 'ytdlp/profile': 'k3x9.default', 'ytdlp/container': 'Ann news'})
    opened(w, VIDEO)
    assert raw_of_open(w).endswith(',cookies-from-browser=%30%firefox:k3x9.default::Ann news')
    assert failed(w, 'ERROR: could not find firefox container "Ann news" in containers.json') == (
        'Browser sign-in did not find the chosen Firefox container (removed or renamed): choose another container '
        '(Video ▸ Browser sign-in).')
    choose(w, {**ON, 'ytdlp/profile': 'k3x9.default', 'ytdlp/container': ''})
    opened(w, VIDEO)
    assert failed(w, 'ERROR: could not find firefox cookies database in profile k3x9.default') == (
        'Browser sign-in found no cookies for the chosen Firefox profile on this PC (removed, or never opened): '
        'choose another profile (Video ▸ Browser sign-in).')


def test_browser_sign_in_takes_a_hand_overs_place_on_its_sites_only(bridged, tmp_path, monkeypatch):
    """An ordinary window's sign-in a page handed over stays for the addresses the window opens itself, and their
    entries, except on a site Browser sign-in lists, where Browser sign-in runs in its place: one sign-in for each
    yt-dlp run, never both (yt-dlp would write the browser's cookies into the hand-over's file)."""
    w, bridge = bridged.window, bridged
    handed_over(bridge, cookies=True, monkeypatch=monkeypatch, tmp_path=tmp_path)
    choose(w)
    opened(w, VIDEO)
    assert signin_options(raw_of_open(w)) == {'no-cookies': '', 'cookies-from-browser': 'firefox'}
    assert w.signin_file is not None
    opened(w, OTHER)
    file = str(w.signin_file)
    assert signin_options(raw_of_open(w)) == {'no-cookies-from-browser': '', 'cookies': file}
    assert w.backend.opened_signin == OpenSignin('own', w.signin_file, '')
    opened(w, PAGE)
    expanded(w)
    assert signin_options(entry_raw(w)) == {'no-cookies': '', 'cookies-from-browser': 'firefox'}


@pytest.mark.parametrize('origin,file,browser,closed', [
    ('own', None, 'firefox', {'no-cookies': '', 'cookies-from-browser': 'firefox'}),
    ('own', 'C:/t.txt', '', {'no-cookies-from-browser': '', 'cookies': 'C:/t.txt'}),
    ('own', None, '', {}),
    ('page', 'C:/t.txt', '', {'no-cookies-from-browser': '', 'cookies': 'C:/t.txt'}),
    ('page', None, '', {'no-cookies': '', 'no-cookies-from-browser': ''}),
], ids=['browser sign-in', 'a page\'s, opened here', 'none, opened here', 'a page\'s video', 'a page\'s, none'])
def test_the_players_sign_in_is_the_last_word_on_yt_dlps_command_line(origin, file, browser, closed):
    """The sign-in a load decided is the only one yt-dlp takes, after the viewer's own configuration (Use my yt-dlp
    config and plugins on): Browser sign-in with no cookie file, a page's cookie file with no browser, a page's video
    without one with neither; only the window's own open without one leaves the configuration's. yt-dlp never
    updates itself."""
    from luxacris.config import ytdl_raw_options
    for user_config in (False, True):
        raw = options_of(ytdl_raw_options(OpenSignin(origin, file, browser), user_config=user_config))
        assert {name: value for name, value in raw.items() if name in SIGNIN_OPTIONS} == closed
        assert 'no-update' in raw and ('ignore-config' in raw) is not user_config


@pytest.mark.parametrize('history,cookies', [('off', True), ('auto', False), ('auto', True)],
                         ids=['private, its sign-in', 'ordinary, no sign-in', 'ordinary, its sign-in'])
def test_a_video_a_page_hands_over_never_uses_browser_sign_in(bridged, tmp_path, monkeypatch, history, cookies):
    """A video moved here from YouTube's page runs with that page's sign-in alone, also on a listed site, and so
    do its reloads, after the browser that handed it over closed too (a private window's sign-in ends then, and the
    video reloads without any)."""
    w, bridge = bridged.window, bridged
    choose(w)
    handed_over(bridge, history, cookies, monkeypatch, tmp_path)
    file = w.signin_file
    first = signin_options(raw_of_open(w))
    assert first == ({'no-cookies-from-browser': '', 'cookies': str(file)} if cookies else
                     {'no-cookies': '', 'no-cookies-from-browser': ''})
    assert w.backend.opened_signin == OpenSignin('page', file, '')
    # loaded, fetched with the sign-in, played in the detached window, which plays on when the browser closes
    bridge.pending_open, w.loaded, w.loading = None, True, False
    w.backend.ytdl_extracted = True
    bridge.overlay.mode = 'detached'
    monkeypatch.setattr(w, 'isVisible', lambda: True)
    bridge.browser_pid = 4242
    count = len(loads(w))
    bridge.browser_exited(4242)
    if len(loads(w)) == count:
        w.open_source(resume=True)      # another quality, say
    assert signin_options(raw_of_open(w)) == (first if history != 'off' else
                                              {'no-cookies': '', 'no-cookies-from-browser': ''})


def test_an_entry_decides_its_sign_in_as_it_starts(window):
    """Each entry of a page's playlist runs with the sign-in decided as it starts, by its own host and the choice of
    then: Browser sign-in turned off in the other player while an entry opened, the next one, which mpv opens after
    it failed, names no browser; an entry on a site not listed never does."""
    w = window
    choose(w)
    opened(w, PAGE)
    redirected(w)
    starts(w, 0)
    assert SIGNED in entry_raw(w) and w.backend.opened_signin == OpenSignin('own', None, 'firefox')
    w.settings.setValue('ytdlp/signin', False)         # the other player's Off
    fails(w, 0)
    starts(w, 1)
    assert signin_options(entry_raw(w)) == {} and w.backend.opened_signin == OpenSignin('own', None, '')
    w.settings.setValue('ytdlp/signin', True)
    other = [{**ENTRIES[0], 'filename': OTHER}]
    starts(w, 0, other)
    assert signin_options(entry_raw(w)) == {}


def failed(w, log, entry=1):
    """mpv opens the window's address, yt-dlp says ``log`` and it ends with an error: the banner."""
    mpv(w, {'event': 'start-file', 'playlist_entry_id': entry})
    said(w, log)
    mpv(w, {'event': 'end-file', 'reason': 'error', 'playlist_entry_id': entry, 'file_error': 'loading failed'})
    return w.error_banner.message()


DPAPI = 'ERROR: Failed to decrypt with DPAPI. See  https://github.com/yt-dlp/yt-dlp/issues/10927  for more info'
LISTED_WORDS = ("The site wants you to sign in, and Firefox's sign-in did not give access: sign in there, or choose "
                'the browser or profile you are signed in with.')
UNSIGNED_WORDS = ("The site wants you to sign in. Browser sign-in can use your browser's sign-in for the sites you "
                  'list (Video ▸ Browser sign-in).')


@pytest.mark.parametrize('address,log,words', [
    (VIDEO, DPAPI, "Browser sign-in could not read Firefox's cookies: close the browser and try again, or choose "
                   'another one (Video ▸ Browser sign-in).'),
    (VIDEO, AGE, LISTED_WORDS),
    (VIDEO, BOT, LISTED_WORDS),
    (OTHER, AGE, UNSIGNED_WORDS),
    (OTHER, BOT, UNSIGNED_WORDS),
], ids=['cookies not read', 'sign-in used', 'bot check, sign-in used', 'sign-in not used', 'bot check, not used'])
def test_an_address_opened_here_says_browser_sign_ins_words_with_this_windows_page(window, address, log, words):
    """A failure of Browser sign-in, or a site that wants an account (YouTube's bot check too), is said in the local
    player's words, naming this window's page, by the sign-in the address ran with."""
    w = window
    choose(w)
    opened(w, address)
    assert failed(w, log) == words


@pytest.mark.parametrize('log,words', [(AGE, UNREAD), (BOT, backend_module.BOT_CHECK)], ids=['account', 'bot check'])
def test_what_ran_with_a_pages_sign_in_says_so(bridged, tmp_path, monkeypatch, log, words):
    """A video a page handed over that wants an account says what it says without Browser sign-in (the page's own
    sign-in is its own); an address the window opens that ran with that sign-in says it did not give access."""
    w, bridge = bridged.window, bridged
    choose(w)
    handed_over(bridge, cookies=True, monkeypatch=monkeypatch, tmp_path=tmp_path)
    assert failed(w, log) == words
    opened(w, OTHER)
    assert failed(w, log) == ('The site wants you to sign in, and the sign-in your browser handed over did not give '
                              'access: sign in there, or list the site in Browser sign-in (Video ▸ Browser sign-in).')


def test_a_pages_sign_in_that_ends_reloads_only_what_ran_with_it(bridged, tmp_path, monkeypatch):
    """A tab's sign-in turned off reloads the address the window opened with it, not one that ran with Browser
    sign-in."""
    w, bridge = bridged.window, bridged
    handed_over(bridge, cookies=True, monkeypatch=monkeypatch, tmp_path=tmp_path)
    choose(w)
    for address, reloads in ((VIDEO, 0), (OTHER, 1)):
        opened(w, address)
        w.loaded, w.loading = True, False
        w.backend.ytdl_extracted = True
        count = len(loads(w))
        w.set_signin(None, reload=True)         # the tab's sign-in off (BrowserBridge._end_signin)
        assert len(loads(w)) - count == reloads, address
        if reloads:
            assert w.status.text() == 'Reloading without your sign-in…' and not signin_options(raw_of_open(w))
        handed_over(bridge, cookies=True, monkeypatch=monkeypatch, tmp_path=tmp_path)
    opened(w, OTHER)
    w.loaded, w.loading = True, False
    w.backend.opened_signin = OpenSignin('own', tmp_path / 'an earlier sign-in.txt', '')     # ran with another
    count = len(loads(w))
    w.set_signin(None, reload=True)
    assert len(loads(w)) == count


def test_a_file_opened_after_an_address_is_said_to_have_used_no_sign_in(window, tmp_path):
    """What an open ran with is its own: a file opened after an address that used Browser sign-in is not said to
    have used it."""
    w = window
    choose(w)
    opened(w, VIDEO)
    assert w.backend.opened_signin == OpenSignin('own', None, 'firefox')
    clip = tmp_path / 'clip.mkv'
    clip.write_bytes(b'not a video')
    opened(w, str(clip))
    assert w.backend.opened_signin is None and failed(w, AGE) == UNREAD


def test_yt_dlps_own_config_and_plugins_run_only_where_the_viewer_chose_them(bridged):
    """The window's yt-dlp runs, a page's video's too, read no yt-dlp configuration or plugins unless Use my yt-dlp
    config and plugins is on, one setting for both players: the window's Browser sign-in page has its switch, with the
    local player's note and where that player has it; a click saves the state opposite to the one drawn."""
    w, bridge = bridged.window, bridged
    menu = w.settings_menu
    handed_over(bridge)
    assert ',ignore-config=,no-plugin-dirs=' in raw_of_open(w)
    opened(w, VIDEO)
    assert ',ignore-config=,no-plugin-dirs=' in raw_of_open(w)
    menu.open_page('ytdlp_signin')
    text = all_text(menu)
    assert local_ytdlp.CONFIG_NOTE in text and local_ytdlp.WindowSigninFeature.CONFIG_SHARED_NOTE in text
    assert f'{local_ytdlp.CONFIG_TITLE} off' in names(menu)
    w.settings.setValue('ytdlp/user_config', True)       # chosen in the local player, after the page was drawn
    opened(w, VIDEO)
    assert 'ignore-config' not in raw_of_open(w) and 'plugin-dirs' not in raw_of_open(w)
    rows(menu)[local_ytdlp.CONFIG_TITLE].click()         # drawn off: on asked
    assert w.settings.value('ytdlp/user_config', False, bool) is True
    assert f'{local_ytdlp.CONFIG_TITLE} on' in names(menu)
    rows(menu)[local_ytdlp.CONFIG_TITLE].click()
    assert w.settings.value('ytdlp/user_config', True, bool) is False
    menu.hide()


def test_an_entrys_answer_and_record_belong_to_its_load_and_request(bridged, tmp_path, monkeypatch):
    """An entry asks for its options as it starts and mpv waits: the answer and what it ran with belong to the load it
    started in and to its own question. One whose load another open replaced (a private window's hand-over, before
    its question is read) is released with no options, no sign-in of the new load's; mpv's word that it took an answer
    keeps the entry's record only for that question and while its load is in force (a reload of the page is another)."""
    w, bridge = bridged.window, bridged
    choose(w)
    opened(w, PAGE)
    redirected(w)
    mpv(w, {'event': 'start-file', 'playlist_entry_id': ENTRIES[0]['id']})
    handed_over(bridge, 'off', cookies=True, monkeypatch=monkeypatch, tmp_path=tmp_path)
    record = w.backend.opened_signin
    assert record.origin == 'page' and record.file is not None
    assert ask(w, ENTRIES[0]['id'], ENTRIES[0]['filename']) is None and w.backend.opened_signin == record
    opened(w, PAGE)
    redirected(w)
    mpv(w, {'event': 'client-message', 'args': ['luxacris-entry', '91', str(ENTRIES[0]['id']), OTHER]})
    assert SIGNED not in entry_raw(w)                   # an entry on a site not listed
    mpv(w, {'event': 'client-message', 'args': ['luxacris-entry-applied', '90']})     # another question's
    assert w.backend.opened_signin == OpenSignin('own', None, 'firefox')                # still the page's
    mpv(w, {'event': 'client-message', 'args': ['luxacris-entry-applied', '91']})
    assert w.backend.opened_signin == OpenSignin('own', None, '')
    mpv(w, {'event': 'client-message', 'args': ['luxacris-entry', '92', str(ENTRIES[1]['id']), OTHER]})
    w.open_source(resume=True)                          # the page again (another quality, say): another load
    record = w.backend.opened_signin
    mpv(w, {'event': 'client-message', 'args': ['luxacris-entry-applied', '92']})
    assert record == OpenSignin('own', None, 'firefox') and w.backend.opened_signin == record
    redirected(w)
    mpv(w, {'event': 'client-message', 'args': ['luxacris-entry', '93', str(ENTRIES[1]['id']), ENTRIES[1]['filename']]})
    opened(w, OTHER)                                    # replaced before mpv said it took the answer
    record = w.backend.opened_signin
    mpv(w, {'event': 'client-message', 'args': ['luxacris-entry-applied', '93']})
    assert w.backend.opened_signin == record


@pytest.mark.parametrize('origin', ['own', 'page'])
def test_a_yt_dlp_too_old_for_the_windows_options_says_so_for_any_video(bridged, origin):
    """A yt-dlp too old to know an option the window gives it (--no-plugin-dirs) fails the video, a page's video's
    too, and the window says why, as the local player does."""
    w, bridge = bridged.window, bridged
    if origin == 'page':
        handed_over(bridge)
    else:
        opened(w, VIDEO)
    assert failed(w, 'yt-dlp: error: no such option: --no-plugin-dirs') == (
        'yt-dlp may be too old for this video: update it or choose a newer copy in Browser setup.')
