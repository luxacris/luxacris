# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import io
import json
import math
from pathlib import Path
import struct
import sys

import pytest

from luxacris.browser_protocol import MAX_MESSAGE, validate, youtube_id
from luxacris.native_host import read_message, write_message
from luxacris.player_source import OpenSignin


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=aqz-KE-bpKQ&t=42",
    "https://youtu.be/aqz-KE-bpKQ", "https://m.youtube.com/shorts/aqz-KE-bpKQ"])
def test_canonical_youtube_open(url):
    result = validate({"action": "open", "url": url, "position": 42, "speed": 1.5})
    assert result["url"] == "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
    assert result["position"] == 42


@pytest.mark.parametrize("url", ["file:///C:/private.mp4", "https://youtube.com.evil.com/watch?v=aqz-KE-bpKQ",
    "https://evil.com@youtube.com/watch?v=aqz-KE-bpKQ", "http://youtube.com/watch?v=aqz-KE-bpKQ",
    "https://youtube.com:444/watch?v=aqz-KE-bpKQ", "https://youtube.com/watch?v=short", None])
def test_untrusted_sources_rejected(url):
    with pytest.raises(ValueError):
        youtube_id(url)


@pytest.mark.parametrize("message", [
    {"action": "run", "command": "quit"}, {"action": "pause", "video": "aqz-KE-bpKQ", "value": "yes"},
    {"action": "seek", "video": "aqz-KE-bpKQ", "value": math.nan},
    {"action": "speed", "video": "aqz-KE-bpKQ", "value": 50},
    {"action": "seek", "video": "aqz-KE-bpKQ", "value": True},
    {"action": "seekBy", "video": "aqz-KE-bpKQ", "value": math.inf}])
def test_restricted_control_protocol(message):
    with pytest.raises(ValueError):
        validate(message)


def test_native_framing_and_truncation():
    buffer = io.BytesIO()
    write_message(buffer, {"action": "status", "title": "日本語"})
    buffer.seek(0)
    assert read_message(buffer)["title"] == "日本語"
    assert read_message(buffer) is None
    for data in (b"\x01", struct.pack("<I", 3) + b"{", struct.pack("<I", MAX_MESSAGE + 1)):
        with pytest.raises(ValueError):
            read_message(io.BytesIO(data))


@pytest.mark.parametrize("action,value", [("preset", "Crisp"), ("scaler", "bilinear"),
    ("picture", {"scaler": "file:///shader"}), ("picture", {"debander": "--script=bad.lua"}), ("picture", {"deband": 1}), ("picture", {"downscaling": "on"}),
    ("picture", {"glsl-shaders": "x.glsl"}), ("picture", {}), ("picture", "Crisp"),
    # keys of extensions from before Rescale and of the retired Deband again: unknown keys now
    ("picture", {"upscaling": True}), ("picture", {"scaler": "spline36"}), ("picture", {"downscaling": False}),
    ("picture", {"debandAgain": False}), ("picture", {"debandAgainPreset": "Deband · compressed video"}),
    ("picture", {"chroma": "ewa_lanczossharp"}), ("picture", {"chroma": "auto"}),
    ("quality", 9999), ("quality", True), ("quality", "1080p"), ("subtitle", 1.5), ("volume", 101), ("mute", 1)])
def test_picture_controls_remain_allowlisted(action, value):
    with pytest.raises(ValueError):
        validate({"action": action, "video": "aqz-KE-bpKQ", "value": value})


def test_picture_and_quality_controls_accept_known_choices():
    change = {"deband": False, "debander": "mpv built-in", "debandStrength": "Strong", "rescale": True,
              "sharpen": True}
    assert validate({"action": "picture", "video": "aqz-KE-bpKQ", "value": change})["value"] == change
    for value in (0, 1080, 4320, "premium"):
        assert validate({"action": "quality", "video": "aqz-KE-bpKQ", "value": value})["value"] == value


@pytest.mark.parametrize("action", ["compare", "fullscreen"])
def test_browser_boolean_controls(action):
    assert validate({"action": action, "video": "aqz-KE-bpKQ", "value": True})["value"] is True
    with pytest.raises(ValueError):
        validate({"action": action, "video": "aqz-KE-bpKQ", "value": 1})


def test_paused_handoff_and_release_identity():
    assert validate({"action": "open", "url": "https://youtu.be/aqz-KE-bpKQ", "paused": True})["paused"] is True
    with pytest.raises(ValueError):
        validate({"action": "open", "url": "https://youtu.be/aqz-KE-bpKQ", "paused": "yes"})
    with pytest.raises(ValueError):
        validate({"action": "release"})


def test_account_language_is_a_bounded_locale_code():
    message = {'action':'open', 'url':'https://youtu.be/aqz-KE-bpKQ', 'language':'zh-Hant-TW'}
    assert validate(message)['language'] == 'zh-Hant-TW'
    for invalid in ('', '--bad', 'en' * 100, None, ['en']):
        with pytest.raises(ValueError):
            validate({**message, 'language':invalid})


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    import os
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    from luxacris.browser_bridge import BrowserBridge

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'bridge.ini'), QSettings.Format.IniFormat))
    window.browser_bridge = BrowserBridge(window, name=f'luxacris-unit-{os.getpid()}-{id(window)}')
    window.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
    window.browser_bridge.page_video = 'aqz-KE-bpKQ'  # as a page's hand-over of it, whose open records it
    yield window.browser_bridge
    window.close()
    app.processEvents()


