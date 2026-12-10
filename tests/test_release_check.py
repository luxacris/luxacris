# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""New versions (luxacris.release_check): the latest GitHub release against the version that runs,
at most once a day, never while the switch is off, quiet on errors, and said by a notice with
Download (the release page in the browser) while nothing plays. Nothing reaches the network: the
request is a fake of component_updates.fetch."""
import io
import json
from types import SimpleNamespace
import urllib.error
import urllib.request  # noqa: F401 (updates.urllib.request below: component_updates imports it only to fetch)

import pytest
from PySide6.QtWidgets import QPushButton

from conftest import RELEASE_PAGES
from luxacris import component_updates as updates
from luxacris import release_check as rc
from test_extension_setup import guide  # noqa: F401 (a fixture)
from test_local_player import make_window

CURRENT = '0.11.0'
PAGE = 'https://github.com/luxacris/luxacris/releases/tag/v1.0.0'
DAY = rc.DAY
# The real request, before keep_ytdlp_contained refuses it for every test (here only its headers are
# checked, against a fake opener).
REAL_FETCH = updates.fetch


def answer(tag='v1.0.0', **changes):
    return json.dumps({'tag_name': tag, 'html_url': PAGE, 'draft': False, 'prerelease': False,
                       **changes}).encode()


@pytest.fixture
def github(monkeypatch):
    """GitHub's API as a fake: each request is recorded (url, limit, headers); the next answer is
    ``github.body`` or ``github.error`` raised."""
    calls = []
    server = SimpleNamespace(calls=calls, body=answer(), error=None)

    def fetch(url, limit, deadline=None, trusted=None, headers=None):
        calls.append(SimpleNamespace(url=url, limit=limit, trusted=trusted, headers=headers))
        if server.error is not None:
            raise server.error
        return server.body
    monkeypatch.setattr(updates, 'fetch', fetch)
    return server


@pytest.mark.parametrize('tag, parsed', [
    ('v1.0.0', (1, 0, 0, 0)), ('1.2', (1, 2, 0, 0)), ('v0.11.0', (0, 11, 0, 0)), ('v2.0.1.3', (2, 0, 1, 3)),
    ('v1.2.0-rc.1', None), ('1.2.0b1', None), ('v1.2.0-beta', None), ('nightly', None), ('', None),
    (None, None), ('v1', None), ('v1.2.3.4.5', None)])
def test_only_stable_version_tags_are_read(tag, parsed):
    assert rc.version(tag) == parsed


@pytest.mark.parametrize('latest, out', [
    ('v1.0.0', True), ('v0.11.1', True), ('v0.11.0', False), ('0.11', False), ('v0.10.9', False),
    ('v1.0.0-rc.1', False), (None, False)])
def test_a_release_is_offered_only_when_newer_and_stable(latest, out):
    found = rc.newer({'latest': latest, 'url': PAGE}, CURRENT)
    assert (found is not None) is out
    if out:
        assert found == (latest, f'https://github.com/luxacris/luxacris/releases/tag/{latest}')


def test_the_request_names_only_the_player_and_its_version(github):
    assert rc.latest(CURRENT) == ('v1.0.0', PAGE)
    call, = github.calls
    assert call.url == rc.API == 'https://api.github.com/repos/luxacris/luxacris/releases/latest'
    # A plain user agent and GitHub's media type: no identifier, no settings, no system information.
    assert call.headers == {'User-Agent': 'LuxAcris/0.11.0', 'Accept': 'application/vnd.github+json'}
    assert call.trusted is rc.trusted


@pytest.mark.parametrize('url, ok', [
    (rc.API, True), ('http://api.github.com/repos/luxacris/luxacris/releases/latest', False),
    ('https://github.com/luxacris/luxacris/releases/latest', False),
    ('https://api.github.com.evil.example/x', False), ('https://objects.githubusercontent.com/x', False)])
def test_the_request_and_its_redirects_go_to_githubs_api_only(url, ok):
    assert rc.trusted(url) is ok


def test_fetch_sends_the_headers_it_is_given(monkeypatch):
    sent = []

    class Response(io.BytesIO):
        headers = {}

        def geturl(self):
            return rc.API

    def opener(*handlers):
        return SimpleNamespace(open=lambda request, timeout: sent.append(dict(request.header_items())) or Response(b'{}'))
    monkeypatch.setattr(updates.urllib.request, 'build_opener', opener)
    REAL_FETCH(rc.API, 10, trusted=rc.trusted, headers={'User-Agent': 'LuxAcris/0.11.0', 'Accept': 'application/vnd.github+json'})
    assert sent == [{'User-agent': 'LuxAcris/0.11.0', 'Accept': 'application/vnd.github+json'}]
    with pytest.raises(ValueError, match='untrusted'):
        REAL_FETCH('https://github.com/luxacris/luxacris/releases/latest', 10, trusted=rc.trusted)
    assert len(sent) == 1


@pytest.mark.parametrize('changes, why', [
    ({'prerelease': True}, 'pre-release'), ({'draft': True}, 'a draft'),
    ({'tag_name': 'v1.1.0-rc.2'}, 'no version number')])
def test_drafts_pre_releases_and_odd_tags_are_never_offered(github, changes, why):
    github.body = answer(**changes)
    with pytest.raises(ValueError, match=why):
        rc.latest(CURRENT)
    state = rc.check(CURRENT, now=10 * DAY)
    assert why in state['error'] and 'latest' not in state


def test_the_off_switch_stops_every_request(github):
    rc.set_enabled(False)
    assert rc.enabled() is False
    assert rc.check(CURRENT, now=10 * DAY) is None
    assert github.calls == [] and not rc.folder().exists()
    rc.set_enabled(True)
    assert rc.check(CURRENT, now=10 * DAY)['latest'] == 'v1.0.0'
    assert len(github.calls) == 1


def test_on_by_default():
    assert rc.enabled() is True


def test_at_most_once_a_day_and_the_result_is_kept(github):
    now = 100 * DAY
    state = rc.check(CURRENT, now=now)
    assert state['latest'] == 'v1.0.0' and state['last_check'] == now
    assert state['next_check'] == now + DAY and 'checking_since' not in state
    assert rc.check(CURRENT, now=now + 3600) is None            # within the day: nothing asked
    assert rc.check(CURRENT, now=now + DAY - 1) is None
    assert len(github.calls) == 1
    assert rc.read_state()['latest'] == 'v1.0.0'                  # the cached result
    github.body = answer('v1.1.0')
    assert rc.check(CURRENT, now=now + DAY)['latest'] == 'v1.1.0'
    assert len(github.calls) == 2


def test_the_check_is_claimed_before_the_request(github, monkeypatch):
    seen = []

    def fetch(url, limit, **kwargs):
        seen.append(rc.read_state())
        return answer()
    monkeypatch.setattr(updates, 'fetch', fetch)
    rc.check(CURRENT, now=5 * DAY)
    assert seen[0]['next_check'] == 6 * DAY and seen[0]['checking_since'] == 5 * DAY


def test_a_clock_once_far_ahead_does_not_stop_the_check(github):
    rc.folder().mkdir(parents=True)
    updates.save_state(rc.folder(), {'next_check': 400 * DAY, 'last_check': 399 * DAY})
    assert rc.check(CURRENT, now=10 * DAY) is not None


@pytest.mark.parametrize('error, why', [
    (urllib.error.URLError('offline'), 'GitHub could not be reached (offline?)'),
    (urllib.error.HTTPError(rc.API, 404, 'Not Found', {}, None), rc.NO_RELEASE),
    (urllib.error.HTTPError(rc.API, 403, 'Forbidden', {}, None), 'GitHub is limiting requests right now'),
    (urllib.error.HTTPError(rc.API, 500, 'Server Error', {}, None), 'GitHub answered with HTTP 500'),
    (TimeoutError(), 'GitHub did not answer in time'),
    (ValueError('Update server redirected to an untrusted address'), 'untrusted address')])
def test_errors_are_quiet_kept_and_logged_once(github, error, why):
    log = []
    assert rc.check(CURRENT, now=10 * DAY)['latest'] == 'v1.0.0'
    github.error = error
    for day in (11, 12, 13):
        state = rc.check(CURRENT, now=day * DAY, log=log.append)
        assert why in state['error']
        assert state['latest'] == 'v1.0.0'          # the last result stays
        assert state['next_check'] == (day + 1) * DAY
    assert len(log) == 1 and why in log[0]
    github.error = None
    rc.check(CURRENT, now=14 * DAY, log=log.append)
    assert rc.read_state()['error'] == ''


def test_an_unreadable_answer_is_an_error(github):
    github.body = b'<html>'
    assert rc.check(CURRENT, now=10 * DAY)['error'] == "GitHub's answer could not be read"
    github.body = json.dumps({'tag_name': 7}).encode()
    assert rc.check(CURRENT, now=11 * DAY)['error'] == "GitHub's answer could not be read"


LATEST = 'https://github.com/luxacris/luxacris/releases/latest'


@pytest.mark.parametrize('url, opened', [
    (PAGE, PAGE), (LATEST, LATEST), ('https://github.com/luxacris/luxacris/releases/tag/1.2', None),
    ('https://github.com/luxacris/luxacris/releases/../../../attacker/repo', LATEST),
    ('https://github.com/luxacris/luxacris/releases/%2e%2e/%2e%2e/%2e%2e/attacker/x', LATEST),
    ('https://github.com/luxacris/luxacris/releases/..%2f..%2f..%2fattacker', LATEST),
    ('https://user:pw@github.com/luxacris/luxacris/releases/tag/v1.0.0', LATEST),
    ('https://github.com:444/luxacris/luxacris/releases/tag/v1.0.0', LATEST),
    ('https://github.com/luxacris/luxacris/releases/tag/v1\t/../../../x', LATEST),
    ('https://github.com/luxacris/luxacris/releases/tag/v1.0.0\n', LATEST),
    ('https://github.com/luxacris/luxacris/releases/tag/v1.0.0#frag', LATEST),
    ('https://github.com/luxacris/luxacris/releases/tag/v1.0.0?x=1', LATEST),
    ('https://github.com/luxacris/luxacris/releases/tag/v1.0.0-rc.1', LATEST),
    ('https://GITHUB.com./luxacris/luxacris/releases/x', LATEST),
    ('https://github.com\\@evil.example/luxacris/luxacris/releases/tag/v1.0.0', LATEST),
    ('https://evil.example/luxacris/luxacris/releases/tag/v1.0.0', LATEST),
    ('http://github.com/luxacris/luxacris/releases/tag/v1.0.0', LATEST),
    ('https://github.com/someone/else/releases/tag/v1.0.0', LATEST),
    ('file:///C:/Windows/System32/calc.exe', LATEST), (None, LATEST)])
def test_download_opens_only_this_repositorys_release_page(url, opened):
    assert rc.page_url(url) == (url if opened is None else opened)


@pytest.mark.parametrize('html_url', ['https://github.com/luxacris/luxacris/releases/../../../attacker/repo',
                                      'https://evil.example/', 'file:///C:/x', None])
def test_the_page_is_built_from_the_tag_never_from_githubs_html_url(github, html_url):
    github.body = answer('v1.2.0', html_url=html_url)
    assert rc.latest(CURRENT) == ('v1.2.0', 'https://github.com/luxacris/luxacris/releases/tag/v1.2.0')
    state = rc.check(CURRENT, now=10 * DAY)
    assert 'url' not in state
    assert rc.newer(state, CURRENT) == ('v1.2.0', 'https://github.com/luxacris/luxacris/releases/tag/v1.2.0')
    # A state written by hand (or by an older build) cannot steer it either.
    assert rc.newer({'latest': 'v1.2.0', 'url': 'https://evil.example/'}, CURRENT)[1].endswith('/tag/v1.2.0')
    assert rc.release_page('v1.0.0\n') == LATEST


def test_off_in_a_checkout_and_without_tls(monkeypatch):
    assert rc.off_reason() == 'only in the installed player'
    assert rc.off_reason(frozen=True, current='unknown') == "the player's version is not known"
    assert rc.off_reason(frozen=True, current=CURRENT) == ''
    import builtins
    real = builtins.__import__

    def no_ssl(name, *args, **kwargs):
        if name == 'ssl':
            raise ImportError(name)
        return real(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', no_ssl)
    assert rc.off_reason(frozen=True, current=CURRENT) == 'this build cannot make secure connections'
    assert rc.status_line({}, CURRENT).startswith('Off: ')


def test_start_does_nothing_in_a_checkout_or_while_off(github, monkeypatch):
    window = SimpleNamespace()
    assert rc.start(window) is None and github.calls == []
    monkeypatch.setattr(rc, 'off_reason', lambda **kwargs: '')
    rc.set_enabled(False)
    assert rc.start(window) is None and github.calls == []


def test_the_notice_text_and_status_lines(github):
    assert rc.notice_text('v1.0.0', CURRENT) == 'Version 1.0.0 is out. You have 0.11.0.'
    assert rc.status_line({}, CURRENT) == 'Off: only in the installed player.'


def test_status_lines_of_an_installed_build(monkeypatch):
    monkeypatch.setattr(rc, 'off_reason', lambda **kwargs: '')
    assert rc.status_line({}, CURRENT) == 'Version 0.11.0. Not checked yet.'
    checked = {'last_check': 1.79e9, 'error': ''}
    assert rc.status_line({**checked, 'latest': 'v0.11.0'}, CURRENT).startswith('Version 0.11.0 is up to date (checked ')
    assert rc.status_line({**checked, 'latest': 'v1.0.0'}, CURRENT) == 'Version 1.0.0 is out. You have 0.11.0.'
    assert rc.status_line({**checked, 'error': rc.NO_RELEASE}, CURRENT).endswith(': no release is published yet.')
    assert 'GitHub could not be reached' in rc.status_line({**checked, 'error': 'GitHub could not be reached (offline?)'}, CURRENT)
    assert rc.status_line(checked, CURRENT, on=False) == 'Off: nothing is checked.'
    assert rc.row_value({**checked, 'latest': 'v1.0.0'}, CURRENT) == 'On · 1.0.0 is out'
    rc.set_enabled(False)
    assert rc.row_value({**checked, 'latest': 'v1.0.0'}, CURRENT) == 'Off'


def installed(monkeypatch, latest='v1.0.0'):
    """An installed build that already saw ``latest``."""
    monkeypatch.setattr(rc, 'off_reason', lambda **kwargs: '')
    monkeypatch.setattr(rc, 'running_version', lambda: CURRENT)
    rc.folder().mkdir(parents=True, exist_ok=True)
    updates.save_state(rc.folder(), {'latest': latest, 'url': PAGE, 'error': '', 'last_check': 1.79e9})


def rows(menu):
    return {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}


def values(menu):
    return [b.accessibleName() for b in menu.body.findChildren(QPushButton) if b.accessibleName()]


def test_the_local_player_says_a_newer_release_on_its_home_page_only(tmp_path, monkeypatch):
    installed(monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        banner = window.notice_banner
        window._show_home()
        assert not banner.isHidden()
        assert banner.text() == 'Note: Version 1.0.0 is out. You have 0.11.0.'
        assert banner.action_button.text() == 'Download' and banner.close_button.text() == 'Close'
        assert banner.action_button.toolTip() == rc.DOWNLOAD_TIP
        banner.action_button.click()
        assert RELEASE_PAGES == [PAGE] and not banner.isHidden()     # nothing downloaded; the notice stays
        window._show_video()                                          # a video plays: the notice goes
        assert banner.isHidden()
        window._show_home()
        assert not banner.isHidden()
        banner.close_button.click()                                   # Close: quiet for this version
        assert banner.isHidden() and rc.read_state()['dismissed'] == 'v1.0.0'
        window._show_home()
        assert banner.isHidden()
        updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.1.0'})
        window._show_home()                                           # a newer one is said again
        assert banner.text() == 'Note: Version 1.1.0 is out. You have 0.11.0.'
        rc.set_enabled(False)
        window._show_home()
        assert banner.isHidden()
    finally:
        window.close()


def test_the_local_player_says_nothing_in_a_checkout(tmp_path, monkeypatch):
    rc.folder().mkdir(parents=True, exist_ok=True)
    updates.save_state(rc.folder(), {'latest': 'v9.0.0', 'url': PAGE})
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window._show_home()
        assert window.notice_banner.isHidden()
    finally:
        window.close()


def test_the_video_page_has_the_new_versions_row_and_switch(tmp_path, monkeypatch):
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.options('video')
        assert 'New versions Off · only in the installed player' in values(menu)
        rows(menu)['New versions'].click()
        assert menu.page == 'versions'
        switch = rows(menu)[rc.SWITCH]
        # Off means off: greyed, off, with the reason; the saved setting (on) is not changed.
        assert not switch.isEnabled() and switch.accessibleName() == 'Tell me about new versions off only in the installed player'
        assert switch.toolTip() == 'Off: only in the installed player.'        # the whole reason, as the page says it
        assert rc.enabled() is True and 'Download' not in rows(menu)
        menu.go_back()
        assert menu.page == 'video'
    finally:
        window.close()


def test_the_switch_on_the_page_is_the_shared_setting(tmp_path, monkeypatch, github):
    installed(monkeypatch)
    monkeypatch.setattr(rc, 'START_DELAY', 0)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        menu = window.settings_menu
        menu.options('video')
        assert 'New versions On · 1.0.0 is out' in values(menu)
        menu.options('versions')
        assert f'{rc.SWITCH} on' in values(menu) and rows(menu)['Download'].accessibleName() == 'Download 1.0.0'
        rows(menu)['Download'].click()
        assert RELEASE_PAGES == [PAGE]
        window._show_home()
        assert not window.notice_banner.isHidden()
        rows(menu)[rc.SWITCH].click()
        assert rc.enabled() is False and window.notice_banner.isHidden()
        assert f'{rc.SWITCH} off' in values(menu) and 'Download' not in rows(menu)
        assert rc.check(CURRENT, now=1e10) is None and github.calls == []
    finally:
        window.close()


def test_browser_setup_has_the_switch_greyed_in_a_checkout(guide):
    window = guide()
    assert window.release_switch.text() == rc.SWITCH
    assert not window.release_switch.isChecked() and not window.release_switch.isEnabled()
    assert window.release_status.text() == 'Off: only in the installed player.'
    assert window.release_download.isHidden()


def test_browser_setup_switch_and_download(guide, monkeypatch):
    installed(monkeypatch)
    window = guide()
    assert window.release_switch.isChecked() and window.release_switch.isEnabled()
    assert window.release_status.text() == 'Version 1.0.0 is out. You have 0.11.0.'
    assert not window.release_download.isHidden()
    window.release_download.click()
    assert RELEASE_PAGES == [PAGE]
    window.release_switch.setChecked(False)
    assert rc.enabled() is False and window.release_download.isHidden()
    assert window.release_status.text() == 'Off: nothing is checked.'


def host(monkeypatch, message, browser='chromium', player=None):
    """The host's answer to `message` (native_host.dispatch) with `player` the player's answer to what the host relays
    (None: no player runs); its own answers reach no player."""
    from luxacris import browser_bridge, native_host

    def request(*_, **__):
        if player is None:
            raise ConnectionError('no player')
        return dict(player)
    monkeypatch.setattr(browser_bridge, 'request', request)
    return native_host.dispatch(message, browser)


def test_the_host_answers_the_extensions_menu_as_the_local_players_page(monkeypatch, github):
    """The extension's menu reads the local player's New versions page from the host, with no player and from this
    PC: nothing is asked online, and a read writes nothing. A Close in a player quiets the notices, not the menu."""
    installed(monkeypatch)
    out = 'Version 1.0.0 is out. You have 0.11.0.'
    record = (rc.folder() / 'state.json').read_bytes()
    monkeypatch.setattr(rc, 'set_enabled', lambda *_, **__: pytest.fail('a read wrote the switch'))
    assert host(monkeypatch, {'action': 'versions'}) == {
        'ok': True, 'title': 'New versions', 'status': out, 'switch': 'Tell me about new versions', 'on': True,
        'reason': '', 'warning': '', 'note': rc.NOTE, 'download': PAGE, 'tip': 'Open the release page in your browser',
        'version': CURRENT}
    assert github.calls == [] and (rc.folder() / 'state.json').read_bytes() == record
    rc.dismiss('v1.0.0')
    assert [host(monkeypatch, {'action': 'versions'})[key] for key in ('status', 'download')] == [out, PAGE]
    updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v0.11.0'})
    reply = host(monkeypatch, {'action': 'versions'})
    assert reply['status'].startswith('Version 0.11.0 is up to date') and reply['download'] is None


def test_the_extensions_switch_is_the_shared_setting_and_off_says_nothing(monkeypatch, github):
    installed(monkeypatch)
    reply = host(monkeypatch, {'action': 'versions', 'value': False})
    assert rc.enabled() is False
    assert [reply[key] for key in ('on', 'status', 'download', 'warning')] == [False, 'Off: nothing is checked.', None, '']
    assert rc.check(CURRENT, now=2e9) is None and github.calls == []
    reply = host(monkeypatch, {'action': 'versions', 'value': True})
    assert rc.enabled() is True and reply['on'] is True and reply['download'] == PAGE
    # A change Windows did not keep: the setting in use, and why.
    monkeypatch.setattr(rc, 'set_enabled', lambda on, check=None: False)
    reply = host(monkeypatch, {'action': 'versions', 'value': False})
    assert reply['on'] is True and reply['warning'] == (
        'Windows could not save this change, so it is not kept. The switch shows the setting in use.')


def test_the_extensions_switch_stays_off_and_unchanged_where_the_build_cannot_check(monkeypatch, github):
    monkeypatch.setattr(rc, 'running_version', lambda: CURRENT)
    rc.folder().mkdir(parents=True, exist_ok=True)
    updates.save_state(rc.folder(), {'latest': 'v1.0.0', 'error': '', 'last_check': 1.79e9})
    reply = host(monkeypatch, {'action': 'versions', 'value': False})
    assert rc.enabled() is True, 'a greyed switch changes nothing'
    assert [reply[key] for key in ('on', 'reason', 'status', 'download')] == [
        False, 'only in the installed player', 'Off: only in the installed player.', None]
    assert host(monkeypatch, {'action': 'status'})['release'] is None, 'no notice either'


@pytest.mark.parametrize('player', [{'ok': True, 'protocol': 7}, None])
def test_each_status_carries_the_notice_due_by_the_players_rule(monkeypatch, github, player):
    """Each status the host relays (or answers itself, no player running yet) carries the player's version and the
    notice due now, read fresh: the players' rule (offer), in words without a version number, with the release page
    it was built from. Off, a Close in a player, nothing newer, a checkout: none."""
    status = {'action': 'status'}
    due = {'tag': 'v1.0.0', 'page': PAGE, 'text': 'A new version is out.', 'tip': 'Open the release page in your browser'}
    assert [host(monkeypatch, status, player=player)[key] for key in ('version', 'release')] == [rc.running_version(), None]
    installed(monkeypatch)
    record = (rc.folder() / 'state.json').read_bytes()
    reads = []
    monkeypatch.setattr(rc, 'running_version', lambda: reads.append(1) or CURRENT)
    reply = host(monkeypatch, status, player=player)
    assert len(reads) == 1, 'one version read for a status'
    assert (reply['version'], reply['release']) == (CURRENT, due) and reply['ok'] is (player is not None)
    rc.set_enabled(False)
    assert host(monkeypatch, status, player=player)['release'] is None, 'off'
    assert (rc.folder() / 'state.json').read_bytes() == record, 'a status writes nothing to the record'
    rc.set_enabled(True)
    assert host(monkeypatch, status, player=player)['release'] == due, 'an Off is no Close'
    rc.dismiss('v1.0.0')
    assert host(monkeypatch, status, player=player)['release'] is None, 'closed in a player'
    updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.1.0'})
    assert host(monkeypatch, status, player=player)['release']['tag'] == 'v1.1.0', 'a newer one is due again'
    updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v0.11.0'})
    assert host(monkeypatch, status, player=player)['release'] is None, 'up to date'
    assert github.calls == []


def test_the_record_keeps_the_newest_release_closed(monkeypatch, github):
    """A Close raises `dismissed` only to a newer release and never lowers it, keeping the rest of the record (the
    next check's time); a release is due only above it. A Close the record could not keep says so."""
    installed(monkeypatch, latest='v1.1.0')
    updates.save_state(rc.folder(), {**rc.read_state(), 'next_check': 1.8e9})
    before = rc.read_state()
    assert rc.dismiss('v1.1.0') is True and rc.read_state() == {**before, 'dismissed': 'v1.1.0'}
    assert rc.notice_due() is None
    assert rc.dismiss('v1.0.0') is True and rc.read_state()['dismissed'] == 'v1.1.0', 'a stale Close lowers nothing'
    updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.0.0'})
    assert rc.notice_due() is None, 'an older release under the newest closed'
    updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.2.0'})
    assert rc.notice_due()[0] == 'v1.2.0'

    def refused(*_):
        raise PermissionError(5, 'Access is denied')
    monkeypatch.setattr(updates, 'save_state', refused)
    assert rc.dismiss('v1.2.0') is False and rc.notice_due()[0] == 'v1.2.0'
    assert host(monkeypatch, {'action': 'dismiss', 'value': 'v1.2.0'}) == {'ok': False}, 'the page keeps it shown'
    assert github.calls == []


def test_close_on_the_pages_notice_is_the_players_close(tmp_path, monkeypatch, github):
    """The page's Close keeps the release quiet as a player's Close does (one `dismissed` for all players): a local
    player's notice showing follows it when its window is activated, as it follows an Off made elsewhere."""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    installed(monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch)
    window.isActiveWindow = lambda: True         # activated (a test never takes the real foreground)
    activate = lambda: QApplication.sendEvent(window, QEvent(QEvent.Type.ActivationChange))  # noqa: E731
    try:
        window._show_home()
        assert not window.notice_banner.isHidden()
        assert host(monkeypatch, {'action': 'dismiss', 'value': 'v1.0.0'}) == {'ok': True}
        assert rc.read_state()['dismissed'] == 'v1.0.0' and rc.notice_due() is None
        activate()
        assert window.notice_banner.isHidden()
        updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.1.0'})
        activate()
        assert window.notice_banner.text() == 'Note: Version 1.1.0 is out. You have 0.11.0.'
        rc.set_enabled(False)
        activate()
        assert window.notice_banner.isHidden(), 'an Off made elsewhere'
    finally:
        window.close()
    assert github.calls == []


def test_a_players_close_closes_the_release_due_then_and_stays_where_not_kept(tmp_path, monkeypatch, github):
    """A notice drawn for one release, the record moved on since (a newer one seen, closed elsewhere): its Close
    closes the release due at that moment, never an older one over a newer Close; where the record could not keep
    it, the notice stays for another Close."""
    installed(monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        banner = window.notice_banner
        window._show_home()
        assert banner.text() == 'Note: Version 1.0.0 is out. You have 0.11.0.'
        updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.1.0'})
        banner.close_button.click()
        assert banner.isHidden() and rc.read_state()['dismissed'] == 'v1.1.0', 'the release due then'
        updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.2.0'})
        window._show_home()
        save = updates.save_state

        def refused(*_):
            raise PermissionError(5, 'Access is denied')
        monkeypatch.setattr(updates, 'save_state', refused)
        banner.close_button.click()
        assert not banner.isHidden(), 'not kept: it stays'
        monkeypatch.setattr(updates, 'save_state', save)
        banner.close_button.click()
        assert banner.isHidden() and rc.read_state()['dismissed'] == 'v1.2.0'
        updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.3.0'})
        window._show_home()
        assert host(monkeypatch, {'action': 'dismiss', 'value': 'v1.3.0'}) == {'ok': True}   # closed in the page
        banner.close_button.click()
        assert banner.isHidden() and rc.read_state()['dismissed'] == 'v1.3.0', 'nothing due: it goes'
        updates.save_state(rc.folder(), {**rc.read_state(), 'latest': 'v1.1.0', 'dismissed': 'v1.2.0'})
        window._show_home()
        assert banner.isHidden(), 'nothing due under the newest closed'
    finally:
        window.close()
    assert github.calls == []


def test_start_checks_in_the_background_and_the_result_reaches_the_window(tmp_path, monkeypatch, github):
    import time
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(rc, 'off_reason', lambda **kwargs: '')
    monkeypatch.setattr(rc, 'running_version', lambda: CURRENT)
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window._show_home()
        assert window.notice_banner.isHidden()          # nothing seen yet
        notifier = rc.start(window, delay=0)
        assert notifier is not None and rc.start(window) is notifier     # once per window
        deadline = time.monotonic() + 10
        while window.notice_banner.isHidden() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        assert window.notice_banner.text() == 'Note: Version 1.0.0 is out. You have 0.11.0.'
        assert len(github.calls) == 1 and rc.read_state()['latest'] == 'v1.0.0'
    finally:
        window.close()


def test_a_players_notice_waits_while_a_video_plays(monkeypatch):
    """offer: a release due is said only while nothing plays (a check that ends during a video hides it)."""
    installed(monkeypatch)
    calls = []
    banner = SimpleNamespace(hide=lambda: calls.append('hide'), show_notice=lambda *args: calls.append('show'))
    playing = SimpleNamespace(notice_banner=banner, source='https://www.youtube.com/watch?v=aqz-KE-bpKQ', loading=False)
    assert rc.offer(playing) is False and calls == ['hide']
    assert rc.offer(SimpleNamespace(notice_banner=banner, source='', loading=False)) is True and calls == ['hide', 'show']


def test_the_browser_player_is_idle_without_a_video():
    assert rc.idle(SimpleNamespace(source='', loading=False))
    assert not rc.idle(SimpleNamespace(source='https://www.youtube.com/watch?v=abc', loading=False))
    assert not rc.idle(SimpleNamespace(source='', loading=True))


def test_the_notice_is_on_the_info_surface_with_the_focus_ring():
    from luxacris import design_tokens as T
    from luxacris.player_ui import STYLE
    assert f'QFrame#noticeBanner {{ background: {T.INFO_SURFACE}; }}' in STYLE
    from PySide6.QtWidgets import QApplication
    from luxacris.player_ui import NoticeBanner, RingButton
    QApplication.instance() or QApplication([])
    assert isinstance(NoticeBanner().close_button, RingButton)     # the focus ring, outside the button
    assert T.contrast_ratio(T.TEXT_PRIMARY, T.INFO_SURFACE) >= 4.5
    assert T.contrast_ratio(T.FOCUS_RING, T.INFO_SURFACE) >= 3


def test_a_held_lock_means_another_player_is_checking(github):
    rc.folder().mkdir(parents=True)
    with updates.locked(rc.folder()):
        assert rc.check(CURRENT, now=10 * DAY) is None
    assert github.calls == []
    assert rc.check(CURRENT, now=10 * DAY)['latest'] == 'v1.0.0'


@pytest.mark.parametrize('text', ['{not json', '[1, 2]', '', '{"next_check": "soon", "latest": 7}'])
def test_a_corrupt_state_is_read_as_none_and_written_again(github, text):
    rc.folder().mkdir(parents=True)
    (rc.folder() / 'state.json').write_text(text, encoding='utf-8')
    assert rc.status_line(rc.read_state(), CURRENT).startswith('Off: ')     # never raises
    state = rc.check(CURRENT, now=10 * DAY)
    assert state['latest'] == 'v1.0.0' and json.loads((rc.folder() / 'state.json').read_text())['latest'] == 'v1.0.0'
    assert len(github.calls) == 1


def wait_for(condition, seconds=10):
    import time
    from PySide6.QtWidgets import QApplication
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    return condition()


def test_turned_off_during_the_wait_nothing_is_asked_and_turned_on_again_it_checks(tmp_path, monkeypatch, github):
    installed(monkeypatch, latest='v0.11.0')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window._show_home()
        notifier = rc.start(window, delay=0.3)
        rc.set_enabled(False)                    # during the wait
        notifier.worker.join(5)
        assert not notifier.worker.is_alive() and github.calls == []
        menu = window.settings_menu
        menu.options('versions')
        menu.body.findChildren(QPushButton)      # the page is built
        rows(menu)[rc.SWITCH].click()            # on again: a new worker, no delay, the check is due
        assert rc.enabled() is True
        again = window.release_notifier
        assert again is not notifier
        assert wait_for(lambda: not window.notice_banner.isHidden())
        assert len(github.calls) == 1 and window.notice_banner.message() == 'Version 1.0.0 is out. You have 0.11.0.'
    finally:
        window.close()


def test_the_result_is_handed_to_the_gui_thread(tmp_path, monkeypatch, github):
    import threading
    installed(monkeypatch, latest='v0.11.0')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        threads = []
        real = rc.offer
        monkeypatch.setattr(rc, 'offer', lambda w, state=None, current=None: threads.append(threading.get_ident()) or real(w, state, current))
        notifier = rc.start(window, delay=0)
        assert wait_for(lambda: len(threads) >= 2)          # at start, then the check's result
        assert notifier.worker.ident != threading.get_ident()
        assert set(threads) == {threading.get_ident()}
    finally:
        window.close()


def test_one_worker_at_a_time(tmp_path, monkeypatch, github):
    installed(monkeypatch, latest='v0.11.0')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        notifier = rc.start(window, delay=0.5)
        assert rc.start(window, delay=0) is notifier        # still waiting: no second worker
        notifier.worker.join(5)
        assert wait_for(lambda: len(github.calls) == 1)
    finally:
        window.close()


def test_browser_setup_shows_the_reason_as_plain_text(guide, monkeypatch):
    from PySide6.QtCore import Qt
    installed(monkeypatch)
    updates.save_state(rc.folder(), {'error': '<a href="https://evil.example/">x</a>', 'last_check': 1.79e9})
    window = guide()
    assert window.release_status.textFormat() == Qt.TextFormat.PlainText
    assert '<a href=' in window.release_status.text()


def test_a_check_that_did_not_finish_is_said_in_the_log(tmp_path, monkeypatch, github):
    """The worker never stops the player, and says why its check ended: its result could not be
    saved (a state.json held open past the save's retries), in the log's words, without a path."""
    installed(monkeypatch, latest='v0.11.0')
    window, fake = make_window(tmp_path, monkeypatch)
    lines = []
    monkeypatch.setattr(window, 'journal', SimpleNamespace(info=lines.append), raising=False)

    def denied(*args, **kwargs):
        raise PermissionError(13, 'Access is denied', str(rc.folder() / 'state.json'))
    monkeypatch.setattr(updates, 'save_state', denied)
    try:
        notifier = rc.start(window, delay=0)
        notifier.worker.join(5)
        assert not notifier.worker.is_alive()
        assert lines == ['new versions: the check did not finish (Access is denied)']
        assert window.notice_banner.isHidden()
    finally:
        window.close()
