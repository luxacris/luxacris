# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import pytest
from yt_dlp.cookies import YoutubeDLCookieJar

from luxacris import signin
from luxacris.browser_protocol import validate
from luxacris.config import YTDL_RAW_OPTIONS, ytdl_raw_options

ACCOUNT = [{"name": "SAPISID", "value": "abc/DEF-123", "domain": ".youtube.com", "path": "/",
            "secure": True, "expires": 2000000000},
           {"name": "PREF", "value": "f6=40000000&hl=en", "domain": ".youtube.com", "path": "/",
            "secure": False, "expires": 0},
           {"name": "VISITOR_INFO1_LIVE", "value": "x y", "domain": "www.youtube.com", "path": "/",
            "secure": True, "expires": 1900000000}]


def test_cookie_file_is_read_by_yt_dlp(tmp_path):
    path = signin.write(signin.validate(ACCOUNT), tmp_path)
    jar = YoutubeDLCookieJar(str(path))
    jar.load(ignore_discard=True, ignore_expires=True)
    cookies = {c.name: c for c in jar}
    assert set(cookies) == {"SAPISID", "PREF", "VISITOR_INFO1_LIVE"}
    assert cookies["SAPISID"].value == "abc/DEF-123" and cookies["SAPISID"].secure
    assert cookies["SAPISID"].domain == ".youtube.com" and cookies["VISITOR_INFO1_LIVE"].domain == "www.youtube.com"
    assert cookies["VISITOR_INFO1_LIVE"].value == "x y"
    signin.remove(path)
    assert not path.exists()
    signin.remove(path)  # already gone: no error


@pytest.mark.parametrize("change", [
    {"domain": ".google.com"}, {"domain": "youtube.com.evil.test"}, {"domain": ".evil-youtube.com"},
    {"value": "a\tb"}, {"value": "a\nPREF\tx"}, {"value": "x" * 4097}, {"name": "a b"}, {"name": ""},
    {"path": "no-slash"}, {"path": "/\t"}, {"secure": "yes"}, {"expires": -1}, {"expires": True}, {"expires": 1.5}])
def test_only_well_formed_youtube_cookies_are_accepted(change):
    # A cookie the file cannot carry safely is left out; the others still sign in.
    assert signin.validate([{**ACCOUNT[0], **change}]) is None
    kept = signin.validate([{**ACCOUNT[0], **change}, ACCOUNT[1], "junk"])
    assert kept == [ACCOUNT[1]]


def test_cookie_lists_are_bounded_and_signed_out_is_none():
    assert signin.validate(None) is None
    for bad in ([], "SAPISID=1", [ACCOUNT[0]] * (signin.MAX_COOKIES + 1)):
        with pytest.raises(ValueError):
            signin.validate(bad)
    assert signin.validate(["SAPISID"]) is None
    assert signin.signed_in(signin.validate(ACCOUNT))
    assert not signin.signed_in(signin.validate([ACCOUNT[1]]))  # visitor cookies only: not signed in


def test_browser_protocol_carries_sign_in_only_through_validation():
    opened = validate({"action": "open", "url": "https://youtu.be/aqz-KE-bpKQ", "cookies": ACCOUNT})
    assert [c["name"] for c in opened["cookies"]] == ["SAPISID", "PREF", "VISITOR_INFO1_LIVE"]
    assert validate({"action": "open", "url": "https://youtu.be/aqz-KE-bpKQ"})["cookies"] is None
    assert validate({"action": "signin", "video": "aqz-KE-bpKQ", "value": None})["value"] is None
    assert validate({"action": "signin", "video": "aqz-KE-bpKQ", "value": ACCOUNT})["value"][0]["name"] == "SAPISID"
    other = {**ACCOUNT[0], "domain": ".google.com"}
    for unusable in ([other], [ACCOUNT[1]]):  # discarded cookie, or only a visitor cookie
        with pytest.raises(ValueError, match="Expected YouTube sign-in cookies"):
            validate({"action": "signin", "video": "aqz-KE-bpKQ", "value": unusable})
    assert [c["name"] for c in validate({"action": "open", "url": "https://youtu.be/aqz-KE-bpKQ",
                                         "cookies": [other, *ACCOUNT]})["cookies"]] == ["SAPISID", "PREF", "VISITOR_INFO1_LIVE"]