def test_a_level_and_its_drag_reach_the_player_from_the_page(bridge):
    """The in-page menu's pick saves a level; a step while its slider is dragged only shows on the picture."""
    w = bridge.window
    w.loaded = True
    reply = bridge.handle({'action': 'preview', 'video': 'aqz-KE-bpKQ', 'value': {'contrast': 135}})
    assert reply['ok'] and w.level_values()['contrast'] == 135 and w.contrast.value() == 100
    reply = bridge.handle({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': {'contrast': 135}})
    assert reply['ok'] and w.contrast.value() == 135 and w.presets.changed() == {'post': {'contrast': 135}}


@pytest.mark.parametrize('end', ['the page ends it', 'the host exits', 'the browser exits', 'a new file',
                                 'a Qt slider drags', 'a pick'])
def test_the_pages_drag_ends_without_saving_however_its_source_goes(bridge, end):
    """The bridge owns the in-page menu's drag on the player: it ends with no level saved when the page ends it
    (its handle let go, Escape, the menu closed, the tab left: background.js dragLeft), when the browser's
    connection goes, at a new file and under another drag; only a pick saves."""
    w = bridge.window
    w.loaded = True
    bridge.host_pid, bridge.browser_pid = 21, 25
    assert bridge.handle({'action': 'preview', 'video': 'aqz-KE-bpKQ', 'value': {'saturation': 40}})['ok']
    assert w.level_values()['saturation'] == 40
    if end == 'the page ends it':
        bridge.handle({'action': 'preview', 'video': 'aqz-KE-bpKQ', 'value': {}})
    elif end == 'the host exits':
        bridge.host_exited(21)
    elif end == 'the browser exits':
        bridge.browser_exited(25)
    elif end == 'a new file':
        w._event({'event': 'start-file'})
    elif end == 'a Qt slider drags':
        w.preview_picture({'brightness': 5}, object())
        assert w.level_values()['brightness'] == 5
        w.preview_picture({}, bridge)                   # the page's late end: not that drag's
        assert w.level_values()['brightness'] == 5
    else:
        bridge.handle({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': {'saturation': 40}})
        assert w.saturation.value() == 40 and w.level_values()['saturation'] == 40
        return
    assert w.level_values()['saturation'] == 100 and w.saturation.value() == 100 and w.presets.changed() == {}


def test_no_subtitles_is_said_only_of_a_loaded_video(bridge):
    """The window's Subtitles/CC page (the gear menu) says "No subtitles for this video" once a video
    without subtitles has loaded and its tracks are read, as a line that cannot be picked; while a
    video opens, between its load and its track list, and with no video, neither the page nor the
    state the browser's page reads says it."""
    from PySide6.QtWidgets import QPushButton
    from luxacris.subtitles import NO_SUBTITLES
    w = bridge.window
    menu = w.settings_menu
    w._tracks([])

    def rows():
        menu.open_page('subtitles')
        return {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
    for loading in (False, True):          # no video; a video opening
        w.loaded, w.loading = False, loading
        assert 'Off' in rows() and NO_SUBTITLES not in rows()
        assert [t['name'] for t in bridge.state()['subtitleMenu']['primary']] == ['Off']
    revision = bridge.handle({'action': 'status'})['metaRevision']
    assert 'subtitleMenu' not in bridge.handle({'action': 'status', 'metaRevision': revision})
    w.loaded, w.loading = True, False
    assert NO_SUBTITLES not in rows()                  # loaded, mpv's track list not read yet
    w._tracks([{'type': 'video', 'id': 1}, {'type': 'audio', 'id': 1, 'lang': 'en'}])
    shown = rows()
    assert not shown[NO_SUBTITLES].isEnabled() and shown['Off'].isEnabled()
    loaded = bridge.handle({'action': 'status', 'metaRevision': revision})    # the page hears of the load
    assert [t['name'] for t in loaded['subtitleMenu']['primary']] == ['Off', NO_SUBTITLES]
    w.loaded, w.loading = False, True                  # the renderer restarts: its tracks stay, the claim waits
    assert NO_SUBTITLES not in rows()


def test_signin_write_failure_reaches_the_page_with_the_switch_off(bridge, monkeypatch):
    from luxacris import signin
    from test_signin import ACCOUNT

    def denied(cookies):
        raise PermissionError(13, "Access denied", "test-cookie-file")

    bridge.window.loaded = True
    warnings = []
    monkeypatch.setattr(bridge.window.message_banner, "show_message", warnings.append)
    monkeypatch.setattr(bridge.window, "open_source", lambda **kwargs: pytest.fail("unchanged sign-in reloaded"))
    monkeypatch.setattr(signin, "write", denied)
    reply = bridge.handle({"action": "signin", "video": "aqz-KE-bpKQ", "value": ACCOUNT})
    assert reply["ok"] and not reply["signedIn"] and not reply["error"]
    assert reply["signinError"] == "Your sign-in is not used: its file could not be written (Access denied)"
    status = bridge.handle({"action": "status"})
    assert status["ok"] and not status["signedIn"] and not status["error"]
    assert warnings == [reply["signinError"]] == [status["signinError"]]


def test_signin_reply_and_status_follow_the_cookie_file(bridge, monkeypatch, tmp_path):
    from luxacris import signin
    from test_signin import ACCOUNT

    monkeypatch.setattr(bridge.window, "show", lambda: None)
    reloads = []
    def reload(**kwargs):
        reloads.append(kwargs)
        bridge.window.loaded, bridge.window.loading = False, True
    monkeypatch.setattr(bridge.window, "open_source", reload)
    write = signin.write
    monkeypatch.setattr(signin, "write", lambda cookies: write(cookies, tmp_path))
    bridge.handle({"action": "open", "url": bridge.window.source, "history": "auto"})     # an ordinary window's
    bridge._ready()  # the browser's video is loading when the viewer opens another address
    for cookies, expected in [(ACCOUNT, True), (None, False)]:
        if cookies is None:
            # The viewer opened another address in the player before the toolbar withdrew access: the hand-over
            # ends, its sign-in stays until the viewer turns it off.
            bridge.window_opens()
            assert bridge.window.signin_file is not None
            bridge.window.source = "https://www.youtube.com/watch?v=Ab3_dE5-gH7"
            bridge.window.backend.opened_signin = OpenSignin('own', bridge.window.signin_file)   # it ran with it
            with pytest.raises(ValueError, match="no longer playing"):
                bridge.handle({"action": "signin", "video": "aqz-KE-bpKQ", "value": ACCOUNT})
        reply = bridge.handle({"action": "signin", "video": "aqz-KE-bpKQ", "value": cookies})
        assert reply["ok"] and not reply["error"] and reply["signedIn"] is expected
        assert bridge.handle({"action": "status"})["signedIn"] is expected
        assert bool(list(tmp_path.glob(f"{signin.PREFIX}*"))) is expected
    assert reloads == [{"start_position": 0, "start_paused": False, "viewing": ("aqz-KE-bpKQ", 0), "audio": None},
                       {"resume": True, "status": "Reloading with your sign-in…"},
                       {"resume": True, "status": "Reloading without your sign-in…"}]
    assert bridge.window.signin_file is None
    assert bridge.window.url.text() == bridge.window.source


# Two browser sign-ins (the extension's signer: one per browser profile and kind of window).
S, T = "a" * 32, "b" * 32


def signed(bridge, monkeypatch, tmp_path):
    """The bridge's sign-in files in tmp_path; the window's opens recorded (no stream opens)."""
    from luxacris import signin
    write = signin.write
    monkeypatch.setattr(signin, "write", lambda cookies: write(cookies, tmp_path))
    opens = []
    monkeypatch.setattr(bridge.window, "open_source", lambda **kwargs: opens.append(kwargs))
    monkeypatch.setattr(bridge.window, "show", lambda: None)
    return opens


def test_an_off_ends_only_its_own_browsers_sign_in(bridge, monkeypatch, tmp_path):
    from test_signin import ACCOUNT
    signed(bridge, monkeypatch, tmp_path)
    bridge.window.loaded = True
    video = "aqz-KE-bpKQ"
    assert bridge.handle({"action": "signin", "video": video, "value": ACCOUNT, "signer": S})["signedIn"]
    path = bridge.window.signin_file
    # Another browser's (profile's, kind of window's) Off and status: its own is not in use; S's is left alone.
    assert not bridge.handle({"action": "signin", "value": None, "signer": T})["signedIn"]
    assert path.is_file()
    assert [bridge.handle({"action": "status", **({"signer": s} if s else {})})["signedIn"]
            for s in (S, T, None)] == [True, False, True]
    assert bridge.handle({"action": "status"})["signers"] is True     # this player says whose sign-in it holds
    off = bridge.handle({"action": "signin", "value": None, "signer": S})
    assert off["ok"] and not off["signedIn"] and not path.exists()
    # An older extension's sign-in (no signer) is anyone's: any browser's Off ends it, and its Off ends any.
    bridge.handle({"action": "signin", "video": video, "value": ACCOUNT})
    assert bridge.handle({"action": "status", "signer": T})["signedIn"]
    bridge.handle({"action": "signin", "value": None, "signer": T})
    assert bridge.window.signin_file is None
    bridge.handle({"action": "signin", "video": video, "value": ACCOUNT, "signer": S})
    assert not bridge.handle({"action": "signin", "video": video, "value": None})["signedIn"]
    assert bridge.window.signin_file is None


def test_an_open_brings_its_browsers_sign_in_or_none(bridge, monkeypatch, tmp_path):
    from test_signin import ACCOUNT
    signed(bridge, monkeypatch, tmp_path)
    url = bridge.window.source
    assert bridge.handle({"action": "open", "url": url, "cookies": ACCOUNT, "signer": S})["signedIn"]
    assert bridge.handle({"action": "open", "url": url, "cookies": ACCOUNT, "signer": T})["signedIn"]
    assert not bridge.handle({"action": "status", "signer": S})["signedIn"]
    assert bridge.handle({"action": "status", "signer": T})["signedIn"]
    assert not bridge.handle({"action": "open", "url": url, "signer": S})["signedIn"]
    assert bridge.window.signin_file is None and not bridge.handle({"action": "status", "signer": T})["signedIn"]


def test_an_open_names_its_hand_over(bridge, monkeypatch, tmp_path):
    """The extension's id for its open is the hand-over's (a late answer is known as that open's by it); an older
    extension's open gets one of the player's."""
    signed(bridge, monkeypatch, tmp_path)
    url, mine = bridge.window.source, "d" * 32
    assert bridge.handle({"action": "open", "url": url, "playId": mine})["playId"] == mine == bridge.play_id
    assert bridge.handle({"action": "status"})["playId"] == mine
    older = bridge.handle({"action": "open", "url": url})["playId"]
    assert older not in (mine, None) and len(older) == 32


def test_a_failed_write_is_the_failing_browsers_own(bridge, monkeypatch, tmp_path):
    from luxacris import signin
    from test_signin import ACCOUNT
    signed(bridge, monkeypatch, tmp_path)
    monkeypatch.setattr(bridge.window.message_banner, "show_message", lambda _text: None)

    def denied(cookies):
        raise PermissionError(13, "Access denied", "test-cookie-file")

    monkeypatch.setattr(signin, "write", denied)
    failed = bridge.handle({"action": "signin", "video": "aqz-KE-bpKQ", "value": ACCOUNT, "signer": S})["signinError"]
    assert "could not be written" in failed
    assert bridge.handle({"action": "status", "signer": S})["signinError"] == failed
    other = bridge.handle({"action": "status", "signer": T})
    assert other["signinError"] is None and other["signedIn"] is False


def test_a_release_or_an_on_for_another_hand_over_of_the_same_video_is_refused(bridge, monkeypatch, tmp_path):
    from test_signin import ACCOUNT
    signed(bridge, monkeypatch, tmp_path)
    video = bridge.handle({"action": "open", "url": bridge.window.source})["video"]
    mine, other = bridge.play_id, "c" * 32
    for message in ({"action": "release", "video": video, "playId": other},
                    {"action": "signin", "video": video, "value": ACCOUNT, "playId": other}):
        with pytest.raises(ValueError, match="no longer playing"):
            bridge.handle(message)
    assert bridge.window.signin_file is None
    assert bridge.handle({"action": "signin", "video": video, "value": ACCOUNT, "playId": mine})["signedIn"]
    assert bridge.handle({"action": "release", "video": video, "playId": mine})["ok"]


@pytest.mark.parametrize("queued", [True, False])
def test_a_release_keeps_the_sign_in_and_an_off_ends_it_without_reloading_the_parked_video(
        bridge, monkeypatch, tmp_path, queued):
    from test_signin import ACCOUNT
    opens = signed(bridge, monkeypatch, tmp_path)
    monkeypatch.setattr(type(bridge.window.backend), "connected", property(lambda _: not queued))
    monkeypatch.setattr(bridge.window, "open_source", lambda **kwargs: (opens.append(kwargs),
                                                                        setattr(bridge.window, "loaded", True)))
    opened = bridge.handle({"action": "open", "url": bridge.window.source, "cookies": ACCOUNT, "signer": S})
    path = bridge.window.signin_file
    assert opened["loading"] is queued and opened["signedIn"] and path.is_file()
    with pytest.raises(ValueError, match="no longer playing"):
        bridge.handle({"action": "release", "video": "Ab3_dE5-gH7"})
    released = bridge.handle({"action": "release", "video": opened["video"], "playId": bridge.play_id})
    # A release is playback only: the sign-in stays (for the window's own videos) until its Off.
    assert released["signedIn"] and path.is_file() and bridge.pending_open is None
    bridge.window.backend.ytdl_extracted = True     # the parked video was fetched with the sign-in
    loads = len(opens)
    off = bridge.handle({"action": "signin", "value": None, "signer": S})
    assert not off["signedIn"] and not path.exists()
    assert len(opens) == loads, "the parked video, the browser's again, is not reloaded"


@pytest.mark.parametrize("history", ["off", "auto"])
def test_the_browsers_exit_ends_a_private_windows_sign_in(bridge, monkeypatch, tmp_path, history):
    from test_signin import ACCOUNT
    opens = signed(bridge, monkeypatch, tmp_path)
    bridge.handle({"action": "open", "url": bridge.window.source, "history": history, "cookies": ACCOUNT,
                   "signer": S})
    bridge.pending_open, bridge.window.loaded, bridge.window.loading = None, True, False     # loaded
    bridge.window.backend.ytdl_extracted = True        # fetched with the sign-in
    bridge.window.backend.opened_signin = OpenSignin('page', bridge.window.signin_file)     # (its load's record)
    monkeypatch.setattr(bridge.window, "isVisible", lambda: True)     # its own window plays on
    bridge.browser_pid = 4242
    loads = len(opens)
    bridge.browser_exited(4242)
    private = history == "off"
    assert (bridge.window.signin_file is None) is private
    assert opens[loads:] == ([{"resume": True, "status": "Reloading without your sign-in…"}] if private else [])


@pytest.mark.parametrize("history", ["off", "auto"])
def test_the_hand_over_connections_end_ends_a_private_windows_sign_in(bridge, monkeypatch, tmp_path, history):
    """The extension turned off or removed: its connection to the player ends, and a private window's sign-in with
    it; an ordinary window's stays."""
    from test_signin import ACCOUNT
    opens = signed(bridge, monkeypatch, tmp_path)
    bridge.handle({"action": "open", "url": bridge.window.source, "history": history, "cookies": ACCOUNT,
                   "signer": S})
    bridge.pending_open, bridge.window.loaded, bridge.window.loading = None, True, False     # loaded
    bridge.window.backend.ytdl_extracted = True        # fetched with the sign-in
    bridge.window.backend.opened_signin = OpenSignin('page', bridge.window.signin_file)     # (its load's record)
    bridge.host_pid = 4242
    loads = len(opens)
    bridge.host_exited(4242)
    private = history == "off"
    assert (bridge.window.signin_file is None) is private
    assert opens[loads:] == ([{"resume": True, "status": "Reloading without your sign-in…"}] if private else [])


@pytest.mark.parametrize("end", ["the browser's exit", "the hand-over connection's end"])
def test_a_private_sign_in_ending_while_its_open_waits_for_the_renderer_leaves_the_open_as_asked(
        bridge, monkeypatch, tmp_path, end):
    """The browser closed, or the extension's connection ended, while the renderer starts: the queued hand-over
    opens without the sign-in, where and as the page asked, never as the window's own open."""
    from test_signin import ACCOUNT
    opens = signed(bridge, monkeypatch, tmp_path)
    bridge.handle({"action": "open", "url": bridge.window.source, "history": "off", "cookies": ACCOUNT,
                   "signer": S, "position": 754, "paused": True})
    assert bridge.pending_open and bridge.window.signin_file is not None     # the renderer is not there yet
    monkeypatch.setattr(bridge.window, "isVisible", lambda: True)
    if end == "the browser's exit":
        bridge.browser_pid = 4242
        bridge.browser_exited(4242)
    else:
        bridge.host_pid = 4242
        bridge.host_exited(4242)
    assert bridge.window.signin_file is None and opens == [] and bridge.window.initial_source == ""
    assert (bridge.pending_open["position"], bridge.pending_open["paused"]) == (754, True)


@pytest.mark.parametrize("writable", [True, False])
def test_open_confirms_signin_before_the_renderer_is_ready(bridge, monkeypatch, tmp_path, writable):
    from luxacris import signin
    from test_signin import ACCOUNT

    directory = tmp_path / "cookies"
    if not writable:
        directory.touch()
    write = signin.write
    monkeypatch.setattr(signin, "write", lambda cookies: write(cookies, directory))
    monkeypatch.setattr(bridge.window, "show", lambda: None)
    # A replacement renderer can still be loading the previous video when this open is queued.
    bridge.window.loading = bridge.window.restart_pending = True
    loads = []
    monkeypatch.setattr(bridge.window, "open_source", lambda **kwargs: loads.append(bridge.window.signin_file))
    reply = bridge.handle({"action": "open", "url": bridge.window.source, "cookies": ACCOUNT})
    assert reply["ok"] and reply["loading"] and reply["signedIn"] is writable
    assert "cookies" not in bridge.pending_open
    status = bridge.handle({"action": "status"})
    assert status["signinError"] == reply["signinError"]
    if writable:
        path = bridge.window.signin_file
        assert path.is_file()
        off = bridge.handle({"action": "signin", "video": reply["video"], "value": None})
        assert off["ok"] and not off["signedIn"] and not off["signinError"] and not path.exists()
    else:
        assert "file could not be written" in reply["signinError"] and not reply["error"]
    bridge.window.restart_pending = False
    bridge._ready()
    assert loads == [None] and not bridge.state()["signedIn"]


def test_status_always_fits_the_native_message_limit(bridge):
    w = bridge.window
    w._tracks([{'type': 'sub', 'id': i, 'lang': f'x{i}', 'title': 'Caption track ' + 'x' * 90}
               for i in range(1, 700)] + [{'type': 'sub', 'id': 700, 'lang': 'en', 'title': 'English'}])
    w.storyboard = {'sheets': ['https://i.ytimg.com/' + 'a' * 23000]}
    w.chapters = [{'start': i, 'end': i + 1, 'title': 'Chapter ' + 'x' * 150} for i in range(128)]
    state = bridge.state()
    assert len(json.dumps(state, allow_nan=False).encode()) < MAX_MESSAGE - 256
    assert [t['name'] for t in state['subtitleMenu']['primary']] == ['Off', 'English']   # no unknown original
    assert 0 < len(state['subtitleMenu']['more']) < 699
    w._tracks([])
    w.storyboard = {'sheets': ['https://i.ytimg.com/sb.jpg']}
    w.chapters = w.chapters[:3]
    state = bridge.state()
    assert state['storyboard'] == w.storyboard and len(state['chapters']) == 3


def test_deband_again_is_neither_listed_nor_taken(bridge):
    """Deband again after sharpening is retired: the host does not list it, and its
    keys are refused as any unknown key."""
    w = bridge.window
    w.loaded = True
    picture = bridge.state()['picture']
    assert not {'debandAgain', 'debandAgainPreset', 'debandAgainPresets', 'debandAgainStatus'} & set(picture)
    assert 'debandAgain' not in picture['values']
    for bad in ({'debandAgain': True}, {'debandAgainPreset': 'Deband · compressed video'}):
        with pytest.raises(ValueError):
            bridge.handle({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': bad})


def test_the_status_says_once_why_the_video_plays_in_the_own_window(bridge):
    """Where the picture found no place over the page and plays on in the player's own window, the status carries
    the reason with a count, which the page shows once."""
    from luxacris import attached_overlay
    assert bridge.state()['unplaced'] is None
    bridge.overlay.unplaced = (3, attached_overlay.UNPLACED)
    assert bridge.state()['unplaced'] == {'id': 3, 'text': attached_overlay.UNPLACED}


def test_overlay_heartbeat_gets_a_compact_reply(bridge):
    reply = bridge.handle({'action': 'overlay', 'video': 'aqz-KE-bpKQ', 'value': {'visible': False}})
    assert reply['ok'] and reply['mode'] == 'detached' and reply['video'] == 'aqz-KE-bpKQ'
    assert 'subtitleMenu' not in reply and len(json.dumps(reply)) < 512
    with pytest.raises(ValueError):
        bridge.handle({'action': 'overlay', 'video': 'Ab3_dE5-gH7', 'value': {'visible': False}})


def test_the_overlay_reply_asks_the_page_to_read_its_place_again_where_the_player_did_not_take_it(bridge, monkeypatch):
    """Firefox: a report the player did not take (its window moved meanwhile, AttachedOverlay.read_again): the reply
    says so, and the page reads its place again."""
    from luxacris.attached_overlay import AttachedOverlay
    message = {'action': 'overlay', 'video': 'aqz-KE-bpKQ', 'value': {'visible': False}}
    for again in (True, False):
        monkeypatch.setattr(AttachedOverlay, 'read_again', property(lambda self, again=again: again))
        assert bridge.handle(message)['readAgain'] is again


def test_only_fatal_backend_errors_end_the_browser_session(bridge):
    backend = bridge.window.backend
    backend.command_error.emit('mpv: error running command')
    assert bridge.state()['error'] == ''
    backend.failed = True
    backend.error.emit('The video renderer (mpv) is missing from this installation. Reinstall the players.')
    # A handoff to a player without mpv must fail now, not load forever.
    with pytest.raises(ValueError, match='is missing from this installation'):
        bridge.handle({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7'})


def test_stream_replacement_keeps_the_requested_position(bridge):
    w = bridge.window
    w.loading, w.position, w.duration = True, 84.0, 600.0
    for name in ('time-pos', 'duration'):
        w._event({'event': 'property-change', 'name': name, 'data': None})
    w._event({'event': 'property-change', 'name': 'time-pos', 'data': 3.0})  # previous file
    assert (bridge.state()['position'], bridge.state()['duration']) == (84.0, 600.0)
    w.loading = False
    w._event({'event': 'property-change', 'name': 'time-pos', 'data': 85.0})
    assert bridge.state()['position'] == 85.0


def test_status_metadata_revision_is_validated():
    assert validate({'action': 'status'}) == {'action': 'status'}
    assert validate({'action': 'status', 'metaRevision': 7})['metaRevision'] == 7
    for invalid in (True, '7', -1, 1.5, 2 ** 31):
        with pytest.raises(ValueError):
            validate({'action': 'status', 'metaRevision': invalid})


def test_status_omits_unchanged_heavy_metadata(bridge):
    w = bridge.window
    w.storyboard = {'sheets': ['https://i.ytimg.com/sb.jpg']}
    w.chapters = [{'start': 0, 'end': 5, 'title': 'Intro'}]
    full = bridge.handle({'action': 'status'})
    revision = full['metaRevision']
    assert all(key in full for key in bridge.HEAVY)
    light = bridge.handle({'action': 'status', 'metaRevision': revision})
    assert light['metaRevision'] == revision and light['position'] == full['position']
    assert not any(key in light for key in bridge.HEAVY)
    # Older extensions (no field) and stale revisions always get everything.
    assert 'subtitleMenu' in bridge.handle({'action': 'status'})
    assert 'subtitleMenu' in bridge.handle({'action': 'status', 'metaRevision': revision - 1})
    for change in (lambda: setattr(w, 'storyboard', {'sheets': ['https://i.ytimg.com/b.jpg']}),
                   lambda: setattr(w, 'chapters', []),
                   lambda: w._tracks([{'type': 'sub', 'id': 1, 'lang': 'en', 'title': 'English'}]),
                   lambda: setattr(w, 'source', 'https://www.youtube.com/watch?v=Ab3_dE5-gH7')):
        change()
        updated = bridge.handle({'action': 'status', 'metaRevision': revision})
        assert updated['metaRevision'] != revision and 'subtitleMenu' in updated
        revision = updated['metaRevision']
        assert 'subtitleMenu' not in bridge.handle({'action': 'status', 'metaRevision': revision})


def test_browser_launched_player_appears_only_for_window_playback(bridge):
    w = bridge.window
    assert not w.isVisible()  # main(--browser) defers show() to the first open
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'position': 0, 'speed': 1,
                   'paused': False, 'mode': 'detached', 'language': 'en'})
    assert w.isVisible() and bridge.overlay.mode == 'detached'


def test_open_carries_the_pages_volume_and_mute_only_when_sent():
    base = {'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7'}
    assert 'volume' not in validate(base) and 'muted' not in validate(base)
    opened = validate({**base, 'volume': 35, 'muted': True})
    assert (opened['volume'], opened['muted']) == (35, True)
    assert validate({**base, 'volume': 0})['volume'] == 0 and validate({**base, 'volume': 100})['volume'] == 100
    for bad in ({'volume': -1}, {'volume': 101}, {'volume': True}, {'volume': '50'}, {'volume': math.nan},
                {'muted': 1}, {'muted': 'yes'}, {'muted': None}):
        with pytest.raises(ValueError):
            validate({**base, **bad})


def test_a_volume_mute_or_speed_carries_that_a_key_made_it_and_nothing_else_does():
    controls = {'volume': 40, 'mute': True, 'speed': 1.25, 'pause': True, 'seek': 30, 'compare': True}
    for action, value in controls.items():
        control = {'action': action, 'video': 'aqz-KE-bpKQ', 'value': value}
        keyed = action in ('volume', 'mute', 'speed')
        assert validate({**control, 'byKey': True}).get('byKey') is (True if keyed else None), action
        assert 'byKey' not in validate({**control, 'byKey': False}) and 'byKey' not in validate(control)
        for bad in (1, 'yes', None):
            if keyed:
                with pytest.raises(ValueError):
                    validate({**control, 'byKey': bad})


def test_open_carries_the_pages_audio_track_only_when_sent():
    base = {'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7'}
    assert 'audio' not in validate(base)
    assert validate({**base, 'audio': 'en-US'})['audio'] == 'en-US'
    for bad in ('', 'de]', 'German', None, 7):
        with pytest.raises(ValueError):
            validate({**base, 'audio': bad})


@pytest.mark.parametrize('player', ['running', 'starting', 'restarting'])
def test_a_handoff_opens_on_the_pages_audio_track(bridge, monkeypatch, player):
    w = bridge.window
    opened = []
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: player != 'starting'))
    w.restart_pending = player == 'restarting'      # the open waits for the new mpv
    monkeypatch.setattr(w, 'open_source', lambda **kw: opened.append(kw['audio']))
    open_ = {'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'mode': 'detached'}
    for message in ({**open_, 'audio': 'de'}, open_):     # the page's own video, then one that follows
        bridge.handle(message)
        if player != 'running':
            w.backend.ready.emit()  # the open that waited for mpv
    assert opened == ['de', None]


def test_the_page_picks_an_audio_track_and_takes_the_one_playing_back(bridge, monkeypatch):
    from test_youtube_audio import ENGLISH, GERMAN, SEVERAL, mpv_tracks
    from luxacris import youtube_audio
    w = bridge.window
    sent = []
    monkeypatch.setattr(w.backend, 'set', lambda name, value: sent.append((name, value)))
    monkeypatch.setattr(w.backend, 'command', lambda *args: sent.append(args))
    w.loaded, w.loading = True, False
    w.media_tracks = mpv_tracks(SEVERAL, ENGLISH)
    w.set_audio_tracks(youtube_audio.tracks(SEVERAL))
    assert bridge.state()['audio'] == 'en-US'
    control = {'action': 'audio', 'video': 'aqz-KE-bpKQ'}
    bridge.handle({**control, 'value': 'de'})
    german = next(t['id'] for t in w.media_tracks if t.get('title') == GERMAN)
    assert sent == [('aid', german), ('get_property', 'track-list')]
    w.media_tracks = mpv_tracks(SEVERAL, GERMAN)
    assert bridge.state()['audio'] == 'de'
    with pytest.raises(ValueError, match='no longer available'):
        bridge.handle({**control, 'value': 'xx'})
    for bad in ('de]', None, 3):
        with pytest.raises(ValueError):
            validate({**control, 'value': bad})
    assert validate({**control, 'value': ''})['value'] == ''      # a video's one unnamed track
    w.audio_language = 'pt-BR'          # asked by the page, not offered: what plays is reported
    assert bridge.state()['audio'] == 'de'
    # Another video opening: none of its track is heard yet, the outgoing file's is not its own.
    bridge.opening, bridge.pending_open = {'video': 'Ab3_dE5-gH7', 'position': 0, 'speed': 1}, {'video': 'Ab3_dE5-gH7'}
    assert (bridge.state()['video'], bridge.state()['audio']) == ('Ab3_dE5-gH7', None)
    bridge.opening = bridge.pending_open = None
    w.media_tracks = []
    assert bridge.state()['audio'] is None


def test_the_page_changes_a_sound_choice_and_one_no_longer_offered_is_refused(bridge, monkeypatch):
    """The Audio pages' sound choices (audio_menu) from the in-page menu, as the window's gear menu takes them."""
    w = bridge.window
    sent = []
    monkeypatch.setattr(w.backend, 'set', lambda name, value: sent.append((name, value)))
    monkeypatch.setattr(w.backend, 'command', lambda *args: sent.append(args))
    monkeypatch.setattr(w, 'show_text', lambda *_: None)
    w.loaded, w.loading = True, False
    w.sound.arguments()                 # a started mpv
    control = {'action': 'audio', 'video': 'aqz-KE-bpKQ'}
    assert bridge.handle({**control, 'value': {'delay': 10}})['ok'] is not False
    assert sent == [('audio-delay', 0.01)] and w.sound.device_delay() == 0.01
    with pytest.raises(ValueError, match='no longer available'):
        bridge.handle({**control, 'value': {'device': 'wasapi/{gone}'}})
    assert sent == [('audio-delay', 0.01)] and w.sound.device == 'auto'


def test_the_extensions_menu_gets_the_output_device_page_by_name_and_sets_one(bridge, monkeypatch):
    """The extension's own menu, which YouTube's page cannot read (background.js, outputDevice): the window's Output
    device page, by name, with no video; a pick there is the window's pick (the store's, one for both players)."""
    w = bridge.window
    monkeypatch.setattr(w.backend, 'set', lambda *_: None)
    monkeypatch.setattr(w.backend, 'command', lambda *_: None)
    from luxacris import local_audio_extras
    monkeypatch.setattr(local_audio_extras, 'default_output_device', lambda: 'wasapi/{tv}')
    w.sound.arguments()
    w._event({'event': 'property-change', 'name': 'audio-device-list',
              'data': [{'name': 'auto', 'description': 'Autoselect device'},
                       {'name': 'wasapi/{tv}', 'description': 'HDMI TV (HDMI Audio)'},
                       {'name': 'wasapi/{phones}', 'description': 'Headphones (USB Audio)'}]})
    rows = lambda reply: [(r['title'], r['value'], r['checked'], r['change']) for r in reply['rows']]   # noqa: E731
    assert validate({'action': 'devices', 'video': 'ignored'}) == {'action': 'devices'}
    assert rows(bridge.handle({'action': 'devices'})) == [
        ('System default', 'HDMI TV', True, {'device': 'auto'}), ('HDMI TV (HDMI Audio)', '', False, {'device': 'wasapi/{tv}'}),
        ('Headphones (USB Audio)', '', False, {'device': 'wasapi/{phones}'})]
    reply = bridge.handle({'action': 'device', 'value': 'wasapi/{phones}'})
    assert [r[0] for r in rows(reply) if r[2]] == ['Headphones (USB Audio)']
    assert w.settings.value('audio/device') == 'wasapi/{phones}' and w.sound.device == 'wasapi/{phones}'
    with pytest.raises(ValueError, match='no longer available'):
        bridge.handle({'action': 'device', 'value': 'wasapi/{gone}'})
    for bad in (None, 'openal/x', 'auto ', 3):
        with pytest.raises(ValueError):
            validate({'action': 'device', 'value': bad})


def test_new_versions_requests_carry_only_the_menus_switch_and_a_closed_release():
    """New versions, which the host answers itself (native_host): the menu's switch, true or false, and the release a
    Close on the page's notice names, a stable version (release_check.STABLE); nothing else is passed on."""
    assert validate({'action': 'versions', 'video': 'aqz-KE-bpKQ', 'value': False}) == {'action': 'versions', 'value': False}
    assert validate({'action': 'versions', 'extension': '1.0.1'}) == {'action': 'versions'}
    assert validate({'action': 'dismiss', 'value': 'v1.0.2', 'video': 'aqz-KE-bpKQ'}) == {'action': 'dismiss', 'value': 'v1.0.2'}
    for bad in ({'action': 'versions', 'value': 'on'}, {'action': 'versions', 'value': 1},
                {'action': 'versions', 'value': None}, {'action': 'dismiss'}, {'action': 'dismiss', 'value': 'v1.0.2-rc.1'},
                {'action': 'dismiss', 'value': 'v1.0.2 '}, {'action': 'dismiss', 'value': 102}):
        with pytest.raises(ValueError):
            validate(bad)



def test_a_video_that_follows_in_the_page_plays_at_most_100(bridge, monkeypatch):
    """A video that follows in the page (no page sound in its open) keeps the player's own, at most 100 %: there
    YouTube's slider sets the volume."""
    w = bridge.window
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    monkeypatch.setattr(w.backend, 'set', lambda name, value: None)
    monkeypatch.setattr(w, 'open_source', lambda **_: None)
    monkeypatch.setattr(bridge.overlay, 'attach', lambda: None)
    monkeypatch.setattr(bridge.overlay, 'reset', lambda: None)
    w.volume.setRange(0, 200)
    w.volume.setValue(150)
    w.mute.setChecked(True)
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'position': 0, 'speed': 1,
                   'paused': False, 'mode': 'attached', 'language': 'en'})
    assert (w.volume.value(), w.mute.isChecked()) == (100, True)


@pytest.mark.parametrize('connected', [True, False], ids=['running', 'starting'])
def test_a_handoff_takes_the_pages_volume_and_mute(bridge, monkeypatch, connected):
    w = bridge.window
    sent = []
    # Starting: the open waits for mpv's ready(), which sends the slider's volume and a checked mute.
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: connected))
    monkeypatch.setattr(w.backend, 'set', lambda name, value: sent.append((name, value)))
    monkeypatch.setattr(w, 'open_source', lambda **_: None)
    w.volume.setValue(80)
    open_ = {'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'position': 0, 'speed': 1,
             'paused': False, 'mode': 'detached', 'language': 'en'}
    reply = bridge.handle({**open_, 'volume': 23, 'muted': True})
    assert (w.volume.value(), w.mute.isChecked()) == (23, True)
    assert (reply['volume'], reply['muted']) == (23, True)
    if not connected:
        # mpv's ready(): the slider's volume and the mute, then the open that waited for it.
        sent.clear()
        w.backend.ready.emit()
        assert bridge.pending_open is None
    assert ('volume', 23) in sent and ('mute', True) in sent
    sent.clear()
    w.mute.setChecked(False)
    bridge.handle({**open_, 'volume': 61, 'muted': False})
    assert (w.volume.value(), w.mute.isChecked()) == (61, False)
    assert ('mute', False) in sent
    # A video that follows (no sound in the message) keeps the player's own.
    w.volume.setValue(44)
    w.mute.setChecked(True)
    bridge.handle(open_)
    assert (w.volume.value(), w.mute.isChecked()) == (44, True)


def test_the_switch_to_in_the_page_keeps_the_players_sound_up_to_100(bridge, monkeypatch):
    """The player's volume and mute are the viewer's latest (YouTube's slider and mute button send theirs, the window
    has its own): the switch to In the page keeps them, the volume at most 100 % once the attach succeeded, where
    YouTube's slider sets it; the reply carries them for YouTube's controls (content.js, showSound). A refused attach
    changes nothing; the switch to the Detached window keeps the player's."""
    w = bridge.window
    sent = []
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    monkeypatch.setattr(w.backend, 'set', lambda name, value: sent.append((name, value)))
    monkeypatch.setattr(bridge.overlay, 'detach', lambda: sent.append('detach'))
    monkeypatch.setattr(bridge, '_handed_over', lambda message: None)
    w.volume.setRange(0, 200)
    w.volume.setValue(180)
    w.mute.setChecked(True)                             # in the window, after the page's last change
    control = {'action': 'mode', 'video': 'aqz-KE-bpKQ'}

    def refused():
        raise ValueError('Attached playback currently requires Windows and Edge, Chrome or Firefox.')
    monkeypatch.setattr(bridge.overlay, 'attach', refused)
    with pytest.raises(ValueError):
        bridge.handle(validate({**control, 'value': 'attached'}))
    assert (w.volume.value(), w.mute.isChecked()) == (180, True), 'a refused attach changes nothing'
    monkeypatch.setattr(bridge.overlay, 'attach', lambda: sent.append('attach'))
    reply = bridge.handle(validate({**control, 'value': 'attached', 'volume': 61, 'muted': False}))     # an older page
    assert (w.volume.value(), w.mute.isChecked()) == (100, True) and ('volume', 100) in sent
    assert (reply['volume'], reply['muted']) == (100, True)
    w.volume.setValue(40)
    bridge.handle(validate({**control, 'value': 'detached'}))
    assert (w.volume.value(), w.mute.isChecked(), sent[-1]) == (40, True, 'detach')


@pytest.mark.parametrize(('action', 'mouse', 'value', 'said'), [
    ('volume', 30, 40, 'Volume 40 %'), ('mute', False, True, 'Mute'), ('mute', True, False, 'Sound on'),
    ('speed', 1.5, 2, 'Speed 2×')])
def test_a_volume_mute_or_speed_a_key_made_in_the_page_shows_the_windows_message(bridge, monkeypatch, action, mouse,
                                                                                    value, said):
    """YouTube's own Up, Down and M and the page's < and > (byKey) show what the window's own key shows for the value
    then held, for as long, also where it held it already (a range's end); a change made with the mouse on YouTube's
    controls shows none, as on the window's."""
    w = bridge.window
    shown = []
    monkeypatch.setattr(w.backend, 'set', lambda name, value: None)
    monkeypatch.setattr(w, 'show_text', lambda text, ms=2000: shown.append((text, ms)))
    w.loaded = True
    held = {'volume': w.volume.value, 'mute': w.mute.isChecked, 'speed': w.speed.value}[action]
    control = {'action': action, 'video': 'aqz-KE-bpKQ'}
    bridge.handle({**control, 'value': mouse})
    assert shown == [] and held() == mouse, 'the mouse: the change, no message'
    bridge.handle({**control, 'value': value, 'byKey': True})
    bridge.handle({**control, 'value': value, 'byKey': True})
    assert held() == value and shown == [(said, 1000)] * 2


def test_open_accepts_only_a_valid_browser_process_id():
    base = {'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7'}
    assert validate({**base, 'browser': 4242})['browser'] == 4242
    assert 'browser' not in validate(base)
    for bad in (0, -1, True, '4242', 2 ** 32):
        with pytest.raises(ValueError):
            validate({**base, 'browser': bad})


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows process wait handles')
@pytest.mark.parametrize('visible', [False, True])
def test_player_closes_with_its_browser_unless_a_window_is_showing(bridge, visible):
    import subprocess, time
    from PySide6.QtWidgets import QApplication
    w = bridge.window
    if visible:
        w.show()
    fake_browser = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(0.3)'],
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    bridge.watch_browser(fake_browser.pid)
    watch = bridge._browser_cancel
    fake_browser.wait()
    deadline = time.monotonic() + 3
    while bridge.browser_pid and time.monotonic() < deadline:
        QApplication.processEvents(); time.sleep(0.01)
    assert bridge.browser_pid is None  # the exit was seen, without polling
    assert getattr(w, '_closing', False) is not visible
    assert watch.cancel() is False     # its handles are closed: nothing is signalled


def test_a_browser_watch_never_signals_its_event_once_closed():
    """The browser exits and the waiting thread closes its handles before the GUI thread lets go of the watch:
    the GUI thread must not signal the closed handle's value (Windows may have given it to another event)."""
    from luxacris.browser_bridge import BrowserWatch
    calls = []

    class Kernel:
        def WaitForMultipleObjects(self, count, handles, wait_all, ms):
            return 0                   # the process exited
        def CloseHandle(self, handle):
            calls.append(('close', handle))
        def SetEvent(self, handle):
            calls.append(('set', handle))
    watch = BrowserWatch(Kernel(), 1, 2)
    assert watch.cancel() is True and calls == [('set', 2)]      # while it waits: woken
    calls.clear()
    assert watch.wait() is True and calls == [('close', 1), ('close', 2)]
    assert watch.cancel() is False and calls == [('close', 1), ('close', 2)]


def test_play_press_is_decided_by_the_current_video_at_the_player(bridge, monkeypatch):
    w = bridge.window
    sent = []
    monkeypatch.setattr(w.backend, 'set', lambda *args: sent.append(args))
    old, new = 'aqz-KE-bpKQ', 'Ab3_dE5-gH7'
    press = {'action': 'pause', 'video': new, 'value': False}
    # A queued open owns readiness immediately, even when the previous video was loaded.
    w.loaded = True
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + new, 'paused': True})
    assert bridge.pending_open and w.loading and not w.loaded
    sent.clear()
    with pytest.raises(ValueError, match='no longer playing'):
        bridge.handle({**press, 'video': old})
    queued = bridge.handle(press)
    assert not queued['ok'] and queued['paused'] and 'Try again when the video opens' in queued['error']
    bridge.pending_open = None
    w.loading, w.loaded = True, False
    opening = bridge.handle(press)
    assert opening == {'ok': False, 'loading': True, 'paused': True, 'error': queued['error']}
    status = bridge.state()
    for revisions in ({}, {'metaRevision': status['metaRevision'], 'menuRevision': bridge.menu_revision},
                      {'metaRevision': 999, 'menuRevision': 999}):
        assert bridge.handle({**press, **revisions}) == opening
    bridge.last_error = 'The video could not be opened.'
    refused = bridge.handle({'action': 'seek', 'video': new, 'value': 35})
    assert refused == {'ok': False, 'loading': False, 'position': 0, 'error': bridge.last_error}
    bridge.last_error = ''
    assert sent == []
    w.loading, w.loaded = False, True
    assert bridge.handle(press)['ok']
    assert sent == [('pause', False)]


@pytest.mark.parametrize(('position', 'duration', 'live', 'end'), [
    (634.579, 635, False, 'finished'), (36, 156, False, 'early'), (100, 156, False, 'early'),
    (2, 156, False, 'early'), (.05, .6, False, 'early'),
    (6, 6, True, 'live'), (2, 0, False, 'unknown'), (634, 635, None, 'unknown')])
def test_page_follows_only_a_finished_recording(bridge, position, duration, live, end):
    w = bridge.window
    w._event({'event': 'property-change', 'name': 'storyboard', 'data': {
        'video': 'aqz-KE-bpKQ', 'recorded': live is False, 'live': live is True}})
    w.loaded, w.duration, w.position, w.paused = True, duration, position, True
    assert bridge.state()['end'] == ''
    w._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
    assert bridge.state()['end'] == end
    for w.loading, w.loaded in ((True, True), (False, False)):
        assert bridge.state()['end'] == ''


def test_a_new_video_waits_for_its_own_stream_metadata(bridge, viewing):
    w = bridge.window
    w.page_stream = 'recorded'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7'})
    assert w.page_stream == ''


def test_end_during_an_unsettled_seek_belongs_to_the_old_frame(bridge, monkeypatch):
    w = bridge.window
    w.loaded, w.page_stream, w.position, w.duration = True, 'recorded', 60, 60
    w.display.end_reached(True)
    monkeypatch.setattr(w.backend, 'command', lambda *args: 1)
    w.seek_to(20.0)             # the viewer's seek runs (PlayerWindow.seek_toward)
    assert bridge.state()['end'] == '' and bridge.state()['seeking']
    bridge.page_video = 'aqz-KE-bpKQ'
    from io import BytesIO
    watcher = bridge.watcher = BytesIO()
    try:
        bridge._send_end()
        assert watcher.getvalue() == b''
        w.end_seeks()
        bridge.page_video = 'Ab3_dE5-gH7'
        bridge.last_end = ''
        bridge._send_end()
        assert watcher.getvalue() == b''
        bridge.page_video = 'aqz-KE-bpKQ'
        bridge._send_end()
        assert json.loads(watcher.getvalue())['end'] == 'finished'
    finally:
        bridge.watcher = None