def test_ytdl_options_quote_the_cookie_path():
    from types import SimpleNamespace
    clean = f"{YTDL_RAW_OPTIONS},ignore-config=,no-plugin-dirs=,no-update="
    assert ytdl_raw_options(None) == clean
    path = r"C:\Users\A, B\Temp\LuxAcris\youtube-signin-1.txt"
    handed = SimpleNamespace(origin='page', file=path, browser='')       # player_source.OpenSignin's fields
    assert ytdl_raw_options(handed) == f"{clean},no-cookies-from-browser=,cookies=%{len(path)}%{path}"
    unicode = r"C:\Users\Иван\x.txt"
    assert f"cookies=%{len(unicode.encode('utf-8'))}%" in ytdl_raw_options(SimpleNamespace(origin='page',
                                                                                           file=unicode, browser=''))


def test_each_write_is_a_new_file_and_prune_knows_its_player(tmp_path, monkeypatch):
    """A new file per write (a yt-dlp holding the last one is never in the way); prune removes a
    file whose process id another program runs now, and keeps this player's."""
    import os
    first = signin.write(signin.validate(ACCOUNT), tmp_path)
    second = signin.write(signin.validate(ACCOUNT), tmp_path)
    assert first != second and first.exists() and second.exists()
    reused = tmp_path / "youtube-signin-4242-1.txt"
    reused.write_text("x")
    from luxacris import child_jobs
    monkeypatch.setattr(signin, "_running", lambda pid: True)
    monkeypatch.setattr(child_jobs, "program", lambda pid: "C:/Player/player.exe" if pid == os.getpid()
                        else "C:/Windows/System32/svchost.exe")
    signin.prune(tmp_path)
    assert not reused.exists() and first.exists() and second.exists()


def test_python_and_pythonw_are_one_player(monkeypatch):
    """A player started with pythonw.exe and one with python.exe keep each other's live files."""
    import os
    from luxacris import child_jobs
    monkeypatch.setattr(child_jobs, "program", lambda pid: "C:/Python312/python.exe" if pid == os.getpid()
                        else "C:/Python312/pythonw.exe" if pid == 4244 else "C:/Other/pythonw.exe")
    assert child_jobs.same_program(4244) and not child_jobs.same_program(4248)
    monkeypatch.setattr(child_jobs, "program", lambda pid: "C:/venv/python3.12.exe" if pid == os.getpid()
                        else "C:/venv/pythonw3.12.exe" if pid == 4244 else "C:/venv/pythonw3.11.exe")
    assert child_jobs.same_program(4244) and not child_jobs.same_program(4248)


def test_prune_removes_files_of_players_that_are_gone(tmp_path):
    import os
    import subprocess
    import sys
    # A process that has exited: its id is (almost certainly) not reused at once.
    gone = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True, check=True,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.strip()
    crashed, own = tmp_path / f"youtube-signin-{gone}-1.txt", tmp_path / f"youtube-signin-{os.getpid()}-2.txt"
    crashed_tmp = tmp_path / f"youtube-signin-{gone}.tmp"
    old, fresh, other = (tmp_path / "youtube-signin-x.txt", tmp_path / "youtube-signin-y.txt", tmp_path / "keep.glsl")
    for path in (crashed, crashed_tmp, own, old, fresh, other):
        path.write_text("x")
    for path in (own, old, other):
        os.utime(path, (0, 0))       # age alone never removes a running player's file
    signin.prune(tmp_path)
    assert not crashed.exists() and not crashed_tmp.exists() and not old.exists()
    assert own.exists() and fresh.exists() and other.exists()