def test_moves_that_end_at_an_answer_push_the_end_then(bridge, monkeypatch):
    """The viewer's seek at the end is refused: the end goes to the page at that answer, not at a later event."""
    w = bridge.window
    w.loaded, w.page_stream, w.position, w.duration = True, 'recorded', 60, 60
    w.display.end_reached(True)
    monkeypatch.setattr(w.backend, 'command', lambda *args: 1)
    w.seek_to(20.0)
    bridge.page_video = 'aqz-KE-bpKQ'
    from io import BytesIO
    watcher = bridge.watcher = BytesIO()
    try:
        w.backend.event.emit({'request_id': 1, 'error': 'error running command'})
        assert json.loads(watcher.getvalue())['end'] == 'finished'
    finally:
        bridge.watcher = None


def test_native_host_delivers_the_owning_playbacks_end_and_replay_without_status(bridge, windows_sessions):
    import time
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QApplication
    from luxacris.app_ids import FIREFOX_ADDON_ID

    # A separate framed host on the fixture's pipe. Its player has a stopped renderer.
    name = bridge.server.serverName()
    bootstrap = ("from luxacris import browser_bridge as b, native_host as h; "
                 f"b.request.__defaults__=({name!r},2000); b.watch_playback.__defaults__=({name!r},); "
                 "import os,sys; print('host pid',os.getpid(),file=sys.stderr,flush=True); "
                 "h.start_player=lambda *a: sys.exit(2); sys.exit(h.main())")
    host = QProcess()
    host.start(sys.executable, ['-c', bootstrap, FIREFOX_ADDON_ID])
    assert host.waitForStarted(5000)
    buffer = bytearray()

    def send(message):
        body = json.dumps(message).encode()
        host.write(struct.pack('<I', len(body)) + body)

    def receive():
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            QApplication.processEvents()
            buffer.extend(bytes(host.readAllStandardOutput()))
            if len(buffer) >= 4:
                size, = struct.unpack('<I', buffer[:4])
                if len(buffer) >= 4 + size:
                    result = json.loads(buffer[4:4 + size])
                    del buffer[:4 + size]
                    return result
            time.sleep(.005)
        pytest.fail(bytes(host.readAllStandardError()).decode(errors='replace') or 'No native message')

    try:
        send({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ', 'watchPlay': True, 'requestId': 7})
        opened = receive()
        assert opened['ok'] and opened['requestId'] == 7
        token = opened['playId']
        assert receive()['playback']['end'] == ''
        if sys.platform == 'win32':
            assert f'host pid {bridge.host_pid}' in bytes(host.readAllStandardError()).decode().splitlines()
        w = bridge.window
        bridge.pending_open = bridge.opening = None
        w.loaded, w.loading, w.page_stream, w.position, w.duration = True, False, 'recorded', 634.579, 635
        for reached, end in [(True, 'finished'), (False, '')]:
            w.backend.event.emit({'event': 'property-change', 'name': 'eof-reached', 'data': reached})
            assert receive()['playback'] == {'playId': token, 'video': 'aqz-KE-bpKQ', 'end': end,
                                             'endNote': '', 'position': w.position}
        send({'action': 'release', 'video': 'aqz-KE-bpKQ', 'requestId': 8})
        assert receive()['requestId'] == 8
        send({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'follow': token, 'requestId': 9})
        assert receive()['ok'] is False
    finally:
        host.closeWriteChannel()
        if not host.waitForFinished(4000):
            host.kill()
            host.waitForFinished()


@pytest.mark.parametrize('reply', ['closed', 'gone'])
def test_follow_never_launches_another_player(monkeypatch, reply):
    from luxacris import browser_bridge, native_host

    def request(_message):
        if reply == 'gone':
            raise ConnectionError
        return dict(browser_bridge.CLOSED)

    monkeypatch.setattr(browser_bridge, 'request', request)
    monkeypatch.setattr(native_host, 'browser_process', lambda _: None)
    monkeypatch.setattr(native_host, 'start_player', lambda *_: pytest.fail('A follow launched a player'))
    assert native_host.dispatch({'action': 'open', 'follow': 'a' * 32,
                                 'url': 'https://youtu.be/aqz-KE-bpKQ'}) == browser_bridge.CLOSED


def test_the_extensions_ids_are_validated():
    from test_signin import ACCOUNT
    s, video, url = 'a' * 32, 'aqz-KE-bpKQ', 'https://youtu.be/aqz-KE-bpKQ'
    assert validate({'action': 'status', 'signer': s})['signer'] == s
    assert validate({'action': 'open', 'url': url, 'signer': s})['signer'] == s
    assert validate({'action': 'release', 'video': video, 'playId': s})['playId'] == s
    on = validate({'action': 'signin', 'video': video, 'value': ACCOUNT, 'signer': s, 'playId': s})
    assert on['signer'] == on['playId'] == s
    # An Off with no tab names the sign-in alone.
    assert validate({'action': 'signin', 'value': None, 'signer': s}) == {
        'action': 'signin', 'video': None, 'value': None, 'signer': s}
    assert 'signer' not in validate({'action': 'pause', 'video': video, 'value': True, 'signer': s})
    for bad in ({'action': 'signin', 'value': None}, {'action': 'signin', 'value': ACCOUNT, 'signer': s},
                {'action': 'status', 'signer': 'A' * 32}, {'action': 'open', 'url': url, 'signer': s[:31]},
                {'action': 'release', 'video': video, 'playId': 5},
                {'action': 'signin', 'video': video, 'value': None, 'playId': s + '0'}):
        with pytest.raises(ValueError):
            validate(bad)


def test_a_player_that_answers_late_is_busy_not_closed(monkeypatch):
    """A running player that took the request and did not answer in time: the host says busy, which keeps the
    page's session (shared.js, sessionEnds), never closed, and starts no other player."""
    from luxacris import browser_bridge, native_host

    def request(_message):
        raise browser_bridge.NoResponse('slow')

    monkeypatch.setattr(browser_bridge, 'request', request)
    monkeypatch.setattr(native_host, 'start_player', lambda *_: pytest.fail('A late answer launched a player'))
    monkeypatch.setattr(native_host, 'browser_process', lambda kind='chromium': None)
    # with what the host says itself: whether the player follows the window of the browser that started it
    assert native_host.dispatch({'action': 'status'}) == {
        'ok': False, 'busy': True, 'error': 'The desktop player is busy and did not respond. Try again in a moment.',
        'inPage': False, **native_host.status_extras()}


def test_a_starting_players_confirmation_asks_in_the_opens_form(monkeypatch):
    """While a player the host started answers the open slowly, the host confirms it with a status
    in the open's form: an open that names the page its menu shows gets this extension's reply."""
    from luxacris import browser_bridge, native_host
    sent = []

    def request(message, timeout=2000):
        sent.append(message)
        if len(sent) == 1:
            raise ConnectionError           # no player yet: the host starts one
        if message['action'] == 'open':
            raise browser_bridge.NoResponse('slow')
        return {'ok': True, 'video': 'aqz-KE-bpKQ'}

    monkeypatch.setattr(browser_bridge, 'request', request)
    monkeypatch.setattr(native_host, 'browser_process', lambda _: None)
    monkeypatch.setattr(native_host, 'player_command', lambda: [])
    monkeypatch.setattr(native_host, 'start_player', lambda *_: None)
    monkeypatch.setattr(native_host.time, 'sleep', lambda _: None)
    reply = native_host.dispatch({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ', 'page': None})
    assert reply['video'] == 'aqz-KE-bpKQ' and sent[-1] == {'action': 'status', 'page': None}


@pytest.mark.parametrize('shown,taken', [('b' * 32, False), ('a' * 32, True)])
def test_a_starting_players_confirmation_takes_only_the_opens_own_hand_over(monkeypatch, shown, taken):
    """An open that may have reached the player is confirmed by its own hand-over alone, never by another browser's
    of the same video, and never sent again: without its own, the host answers Busy (the page's late answer decides)."""
    from luxacris import browser_bridge, native_host
    sent = []

    def request(message, timeout=2000):
        sent.append(message['action'])
        if len(sent) == 1:
            raise ConnectionError           # no player yet: the host starts one
        if message['action'] == 'open':
            raise browser_bridge.NoResponse('slow')
        return {'ok': True, 'video': 'aqz-KE-bpKQ', 'playId': shown}

    monkeypatch.setattr(browser_bridge, 'request', request)
    monkeypatch.setattr(native_host, 'browser_process', lambda _: None)
    monkeypatch.setattr(native_host, 'player_command', lambda: [])
    monkeypatch.setattr(native_host, 'start_player', lambda *_: None)
    monkeypatch.setattr(native_host.time, 'sleep', lambda _: None)
    reply = native_host.dispatch({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ', 'playId': 'a' * 32})
    assert reply == ({'ok': True, 'video': 'aqz-KE-bpKQ', 'playId': 'a' * 32} if taken else native_host.BUSY)
    assert sent.count('open') == 2 and sent[:2] == ['open', 'open'] and set(sent[2:]) == {'status'}


def test_show_log_from_the_page_opens_the_playback_log_whatever_plays(bridge, monkeypatch):
    """The page's error note's Show log: the player's Playback log, shown and asked to come to the front
    (come_forward, recorded here, never real), named by no video: the playback it was about has ended. Nothing
    else the request carries is read."""
    assert validate({'action': 'log', 'video': 'aqz-KE-bpKQ', 'value': 'x'}) == {'action': 'log'}
    log = bridge.window.log_window
    forward = []
    monkeypatch.setattr(type(log), 'come_forward', lambda self: forward.append(self))
    bridge.window.source = ''
    assert not log.isVisible()
    assert bridge.handle({'action': 'log'}) == {'ok': True}
    assert log.isVisible() and forward == [log]


def test_the_players_report_that_it_cannot_play_is_said_alike_by_its_status_and_a_refused_open(bridge, monkeypatch):
    """The page keeps the player's own report that it cannot play the video as an error, with Show log, on the reply
    that brings it (cannotPlay): the status with a playback's error, and an open refused while the renderer is not
    running or is stopped after a second loss (CannotPlay). Another refusal is no such report."""
    w = bridge.window
    assert bridge.state()['cannotPlay'] is False
    w.backend.failed = True
    bridge._error('The video renderer stopped.')
    assert bridge.state()['cannotPlay'] is True and bridge.state()['error'] == 'The video renderer stopped.'

    def ask(message):
        client = FakeClient((json.dumps(message) + '\n').encode())
        bridge.clients[client] = bytearray()
        bridge._read(client)
        return json.loads(client.written)
    opening = {'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7'}
    assert ask(opening) == {'ok': False, 'error': 'The video renderer stopped.', 'cannotPlay': True}
    monkeypatch.setattr(w, 'stopped_after_loss', True)
    monkeypatch.setattr(w, 'revive', lambda: False)                 # too soon after the last restart
    monkeypatch.setattr(w, 'stopped_message', lambda: 'The video renderer is stopped: again soon after a restart.')
    assert ask(opening) == {'ok': False, 'error': 'The video renderer is stopped: again soon after a restart.',
                            'cannotPlay': True}
    assert ask({**opening, 'follow': 'a' * 32}) == {'ok': False, 'error': 'This playback is no longer connected.'}


def test_the_detached_window_has_the_pages_lines_at_an_end():
    """The page's lines where what YouTube does after a video's end does not follow at once (shared.js,
    FOLLOW_NOTES) are the detached window's, word for word."""
    import re
    from luxacris import browser_bridge
    shared = (Path(__file__).parents[1] / 'edge-extension' / 'shared.js').read_text(encoding='utf-8')
    block = re.search(r'^  FOLLOW_NOTES: \{\n(.*?)^  \},', shared, re.M | re.S).group(1)
    assert dict(re.findall(r"^    (\w+): '([^']*)',$", block, re.M)) == browser_bridge.FOLLOW_NOTES


@pytest.mark.parametrize(('value', 'said'), [('ad', 'YouTube is playing an ad in the browser.'),
                                             ('unavailable', 'YouTube cannot play the video in the browser.')])
def test_detached_window_says_why_the_next_video_waits_or_does_not_follow_only_for_its_video(bridge, monkeypatch,
                                                                                            value, said):
    bridge.page_video = 'aqz-KE-bpKQ'
    seen = []
    monkeypatch.setattr(bridge.window, 'show_text', lambda text, ms: seen.append(text))
    request = {'action': 'followNote', 'video': bridge.page_video, 'value': value}
    bridge.handle(request)
    assert seen == [said]
    with pytest.raises(ValueError):
        bridge.handle({**request, 'video': 'Ab3_dE5-gH7'})
    with pytest.raises(ValueError):
        bridge.handle({**request, 'value': 'arbitrary text'})
    assert len(seen) == 1


@pytest.mark.parametrize(('kind', 'position', 'replay'), [
    ('recorded', 155.7, True), ('recorded', 36, False), ('live', 156, False), ('', 156, False)])
def test_page_play_restarts_only_a_finished_video(bridge, monkeypatch, kind, position, replay):
    w = bridge.window
    w.loaded, w.page_stream, w.position, w.duration = True, kind, position, 156
    sent = []
    monkeypatch.setattr(w.backend, 'set', lambda *args: sent.append(args))
    monkeypatch.setattr(w.backend, 'command', lambda *args: sent.append(args) or len(sent))
    for ended, pause in ((False, False), (True, True), (True, False)):
        w.display.end_reached(ended)
        bridge.handle({'action': 'pause', 'video': 'aqz-KE-bpKQ', 'value': pause})
    assert sent == [('pause', False), ('pause', True)] + ([('seek', 0, 'absolute+exact')] if replay else []) + [('pause', False)]
    # the replay is the viewer's seek: the page's clock stands at the start until mpv has run it
    assert (bridge.state()['seeking'], bridge.state()['position']) == ((True, 0.0) if replay else (False, position))


@pytest.mark.parametrize('follow', [True, False])
def test_only_an_explicit_open_restores_a_minimized_window(bridge, monkeypatch, follow):
    w = bridge.window
    shown = []
    monkeypatch.setattr(w, 'open_source', lambda **kw: shown.append(('open', kw)))
    monkeypatch.setattr(w, 'isVisible', lambda: True)
    monkeypatch.setattr(w, 'isMinimized', lambda: True)
    for name in ('showNormal', 'show'):
        monkeypatch.setattr(w, name, lambda name=name: shown.append(name))
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda _: True))
    bridge.play_id, bridge.page_video = 'a' * 32, 'aqz-KE-bpKQ'
    source = {'follow': bridge.play_id} if follow else {}
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'mode': 'detached', **source})
    assert shown == ([] if follow else ['showNormal']) + [('open', {'start_position': 0, 'start_paused': False,
                                                                    'viewing': (None, 0), 'audio': None})]


def test_a_page_step_adds_to_where_the_viewer_is_going(bridge, monkeypatch):
    """The page's arrows, J and L come as steps (seekBy, seconds): the player adds each to its own target, which a key
    it ran (Home here) moved before the page's next status; the reply holds that target, and the video bounds it."""
    w = bridge.window
    w.loaded, w.position, w.duration = True, 40.0, 600.0
    sent = []
    monkeypatch.setattr(w.backend, 'command', lambda *args: sent.append(args) or len(sent))
    bridge.handle({'action': 'key', 'video': 'aqz-KE-bpKQ', 'value': 'start_over'})
    reply = bridge.handle({'action': 'seekBy', 'video': 'aqz-KE-bpKQ', 'value': 5})
    assert reply['position'] == 5.0 and reply['seeking'] is True and w.shown_position() == 5.0
    assert reply['steps'] is True       # the worker lets the page send steps only to a player that says so
    assert bridge.handle({'action': 'seekBy', 'video': 'aqz-KE-bpKQ', 'value': 5})['position'] == 10.0
    assert bridge.handle({'action': 'seekBy', 'video': 'aqz-KE-bpKQ', 'value': -20})['position'] == 0.0
    assert [args for args in sent if args[0] == 'seek'] == [('seek', 0.0, 'absolute+exact')]


def test_page_clock_holds_a_seek_target_and_stops_while_buffering(bridge, monkeypatch):
    """The page's seeks move the viewer's seek's target (PlayerWindow.seek_toward): the status holds it, 'seeking',
    until the seek there has ended, whatever mpv's clock says meanwhile, so the page clock does not snap back; a
    drag's seeks while one runs send nothing, the exact seek to the last one follows (the page holds no key), and
    only the seek mpv ran last ends the hold."""
    w = bridge.window
    w.loaded, w.position, w.duration = True, 100.0, 600.0
    sent = []
    monkeypatch.setattr(w.backend, 'command', lambda *args: sent.append(args) or len(sent))
    bridge.handle({'action': 'seek', 'video': 'aqz-KE-bpKQ', 'value': 300.0})
    assert sent == [('seek', 300.0, 'absolute+exact')]
    w._event({'event': 'property-change', 'name': 'time-pos', 'data': 100.5})   # before the seek
    assert bridge.state()['position'] == 300.0 and bridge.state()['seeking'] is True   # the page clock stands
    for value in (310.0, 320.0, 330.0):
        bridge.handle({'action': 'seek', 'video': 'aqz-KE-bpKQ', 'value': value})
    assert len(sent) == 1 and bridge.state()['position'] == 330.0
    w._event({'request_id': 1, 'error': 'success'})
    w._event({'event': 'seek'})
    w._event({'event': 'playback-restart'})
    assert sent[1:] == [('seek', 330.0, 'absolute+exact')] and bridge.state()['seeking'] is True
    assert bridge.state()['position'] == 330.0                      # mpv's clock is still the old picture's
    w._event({'request_id': 2, 'error': 'success'})
    w._event({'event': 'seek'})
    w._event({'event': 'property-change', 'name': 'time-pos', 'data': 330.0})
    w._event({'event': 'playback-restart'})
    assert len(sent) == 2 and bridge.state()['position'] == 330.0 and bridge.state()['seeking'] is False
    w._event({'event': 'property-change', 'name': 'time-pos', 'data': 330.04})
    assert bridge.state()['position'] == 330.04
    assert bridge.state()['buffering'] is False
    bridge._event({'event': 'property-change', 'name': 'paused-for-cache', 'data': True})
    assert bridge.state()['buffering'] is True
    bridge._event({'event': 'start-file'})
    assert bridge.state()['buffering'] is False


def test_the_page_named_goes_out_once_per_change(bridge):
    """A request names the page its menu shows and gets it while it holds another revision of it
    (the player's), and only that page; a change the page shows, made from the page, the window, a
    key or the player itself, gives it a new revision in the next reply that names it."""
    from luxacris.player_ui import menu_page
    w = bridge.window
    w.loaded = True
    video = 'aqz-KE-bpKQ'
    first = bridge.handle({'action': 'status', 'page': 'sharpen'})
    sent = first['pages']['sharpen']
    revision = sent.pop('revision')
    assert list(first['pages']) == ['sharpen'] and sent == json.loads(json.dumps(menu_page(w, 'sharpen')))
    meta = {'metaRevision': first['metaRevision']}
    held = bridge.handle({'action': 'status', 'page': 'sharpen', 'pageRevision': revision, **meta})
    assert 'pages' not in held and held['keys'] and held['menuRows']
    # Another page held at that revision is not this one: it comes.
    assert 'motion' in bridge.handle({'action': 'status', 'page': 'motion', 'pageRevision': revision, **meta})['pages']
    # A change from the page: its reply carries the page shown after it.
    reply = bridge.handle({'action': 'picture', 'video': video, 'value': {'sharpen': not w.sharpen.isChecked()},
                           'page': 'sharpen', 'pageRevision': revision, **meta})
    changed = reply['pages']['sharpen']['revision']
    assert changed != revision and 'chapters' not in reply, 'a control reply leaves out the metadata held'
    # A change in the window: the next status brings the page.
    w.sharpener.setCurrentText('High' if w.sharpener.currentText() != 'High' else 'Low')
    status = bridge.handle({'action': 'status', 'page': 'sharpen', 'pageRevision': changed, **meta})
    assert status['pages']['sharpen']['revision'] != changed
    assert status['pages']['sharpen']['rows'] == json.loads(json.dumps(menu_page(w, 'sharpen')))['rows']
    # A key: Subtitle delay's page and its row on the Subtitles page both say the new delay.
    page = bridge.handle({'action': 'page', 'video': video, 'value': 'sub_delay', 'page': 'sub_delay', **meta})
    keyed = bridge.handle({'action': 'key', 'video': video, 'value': 'subtitles_later', 'page': 'sub_delay',
                           'pageRevision': page['pages']['sub_delay']['revision'], **meta})
    assert keyed['pages']['sub_delay']['value'] == keyed['menuRows']['sub_delay']['value'] == '+100 ms'
    # Every page's revision is one a request carries back, and the same page keeps it.
    from luxacris.player_ui import MENU_PAGES
    for page in MENU_PAGES:
        sent = bridge.handle({'action': 'status', 'page': page, **meta})['pages'][page]
        assert 'pages' not in bridge.handle({'action': 'status', 'page': page, 'pageRevision': sent['revision'], **meta})


def test_every_reply_says_which_page_the_player_has_and_a_revision_names_one_page(bridge, monkeypatch):
    """Every reply gives each page's revision, so a copy the tab holds is drawn only while the player
    still has it: a page changed while it was not shown (in the window, by a key, by Auto) has
    another revision in the next reply. A revision moves whenever the page built differs from the one
    before, its actions too (a row's change or next), and never comes back: a step and its undo sent
    before either reply leave the tab the page the player has."""
    from luxacris import browser_bridge
    w = bridge.window
    w.loaded = True
    video = 'aqz-KE-bpKQ'
    first = bridge.handle({'action': 'status', 'page': None})
    meta = {'metaRevision': first['metaRevision']}
    w.sharpener.setCurrentText('High' if w.sharpener.currentText() != 'High' else 'Low')
    later = bridge.handle({'action': 'key', 'video': video, 'value': 'subtitles_later', 'page': None, **meta})
    moved = {page for page, revision in later['pageRevisions'].items() if revision != first['pageRevisions'][page]}
    assert {'sharpen', 'sub_delay'} <= moved and 'motion' not in moved and 'pages' not in later
    # +100 ms and -100 ms sent before either reply: both hold the same revision.
    held = bridge.handle({'action': 'page', 'video': video, 'value': 'sub_delay', 'page': 'sub_delay', **meta})
    r0 = held['pages']['sub_delay']['revision']
    up, down = (bridge.handle({'action': 'key', 'video': video, 'value': key, 'page': 'sub_delay', 'pageRevision': r0,
                               **meta}) for key in ('subtitles_later', 'subtitles_earlier'))
    assert (up['pages']['sub_delay']['value'], down['pages']['sub_delay']['value']) == ('+200 ms', '+100 ms')
    assert len({r0, up['pages']['sub_delay']['revision'], down['pages']['sub_delay']['revision']}) == 3
    # Only an action differs (a row's change, then its next): another revision each time.
    model = {'title': 'Preset', 'parent': 'post', 'rows': [{'kind': 'choice', 'title': 'Mine', 'change': {'op': 'choose',
                                                                                                         'id': 'p1'}}]}
    monkeypatch.setattr(browser_bridge, 'menu_pages', lambda window: {'presets': model})
    seen = [bridge.handle({'action': 'status', 'page': None, **meta})['pageRevisions']['presets']]
    for change in ({'change': {'op': 'choose', 'id': 'p2'}}, {'next': 'presets'}, {'change': {'op': 'choose', 'id': 'p1'}}):
        model['rows'][0].update(change)
        seen.append(bridge.handle({'action': 'status', 'page': None, **meta})['pageRevisions']['presets'])
    assert len(set(seen)) == 4


def test_the_menu_takes_no_room_from_the_metadata(bridge):
    """The rows, keys and revisions go after the metadata, as an older extension's menu does: with
    metadata past the 64 KiB reply, this extension gets as many chapters as an older one."""
    w = bridge.window
    w.loaded = True
    w._tracks([{'type': 'sub', 'id': i, 'lang': f'l{i}', 'title': f'Language {i} (auto-translated from English)'}
               for i in range(1, 201)])
    w.storyboard = {'sheets': ['https://i.ytimg.com/sb/' + 'a' * 24000]}
    w.chapters = [{'start': 60 * i, 'end': 60 * i + 60, 'title': f'Chapter {i}: a title of usual length'}
                  for i in range(300)]
    current, older = bridge.handle({'action': 'status', 'page': None}), bridge.handle({'action': 'status'})
    assert len(current['chapters']) == len(older['chapters']) < 300


def test_an_older_extension_gets_every_page_but_the_presets_once_per_change(bridge):
    """A request that names no page (an older extension's): every page but the presets' and those it has no row for
    (LATER_PAGES), and the keys (about 25 KB), under their own revision: a status or a control reply leaves them out
    while the extension holds the current ones."""
    from luxacris import preset_menu
    from luxacris.player_ui import LATER_PAGES, MENU_PAGES, menu_pages
    w = bridge.window
    w.loaded = True
    first = bridge.handle({'action': 'status'})
    older = [page for page in MENU_PAGES if page not in (*preset_menu.PAGES, *LATER_PAGES)]
    assert first['menu'] == json.loads(json.dumps(menu_pages(w, older))) and first['keys']['PageDown'] == 'next_chapter'
    assert not {'menuRows', 'pageRevisions', 'pages'} & set(first)
    revision = first['menuRevision']
    held = bridge.handle({'action': 'status', 'metaRevision': first['metaRevision'], 'menuRevision': revision})
    assert 'menu' not in held and 'keys' not in held and held['menuRevision'] == revision
    assert 'chapters' not in held and 'storyboard' not in held
    assert len(json.dumps(held).encode()) * 4 < len(json.dumps(first).encode())
    # A setting the menu shows: a new revision, in the reply.
    reply = bridge.handle({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': {'sharpen': not w.sharpen.isChecked()},
                           'metaRevision': first['metaRevision'], 'menuRevision': revision})
    assert reply['menuRevision'] != revision and reply['menu'] and reply['keys']
    assert 'chapters' not in reply, 'a control reply leaves out the metadata the extension holds'
    held = bridge.handle({'action': 'status', 'metaRevision': first['metaRevision'], 'menuRevision': reply['menuRevision']})
    assert 'menu' not in held
    # An extension that sends no revision gets the menu every time; a presets page only on request.
    assert 'menu' in bridge.handle({'action': 'status', 'metaRevision': first['metaRevision']})
    asked = bridge.handle({'action': 'page', 'video': 'aqz-KE-bpKQ', 'value': 'presets'})
    assert asked['pages']['presets']['title'] == 'Preset' and 'presets' not in asked['menu']


def test_the_revisions_a_request_may_carry():
    assert validate({'action': 'status', 'metaRevision': 3, 'menuRevision': 9}) == {
        'action': 'status', 'metaRevision': 3, 'menuRevision': 9}
    assert validate({'action': 'key', 'video': 'aqz-KE-bpKQ', 'value': 'next_frame', 'menuRevision': 0}) == {
        'action': 'key', 'video': 'aqz-KE-bpKQ', 'value': 'next_frame', 'menuRevision': 0}
    assert validate({'action': 'status', 'page': 'motion', 'pageRevision': 5}) == {
        'action': 'status', 'page': 'motion', 'pageRevision': 5}
    assert validate({'action': 'status', 'page': None}) == {'action': 'status', 'page': None}
    assert validate({'action': 'page', 'video': 'aqz-KE-bpKQ', 'value': 'display', 'page': 'display'}) == {
        'action': 'page', 'video': 'aqz-KE-bpKQ', 'value': 'display', 'page': 'display'}
    opened = {'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ'}
    assert validate({**opened, 'page': None})['page'] is None and 'page' not in validate(opened)
    for bad in (True, -1, 2 ** 31, 1.5, '3'):
        with pytest.raises(ValueError):
            validate({'action': 'status', 'menuRevision': bad})
        with pytest.raises(ValueError):
            validate({'action': 'status', 'page': 'motion', 'pageRevision': bad})
        with pytest.raises(ValueError):
            validate({'action': 'mute', 'video': 'aqz-KE-bpKQ', 'value': True, 'metaRevision': bad})
    # A page the player does not give (the extension's own, a newer player's) gets nothing, never an error;
    # asked for, it is refused.
    for bad in ('subtitles', 'chapters', 'nope', '', 5, ['post'], {'page': 'post'}):
        assert validate({'action': 'status', 'page': bad}) == {'action': 'status', 'page': None}
        assert validate({**opened, 'page': bad})['page'] is None
        with pytest.raises(ValueError, match='Unsupported menu page'):
            validate({'action': 'page', 'video': 'aqz-KE-bpKQ', 'value': bad})


@pytest.mark.parametrize('whole', [True, False])
def test_metadata_keeps_its_room_and_the_page_follows(bridge, whole):
    """200 caption languages, a storyboard and 60 chapters all go out whole in the first reply;
    the menu's part after them, each whole: the rows, keys and revisions, then the page the menu
    shows. Where the storyboard leaves room for both (`whole`), both come; where it leaves room for
    the page alone, the rows part comes and the page with the next status, which leaves out the
    metadata now held. An older extension's menu the same, in the first reply or the next."""
    from luxacris import preset_menu
    from luxacris.player_ui import LATER_PAGES, menu_page, menu_pages
    w = bridge.window
    w.loaded = True
    w._tracks([{'type': 'sub', 'id': i, 'lang': f'l{i}', 'title': f'Language {i} (auto-translated from English)'}
               for i in range(1, 201)])
    w.chapters = [{'start': 60 * i, 'end': 60 * i + 60, 'title': f'Chapter {i}: a title of usual length'}
                  for i in range(60)]
    w.storyboard = {'sheets': ['https://i.ytimg.com/sb/']}
    status = bridge.handle({'action': 'status', 'page': None})
    room = MAX_MESSAGE - 512 - len(json.dumps(status).encode())
    rows = len(json.dumps({key: status[key] for key in ('menuRows', 'keys', 'pageRevisions')}).encode())
    page = len(json.dumps(menu_page(w, 'post')).encode())
    w.storyboard = {'sheets': ['https://i.ytimg.com/sb/' + 'a' * (room - 2 * page if whole else room - page + rows // 2)]}
    first = bridge.handle({'action': 'status', 'page': 'post'})
    assert len(json.dumps(first, allow_nan=False).encode()) < MAX_MESSAGE - 256
    assert first['storyboard'] is w.storyboard and first['chapters'] == w.chapters
    assert len(first['subtitleMenu']['more']) + len(first['subtitleMenu']['primary']) >= 200
    assert 'subtitles' not in first           # the list of extensions before subtitleMenu is gone
    assert ('pages' in first) is whole and 'pageRevisions' in first
    later = bridge.handle({'action': 'status', 'page': 'post', 'metaRevision': first['metaRevision']})
    sent = (first if whole else later)['pages']['post']
    assert {k: v for k, v in sent.items() if k != 'revision'} == json.loads(json.dumps(menu_page(w, 'post')))
    first = bridge.handle({'action': 'status'})
    later = first if 'menu' in first else bridge.handle({'action': 'status', 'metaRevision': first['metaRevision']})
    assert later['menu'].keys() == menu_pages(w).keys() - {*preset_menu.PAGES, *LATER_PAGES}
    assert isinstance(later['menuRevision'], int)
    assert len(json.dumps(later, allow_nan=False).encode()) < MAX_MESSAGE - 256


def test_a_reply_fits_whatever_the_page_or_the_menu(bridge, monkeypatch):
    """A page, or an older extension's menu, goes out whole or not at all within the 64 KiB reply, on
    every path, the metadata held or not: never a reply the host refuses. An older extension's
    presets page goes before its menu."""
    from luxacris import browser_bridge
    w = bridge.window
    w.loaded = True
    video = 'aqz-KE-bpKQ'
    meta = bridge.state()['metaRevision']
    big = {'title': 'Big', 'parent': 'post', 'rows': [{'kind': 'note', 'text': 'Row ' + 'x' * 200}] * 400}  # 85 KB
    monkeypatch.setattr(browser_bridge, 'menu_pages', lambda window: {'post': big, 'display': big, 'presets': big})
    for message in ({'action': 'status', 'page': 'post'}, {'action': 'page', 'video': video, 'value': 'post', 'page': 'post'},
                    {'action': 'status'}, {'action': 'page', 'video': video, 'value': 'presets'},
                    {'action': 'preset', 'video': video, 'value': {'change': {'op': 'save'}, 'page': 'presets'}}):
        for held in ({}, {'metaRevision': meta}):
            reply = bridge.handle({**message, **held})
            assert reply['ok'] and len(json.dumps(reply, allow_nan=False).encode()) < MAX_MESSAGE - 256, message
            assert not {'menu', 'pages'} & set(reply), message
    # 40 KB of menu and a 30 KB presets page: only one fits, the page.
    monkeypatch.setattr(browser_bridge, 'menu_pages', lambda window: {'display': {**big, 'rows': big['rows'][:190]},
                                                                       'presets': {**big, 'rows': big['rows'][:140]}})
    reply = bridge.handle({'action': 'page', 'video': video, 'value': 'presets', 'metaRevision': meta})
    assert 'presets' in reply['pages'] and 'menu' not in reply and 'menuRevision' not in reply


class FakeClient:
    def __init__(self, data):
        self.data, self.written = data, b''

    def readAll(self):
        data, self.data = self.data, b''
        return data

    def write(self, data):
        self.written += data

    def flush(self):
        pass

    def disconnectFromServer(self):
        pass

    def abort(self):
        pass


def test_a_fault_in_the_player_is_answered_not_left_to_time_out(bridge, monkeypatch):
    def broken(raw):
        raise IndexError('list index out of range')
    monkeypatch.setattr(bridge, '_handle', broken)
    journal = []
    monkeypatch.setattr(bridge.window.journal.logger, 'info', journal.append)
    client = FakeClient(b'{"action": "status"}\n')
    bridge.clients[client] = bytearray()
    bridge._read(client)
    reply = json.loads(client.written)
    # plain words for the user, the fault itself in the Playback log
    assert reply == {'ok': False, 'error': 'The desktop player could not do that (see its Playback log).'}
    assert 'IndexError' in journal[-1] and 'IndexError' not in reply['error']
    # Answered: no longer waiting, so a closing player says nothing more to it.
    assert client not in bridge.clients
    client.data = b'{"action": "status"}\n'
    bridge._read(client)
    assert client.written.count(b'\n') == 1


def test_an_oversized_native_message_is_answered_with_its_size():
    from luxacris.native_host import TooLarge
    body = json.dumps({'action': 'open', 'requestId': 7, 'cookies': ['x' * 70000]}).encode()
    stream = io.BytesIO(struct.pack('<I', len(body)) + body + struct.pack('<I', 20) + b'{"action": "status"}')
    with pytest.raises(TooLarge) as refused:
        read_message(stream)
    assert refused.value.request_id == 7 and 'too large' in str(refused.value) and '68 KB' in str(refused.value)
    assert read_message(stream) == {'action': 'status'}      # the next message is read as usual


@pytest.fixture
def viewing(bridge, monkeypatch):
    """The real open and event routes, with mpv's IPC commands captured."""
    window = bridge.window
    commands = []
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda _: True))
    monkeypatch.setattr(window.backend.socket, 'write', lambda payload: commands.append(tuple(json.loads(payload)['command'])))
    monkeypatch.setattr(window.backend, 'set', lambda *_: None)
    return window, window.youtube_resume.library, commands


def loaded_youtube(window, video, *, live=False):
    window._event({'event': 'file-loaded'})
    window._event({'event': 'property-change', 'name': 'duration', 'data': 600})
    window._event({'event': 'property-change', 'name': 'storyboard',
                   'data': {'video': video, 'recorded': not live}})


def elapsed(window, seconds):
    window._event({'event': 'property-change', 'name': 'time-pos', 'data': seconds})


def test_a_video_runs_the_copy_chosen_as_it_opens_and_its_error_is_that_copys_without_its_path(
        bridge, viewing, tmp_path, monkeypatch):
    """The copy both players run is read as each video opens (another chosen since mpv started): mpv's hook gets
    it before the load. The video's error is that open's copy's reason, also after another copy is chosen, said by
    its kind and never its path (the Windows account's name in it) in what the page receives."""
    from luxacris import ytdlp
    window, _, commands = viewing
    window.backend.ytdl_path = str(tmp_path / 'started' / 'yt-dlp.exe')        # what mpv started with
    gone = tmp_path / 'Users' / 'someone' / 'yt-dlp.exe'
    ytdlp.choose('own', str(gone))
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'history': 'auto'})
    hook = ('change-list', 'script-opts', 'append', f'ytdl_hook-ytdl_path={ytdlp.NO_COPY}')
    loads = [command for command in commands if command[0] == 'loadfile']
    assert loads and commands.index(hook) < commands.index(loads[-1])
    ytdlp.choose('auto', '')                    # another copy chosen before the failure comes
    monkeypatch.setattr(window.backend, 'failure_log',
                        lambda: '[ytdl_hook] youtube-dl failed: not found or not enough permissions')
    window.backend.event.emit({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
    said = ('yt-dlp is not installed: your own copy is not there, so this video cannot play here. Download it or '
            'choose another copy in Browser setup.')
    assert bridge.state()['error'] == said
    assert window.backend.failure_reason() == said          # an entry of a page's playlist: its row's words


@pytest.mark.parametrize('stop', ['checkpoint', 'release', 'replacement', 'close'])
def test_browser_remembers_the_outgoing_video(bridge, viewing, stop):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    elapsed(window, 93)
    if stop == 'release':
        bridge.handle({'action': 'release', 'video': video})
        elapsed(window, 150)  # the released player still has the paused file
        window.close()
    elif stop == 'replacement':
        bridge.handle({'action': 'open', 'url': 'https://youtu.be/aqz-KE-bpKQ', 'history': 'auto'})
        assert not library.youtube_position('aqz-KE-bpKQ')
    elif stop == 'close':
        window.close()
    else:
        window.youtube_resume.timer.timeout.emit()
    assert library.youtube_position(video) == 93


@pytest.mark.parametrize('history,initial,kept,expected', [
    ('auto', 31, 293, 293), ('auto', 120, 293, 293), ('auto', 31, 0, 31), ('auto', 700, 400, 700), ('auto', 293, 293, 293),
    ('page', 0, 293, 0), ('page', 900, 293, 900), ('off', 2, 293, 2)])
def test_pending_page_open_respects_the_viewing_choice(bridge, viewing, monkeypatch, history, initial, kept, expected):
    window, library, commands = viewing
    video = 'aqz-KE-bpKQ'
    library.record_youtube(video, kept, 1800)
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda _: False))
    reply = bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': history, 'position': initial})
    assert reply['position'] == expected
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda _: True))
    bridge._ready()
    assert float(next(args[-1]['start'] for args in commands if args[0] == 'loadfile')) == expected
    loaded_youtube(window, video)
    assert not any(args[0] == 'seek' for args in commands)
    notices = [args[1] for args in commands if args[0] == 'show-text' and args[1].startswith('Resumed at')]
    assert notices == (['Resumed at 4:53 · Home: start over'] if history == 'auto' and kept > initial else [])
    window.start_over()
    assert ('seek', 0, 'absolute+exact') in commands
    elapsed(window, 75)
    window.close()
    assert library.youtube_position(video) == (kept if history == 'off' else 75)


@pytest.mark.parametrize('history,page_time,expected', [('auto', .375, 293), ('auto', 310, 310), ('off', .375, .375)])
def test_playlist_follow_uses_the_next_videos_own_stop(bridge, viewing, history, page_time, expected):
    window, library, commands = viewing
    first, following = 'aqz-KE-bpKQ', 'Ab3_dE5-gH7'
    library.record_youtube(first, 120, 600)
    library.record_youtube(following, 293, 600)
    opened = bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + first, 'history': history})
    loaded_youtube(window, first)
    # mpv can pause before reporting its last frame. An older sample may already have been saved.
    elapsed(window, 280)
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    elapsed(window, 599.6)
    window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
    assert bridge.state()['end'] == 'finished'
    assert library.youtube_position(first) == (120 if history == 'off' else 0)
    commands.clear()
    bridge.handle({'action': 'open', 'follow': opened['playId'], 'url': 'https://youtu.be/' + following,
                   'history': history, 'position': page_time})
    assert float(next(args[-1]['start'] for args in commands if args[0] == 'loadfile')) == expected
    loaded_youtube(window, following)
    notices = [args[1] for args in commands if args[0] == 'show-text' and args[1].startswith('Resumed at')]
    assert notices == (['Resumed at 4:53 · Home: start over'] if expected == 293 else [])
    elapsed(window, 350)
    bridge.handle({'action': 'release', 'video': following})
    assert library.youtube_position(following) == (293 if history == 'off' else 350)


@pytest.mark.parametrize('address,start', [
    ('https://music.youtube.com/watch?v={}', 81), ('https://www.youtube.com/embed/{}', 81),
    ('https://www.youtube-nocookie.com/embed/{}', 81), ('https://youtube.com/watch_popup?v={}', 81),
    ('https://youtube.com/v/{}', 81), ('https://youtube.com/e/{}', 81), ('https://youtu.be/{}?t=0', 0),
    ('https://youtu.be/{}?start=1m4s', 64)])
def test_open_video_window_uses_its_link_or_saved_position(viewing, address, start):
    window, library, commands = viewing
    video = 'Ab3_dE5-gH7'
    library.record_youtube(video, 81, 600)
    url = address.format(video)
    window.url.setText(url)
    window.open_source()
    assert float(next(args[-1]['start'] for args in commands if args[0] == 'loadfile')) == start
    loaded_youtube(window, video)
    elapsed(window, 155)
    window.close()
    assert library.youtube_position(video) == 155
    if 'youtu.be/' not in url:
        with pytest.raises(ValueError):
            validate({'action': 'open', 'url': url})


@pytest.mark.parametrize('end,kept', [(35.958, 35.958), (598, 0)])
def test_browser_eof_records_the_actual_stop(bridge, viewing, end, kept):
    window, library, _ = viewing
    video = 'aqz-KE-bpKQ'
    library.record_youtube(video, 120, 600)
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'page'})
    loaded_youtube(window, video)
    elapsed(window, end)
    window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})
    assert library.youtube_position(video) == kept


@pytest.mark.parametrize('first,other,want', [(0, 'clear', 0), (93, 'clear', 0), (0, 'save', 293),
                                               (93, 'another video', 104)])
def test_paused_checkpoint_and_close_keep_other_windows_changes(bridge, viewing, first, other, want):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    if first:
        elapsed(window, first)
        window.youtube_resume.timer.timeout.emit()
    elapsed(window, 104)
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    assert library.youtube_position(video) == 104
    second = type(library)(library.path)
    if other == 'clear':
        second.clear()
    else:
        second.record_youtube(video if other == 'save' else 'aqz-KE-bpKQ', 293, 600)
    window.youtube_resume.timer.timeout.emit()
    assert library.youtube_position(video) == want
    window.close()
    assert library.youtube_position(video) == want


@pytest.mark.parametrize('reason', ['live', 'unknown duration', 'missing privacy', 'other video metadata'])
def test_unrecordable_viewing_leaves_no_position_file(bridge, viewing, reason):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    privacy = {} if reason == 'missing privacy' else {'history': 'auto'}
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, **privacy})
    loaded_youtube(window, 'aqz-KE-bpKQ' if reason == 'other video metadata' else video, live=reason == 'live')
    if reason == 'unknown duration':
        window._event({'event': 'property-change', 'name': 'duration', 'data': None})
    elapsed(window, 110)
    window.close()
    assert not library.path.with_suffix('.youtube.sqlite').exists()


def test_release_during_load_returns_the_chosen_start(bridge, viewing):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    library.record_youtube(video, 293, 600)
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto', 'position': 2})
    elapsed(window, 2)
    assert bridge.handle({'action': 'release', 'video': video})['position'] == 293
    assert library.youtube_position(video) == 293


def test_open_requires_a_known_history_choice():
    with pytest.raises(ValueError, match='history'):
        validate({'action': 'open', 'url': 'https://youtu.be/Ab3_dE5-gH7', 'history': True})


def test_a_failed_load_contributes_no_late_position(bridge, viewing):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    elapsed(window, 93)
    window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
    elapsed(window, 0)
    window.close()
    assert library.youtube_position(video) == 93


def test_watching_on_after_clear_keeps_the_new_position(bridge, viewing):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    elapsed(window, 104)
    window.youtube_resume.timer.timeout.emit()
    library.clear()
    elapsed(window, 140)
    window.close()
    assert library.youtube_position(video) == 140


@pytest.mark.parametrize('live', [True, False])
def test_position_events_do_not_open_the_database(bridge, viewing, monkeypatch, live):
    import sqlite3
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    library.record_youtube(video, 93, 600)
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video, live=live)
    connect = sqlite3.connect
    opens = []
    def counted(*args, **kwargs):
        opens.append(args[0])
        return connect(*args, **kwargs)
    monkeypatch.setattr(sqlite3, 'connect', counted)
    elapsed(window, 104)
    elapsed(window, 110)
    assert opens == []
    db = library.path.with_suffix('.youtube.sqlite')
    moved = db.rename(db.with_suffix('.moved'))
    moved.rename(db)  # a viewing keeps no Windows file handle
    window.close()
    assert bool(opens) == (not live)


def mpv_reply(window, request, data=None, error='success'):
    window.backend.lines.append(json.dumps({'request_id': request, 'data': data, 'error': error}).encode())
    window.backend._dispatch()


@pytest.mark.parametrize('control,target', [('Home', 0), ('page', 211), ('forward frame', 93.04),
                                            ('backward frame', 92.96), ('backend', 111)])
def test_resume_saves_the_confirmed_seek_including_a_pause_after_the_command(bridge, viewing, control, target):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    elapsed(window, 93)
    pause = {'event': 'property-change', 'name': 'pause', 'data': True}
    if control != 'page':
        window._event(pause)
    if control == 'Home':
        window.start_over()
    elif control == 'page':
        bridge.handle({'action': 'seek', 'video': video, 'value': target})
    elif control == 'backend':
        window.backend.command('sub-seek', 1)
    else:
        window.frame_step(forward=control == 'forward frame')
    request = next(i for i, args in reversed(window.backend.pending.items())
                   if args[0] in ('seek', 'sub-seek', 'frame-step', 'frame-back-step'))
    if control == 'page':
        window._event(pause)
    elapsed(window, 94)  # an older clock still in the IPC stream
    mpv_reply(window, request)
    assert library.youtube_position(video) == 93
    if control == 'forward frame':
        elapsed(window, target)
    else:
        elapsed(window, 95)
        assert library.youtube_position(video) == 93
        before = window.backend.request_id
        window._event({'event': 'playback-restart'})
        request, = [i for i, args in window.backend.pending.items()
                    if i > before and args == ('get_property', 'time-pos')]
        mpv_reply(window, request, target)
    assert library.youtube_position(video) == target


@pytest.mark.parametrize('finish', ['same time', 'failed', 'reload', 'superseded'])
def test_obsolete_or_unmoved_seek_cannot_write_after_clear(bridge, viewing, finish):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    elapsed(window, 93)
    window._event({'event': 'property-change', 'name': 'pause', 'data': True})
    library.clear()
    request = window.backend.command('seek', 93, 'absolute+exact')
    mpv_reply(window, request, error='command failed' if finish == 'failed' else 'success')
    before = window.backend.request_id
    window._event({'event': 'playback-restart'})
    if finish == 'failed':
        assert window.backend.request_id == before
    else:
        clock = window.backend.request_id
        if finish == 'reload':
            window._quality_changed()
            loaded_youtube(window, video)
        elif finish == 'superseded':
            window.seek_to(200)
        mpv_reply(window, clock, 93 if finish == 'same time' else 130)
    elapsed(window, 131)
    window.close()
    assert not library.youtube_position(video)


def test_an_unchanged_playback_clock_does_not_repeat_a_checkpoint(bridge, viewing, monkeypatch):
    window, library, _ = viewing
    video = 'Ab3_dE5-gH7'
    writes = []
    monkeypatch.setattr(library, 'record_youtube', lambda *args: writes.append(args))
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    for seconds in (93, 93, 97):
        elapsed(window, seconds)
        window.youtube_resume.timer.timeout.emit()
    assert writes == [(video, 93, 600), (video, 97, 600)]


def test_an_entrys_answer_is_not_held_by_the_wait_after_a_private_video(bridge, viewing):
    """mpv holds an entry of a page's playlist until the player answers (page_playlist): the answer goes out at once,
    also while the commands of an ordinary open wait for mpv's idle after a private video, which mpv would never reach
    while it waits for the answer."""
    window, _, commands = viewing
    backend = window.backend
    backend.after_idle = [(0, 'loadfile', b'')]         # an ordinary open's commands, waiting for idle
    commands.clear()
    window._event({'event': 'client-message', 'args': ['luxacris-entry', '3', '9', 'https://youtu.be/aqz-KE-bpKQ']})
    assert commands == [('script-message', 'luxacris-entry-options', '3', '')]     # its load replaced: released
    backend.after_idle = None


@pytest.mark.parametrize('history', [{'history': 'off'}, {}], ids=['private', 'unknown'])
@pytest.mark.parametrize('ordinary_open', ['tab', 'window'])
def test_private_playback_stays_hidden_until_the_next_ordinary_open(bridge, viewing, history, monkeypatch, ordinary_open):
    window, library, commands = viewing
    backend = window.backend
    video = 'pRiVaTe_492'
    title = 'Private geometric pattern'
    url = 'https://www.youtube.com/watch?v=' + video
    marker = b'private-boundary'
    writes = []
    monkeypatch.setattr(window.journal, 'crash_marker', marker.decode())
    monkeypatch.setattr('luxacris.player_log.os.write', lambda fd, data: writes.append((fd, data)))

    def dispatch(**message):
        backend.lines.append(json.dumps(message).encode())
        backend._dispatch()

    def started(entry):
        dispatch(request_id=backend.load_request, data={'playlist_entry_id': entry}, error='success')
        dispatch(event='start-file', playlist_entry_id=entry)

    def warning(text):
        dispatch(event='log-message', level='warn', prefix='ytdl_hook', text=text)

    bridge.handle({'action': 'open', 'url': url, 'position': 42, **history})
    started(1)
    warning(video + title)
    window._quality_changed()
    backend.generation += 1
    window._resume = {'source': url, 'position': 4, 'paused': False}
    backend.ready.emit()
    loaded_youtube(window, video)
    bridge.handle({'action': 'release', 'video': video})
    assert writes == [(2, marker)]
    # The box still holds the hand-off after returning to the page. Enter retries it.
    window.show_source()
    window.url.returnPressed.emit()
    started(2)
    loaded_youtube(window, video)
    elapsed(window, 97)
    window.youtube_resume.save()
    assert not library.youtube_position(video)
    assert '── YouTube video <hidden> ──' in window.log_window.text()
    assert writes == [(2, marker)]
    warning(url + title)
    rejected = backend.command('loadfile', url)
    backend._lines('stderr', f'[ytdl_hook] {video} {url} '.encode())
    ordinary = 'oRdNaRy_492'
    if ordinary_open == 'tab':
        bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + ordinary, 'history': 'page'})
    else:
        window.url.setText('https://youtu.be/' + ordinary)
        window.open_source()
    assert not window.loaded and window.loading
    assert writes == [(2, marker)]
    warning(f'{title} ({video}) {url}')  # still the outgoing entry
    dispatch(request_id=rejected, error='command failed')
    before_idle = len(commands)
    dispatch(event='property-change', name='idle-active', data=True)
    after_idle = commands[before_idle:]
    load = next(i for i, args in enumerate(after_idle) if args[0] == 'loadfile')
    assert [args[1] for args in after_idle[:load] if args[0] == 'request_log_messages'] == ['no', backend.ipc_level]
    warning(title + video)  # an old IPC line already on the wire before the ordinary reply
    started(3)
    assert writes == [(2, marker), (2, marker)]
    backend._lines('stderr', title.encode(), final=True)
    warning(ordinary + ': ordinary details')
    journal = Path(window.journal.logger.handlers[0].baseFilename).read_text(encoding='utf-8')
    assert 'browser open at 42.0 s, detached, playing' in journal
    assert 'browser release at 4.0 s' in journal
    for text in (window.log_window.text(), window.log_window.shared_text()):
        assert f'── <youtube {ordinary}> ──' in text
    for text in (window.log_window.text(), window.log_window.shared_text(), journal):
        assert ordinary + ': ordinary details' in text
        assert all(secret not in text for secret in (video, title, url))


def test_ordinary_video_id_reaches_disk_only_in_an_identifying_diagnostic(bridge, viewing):
    window, _, _ = viewing
    video = 'oRdNaRy_451'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'auto'})
    loaded_youtube(window, video)
    log = Path(window.journal.logger.handlers[0].baseFilename)
    for text in (window.log_window.text(), window.log_window.shared_text()):
        assert f'── <youtube {video}> ──' in text
    assert video not in log.read_text(encoding='utf-8')
    warning = f'[ytdl_hook] ERROR: [youtube] {video}: Video unavailable'
    window.backend._lines('stderr', (warning + '\n').encode())
    lines = log.read_text(encoding='utf-8').splitlines()
    assert [line.partition('] ')[2] for line in lines if video in line] == [warning]


@pytest.mark.parametrize('address,start', [
    ('https://www.youtube.com/watch?v={}&t=1m15s', 75),
    ('https://youtu.be/{}?t=75', 75),
    ('https://youtu.be/{}', 0),
    ('https://www.youtube.com/watch/?v={}', 0),
])
def test_private_window_retry_uses_the_link_time_and_keeps_no_position(bridge, viewing, address, start):
    window, library, commands = viewing
    video = 'pRiVaTe_675'
    library.record_youtube(video, 160, 600)
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'off'})
    url = address.format(video)
    window.url.setText(url)
    window.url.returnPressed.emit()
    load = [cmd for cmd in commands if cmd[0] == 'loadfile'][-1]
    assert load[1] == url and float(load[-1]['start']) == start
    loaded_youtube(window, video)
    elapsed(window, 93)
    window.youtube_resume.save()
    assert library.youtube_position(video) == 160
    assert window.journal.private_video == video
    window.backend._lines('stderr', f'[ytdl_hook] {video}: unavailable\n'.encode())
    disk = Path(window.journal.logger.handlers[0].baseFilename).read_text(encoding='utf-8')
    for text in (disk, window.log_window.text(), window.log_window.shared_text()):
        assert video not in text


def test_confirmed_ordinary_tab_can_reopen_the_same_private_video(bridge, viewing):
    window, library, _ = viewing
    video = 'sAmEvId_492'
    hand_off = {'action': 'open', 'url': 'https://youtu.be/' + video}
    bridge.handle({**hand_off, 'history': 'off'})
    bridge.handle({**hand_off, 'history': 'auto'})
    window.backend.lines.append(b'{"event":"property-change","name":"idle-active","data":true}')
    window.backend._dispatch()
    loaded_youtube(window, video)
    elapsed(window, 97)
    window.youtube_resume.save()
    assert library.youtube_position(video) == 97
    assert f'── <youtube {video}> ──' in window.log_window.text()


@pytest.mark.parametrize('newer', [None, 'nEwViDe_492'], ids=['release', 'replacement'])
def test_only_the_latest_open_loads_after_private_playback_becomes_idle(bridge, viewing, newer):
    window, _, commands = viewing
    private, ordinary = 'pRiVaTe_492', 'oRdNaRy_492'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + private, 'history': 'off'})
    loaded_youtube(window, private)
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + ordinary, 'history': 'auto'})
    if newer:
        bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + newer, 'history': 'auto'})
    else:
        bridge.handle({'action': 'release', 'video': ordinary})
    window.backend.lines.append(b'{"event":"property-change","name":"idle-active","data":false}')
    window.backend._dispatch()
    assert [c[1].split('=')[-1] for c in commands if c[0] == 'loadfile'] == [private]
    window.backend.lines.append(b'{"event":"property-change","name":"idle-active","data":true}')
    window.backend._dispatch()
    assert [c[1].split('=')[-1] for c in commands if c[0] == 'loadfile'] == ([private, newer] if newer else [private])


def test_a_closed_crash_reader_does_not_stop_a_private_or_ordinary_open(bridge, viewing, monkeypatch):
    window, _, commands = viewing
    monkeypatch.setattr(window.journal, 'crash_marker', 'test-boundary')
    import os
    reader, writer = os.pipe()
    os.close(reader)
    write = os.write
    monkeypatch.setattr('luxacris.player_log.os.write', lambda fd, data: write(writer, data))
    with os.fdopen(writer, 'wb'):
        for video, history in [('pRiVaTe_492', 'off'), ('oRdNaRy_492', 'auto')]:
            url = 'https://www.youtube.com/watch?v=' + video
            assert bridge.handle({'action': 'open', 'url': url, 'history': history})['ok']
            if history == 'auto':
                window.backend.lines.append(b'{"event":"property-change","name":"idle-active","data":true}')
                window.backend._dispatch()
            assert [args[1] for args in commands if args[0] == 'loadfile'][-1] == url


@pytest.mark.parametrize(('warning', 'kind'), [('Sign in to confirm you are not a bot', 'sign-in/bot check'),
                                              ('Video unavailable', 'video unavailable')])
def test_private_open_keeps_its_failure_category_and_player_events(bridge, viewing, warning, kind):
    window, _, _ = viewing
    video = 'pRiVaTe_492'
    bridge.handle({'action': 'open', 'url': 'https://youtu.be/' + video, 'history': 'off'})
    window.backend._lines('stderr', f'[ytdl_hook] ERROR: {video}: {warning}\n'.encode())
    bridge._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
    window.backend.note_apart('Player: 4 frames dropped at 1:06')
    window.backend.note('Player: restarting the renderer')
    window.backend.error.emit('The renderer could not start: ' + video)
    from PySide6.QtCore import QProcess
    window.backend.closing = True
    window.backend._finished(1, QProcess.ExitStatus.CrashExit)
    journal = Path(window.journal.logger.handlers[0].baseFilename).read_text(encoding='utf-8')
    for text in (window.log_window.text(), journal):
        assert f'YouTube video <hidden> could not open ({kind})' in text
        assert '4 frames dropped' in text and 'restarting the renderer' in text
        assert 'The video renderer could not start.' in text
        assert video not in text
    assert 'mpv exited (code 1, crashed)' in journal


def test_buffered_crash_output_stays_on_its_side_of_the_marker(bridge, monkeypatch):
    from contextlib import redirect_stderr
    from io import BytesIO, TextIOWrapper
    journal = bridge.window.journal
    journal.crash_marker = 'boundary'
    data = BytesIO()
    monkeypatch.setattr('luxacris.player_log.os.write', lambda fd, b: data.write(b))
    stream = TextIOWrapper(data, encoding='utf-8')
    with redirect_stderr(stream):
        stream.write('ordinary')
        journal.select('pRiVaTe_492')
        stream.write('private title')
        journal.select(None)
        journal.crash_span(False)
    assert data.getvalue() == b'ordinaryboundaryprivate titleboundary'


def test_private_hand_off_that_faults_before_load_is_hidden(bridge, monkeypatch):
    video = 'pRiVaTe_731'
    def failed():
        raise RuntimeError(f'Could not attach the picture for {video}')
    monkeypatch.setattr(bridge.overlay, 'detach', failed)
    client = FakeClient(json.dumps({'action': 'open', 'url': 'https://youtu.be/' + video}).encode() + b'\n')
    bridge.clients[client] = bytearray()
    bridge._read(client)
    assert not json.loads(client.written)['ok']
    text = Path(bridge.window.journal.logger.handlers[0].baseFilename).read_text(encoding='utf-8')
    assert 'Browser request failed for YouTube video <hidden>' in text and video not in text


@pytest.fixture
def windows_sessions(monkeypatch):
    from luxacris import local_shell
    from test_local_shell import FakeControls
    made = []
    monkeypatch.setattr(local_shell, 'SMTC_ENABLED', True)
    def create(hwnd):
        made.append(FakeControls(hwnd))
        return made[-1]
    monkeypatch.setattr(local_shell, 'media_controls', create)
    return made


@pytest.mark.parametrize('private', [False, True])
def test_browser_window_publishes_only_the_current_videos_title(bridge, windows_sessions, private):
    w = bridge.window
    w.journal.select(bridge._source_video() if private else None)
    w.backend.event.emit({'event': 'start-file'})
    w.loaded, w.loading, w.paused = True, False, False
    bridge._event({'event': 'file-loaded'})
    session, = windows_sessions
    w.backend.event.emit({'event': 'property-change', 'name': 'media-title', 'data': 'watch?v=aqz-KE-bpKQ'})
    assert w.title.text() == 'Video'
    assert bridge.state()['mediaTitle'] == ('Private video' if private else 'Video')
    w.backend.event.emit({'event': 'property-change', 'name': 'force-media-title', 'data': ''})
    w.backend.event.emit({'event': 'property-change', 'name': 'metadata/by-key/title', 'data': 'A title about https://'})
    assert w.title.text() == 'A title about https://'
    assert bridge.state()['mediaTitle'] == ('Private video' if private else 'A title about https://')
    # A multipart selection can name the current part explicitly as well as supplying global tags.
    w.backend.event.emit({'event': 'property-change', 'name': 'force-media-title', 'data': 'A title about https://'})
    w.backend.event.emit({'event': 'property-change', 'name': 'metadata/by-key/title', 'data': 'Collection title'})
    assert w.title.text() == 'A title about https://'
    assert bridge.state()['mediaTitle'] == ('Private video' if private else 'A title about https://')
    w.paused = True
    bridge._event({'event': 'property-change', 'name': 'pause', 'data': True})
    bridge.handle({'action': 'release', 'video': bridge._source_video()})
    assert session.calls[-1] == ('close',)
    bridge._event({'event': 'property-change', 'name': 'pause', 'data': True})
    first = 'Private video' if private else 'Video'
    title = 'Private video' if private else 'A title about https://'
    def update(name, state):
        return [('set_title', name), ('set_buttons', False, False), ('set_status', state)]
    assert session.calls == (update(first, 'playing') + [('set_enabled', True)]
                             + ([] if private else update(title, 'playing')) + update(title, 'paused') + [('close',)])
    assert windows_sessions == [session]
    w.backend.event.emit({'event': 'start-file'})
    assert bridge.state()['mediaTitle'] == first


def test_media_keys_from_qt_and_windows_act_once_and_play_replays(bridge, windows_sessions, monkeypatch):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    from luxacris import local_shell
    w = bridge.window
    w.loaded, w.paused = True, False
    actions = []
    monkeypatch.setattr(w, 'request_pause', lambda: actions.append('pause'))
    monkeypatch.setattr(w, 'unpause', lambda: actions.append('play'))
    monkeypatch.setattr(w.backend, 'command', lambda *args: actions.append(args))
    now = [5.0]
    monkeypatch.setattr(local_shell, 'clock', lambda: now[0])
    bridge._event({'event': 'file-loaded'})
    session, = windows_sessions
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_MediaTogglePlayPause, Qt.KeyboardModifier.NoModifier)
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: None))
    assert not bridge.media_filter.eventFilter(w, event)
    assert not actions
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: w))
    session.buttonPressed.emit('pause')
    assert bridge.media_filter.eventFilter(w, event)
    now[0] += 1
    w.display.at_end = True
    monkeypatch.setattr(w, 'page_end', lambda: 'finished')
    assert bridge.media_filter.eventFilter(w, event)
    session.buttonPressed.emit('play')
    assert actions == ['pause', ('seek', 0, 'absolute+exact'), 'play']


def test_only_the_connected_page_can_offer_track_buttons_or_yield_to_an_ad(bridge, windows_sessions):
    w = bridge.window
    video = bridge.page_video = bridge._source_video()
    token = bridge.play_id = 'a' * 32
    w.loaded, w.loading = True, False
    stream = bridge.watcher = io.BytesIO()
    bridge._event({'event': 'file-loaded'})
    assert windows_sessions == []
    request = {'action': 'transport', 'video': video, 'playId': token, 'value': ['previous']}
    for bad in ({'playId': 'b' * 32}, {'video': 'Ab3_dE5-gH7'}, {'value': ['seek']}, {'playId': None}):
        with pytest.raises(ValueError):
            bridge.handle({**request, **bad})
    try:
        assert bridge.handle(request)['ok']
        session, = windows_sessions
        assert ('set_buttons', True, False) in session.calls
        session.buttonPressed.emit('previous')
        session.buttonPressed.emit('next')
        bridge.handle({**request, 'value': ['next']})
        assert ('set_buttons', False, True) in session.calls
        session.buttonPressed.emit('next')
        bridge.handle({**request, 'value': None})
        session.buttonPressed.emit('next')
        assert session.calls[-1] == ('close',)
        assert [json.loads(line) for line in stream.getvalue().splitlines()] == [
            {'video': video, 'playId': token, 'track': button} for button in ('previous', 'next')]
        bridge.handle({**request, 'value': []})
        assert len(windows_sessions) == 2 and ('set_buttons', False, False) in windows_sessions[-1].calls
    finally:
        bridge.watcher = None


def test_media_session_follows_the_page_channel_and_the_detached_window(bridge, windows_sessions, monkeypatch):
    w = bridge.window
    w.loaded, w.loading, w.paused = True, False, False
    video = bridge.page_video = bridge._source_video()
    token = bridge.play_id = 'a' * 32
    client = bridge.watcher = FakeClient(b'')
    client.deleteLater = lambda: None
    bridge._event({'event': 'file-loaded'})
    assert not windows_sessions
    bridge._remove(client)
    assert not windows_sessions and not w.paused
    request = {'action': 'transport', 'video': video, 'playId': token, 'value': ['next']}
    # A claim can arrive before the new watch socket is attached.
    bridge.handle(request)
    session, = windows_sessions
    assert ('set_status', 'playing') in session.calls and not w.paused
    assert ('set_buttons', False, True) not in session.calls
    sent = []
    monkeypatch.setattr(bridge, '_notify_page', sent.append)
    session.buttonPressed.emit('next')
    assert sent == []
    bridge.watcher = client
    bridge.handle({**request, 'value': None})
    assert session.calls[-1] == ('close',)
    bridge.browser_pid = 25
    monkeypatch.setattr(w, 'isVisible', lambda: True)
    bridge.browser_exited(25)
    assert bridge.play_id is None and bridge.watcher is None
    assert ('set_status', 'playing') in windows_sessions[-1].calls
    assert not w.paused


def test_media_session_waits_for_the_open_and_closes_on_renderer_failure(bridge, windows_sessions, tmp_path):
    w = bridge.window
    w.loaded, w.loading = True, False
    bridge.pending_open = {'url': w.source}
    bridge._event({'event': 'file-loaded'})
    assert not windows_sessions
    bridge.pending_open = None
    w.source = str(tmp_path / 'Example.mkv')
    bridge._event({'event': 'file-loaded'})
    session, = windows_sessions
    assert ('set_title', 'Example') in session.calls
    w.backend.failed = True
    bridge._error('The video renderer stopped.')
    assert session.calls[-1] == ('close',)


def test_media_session_removes_the_window_key_filter_on_close(bridge, windows_sessions, monkeypatch):
    from PySide6.QtWidgets import QApplication
    w = bridge.window
    w.loaded, w.loading = True, False
    bridge._event({'event': 'file-loaded'})
    installed = bridge.media_filter
    app = QApplication.instance()
    removed = []
    remove = app.removeEventFilter
    def track(obj):
        removed.append(obj)
        remove(obj)
    monkeypatch.setattr(app, 'removeEventFilter', track)
    bridge.close()
    assert installed in removed and bridge.media_filter is None


def test_media_session_failure_lasts_only_for_the_windows_turn(bridge, windows_sessions, monkeypatch, caplog):
    from luxacris import local_shell
    w = bridge.window
    w.loaded, w.loading = True, False
    video = bridge.page_video = bridge._source_video()
    bridge.watcher = FakeClient(b'')
    token = bridge.play_id = 'a' * 32
    request = {'action': 'transport', 'video': video, 'playId': token, 'value': []}
    factory = local_shell.media_controls
    def refused(hwnd):
        raise OSError('refused')
    monkeypatch.setattr(local_shell, 'media_controls', refused)
    monkeypatch.setattr(w.message_banner, 'show_message', lambda *args: pytest.fail(str(args)))
    bridge.handle(request)
    assert 'Windows media controls unavailable' in caplog.text
    monkeypatch.setattr(local_shell, 'media_controls', factory)
    bridge._sync_transport()
    assert not windows_sessions
    assert bridge.handle({**request, 'value': None})['ok']
    assert bridge.handle(request)['ok'] and len(windows_sessions) == 1


def test_checked_settings_disable_the_browser_window_media_session(bridge, windows_sessions, monkeypatch, tmp_path):
    monkeypatch.setenv('LUXACRIS_TEST_SETTINGS_DIR', str(tmp_path))
    bridge.window.loaded, bridge.window.loading = True, False
    bridge._event({'event': 'file-loaded'})
    assert not bridge.state()['mediaControls'] and not windows_sessions


@pytest.mark.integration
def test_split_youtube_edl_title_reaches_the_player_and_both_sessions(tmp_path, monkeypatch, windows_sessions):
    import wave
    from PySide6.QtCore import QSettings
    from conftest import background_window, styled_app
    from luxacris.app import PlayerWindow
    from luxacris.browser_bridge import BrowserBridge
    from test_player import make_clip, wait_until

    clip, audio = tmp_path / 'video.y4m', tmp_path / 'audio.wav'
    make_clip(clip)
    with wave.open(str(audio), 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', ''))
        wav.writeframes(bytes(16000 * 12))

    def field(value):
        return f'%{len(value.encode("utf-8"))}%{value}'

    title = 'Sample title'
    edl = ('edl://!new_stream;!no_clip;!no_chapters;' + field(clip.as_posix())
           + ';!new_stream;!no_clip;!no_chapters;' + field(audio.as_posix())
           + ';!global_tags,title=' + field(title))
    video = 'aqz-KE-bpKQ'
    url = 'https://www.youtube.com/watch?v=' + video
    arguments = PlayerWindow.mpv_arguments
    monkeypatch.setattr(PlayerWindow, 'mpv_arguments', lambda self: [*arguments(self), '--ao=null'])
    app = styled_app()
    settings = QSettings(str(tmp_path / 'browser.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', False)
    w = PlayerWindow(settings=settings)
    background_window(w)
    bridge = w.browser_bridge = BrowserBridge(w, name=f'luxacris-title-{id(w)}')
    backend = w.backend
    command = backend.command
    selected = []
    def load_fixture(*args):
        if args[:2] == ('loadfile', url):
            selected.append(args[4]['ytdl-format'])
            return command('loadfile', edl, *args[2:])
        return command(*args)
    monkeypatch.setattr(backend, 'command', load_fixture)
    try:
        wait_until(app, lambda: backend.connected)
        bridge.handle({'action':'open', 'url':url, 'paused':True, 'history':'auto',
                       'mode':'detached', 'muted':True})
        claim = {'action':'transport', 'playId':bridge.play_id, 'video':video}
        bridge.handle({**claim, 'value':[]})
        wait_until(app, lambda: w.loaded and w.title.text() == title, timeout=20)
        assert selected and not w.source_titles.get('force-media-title')
        assert w.source_titles['metadata/by-key/title'] == title
        assert ('set_title', title) in windows_sessions[-1].calls
        bridge.handle({**claim, 'value':None})
        assert windows_sessions[-1].calls[-1] == ('close',)
        assert bridge.state()['mediaTitle'] == w.title.text()
    finally:
        w.close()
        app.processEvents()


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows native host process')
def test_disappearing_native_host_pauses_borrowed_playback_and_a_new_watch_continues_it(bridge, windows_sessions, monkeypatch):
    from luxacris.browser_bridge import BrowserWatch
    from unittest.mock import Mock
    w = bridge.window
    w.loaded, w.loading, w.paused = True, False, False
    token = bridge.play_id = 'a' * 32
    bridge.page_video = bridge._source_video()
    writes = []
    monkeypatch.setattr(w.backend, 'set', lambda name, value: writes.append((name, value)))
    starts = []
    def monitor(pid, exited):
        starts.append(pid)
        return Mock()
    monkeypatch.setattr(BrowserWatch, 'start', monitor)
    def watch(pid):
        message = {'action':'watch', 'playId':token, 'hostPid':pid}
        socket = FakeClient((json.dumps(message) + '\n').encode())
        bridge.clients[socket] = bytearray()
        bridge._read(socket)
        return socket
    first = watch(21)
    assert starts == [21]
    bridge.host_gone.emit(22)
    assert not writes
    bridge.host_gone.emit(21)
    assert writes == [('pause', True)] and not w.viewer_paused
    w.paused = True  # mpv acknowledges the hold
    watch(22)
    assert starts == [21, 22] and writes[-1] == ('pause', False)
    first.deleteLater = lambda: None
    bridge._remove(first)
    assert bridge.host_pid == 22
    # A pause chosen by the viewer belongs to the viewer through a host replacement.
    w.paused, w._pause_request = True, None
    writes.clear()
    bridge.host_exited(22)
    watch(23)
    assert not writes


@pytest.mark.parametrize('resume', ['window play', 'toggle key', 'browser exits', 'already paused'])
def test_window_media_controls_after_the_publishing_host_exits(bridge, windows_sessions, monkeypatch, resume):
    w = bridge.window
    w.loaded, w.loading, w.paused = True, False, resume == 'already paused'
    bridge.page_video = bridge._source_video()
    bridge.play_id, bridge.host_pid, bridge.browser_pid = 'a' * 32, 21, 25
    bridge.overlay.mode = 'detached'
    monkeypatch.setattr(w, 'isVisible', lambda: True)
    writes = []
    monkeypatch.setattr(w.backend, 'set', lambda name, value: writes.append((name, value)))
    bridge.host_exited(21)
    session, = windows_sessions
    assert ('set_status', 'paused') in session.calls and ('set_buttons', False, False) in session.calls
    if resume == 'already paused':
        assert not writes
        return
    assert writes == [('pause', True)]
    w.paused = True
    if resume == 'browser exits':
        bridge.browser_exited(25)
    elif resume == 'toggle key':
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication
        monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: w))
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_MediaTogglePlayPause, Qt.KeyboardModifier.NoModifier)
        assert bridge.media_filter.eventFilter(w, event)
    else:
        session.buttonPressed.emit('play')
    assert writes[-1] == ('pause', False)
    w.paused = False
    bridge._event({'event': 'property-change', 'name': 'pause', 'data': False})
    assert windows_sessions == [session] and ('set_status', 'playing') in session.calls


def test_native_track_buttons_expire_with_their_notification_socket(bridge, windows_sessions):
    w = bridge.window
    w.loaded, w.loading = True, False
    bridge.page_video = bridge._source_video()
    bridge.play_id = 'a' * 32
    client = bridge.watcher = FakeClient(b'')
    client.deleteLater = lambda: None
    bridge.handle({'action':'transport', 'video':bridge.page_video, 'playId':bridge.play_id, 'value':['next']})
    session, = windows_sessions
    assert ('set_buttons', False, True) in session.calls
    bridge._remove(client)
    assert bridge.state()['mediaButtons'] == []
    assert ('set_buttons', False, False) in session.calls
