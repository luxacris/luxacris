# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/locked_run.py: a browser in front counts as a video player only while Windows
reports a playing media session for it, or one of our players plays on its monitor (Lux Acris for
the browser). The media-session query and the desktop's windows are stubbed here."""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

from job_children import orphan_job, pid_text

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "locked_run.py"

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="locked_run.py drives Win32")


@pytest.fixture
def lr(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("locked_run_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # The machine's lock is never a test's: its queue holds the real waiters' tickets, and a test's declarations
    # would land there. The default lock is the test's own, apart from tmp_path (the tests' "another lock").
    machine = tmp_path_factory.mktemp("machine")
    module.DEFAULT_LOCK = str(machine / "gpu-bench.lock")
    module.LOCK = Path(module.DEFAULT_LOCK)
    # A process without a lock switch waits for the default lock: the test's own folder, as this one's.
    module.user_lock_dir = lambda env=None: machine
    # The machine's real display-driver resets never steer a test; the reset tests use the real reader.
    module.real_last_gpu_reset = module.last_gpu_reset
    module.last_gpu_reset = lambda max_age=None: 0
    # Nor do the machine's real windows: player_on_screen looks at every window on every monitor.
    module.real_windows = module._windows
    module._windows = lambda: []
    module._monitor_rects = lambda: [(0, 0, 3840, 2160), (3840, 0, 7680, 2160)]   # MONITOR and one to its right
    module._child_area = lambda hwnd: 1
    module._minimized = lambda hwnd: False
    return module


def front(lr, monkeypatch, exe, title="", sessions=(), fullscreen=False):
    """Make `exe` with `title` the foreground window and stub the media-session query."""
    monkeypatch.setattr(lr.psutil, "Process", lambda pid: type("P", (), {"name": lambda self: exe})())
    monkeypatch.setattr(lr, "_titles", lambda pid: [title])
    monkeypatch.setattr(lr.u32, "GetWindowTextW", lambda hwnd, buf, n: setattr(buf, "value", title) or len(title))
    monkeypatch.setattr(lr, "media_sessions", lambda max_age=3.0: None if sessions is None else list(sessions))
    monkeypatch.setattr(lr, "_fullscreen", lambda hwnd: fullscreen)
    monkeypatch.setattr(lr, "_app_model_id", lambda pid: "")       # no packaged app (never a real process's)
    screen(lr, monkeypatch, [])                     # no player window on screen (never the real desktop)


MONITOR = (0, 0, 3840, 2160)
OFF = (-10000, -10000, -10000 + 1280, -10000 + 720)          # where tests and benchmarks park their windows


def screen(lr, monkeypatch, windows, children=None, cmdlines=None, mpv=None, monitor=MONITOR, areas=None):
    """Stub the desktop: the top-level windows that show something ([lr.Win]), the (child window, pid)
    pairs inside each, process command lines, and what each mpv IPC pipe answers (None: unreadable)."""
    children, cmdlines, mpv = children or {}, cmdlines or {}, mpv or {}
    queries = []
    monkeypatch.setattr(lr, "_monitor_rect", lambda hwnd: monitor)
    monkeypatch.setattr(lr, "_windows", lambda: list(windows))
    monkeypatch.setattr(lr, "_window_pids", lambda hwnd: set(children.get(hwnd, ())))
    monkeypatch.setattr(lr, "_cmdline", lambda pid: cmdlines.get(pid, ""))
    monkeypatch.setattr(lr, "_mpv_query", lambda pipe, timeout=None: queries.append(pipe) or mpv.get(pipe))
    monkeypatch.setattr(lr, "_child_area", lambda hwnd: (areas or {}).get(hwnd, 1))
    for cache in (lr._EXE_CACHE, lr._IPC_PIPE_CACHE, lr._IPC_CACHE):
        cache.clear()
    return queries


@pytest.mark.parametrize("exe, app", [("msedge.exe", "MSEdge"), ("chrome.exe", "Chrome"),
                                      ("firefox.exe", "308046B0AF4A39CB"), ("brave.exe", "Brave")])
def test_a_browser_playing_media_counts_as_a_player(lr, monkeypatch, exe, app):
    front(lr, monkeypatch, exe, "Some page", sessions=[(app, "Playing")])
    assert lr.player_in_front()


def test_a_film_page_that_plays_nothing_does_not_count(lr, monkeypatch):
    front(lr, monkeypatch, "msedge.exe", "An Example Film - Wikipedia",
          sessions=[("MSEdge", "Paused")])
    assert not lr.player_in_front()


def test_another_app_playing_does_not_make_the_browser_a_player(lr, monkeypatch):
    front(lr, monkeypatch, "msedge.exe", "Docs", sessions=[("Spotify.exe", "Playing")])
    assert not lr.player_in_front()


def test_a_media_session_of_a_browser_that_is_not_in_front_does_not_count(lr, monkeypatch):
    front(lr, monkeypatch, "Code.exe", "editor", sessions=[("MSEdge", "Playing")])
    assert not lr.player_in_front()


@pytest.mark.parametrize("fullscreen", [True, False])
def test_without_the_media_session_api_only_a_fullscreen_browser_counts(lr, monkeypatch, fullscreen):
    front(lr, monkeypatch, "chrome.exe", "Watch", sessions=None, fullscreen=fullscreen)
    assert lr.player_in_front() is fullscreen


def test_players_and_video_titles_still_count(lr, monkeypatch):
    front(lr, monkeypatch, "potplayermini64.exe", "x", sessions=[])
    assert lr.player_in_front()
    front(lr, monkeypatch, "SomeViewer.exe", "film.mkv", sessions=[])
    assert lr.player_in_front()


@pytest.mark.parametrize("title", ["Lux Acris", "Lux Acris for the browser", "film.mkv"])
def test_an_explorer_folder_named_like_a_player_or_video_does_not_count(lr, monkeypatch, title):
    """Explorer titles its windows after folders (Pictures\\Lux Acris): never a player."""
    front(lr, monkeypatch, "explorer.exe", title, sessions=[])
    assert not lr.player_in_front()


def test_the_media_session_query_is_cached(lr, monkeypatch):
    calls = []

    def run(*a, **k):
        calls.append(1)
        return type("R", (), {"stdout": "MSEdge|Playing\nok\n"})()
    monkeypatch.setattr(lr.subprocess, "run", run)
    assert lr.media_sessions() == [("MSEdge", "Playing")]
    assert lr.media_sessions() == [("MSEdge", "Playing")]
    assert len(calls) == 1


def test_an_unreadable_media_session_api_reads_as_none(lr, monkeypatch):
    monkeypatch.setattr(lr.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": "error\n"})())
    assert lr.media_sessions() is None


class FakeProc:
    """A process that only counts suspend and resume calls."""

    def __init__(self):
        self.suspends = self.resumes = 0

    def suspend(self):
        self.suspends += 1

    def resume(self):
        self.resumes += 1


class Polls:
    """Counts run()'s polls (one player_in_front call each, installed here): the tests steer the
    player and the process tree by poll number, not by windows of wall-clock time, which a loop
    starved at full CPU load can miss. The job (`cmd`) runs until the pause has been resumed: the
    resume creates a file it waits for (60 s at most), so it never ends before the resume poll."""
    def __init__(self, lr, monkeypatch, tmp_path, playing=()):
        self.n, self.playing, resumed = 0, playing, tmp_path / 'resumed'
        real = lr._set_suspended

        def set_suspended(procs, suspend):
            real(procs, suspend)
            if not suspend:
                resumed.touch()
        monkeypatch.setattr(lr, "_set_suspended", set_suspended)
        monkeypatch.setattr(lr, "player_in_front", self.player_in_front)
        self.cmd = [sys.executable, "-c", "import os, time\nt = time.monotonic()\n"
                    f"while not os.path.exists({str(resumed)!r}) and time.monotonic() - t < 60:\n"
                    "    time.sleep(0.01)\n"]

    def player_in_front(self):
        self.n += 1
        return self.n in self.playing


def test_a_process_started_during_a_pause_is_suspended_once_and_resumed(lr, monkeypatch, tmp_path):
    """NtSuspendProcess counts: a process suspended on every poll of a pause would stay
    frozen after the single resume, and the job would hang."""
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "RESUME_AFTER", 0.2)
    late, polls = FakeProc(), Polls(lr, monkeypatch, tmp_path, range(6, 20))
    real_tree = lr._tree
    # the fake child shows up in the tree once the pause has begun (a CreateProcess in flight)
    monkeypatch.setattr(lr, "_tree", lambda root: real_tree(root) + ([late] if polls.n >= 9 else []))
    assert lr.run(polls.cmd, "test") == 0
    assert (late.suspends, late.resumes) == (1, 1)


def test_the_resume_resumes_exactly_the_processes_the_pause_suspended(lr, monkeypatch, tmp_path):
    """A process that appears after the player left, before the resume, was never suspended by
    this pause (it may be another guard's): it is not resumed."""
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "RESUME_AFTER", 0.2)
    during, after, polls = FakeProc(), FakeProc(), Polls(lr, monkeypatch, tmp_path, range(6, 20))
    real_tree = lr._tree
    monkeypatch.setattr(lr, "_tree", lambda root: real_tree(root) + [during] + ([after] if polls.n >= 20 else []))
    assert lr.run(polls.cmd, "test") == 0
    assert (during.suspends, during.resumes) == (1, 1)
    assert (after.suspends, after.resumes) == (0, 0)


def test_release_removes_only_a_lock_this_process_owns(lr, monkeypatch, tmp_path):
    import os
    lock = tmp_path / "gpu-bench.lock"
    monkeypatch.setattr(lr, "LOCK", lock)
    lock.mkdir()
    (lock / "owner.txt").write_text("other-job pid 999999 since 2026-10-03 12:00:00\n")
    lr.release()
    assert (lock / "owner.txt").exists(), "another job's lock was removed"
    (lock / "owner.txt").write_text(f"test pid {os.getpid()} since 2026-10-03 12:00:00\n")
    lr.release()
    assert not lock.exists()


def test_release_leaves_a_lock_without_a_readable_owner_alone(lr, monkeypatch, tmp_path):
    """owner.txt missing (someone else's lock being written): retried briefly, then left."""
    import os
    lock = tmp_path / "gpu-bench.lock"
    monkeypatch.setattr(lr, "LOCK", lock)
    lock.mkdir()
    lr.release(tries=3, wait=0.01)
    assert lock.exists()
    # an undecodable owner file is read with replacement characters, never an exception
    (lock / "owner.txt").write_bytes(b"\xff\xfe bad pid " + str(os.getpid()).encode() + b" since x\n")
    lr.release()
    assert not lock.exists()


def test_the_lock_follows_luxacris_gpu_lock_and_records_an_epoch(monkeypatch, tmp_path):
    import re
    import time
    monkeypatch.setenv("LUXACRIS_GPU_LOCK", str(tmp_path / "elsewhere.lock"))
    spec = importlib.util.spec_from_file_location("locked_run_env", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.LOCK == tmp_path / "elsewhere.lock"
    line = module.owner_line("job")
    epoch = int(re.search(r"epoch (\d+)", line).group(1))
    assert line.startswith("job pid ") and abs(epoch - time.time()) < 5


def _fresh(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_locks_are_found_by_their_switch_then_the_lock_folder_then_the_users_folder(monkeypatch, tmp_path):
    """One owner (lock_path), in order: LUXACRIS_GPU_LOCK / LUXACRIS_TESTS_LOCK, LUXACRIS_LOCK_DIR, then
    %LOCALAPPDATA%\\LuxAcris\\locks, made when used; no path of a particular machine."""
    for name in ("LUXACRIS_GPU_LOCK", "LUXACRIS_TESTS_LOCK", "LUXACRIS_LOCK_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    module = _fresh("locked_run_user")
    user = tmp_path / "local" / "LuxAcris" / "locks"
    assert module.LOCK == user / "gpu-bench.lock" and Path(module.DEFAULT_LOCK) == module.LOCK
    assert not user.exists()                    # not on import: a script that only asks player_in_front writes nothing
    assert module.try_take("job") and user.is_dir()                 # made when first used
    assert module.release() is None and not module.LOCK.exists()
    assert module.write_ticket(module.make_ticket("job", "probe", "locked_run", 1, 0.0, 0.0, 0.0))
    assert module.lock_path("tests") == user / "test-suite.lock"
    monkeypatch.setenv("LUXACRIS_LOCK_DIR", str(tmp_path / "shared"))
    module = _fresh("locked_run_dir")
    assert module.LOCK == tmp_path / "shared" / "gpu-bench.lock" == Path(module.DEFAULT_LOCK)
    assert module.lock_path("tests") == tmp_path / "shared" / "test-suite.lock"
    monkeypatch.setenv("LUXACRIS_TESTS_LOCK", str(tmp_path / "t.lock"))
    monkeypatch.setenv("LUXACRIS_GPU_LOCK", str(tmp_path / "g.lock"))
    module = _fresh("locked_run_own")
    assert module.LOCK == tmp_path / "g.lock" and module.lock_path("tests") == tmp_path / "t.lock"
    assert Path(module.DEFAULT_LOCK) == tmp_path / "shared" / "gpu-bench.lock"    # the lock without its switch
    # another process's lock, by its own environment (any case, as psutil reads it)
    assert module.lock_path("gpu", {"luxacris_lock_dir": str(tmp_path / "x")}) == tmp_path / "x" / "gpu-bench.lock"
    assert module.lock_path("gpu", {"LOCALAPPDATA": str(tmp_path / "other")}) == (
        tmp_path / "other" / "LuxAcris" / "locks" / "gpu-bench.lock")


def test_a_redirected_users_lock_folder_is_said(monkeypatch, tmp_path, capsys):
    """A Microsoft Store Python sees %LOCALAPPDATA% in its package's LocalCache: its locks are not the other
    Pythons', so it says so (once) and names the switch that joins them; LUXACRIS_LOCK_DIR's folder is the
    setter's choice and is never questioned."""
    for name in ("LUXACRIS_GPU_LOCK", "LUXACRIS_TESTS_LOCK", "LUXACRIS_LOCK_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    module = _fresh("locked_run_redirect")
    capsys.readouterr()
    assert module.lock_path("gpu", create=True) == tmp_path / "local" / "LuxAcris" / "locks" / "gpu-bench.lock"
    assert capsys.readouterr().err == ""                            # not redirected
    store = tmp_path / "Packages" / "PythonSoftwareFoundation.Python.3.12_x" / "LocalCache" / "Local"
    monkeypatch.setattr(module.os.path, "realpath", lambda p: str(store / "LuxAcris" / "locks"))
    module.lock_path("gpu", create=True)
    module.lock_path("tests", create=True)
    err = capsys.readouterr().err
    assert err.count("is redirected to") == 1 and "LUXACRIS_LOCK_DIR" in err and str(store) in err, err
    monkeypatch.setenv("LUXACRIS_LOCK_DIR", str(tmp_path / "shared"))
    module._WARNED.clear()
    module.lock_path("gpu", create=True)
    assert capsys.readouterr().err == ""


def test_test_tiers_and_gpulock_take_the_locks_from_locked_run():
    """Neither names a folder of its own: both take locked_run's answer."""
    scripts = SCRIPT.parent
    for name in ("test_tiers.py", "jobs/gpulock.py"):
        text = (scripts / name).read_text(encoding="utf-8")
        assert ".lock'" not in text and "LUXACRIS_GPU_LOCK')" not in text and "LUXACRIS_TESTS_LOCK')" not in text, name
    assert "lock_path('tests'" in (scripts / "test_tiers.py").read_text(encoding="utf-8")
    assert "_locked_run().LOCK" in (scripts / "jobs/gpulock.py").read_text(encoding="utf-8")


def test_a_lock_being_deleted_is_busy_and_a_failed_owner_write_removes_the_lock(lr, monkeypatch, tmp_path):
    import pathlib
    lock = tmp_path / "gpu-bench.lock"

    class Deleting(type(lock)):
        def mkdir(self, *a, **k):
            raise PermissionError(5, "Access is denied")
    assert lr.try_take("x", Deleting(lock)) is False

    def full(self, *a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(pathlib.Path, "write_text", full)
    with pytest.raises(OSError):
        lr.try_take("x", lock)
    assert not lock.exists()


def test_of_two_waiters_only_one_clears_a_stale_lock_and_no_new_lock_is_removed(lr, tmp_path):
    """Both judged the dead owner's lock stale. Before: both cleared it, and the second removed the
    lock the first had just taken, so both ran. Now the claim is a claim file created exclusively in
    the lock, plus a second look."""
    import os
    import threading
    import time
    lock = tmp_path / "gpu-bench.lock"
    lock.mkdir()
    (lock / "owner.txt").write_text("dead pid 999999 since 2026-10-03 12:00:00\n")
    t = time.time() - 600
    os.utime(lock, (t, t))
    seen, mtime = lr.read_owner(lock), lr._mtime(lock)
    start, results = threading.Barrier(8), []

    def waiter():
        start.wait()
        cleared = lr.claim_stale(lock, seen, mtime)
        results.append((cleared, lr.try_take("waiter", lock)))
    threads = [threading.Thread(target=waiter) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)
    assert sum(c for c, _ in results) == 1 and sum(t for _, t in results) == 1
    assert lr.read_owner(lock).startswith("waiter pid ")
    # a late waiter still holding the old judgement removes nothing
    assert not lr.claim_stale(lock, seen, mtime) and lock.exists()
    assert not (lock / "claim").exists()


def test_a_file_at_the_lock_path_is_no_ones_lock_and_is_removed_after_a_minute(lr, tmp_path, capsys):
    """A probe's open(lock, 'a') can leave an empty FILE at the lock path. No claim can be made inside a
    file and busy() stayed True: every GPU job would have waited for ever. A lock is a directory; a file there is
    removed once NOT_A_LOCK_AFTER old, said on stderr, and --status calls it what it is."""
    import time
    lock = tmp_path / "gpu-bench.lock"
    lock.write_bytes(b"")
    assert lr.not_a_lock(lock) and not lr.try_take("probe", lock)
    assert not lr.clear_not_a_lock(lock)                                # a fresh file: not yet
    assert "a file, not a lock" in "\n".join(lr.status(lock))
    old = time.time() - lr.NOT_A_LOCK_AFTER - 5
    os.utime(lock, (old, old))
    assert not lr.claim_stale(lock, None, old + 1)                      # judged on another state: kept
    assert lr.claim_stale(lock, None, lr._mtime(lock)) and not lock.exists()
    assert "a file, not a lock" in capsys.readouterr().err
    assert lr.try_take("probe", lock) and lock.is_dir()
    assert not lr.not_a_lock(lock) and not lr.clear_not_a_lock(lock) and lock.is_dir()   # a real lock: never


def test_gpulock_judges_a_file_at_the_lock_path_stale_and_not_busy(lr, tmp_path, monkeypatch):
    import time
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    from jobs import gpulock as G
    monkeypatch.setattr(G, "_locked_run", lambda: lr)
    lock = tmp_path / "gpu-bench.lock"
    lock.write_bytes(b"")
    assert G.stale(lock) == "" and G.busy(lock)                          # fresh: a writer may still be at it
    old = time.time() - lr.NOT_A_LOCK_AFTER - 5
    os.utime(lock, (old, old))
    assert G.stale(lock).startswith("a file, not a lock")
    assert G.claim_stale(lock, G.read(lock), G.mtime(lock)) and not lock.exists()
    lock.write_bytes(b"")
    os.utime(lock, (old, old))
    assert not G.busy(lock) and not lock.exists()


def test_a_link_at_the_lock_path_is_never_removed_as_a_file(lr, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    lock = tmp_path / "gpu-bench.lock"
    try:
        os.symlink(target, lock, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks cannot be made here")
    assert not lr.not_a_lock(lock) and not lr.clear_not_a_lock(lock, now=4e9) and lock.is_symlink()
    (target / "result.json").write_text("kept")
    assert lr.foreign(lock) == "a link or a junction"
    assert not lr.claim_stale(lock, None, lr._mtime(lock)) and not lr.remove_lock(lock)
    assert lock.is_symlink() and (target / "result.json").read_text() == "kept"


def test_a_stale_lock_that_did_not_all_go_is_no_clear(lr, tmp_path, monkeypatch):
    """claim_stale said True (cleared) whether or not remove_lock deleted the lock, so a waiter looked again at once,
    without its poll, and said it cleared the lock in a loop while the folder stayed. True only when it went."""
    lock = tmp_path / "gpu.lock"
    lock.mkdir()
    (lock / "owner.txt").write_text("gone pid 1 since 2026-01-01 00:00:00\n")
    with monkeypatch.context() as m:
        m.setattr(lr, "remove_lock", lambda lock, last=None, **k: False)
        assert lr.claim_stale(lock, lr.read_owner(lock), lr._mtime(lock)) is False and lock.exists()
    (lock / "claim").unlink()
    assert lr.claim_stale(lock, lr.read_owner(lock), lr._mtime(lock)) is True and not lock.exists()


def test_not_a_lock_names_the_switch_of_its_lock(lr, tmp_path, monkeypatch):
    """The message named LUXACRIS_GPU_LOCK for any lock, the test-suite lock (test_tiers.py) too."""
    monkeypatch.setenv("LUXACRIS_GPU_LOCK", str(tmp_path / "gpu.lock"))
    monkeypatch.setenv("LUXACRIS_TESTS_LOCK", str(tmp_path / "tests.lock"))
    said = str(lr.NotALock(tmp_path / "tests.lock", "a folder holding x"))
    assert "is no lock (a folder holding x)" in said and "check LUXACRIS_TESTS_LOCK and LUXACRIS_LOCK_DIR" in said
    assert "check LUXACRIS_GPU_LOCK and LUXACRIS_LOCK_DIR" in str(lr.NotALock(tmp_path / "gpu.lock", "x"))
    assert "check LUXACRIS_GPU_LOCK or LUXACRIS_TESTS_LOCK and" in str(lr.NotALock(tmp_path / "other", "x"))
    many = tmp_path / "many"
    many.mkdir()
    for name in "abcdef":
        (many / name).write_text("kept")
    assert lr.foreign(many) == "a folder holding a, b, c and more"


def test_a_folder_that_is_no_lock_is_never_cleared_and_stops_a_taker(lr, tmp_path, monkeypatch, capsys):
    """A lock switch naming a data folder by mistake: a lock without a readable owner is cleared after 30 min, and
    clearing would delete the folder's top-level files. A link, a junction or a folder holding anything but owner.txt and
    the claim is no lock: claim_stale and remove_lock leave it, a taker stops (NotALock: locked_run exits 1 with
    the reason), and --status says what it is."""
    import subprocess
    import time
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    monkeypatch.setattr(lr, "_older_waiter", lambda since=None, lock=None, cls=None: False)
    lock = lr.LOCK
    lock.mkdir(parents=True)
    (lock / "result.json").write_text("kept")
    old = time.time() - lr.UNKNOWN_AFTER - 60
    os.utime(lock, (old, old))
    assert lr.foreign(lock) == "a folder holding result.json"
    assert not lr.claim_stale(lock, None, lr._mtime(lock)) and not (lock / "claim").exists()
    assert not lr.remove_lock(lock)
    with pytest.raises(lr.NotALock, match="is no lock"):
        lr._take_once("next", {})
    assert "not a lock (a folder holding result.json)" in "\n".join(lr.status(lock))
    monkeypatch.setattr(sys, "argv", ["locked_run.py", "job", "--", sys.executable, "-c", "pass"])
    monkeypatch.setattr(lr, "run", lambda cmd, name: pytest.fail("the job ran"))
    assert lr.main() == 1
    assert "is no lock (a folder holding result.json)" in capsys.readouterr().err
    assert (lock / "result.json").read_text() == "kept"
    # A lock's own files are no reason; a junction is one.
    (lock / "result.json").unlink()
    (lock / "claim").write_bytes(b"")
    assert lr.foreign(lock) == ""
    junction = tmp_path / "junction.lock"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(lock)], capture_output=True,
                          creationflags=0x08000000, stdin=subprocess.DEVNULL, timeout=60)
    if made.returncode == 0:
        assert lr.foreign(junction) == "a link or a junction" and not lr.remove_lock(junction)
        assert (lock / "claim").exists()
        os.rmdir(junction)                                              # the junction itself, not its target
        # A dangling junction (its target gone): no file at the lock path to remove, and no lock being deleted.
        gone = tmp_path / "gone"
        gone.mkdir()
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(gone)], capture_output=True,
                              creationflags=0x08000000, stdin=subprocess.DEVNULL, timeout=60)
        assert made.returncode == 0
        gone.rmdir()
        try:
            assert lr.foreign(junction) == "a link or a junction"
            assert not lr.claim_stale(junction, None, None) and os.path.lexists(junction)
            monkeypatch.setattr(lr, "LOCK", junction)
            with pytest.raises(lr.NotALock, match="a link or a junction"):
                lr._take_once("next", {})
            assert "not a lock (a link or a junction)" in "\n".join(lr.status(junction))
            assert os.path.lexists(junction)
        finally:
            os.rmdir(junction)


def test_an_in_process_waiter_defers_to_locked_runs_already_waiting(lr, monkeypatch, tmp_path):
    """_older_waiter(since): a locked_run that queued after this process started but before the in-process taker
    began to wait goes first (the same class: first come, first served)."""
    import json
    import subprocess
    import time
    import psutil
    lock = tmp_path / "gpu-bench.lock"
    monkeypatch.setattr(lr, "LOCK", lock)
    waiter = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], creationflags=0x08000000)
    try:
        created = psutil.Process(waiter.pid).create_time()
        lr.queue_dir(lock).mkdir()
        ticket = lr.make_ticket("job", "probe", "locked_run", waiter.pid, created, created, created)
        (lr.queue_dir(lock) / f"{waiter.pid}.json").write_text(json.dumps(ticket))
        assert not lr._older_waiter()                     # it queued after this test process started
        assert lr._older_waiter(since=time.time())        # but before this wait began
    finally:
        waiter.kill()


# ---------------------------------------------- first come, first served: one chain, one place
VENV_PY = r"C:\src\checkout\.venv\Scripts\python.exe"
REAL_PY = r"C:\Users\someone\AppData\Local\Microsoft\WindowsApps\python3.12.exe"
T0 = 1_791_000_000.0


class ChainProc:
    """A psutil.Process stand-in: pid, name, command line, creation time, parent, environment."""

    def __init__(self, table, pid, name, cmdline, created, parent=None, env=None):
        self.table, self.pid, self._name, self._cmdline = table, pid, name, cmdline
        self._created, self._parent, self._env = created, parent, env or {}
        table[pid] = self

    @property
    def info(self):
        return {"pid": self.pid, "name": self._name, "cmdline": self._cmdline, "create_time": self._created}

    def is_running(self):
        return self.table.get(self.pid) is self      # a pid another process now has: not this one

    def name(self):
        return self._name

    def cmdline(self):
        return self._cmdline

    def create_time(self):
        return self._created

    def environ(self):
        return self._env

    def parent(self):
        return self.table.get(self._parent)

    def parents(self):
        out, p = [], self.parent()
        while p is not None:
            out.append(p)
            p = p.parent()
        return out

    def children(self, recursive=False):
        kids = [p for p in self.table.values() if p._parent == self.pid]
        if recursive:
            kids += [g for k in kids for g in k.children(recursive=True)]
        return kids


class ChainPsutil:
    """lr.psutil for one snapshot of the machine; Process() is the process `me`."""

    def __init__(self, table, me):
        import psutil
        self.table, self.me, self.Error, self._gone = table, me, psutil.Error, psutil.NoSuchProcess
        self.NoSuchProcess = psutil.NoSuchProcess

    def Process(self, pid=None):
        pid = self.me if pid is None else pid
        if pid not in self.table:
            raise self._gone(pid)
        return self.table[pid]

    def process_iter(self, attrs=None):
        return iter(list(self.table.values()))


def locked_run_pair(table, launcher, real, t_launcher, t_real, name, parent=100, env=None):
    """One locked_run as the venv runs it: the launcher stub, and the real interpreter as its child
    with the same command line."""
    args = ["scripts/locked_run.py", name, "--", "python", "probe.py"]
    ChainProc(table, launcher, "python.exe", [VENV_PY] + args, T0 + t_launcher, parent, env)
    ChainProc(table, real, "python3.12.exe", [REAL_PY] + args, T0 + t_real, launcher, env)


def machine():
    table = {}
    ChainProc(table, 100, "powershell.exe", ["powershell.exe"], T0 - 1000)
    return table


def older(lr, monkeypatch, table, me, owner=None, since=None, lock=None):
    """me's _older_waiter, each locked_run of the table queued as locked_run queues it: a ticket in its lock's
    queue (LUXACRIS_GPU_LOCK, else the default lock) under its chain's top, the launcher."""
    import json
    monkeypatch.setattr(lr, "psutil", ChainPsutil(table, me))
    monkeypatch.setattr(lr, "read_owner", lambda lock=None: None if owner is None else f"x pid {owner} since -")
    for p in table.values():
        if lr._runs_locked_run(p.name(), p.cmdline()) and lr._chain_top(p) is p:
            real = next(k for k in p.children() if lr._runs_locked_run(k.name(), k.cmdline()))
            switch = next((v for k, v in p.environ().items() if k.upper() == "LUXACRIS_GPU_LOCK"), None)
            q = lr.queue_dir(Path(switch) if switch else lr.LOCK)
            q.mkdir(parents=True, exist_ok=True)
            t = p.create_time()
            (q / f"{p.pid}.json").write_text(json.dumps(
                lr.make_ticket(p.cmdline()[2], "probe", "locked_run", p.pid, t, t, t, owner_pid=real.pid)))
    return lr._older_waiter(since=since, lock=lock)


def test_two_locked_runs_started_together_never_wait_for_each_other(lr, monkeypatch):
    """Measured: each real interpreter compared its own creation time with the
    other's launcher, which was older, and both waited for ever with no lock taken."""
    table = machine()
    locked_run_pair(table, 20096, 4448, 0.000, 0.033, "probe-a")
    locked_run_pair(table, 5676, 23032, 0.015, 0.056, "probe-b")
    waits = {me: older(lr, monkeypatch, table, me) for me in (4448, 23032)}
    assert waits == {4448: False, 23032: True}               # the first launcher's chain goes first
    # the chain's top is the launcher, whichever of its processes asks
    assert lr._chain_top(table[4448]).pid == 20096 and lr._chain_top(table[20096]).pid == 20096


def test_chains_started_in_the_same_instant_are_ordered_by_pid(lr, monkeypatch):
    table = machine()
    locked_run_pair(table, 700, 701, 0.0, 0.03, "a")
    locked_run_pair(table, 500, 501, 0.0, 0.04, "b")
    locked_run_pair(table, 900, 901, 0.0, 0.02, "c")
    waits = {me: older(lr, monkeypatch, table, me) for me in (501, 701, 901)}
    assert waits == {501: False, 701: True, 901: True}        # exactly one goes first


def test_many_interleaved_chains_have_exactly_one_oldest(lr, monkeypatch):
    import random
    rng = random.Random(4)
    for _ in range(50):
        table, reals = machine(), []
        for k in range(6):
            t = rng.choice([0.0, 0.01, 0.02])                  # ties and interleavings
            locked_run_pair(table, 1000 + 2 * k, 1001 + 2 * k, t, t + rng.uniform(0.0, 0.05), f"j{k}")
            reals.append(1001 + 2 * k)
        assert sum(not older(lr, monkeypatch, table, me) for me in reals) == 1


def test_the_owner_and_its_process_tree_are_no_waiters(lr, monkeypatch):
    """The owner's job may run another locked_run (here under a cmd.exe of the job): neither it
    nor the owner is a waiter, whatever their age."""
    table = machine()
    locked_run_pair(table, 10, 11, 0.0, 0.03, "owner")
    ChainProc(table, 12, "cmd.exe", ["cmd.exe"], T0 + 1.0, 11)
    locked_run_pair(table, 13, 14, 2.0, 2.03, "inner", parent=12)
    locked_run_pair(table, 20, 21, 5.0, 5.03, "waiter")
    locked_run_pair(table, 30, 31, 6.0, 6.03, "later")
    assert not older(lr, monkeypatch, table, 21, owner=11)
    assert older(lr, monkeypatch, table, 31, owner=11)        # it still waits for the earlier waiter
    assert older(lr, monkeypatch, table, 21, owner=None)      # without the skip: the inner one was older


def test_a_locked_run_this_process_runs_under_is_no_waiter(lr, monkeypatch):
    """An in-process taker (jobs/gpulock.py) inside a locked_run job, or a locked_run started by
    one, never waits for the locked_run it runs under."""
    table = machine()
    locked_run_pair(table, 30, 31, 0.0, 0.03, "outer")
    ChainProc(table, 32, "cmd.exe", ["cmd.exe"], T0 + 1.0, 31)
    ChainProc(table, 40, "python3.12.exe", [REAL_PY, "bench.py"], T0 + 10.0, 32)
    assert not older(lr, monkeypatch, table, 40, since=T0 + 20)
    locked_run_pair(table, 41, 42, 11.0, 11.03, "nested", parent=40)
    assert not older(lr, monkeypatch, table, 42)


def test_an_in_process_taker_counts_each_locked_run_once_from_its_launcher(lr, monkeypatch):
    table = machine()
    locked_run_pair(table, 20096, 4448, 0.000, 0.033, "probe-a")
    ChainProc(table, 50, "python3.12.exe", [REAL_PY, "bench.py"], T0 - 5)
    assert older(lr, monkeypatch, table, 50, since=T0 + 0.02)  # began between launcher and interpreter
    assert not older(lr, monkeypatch, table, 50, since=T0 - 0.01)


def test_a_locked_run_for_another_lock_is_no_competitor(lr, monkeypatch, tmp_path):
    """Waiters for a test's lock (LUXACRIS_GPU_LOCK) and for the real one never wait for each other: their
    tickets are in each lock's own queue."""
    mine = tmp_path / "gpu-bench.lock"
    table = machine()
    locked_run_pair(table, 10, 11, 0.0, 0.03, "real-lock", env={"PATH": "x"})
    locked_run_pair(table, 20, 21, 1.0, 1.03, "test", env={"Luxacris_Gpu_Lock": str(mine)})
    assert not older(lr, monkeypatch, table, 21, lock=mine)
    assert older(lr, monkeypatch, table, 21, lock=Path(lr.DEFAULT_LOCK))


@pytest.mark.integration
def test_real_locked_runs_started_together_all_finish(lr, monkeypatch, tmp_path):
    """Pairs of real locked_runs (each a venv launcher and its interpreter) started back to back, each
    pair on its own test lock (LUXACRIS_GPU_LOCK, never the real one): every one finishes, neither of a
    pair waits for the other. Integration tier: 40 real processes and the real media-session query."""
    import subprocess
    import time
    import psutil
    monkeypatch.setattr(lr, "last_gpu_reset", lr.real_last_gpu_reset)       # what the locked_runs will see
    if lr.player_in_front() or lr.gpu_reset_hold():
        pytest.skip("a video player is in front, or a GPU reset hold: locked_run would wait")
    pairs, procs = 20, []
    try:
        for k in range(pairs):
            env = dict(os.environ, LUXACRIS_GPU_LOCK=str(tmp_path / f"lock{k}"))
            for side in "ab":
                cmd = [sys.executable, str(SCRIPT), f"fcfs-{k}{side}", "--", sys.executable, "-c", "pass"]
                procs.append(subprocess.Popen(cmd, env=env, creationflags=0x08000000, stdin=subprocess.DEVNULL,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        deadline = time.monotonic() + 90
        while any(p.poll() is None for p in procs) and time.monotonic() < deadline:
            time.sleep(0.2)
        stuck = [k for k, p in enumerate(procs) if p.poll() is None]
        if stuck and lr.player_in_front():
            pytest.skip("a video player came to the front: locked_run paused")
        assert not stuck, f"locked_runs still waiting: {stuck}"
        assert all(p.returncode == 0 for p in procs)
        assert not any((tmp_path / f"lock{k}").exists() for k in range(pairs))
    finally:
        for p in procs:
            if p.poll() is None:
                for q in reversed(lr._tree(psutil.Process(p.pid))):
                    try:
                        q.kill()
                    except psutil.Error:
                        pass


def test_take_clears_a_lock_without_a_readable_owner_after_30_minutes(lr, monkeypatch, tmp_path):
    """Before: locked_run never cleared such a lock, so its waiters waited for ever."""
    import os
    import time
    lock = tmp_path / "gpu-bench.lock"
    monkeypatch.setattr(lr, "LOCK", lock)
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    monkeypatch.setattr(lr, "_older_waiter", lambda since=None: False)
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        if len(sleeps) > 2:
            raise TimeoutError("still waiting")
    monkeypatch.setattr(lr, "wait", sleep)
    lock.mkdir()
    t = time.time() - 29 * 60
    os.utime(lock, (t, t))
    with pytest.raises(TimeoutError):
        lr.take("x")                                         # 29 min: still waits
    t = time.time() - 31 * 60
    os.utime(lock, (t, t))
    sleeps.clear()
    lr.take("x")
    assert lr.read_owner(lock).startswith(f"x pid {os.getpid()} ")


def test_release_never_raises_while_a_waiter_holds_the_owner_file(lr, monkeypatch, tmp_path):
    import os
    lock = tmp_path / "gpu-bench.lock"
    monkeypatch.setattr(lr, "LOCK", lock)
    lock.mkdir()
    (lock / "owner.txt").write_text(f"test pid {os.getpid()} since 2026-10-03 12:00:00\n")

    def busy(self, *a, **k):
        raise PermissionError(32, "The process cannot access the file because it is being used by another process")
    monkeypatch.setattr(type(lock), "unlink", busy)
    monkeypatch.setattr(lr.remove_lock, "__defaults__", (None, 20, 0))   # 20 tries without the 50 ms waits
    lr.release()                                             # no exception
    assert not lr.remove_lock(lock, tries=2, wait=0)


# ---- Lux Acris for the browser: the page's <video> is paused and muted, our player plays it in a window over
# the page that never comes to the front, and its mpv has no media session (--media-controls=no).
# GPU jobs must wait while a video plays this way, as for any player in front.
YT_PIPE = r"\\.\pipe\luxacris-0123456789abcdef"
TEST_PIPE = r"\\.\pipe\luxacris-fid-fedcba9876543210"
PLAYING = {"pause": False, "idle-active": False}
PAUSED = {"pause": True, "idle-active": False}
IDLE = {"pause": False, "idle-active": True}


def youtube_overlay(lr, rect=(400, 300, 2400, 1425), title="Lux Acris for the browser", exe="pythonw.exe"):
    """The attached player window (pid 100); its mpv (pid 101) draws into a child window."""
    return lr.Win(0x5000, 100, exe, title, rect)


def overlay_desktop(lr, monkeypatch, state, windows=None, sessions=(("MSEdge", "Paused"),)):
    front(lr, monkeypatch, "msedge.exe", "Video - YouTube - Microsoft Edge", sessions=sessions)
    return screen(lr, monkeypatch, windows if windows is not None else [youtube_overlay(lr)],
                  children={0x5000: {(0x5001, 100), (0x5002, 101)}},
                  cmdlines={100: "pythonw.exe -m luxacris", 101: f"mpv.exe --wid=20481 --input-ipc-server={YT_PIPE}"},
                  mpv={YT_PIPE: state})


def test_a_browser_in_front_with_our_player_playing_over_it_counts(lr, monkeypatch):
    overlay_desktop(lr, monkeypatch, PLAYING)
    assert lr.player_in_front()


@pytest.mark.parametrize("state", [PAUSED, IDLE])
def test_our_player_paused_or_idle_over_the_browser_does_not_count(lr, monkeypatch, state):
    """A paused YouTube video in our player lets the jobs resume (after RESUME_AFTER, like any player)."""
    overlay_desktop(lr, monkeypatch, state)
    assert not lr.player_in_front()


def test_the_installed_player_counts_as_well(lr, monkeypatch):
    """Installed, the player is LuxAcris-Browser.exe; its mpv is the child window's process as in development."""
    overlay_desktop(lr, monkeypatch, PLAYING, windows=[youtube_overlay(lr, exe="luxacris-browser.exe")])
    assert lr.player_in_front()


def test_an_off_screen_test_mpv_that_plays_never_counts(lr, monkeypatch):
    """Tests and benchmarks park their players at (-10000, -10000), and a benchmark mpv may even report a
    Playing media session: neither is the user's video."""
    front(lr, monkeypatch, "msedge.exe", "Docs", sessions=[("MSEdge", "Paused"), ("mpv.exe", "Playing")])
    queries = screen(lr, monkeypatch, [lr.Win(0x6000, 200, "mpv.exe", "testsrc - mpv", OFF),
                                       lr.Win(0x6100, 300, "pythonw.exe", "Lux Acris for the browser", OFF)],
                     children={0x6100: {(0x6101, 301)}},
                     cmdlines={200: f"mpv.exe --input-ipc-server={TEST_PIPE}",
                               301: f"mpv.exe --input-ipc-server={YT_PIPE}"},
                     mpv={TEST_PIPE: PLAYING, YT_PIPE: PLAYING})
    assert not lr.player_in_front()
    assert queries == [], "off-screen windows are not even asked"


def test_a_player_playing_on_another_monitor_counts_as_well(lr, monkeypatch):
    overlay_desktop(lr, monkeypatch, PLAYING, windows=[youtube_overlay(lr, rect=(3840, 0, 5760, 1080))])
    assert not lr.player_over_browser(0x1), "not over the browser"
    assert lr.player_in_front(), "but on screen and playing"


def test_our_player_playing_counts_whatever_window_is_in_front(lr, monkeypatch):
    """A video playing in a browser behind another window still counts: the foreground rule alone cannot
    see it."""
    front(lr, monkeypatch, "Code.exe", "editor", sessions=[])
    screen(lr, monkeypatch, [youtube_overlay(lr)], children={0x5000: {(0x5002, 101)}},
           cmdlines={101: f"mpv.exe --input-ipc-server={YT_PIPE}"}, mpv={YT_PIPE: PLAYING})
    assert lr.player_in_front() and lr.player_on_screen()
    screen(lr, monkeypatch, [youtube_overlay(lr)], children={0x5000: {(0x5002, 101)}},
           cmdlines={101: f"mpv.exe --input-ipc-server={YT_PIPE}"}, mpv={YT_PIPE: PAUSED})
    assert not lr.player_in_front(), "paused: the jobs resume"


def _foreground_pid(lr, monkeypatch, pid):
    def thread_process(hwnd, ref):
        ref._obj.value = pid
        return 1
    monkeypatch.setattr(lr.u32, "GetWindowThreadProcessId", thread_process)


def test_the_jobs_own_player_never_pauses_it(lr, monkeypatch):
    """A real-display test (LUXACRIS_REFRESH_TESTS) under locked_run plays an HDR clip in a window of its own
    process, titled "pq.mkv · Lux Acris": in front or on screen, it never pauses its own job (which would
    hold the GPU lock for ever). Any other player still counts."""
    title = "pq.mkv · Lux Acris"
    job = lr.Win(0x6000, 4321, "python.exe", title, MONITOR)
    children = {0x6000: {(0x6001, 4322)}}
    cmdlines = {4322: f"mpv.exe --input-ipc-server={TEST_PIPE}"}
    front(lr, monkeypatch, "python.exe", title, sessions=[])
    _foreground_pid(lr, monkeypatch, 4321)
    screen(lr, monkeypatch, [job], children=children, cmdlines=cmdlines, mpv={TEST_PIPE: PLAYING})
    monkeypatch.setattr(lr, "_own_pids", lambda: {os.getpid(), 4321, 4322})
    assert not lr.player_in_front(), "the job's own player in front"
    _foreground_pid(lr, monkeypatch, 777)                      # the user's editor in front, the job's player on screen
    front(lr, monkeypatch, "Code.exe", "editor", sessions=[])
    _foreground_pid(lr, monkeypatch, 777)
    screen(lr, monkeypatch, [job], children=children, cmdlines=cmdlines, mpv={TEST_PIPE: PLAYING})
    assert not lr.player_in_front() and not lr.player_on_screen()
    monkeypatch.setattr(lr, "_own_pids", lambda: {os.getpid()})  # the same player, not the job's: the user's
    assert lr.player_in_front() and lr.player_on_screen()
    front(lr, monkeypatch, "python.exe", title, sessions=[])
    _foreground_pid(lr, monkeypatch, 4321)
    screen(lr, monkeypatch, [job], children=children, cmdlines=cmdlines, mpv={TEST_PIPE: PLAYING})
    assert lr.player_in_front()


def test_the_jobs_own_processes_are_this_process_its_children_and_the_jobs(lr, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    import sys
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], creationflags=0x08000000)
    try:
        orphan = SimpleNamespace(pid=999999)
        monkeypatch.setattr(lr, "_TREE", [SimpleNamespace(procs=lambda: [orphan])])
        own = lr._own_pids()
        assert {os.getpid(), child.pid, 999999} <= own
    finally:
        child.kill()
        child.wait()


def test_the_player_window_itself_in_front_still_counts(lr, monkeypatch):
    """Detached, or clicked: the player is the foreground window (its title), playing or not."""
    front(lr, monkeypatch, "pythonw.exe", "Lux Acris for the browser", sessions=[])
    assert lr.player_in_front()


def test_our_player_whose_state_cannot_be_read_counts_and_says_so(lr, monkeypatch, capsys):
    """Off means off: an on-screen window of ours whose mpv does not answer counts as playing, and the log
    says why, once."""
    overlay_desktop(lr, monkeypatch, None)
    assert lr.player_in_front() and lr.player_in_front()
    assert capsys.readouterr().err.count("cannot read whether 'Lux Acris for the browser'") == 1


def test_another_player_over_the_browser_counts_by_its_media_session(lr, monkeypatch):
    """No IPC: the player's own media session tells; without one it does not count (as before)."""
    vlc = lr.Win(0x7000, 400, "vlc.exe", "film.mkv - VLC media player", (0, 0, 1920, 1080))
    for sessions, expected in (([("MSEdge", "Paused"), ("VLC", "Playing")], True),
                               ([("MSEdge", "Paused"), ("VLC", "Paused")], False), ([("MSEdge", "Paused")], False)):
        front(lr, monkeypatch, "msedge.exe", "Docs", sessions=sessions)
        screen(lr, monkeypatch, [vlc])
        assert lr.player_in_front() is expected, sessions


def test_explorer_and_editors_titled_like_a_player_do_not_count(lr, monkeypatch):
    front(lr, monkeypatch, "msedge.exe", "Docs", sessions=[("MSEdge", "Paused")])
    screen(lr, monkeypatch, [lr.Win(0x8000, 500, "explorer.exe", "Lux Acris", (0, 0, 800, 600)),
                             lr.Win(0x8100, 501, "code.exe", "notes.md - film.mkv", (0, 0, 800, 600))])
    assert not lr.player_in_front()


def test_the_player_state_is_cached_and_a_pause_is_seen_within_a_second(lr, monkeypatch):
    queries = overlay_desktop(lr, monkeypatch, PLAYING)
    assert lr.player_in_front() and lr.player_in_front()
    assert queries == [YT_PIPE], "read once per IPC_MAX_AGE"
    monkeypatch.setattr(lr, "IPC_MAX_AGE", 0.0)
    monkeypatch.setattr(lr, "_mpv_query", lambda pipe, timeout=None: PAUSED)
    assert not lr.player_in_front()


def test_a_window_shows_nothing_when_hidden_minimized_cloaked_or_with_an_empty_region(lr, monkeypatch):
    from types import SimpleNamespace

    def shown(visible=True, iconic=False, cloaked=0, region=(0, None)):
        def rect(hwnd, r):
            r._obj.l, r._obj.t, r._obj.r, r._obj.b = 100, 100, 900, 600
            return 1

        def rgn(hwnd, r):
            kind, box = region
            if box:
                r._obj.l, r._obj.t, r._obj.r, r._obj.b = box
            return kind

        def attr(hwnd, what, out, size):
            out._obj.value = cloaked
            return 0
        monkeypatch.setattr(lr, "u32", SimpleNamespace(IsWindowVisible=lambda h: visible, IsIconic=lambda h: iconic,
                                                       GetWindowRect=rect, GetWindowRgnBox=rgn))
        monkeypatch.setattr(lr, "dwm", SimpleNamespace(DwmGetWindowAttribute=attr))
        return lr._shown_rect(1)
    assert shown() == (100, 100, 900, 600)
    assert shown(visible=False) is None
    assert shown(iconic=True) is None
    assert shown(cloaked=2) is None                                 # on another virtual desktop
    assert shown(region=(1, None)) is None                          # the attached surface, concealed
    assert shown(region=(2, (10, 20, 210, 120))) == (110, 120, 310, 220)


def test_a_checking_error_never_stops_the_guard(lr, monkeypatch, capsys):
    front(lr, monkeypatch, "msedge.exe", "Docs", sessions=[("MSEdge", "Paused")])

    def broken():
        raise OSError(5, "Access is denied")
    monkeypatch.setattr(lr, "_windows", broken)
    assert not lr.player_in_front() and not lr.player_in_front()
    err = capsys.readouterr().err
    assert err.count("players over the browser cannot be checked") == 1
    assert err.count("players on screen cannot be checked") == 1


# ---- the overlay may hide itself ("page reports not visible") while the player stays attached to the page: the
# guards must not resume the GPU jobs for that alone.
def hide_overlay(lr, monkeypatch, state, alive=100, front_exe="msedge.exe"):
    """The attached window (0x5000, pid 100) shows nothing now; its mpv answers `state`."""
    front(lr, monkeypatch, front_exe, "Video - YouTube - Microsoft Edge", sessions=[("MSEdge", "Paused")])
    monkeypatch.setattr(lr, "_windows", lambda: [])
    monkeypatch.setattr(lr, "_mpv_query", lambda pipe, timeout=None: state if pipe == YT_PIPE else None)
    monkeypatch.setattr(lr, "_window_pid", lambda hwnd: alive if hwnd == 0x5000 else 0)
    monkeypatch.setattr(lr, "IPC_MAX_AGE", 0.0)


def test_our_player_that_hides_its_overlay_while_it_plays_still_counts(lr, monkeypatch):
    overlay_desktop(lr, monkeypatch, PLAYING)
    assert lr.player_in_front()
    hide_overlay(lr, monkeypatch, PLAYING)
    assert lr.player_in_front() and lr.player_in_front()


def test_a_hidden_player_that_pauses_is_forgotten_until_it_plays_on_screen_again(lr, monkeypatch):
    overlay_desktop(lr, monkeypatch, PLAYING)
    assert lr.player_in_front()
    hide_overlay(lr, monkeypatch, PAUSED)
    assert not lr.player_in_front()
    hide_overlay(lr, monkeypatch, PLAYING)
    assert not lr.player_in_front(), "only a window seen playing on screen is followed while hidden"


@pytest.mark.parametrize("alive", [0, 999])
def test_a_closed_or_replaced_player_window_does_not_count(lr, monkeypatch, alive):
    overlay_desktop(lr, monkeypatch, PLAYING)
    assert lr.player_in_front()
    hide_overlay(lr, monkeypatch, PLAYING, alive=alive)
    assert not lr.player_in_front()


def test_a_hidden_player_that_plays_counts_whatever_window_is_in_front(lr, monkeypatch):
    overlay_desktop(lr, monkeypatch, PLAYING)
    assert lr.player_in_front()
    hide_overlay(lr, monkeypatch, PLAYING, front_exe="Code.exe")
    assert lr.player_in_front() and lr.player_on_screen()
    hide_overlay(lr, monkeypatch, PLAYING)
    monkeypatch.setattr(lr, "_monitor_rect", lambda hwnd: (3840, 0, 7680, 2160))      # a browser on the other monitor
    assert not lr.player_over_browser(0x1) and lr.player_in_front()
    hide_overlay(lr, monkeypatch, PAUSED, front_exe="Code.exe")
    assert not lr.player_in_front() and not lr._SEEN


def test_a_hidden_player_whose_state_cannot_be_read_counts_for_a_minute(lr, monkeypatch):
    overlay_desktop(lr, monkeypatch, None)
    assert lr.player_in_front()
    hide_overlay(lr, monkeypatch, None)
    assert lr.player_in_front()
    seen = lr._SEEN[0x5000]
    lr._SEEN[0x5000] = seen._replace(at=seen.at - lr.UNREADABLE_HIDDEN - 1)
    assert not lr.player_in_front() and 0x5000 not in lr._SEEN


def test_a_test_player_never_shown_on_the_monitor_never_counts_when_hidden(lr, monkeypatch):
    """Tests park their players off-screen: never seen playing over the browser, so never followed."""
    front(lr, monkeypatch, "msedge.exe", "Docs", sessions=[("MSEdge", "Paused")])
    screen(lr, monkeypatch, [youtube_overlay(lr, rect=OFF)], children={0x5000: {(0x5002, 101)}},
           cmdlines={101: f"mpv.exe --input-ipc-server={YT_PIPE}"}, mpv={YT_PIPE: PLAYING})
    assert not lr.player_in_front()
    hide_overlay(lr, monkeypatch, PLAYING)
    assert not lr.player_in_front() and not lr._SEEN


# ---- GPU work waits after a display-driver timeout (TDR)
def wer_log(lr, monkeypatch, text, code=0):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return type("R", (), {"stdout": text, "stderr": "boom", "returncode": code})()
    monkeypatch.setattr(lr.subprocess, "run", run)
    monkeypatch.setattr(lr, "last_gpu_reset", lr.real_last_gpu_reset)
    return calls


def livedump(folder, minutes_ago):
    import time
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime(time.time() - minutes_ago * 60))
    return (f"Event Name: LiveKernelEvent\nP1: 141\nAttached files:\n"
            f"\\\\?\\C:\\WINDOWS\\LiveKernelReports\\{folder}\\{folder}-{stamp}.dmp\n")


def test_a_recent_gpu_timeout_holds_gpu_work_and_old_resent_reports_do_not(lr, monkeypatch):
    calls = wer_log(lr, monkeypatch, livedump("WATCHDOG", 2) + livedump("AMD_WATCHDOG", 3)
                    + "\\\\?\\C:\\WINDOWS\\LiveKernelReports\\WATCHDOG\\WATCHDOG-20250720-1918.dmp\n")
    hold = lr.gpu_reset_hold()
    assert hold.startswith("display driver reset (GPU timeout) at ") and "GPU work waits until" in hold
    assert lr.gpu_reset_hold() == hold and len(calls) == 1, "the log is read at most every RESET_MAX_AGE"
    assert calls[0][:3] == ["wevtutil", "qe", "Application"] and "EventID=1001" in calls[0][3]


def test_gpu_work_goes_on_once_the_hold_has_passed(lr, monkeypatch):
    wer_log(lr, monkeypatch, livedump("WATCHDOG", 12)
            + "\\\\?\\C:\\WINDOWS\\LiveKernelReports\\WATCHDOG\\WATCHDOG-20250720-1918.dmp\n")
    assert lr.gpu_reset_hold() == ""


def test_an_unreadable_log_holds_nothing_and_says_so_once(lr, monkeypatch, capsys):
    wer_log(lr, monkeypatch, "", code=5)
    monkeypatch.setattr(lr, "RESET_MAX_AGE", 0.0)
    assert lr.gpu_reset_hold() == "" and lr.gpu_reset_hold() == ""
    assert capsys.readouterr().err.count("display-driver resets cannot be read") == 1


def test_the_real_application_log_can_be_read(lr):
    """The real reader on this Windows: skipped where the account cannot read the Application log."""
    try:
        lr._reset_dumps(60)
    except OSError as e:
        pytest.skip(f'the Windows Application log cannot be read here ({e})')
    assert lr.real_last_gpu_reset() is not None


def test_a_job_that_started_after_a_timeout_is_suspended_during_the_hold_and_resumed_after(
        lr, monkeypatch, capsys, tmp_path):
    """A timeout in a minute before the job's start: the job was not on the GPU then, so it is only held."""
    import time
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "RESUME_AFTER", 0.2)
    proc, polls = FakeProc(), Polls(lr, monkeypatch, tmp_path)                          # no player: counts polls
    before = time.time() - 120
    before -= before % 60
    monkeypatch.setattr(lr, "last_gpu_reset", lambda max_age=None: before if 5 <= polls.n < 13 else 0)
    real_tree = lr._tree
    monkeypatch.setattr(lr, "_tree", lambda root: real_tree(root) + [proc])
    assert lr.run(polls.cmd, "test") == 0
    assert (proc.suspends, proc.resumes) == (1, 1)
    err = capsys.readouterr().err
    assert "display driver reset (GPU timeout) at" in err and ": paused " in err and "resumed" in err
    assert "stopped" not in err and "ended" not in err


# ---- a job on the GPU at a display-driver timeout is not resumed (resumed after the hold, it can reset the
# driver again). Every test's job ends by itself within 30 s, so a job that is wrongly held and
# resumed fails the test (a wrong exit code) instead of hanging it.
JOB = ("import pathlib, subprocess, sys, time\n"
       "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
       "pathlib.Path(sys.argv[1]).write_text(str(child.pid))\n"
       "time.sleep(30)\n")


class Resets:
    """last_gpu_reset as run() reads it, once per poll: 0 until when() holds, then for `hold` polls the minute of a
    timeout that came while the job ran (the minute of that poll), then 0 again: the hold is bounded (40 polls of
    0.05 s), so a job wrongly held is resumed and ends by itself instead of hanging for the real 10 min."""

    def __init__(self, when, hold=40):
        self.when, self.hold, self.t, self.calls, self.shown = when, hold, None, 0, 0

    def __call__(self, max_age=None):
        import time
        self.calls += 1
        if self.t is None and self.when(self):
            now = time.time()
            self.t = now - now % 60
        if self.t is None or self.shown >= self.hold:
            return 0
        self.shown += 1
        return self.t


def _seen_tree(lr, monkeypatch):
    """Every process run() saw in the job's tree."""
    import psutil
    seen, real = {}, lr._tree

    def tree(root):
        out = real(root)
        for p in out:
            try:
                seen.setdefault((p.pid, p.create_time()), p)
            except psutil.Error:
                pass
        return out
    monkeypatch.setattr(lr, "_tree", tree)
    return seen


def _all_gone(seen):
    import psutil
    return [p.pid for p in seen.values() if p.is_running() and p.status() != psutil.STATUS_ZOMBIE] == []


def test_a_job_on_the_gpu_at_a_timeout_is_stopped_not_resumed(lr, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    started = tmp_path / "child.pid"
    monkeypatch.setattr(lr, "last_gpu_reset", Resets(lambda r: started.exists()))
    seen = _seen_tree(lr, monkeypatch)
    assert lr.run([sys.executable, "-c", JOB, str(started)], "test") == lr.RESET_STOP
    assert _all_gone(seen) and len(seen) >= 2, "the whole tree, the job's own child too"
    err = capsys.readouterr().err
    assert "while this job was on the GPU: stopped, not resumed" in err and "resumed\n" not in err


def test_a_job_paused_for_a_player_when_the_timeout_shows_is_stopped_not_resumed(lr, monkeypatch, capsys, tmp_path):
    """Once the timeout was only looked at when a pause began, so a job a player had paused first
    (the player came to the front within the detection lag) was resumed after the hold."""
    monkeypatch.setattr(lr, "POLL", 0.05)
    started = tmp_path / "child.pid"
    polls = Polls(lr, monkeypatch, tmp_path, playing=range(1, 400))       # in front for 20 s at most
    resets = Resets(lambda r: started.exists() and polls.n >= 3)        # paused for the player first
    monkeypatch.setattr(lr, "last_gpu_reset", resets)
    real_player = lr.player_in_front

    def player():                       # in front from the moment the job's child runs, before the timeout shows
        return real_player() if started.exists() else False
    monkeypatch.setattr(lr, "player_in_front", player)
    seen = _seen_tree(lr, monkeypatch)
    assert lr.run([sys.executable, "-c", JOB, str(started)], "test") == lr.RESET_STOP
    assert _all_gone(seen)
    err = capsys.readouterr().err
    assert "video player in front: paused" in err and "stopped, not resumed" in err and "resumed\n" not in err


def test_an_unreadable_log_stops_nothing(lr, monkeypatch, capsys):
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    monkeypatch.setattr(lr, "last_gpu_reset", lambda max_age=None: None)
    assert lr.run([sys.executable, "-c", "import time; time.sleep(0.5)"], "test") == 0
    assert "paused" not in capsys.readouterr().err


SPARED = ("import pathlib, subprocess, sys\n"
          "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
          "pathlib.Path(sys.argv[1]).write_text(str(child.pid))\n"
          "sys.exit(0 if child.wait() != 0 else 5)\n")


def test_the_processes_an_extension_keeps_at_a_timeout_live_on_held_and_the_others_are_ended(
        lr, monkeypatch, capsys, tmp_path):
    """The extension point's keep_at_timeout: the processes it keeps (here all but the job's child) are held through
    the hold and resumed; the others are ended. Without it (the default) the whole job is stopped."""
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "RESUME_AFTER", 0.2)
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    started = tmp_path / "child.pid"
    resets = Resets(lambda r: (pid_text(started) or '').isdigit(), hold=8)
    monkeypatch.setattr(lr, "last_gpu_reset", resets)
    asked = []

    def keep(job, tree):
        asked.append(job.name)
        return {p.pid for p in tree} - {int(started.read_text())}, "the job's own processes"
    monkeypatch.setattr(lr, "keep_at_timeout", keep)
    code = lr.run([sys.executable, "-c", SPARED, str(started)], "spared")
    pid = pid_text(started)
    assert pid and pid.isdigit(), f'{started} did not contain a PID: {pid!r}'
    assert code == 0
    err = capsys.readouterr().err
    assert asked == ["spared"] and "kept the job's own processes, held until the hold has passed" in err
    assert "resumed" in err and "stopped" not in err


def test_the_extension_points_poll_sees_the_running_job(lr, monkeypatch):
    """during_run is called at each poll with the job (its name, its Popen, its psutil process); after_run only
    when run() ends while the command still runs."""
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    seen, ended = [], []
    monkeypatch.setattr(lr, "during_run", lambda job: seen.append((job.name, job.root.pid == job.child.pid)))
    monkeypatch.setattr(lr, "after_run", lambda job: ended.append(job.name))
    assert lr.run([sys.executable, "-c", "import time; time.sleep(0.5)"], "hooked") == 0
    assert seen and set(seen) == {("hooked", True)} and ended == []


def test_which_timeouts_a_job_was_on_the_gpu_at(lr):
    """A timeout before the job's start minute is only held. One while a job is held after a timeout at which
    some of its processes were kept (keep_at_timeout; timeouts can come within minutes) is not its restarted work's:
    only one once it runs again stops it."""
    gpu = lr.OnGpu(started=1000.0)
    assert gpu.timeout(0) == "" and gpu.timeout(None) == "" and gpu.timeout(900.0) == ""   # before its start minute
    assert gpu.timeout(960.0) == "spare", "a timeout in its start minute counts (the dump names the minute)"
    gpu.ended = 1010.0
    assert gpu.timeout(960.0) == "" and gpu.timeout(1020.0) == "spare", "seen once; held, not yet run again"
    gpu.resumed(1700.0)
    gpu.resumed(1800.0)
    assert gpu.again == 1700.0 and gpu.timeout(1680.0) == "stop"
    assert lr.OnGpu(started=1000.0).timeout(1080.0) == "spare"


# ---- a time limit (--limit) counts the time this wrapper saw the job run
class Clock:
    """time as run() reads it, on a fake clock from 1000 s: sleep() advances monotonic() by the time asked, and the
    first sleep at or after `held_at` by `held` more (this wrapper itself held: its whole tree suspended from
    outside); the rest is time's own."""

    def __init__(self, held_at=None, held=0.0):
        self.now, self.held_at, self.held = 1000.0, held_at, held

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        if self.held_at is not None and self.now >= self.held_at:
            self.now, self.held_at = self.now + self.held, None
        self.now += seconds

    def __getattr__(self, name):
        import time
        return getattr(time, name)


def test_the_limit_counts_the_time_the_job_was_seen_running(lr, monkeypatch, capsys):
    """Not counted: a pause for a player (1001-1004, and the 0.5 s before the resume), this wrapper held itself (5 s
    in one wait: the user's pause of the whole tree), the lock given up at a yield point (1010.5-1012). The job is
    ended once it has been seen running its 2.5 s, within a poll."""
    clock = Clock(held_at=1005.0, held=5.0)
    monkeypatch.setattr(lr, "time", clock)
    monkeypatch.setattr(lr, "POLL", 0.25)
    monkeypatch.setattr(lr, "RESUME_AFTER", 0.5)
    monkeypatch.setattr(lr, "player_in_front", lambda: 1001.0 <= clock.now < 1004.0)
    monkeypatch.setattr(lr, "during_run", lambda job: setattr(job, "lock_given_up", 1010.5 <= clock.now < 1012.0))
    calls, real = [], lr._set_suspended
    monkeypatch.setattr(lr, "_set_suspended", lambda procs, on: calls.append((on, clock.now)) or real(procs, on))
    assert lr.run([sys.executable, "-c", "import time; time.sleep(30)"], "test", limit=2.5) == 124
    paused, resumed = next(t for on, t in calls if on), next(t for on, t in calls if not on)
    seen = clock.now - 1000.0 - (resumed - paused) - 5.0 - (1012.0 - 1010.5)
    assert 2.5 <= seen < 2.5 + lr.POLL
    assert "seen running 2.5 s" in capsys.readouterr().err


def test_the_limit_is_read_from_the_command_line_and_the_whole_tree_ended_at_it(lr, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(lr, "POLL", 0.05)
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    seen = _seen_tree(lr, monkeypatch)
    monkeypatch.setattr(sys, "argv", ["locked_run.py", "--limit", "1.5", "limited", "--", sys.executable, "-c", JOB,
                                      str(tmp_path / "child.pid")])
    assert lr.main() == 124 and not lr.LOCK.exists()
    assert _all_gone(seen) and len(seen) >= 2
    err = capsys.readouterr().err
    assert "time limit 1.5 s" in err and "left running" not in err


@pytest.mark.parametrize("head", [["--limit", "0", "x"], ["--limit", "-1", "x"], ["--limit", "nan", "x"],
                                  ["--limit", "inf", "x"], ["--limit=abc", "x"], ["x", "--limit"]])
def test_a_limit_that_is_no_positive_number_of_seconds_is_refused_before_the_lock(lr, monkeypatch, head):
    monkeypatch.setattr(sys, "argv", ["locked_run.py", *head, "--", sys.executable, "-c", "raise SystemExit(5)"])
    with pytest.raises(SystemExit) as refused:
        lr.main()
    assert "[--limit S] <name>" in str(refused.value.code) and not lr.LOCK.exists()


def test_a_timeout_seen_on_the_poll_the_limit_runs_out_is_what_stops_the_job(lr, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(lr, "time", clock)
    monkeypatch.setattr(lr, "POLL", 0.25)
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    monkeypatch.setattr(lr, "last_gpu_reset", Resets(lambda r: clock.now >= 1001.0))
    assert lr.run([sys.executable, "-c", "import time; time.sleep(30)"], "test", limit=1.0) == lr.RESET_STOP


class Kill(FakeProc):
    def __init__(self, pid):
        super().__init__()
        self.pid, self.killed = pid, False

    def kill(self):
        self.killed = True


def test_a_process_started_while_the_tree_is_ended_is_ended_too(lr, monkeypatch):
    """Once, one started between the look at the tree and the kills survived. Each look's processes
    are suspended (a suspended process starts nothing) until a look finds none new; then all are killed."""
    a, b, kept = Kill(1), Kill(2), Kill(3)
    looks = iter([[kept, a], [kept, a, b], [kept, a, b]])
    monkeypatch.setattr(lr, "_tree", lambda root: next(looks))
    monkeypatch.setattr(lr.psutil, "wait_procs", lambda procs, timeout=None: (procs, []))
    assert lr._end_tree(None, keep={3}) == [a, b]
    assert a.killed and b.killed and a.suspends == b.suspends == 1 and not kept.killed and kept.suspends == 0


def test_an_unreadable_log_is_said_with_each_callers_own_consequence(lr, monkeypatch, capsys):
    """gpu_lock's end check said 'a job that died is not restarted', which is one caller's consequence, not
    every caller's."""
    import time
    wer_log(lr, monkeypatch, "", code=5)
    assert lr.gpu_resets_since(time.time() - 60) is None
    assert lr.gpu_resets_since(time.time() - 60, then="the hold is not reported") is None
    assert lr.gpu_resets_since(time.time() - 60, then="the hold is not reported") is None
    err = capsys.readouterr().err
    assert err.count("not restarted for a lost GPU context") == 1 and err.count("the hold is not reported") == 1


def test_the_lock_is_not_taken_during_the_hold(lr, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(lr, "LOCK", tmp_path / "gpu-bench.lock")
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    monkeypatch.setattr(lr, "_older_waiter", lambda since=None: False)
    holds = iter(["display driver reset at 00:57", "display driver reset at 00:57", ""])
    monkeypatch.setattr(lr, "gpu_reset_hold", lambda: next(holds))
    sleeps = []
    monkeypatch.setattr(lr, "wait", lambda s: sleeps.append(s) or (lr.LOCK.exists() and pytest.fail("taken")))
    lr.take("test")
    assert len(sleeps) == 2 and lr.LOCK.exists()
    assert capsys.readouterr().err.count("display driver reset at 00:57") == 1


def test_the_mpv_ipc_pipe_is_read_from_the_command_line(lr, monkeypatch):
    screen(lr, monkeypatch, [], children={0x5000: {(0x5001, 100), (0x5002, 101)}},
           cmdlines={100: "pythonw.exe -m luxacris", 101: f'mpv.exe "--input-ipc-server={YT_PIPE}" --wid=1'})
    assert lr._ipc_pipes(0x5000, 100) == [YT_PIPE]


def test_the_command_line_is_read_with_and_without_psutil(lr, monkeypatch):
    import os
    # The interpreter's own name: a pytest-xdist worker's command line is "python -c ...", without "pytest".
    assert "python" in lr._cmdline(os.getpid()).lower()
    monkeypatch.setattr(lr, "psutil", None)
    assert "python" in lr._cmdline(os.getpid()).lower()             # ntdll (an interpreter without psutil)


def test_the_mpv_query_reads_pause_and_idle_over_a_named_pipe(lr):
    """_mpv_query against a stand-in mpv JSON IPC server (a real named pipe): replies are matched by
    request id among events, and a server that never answers is unreadable within the timeout."""
    import json
    import threading
    import uuid
    from multiprocessing.connection import Listener
    pipe = rf"\\.\pipe\luxacris-test-{uuid.uuid4().hex}"
    listener = Listener(pipe, family="AF_PIPE")
    served = []

    def serve(answer):
        conn = listener.accept()
        try:
            asked = [json.loads(line) for line in conn.recv_bytes().decode().splitlines() if line]
            served.append([a["command"] for a in asked])
            if answer:
                conn.send_bytes(b'{"event":"playback-restart"}\n')
                for a in asked:
                    value = {"pause": True, "idle-active": False}[a["command"][1]]
                    conn.send_bytes(json.dumps({"data": value, "request_id": a["request_id"],
                                                "error": "success"}).encode() + b"\n")
            else:
                threading.Event().wait(1.0)
        finally:
            conn.close()
    try:
        t = threading.Thread(target=serve, args=(True,), daemon=True)
        t.start()
        assert lr._mpv_query(pipe, timeout=5) == {"pause": True, "idle-active": False}
        t.join(5)
        assert served[0] == [["get_property", "pause"], ["get_property", "idle-active"]]
        t = threading.Thread(target=serve, args=(False,), daemon=True)
        t.start()
        assert lr._mpv_query(pipe, timeout=0.3) is None
        t.join(5)
    finally:
        listener.close()
    assert lr._mpv_query(r"\\.\pipe\luxacris-no-such-pipe") is None


@pytest.mark.integration
def test_a_real_mpv_reads_as_idle_playing_and_paused(lr):
    """mpv without a window (--vo=null, --ao=null): idle, then playing a generated clip, then paused."""
    import subprocess
    import time
    import uuid
    mpv = os.environ.get("LUXACRIS_MPV") or str(Path(__file__).resolve().parents[1] / ".tools" / "mpv-patched" / "mpv.exe")
    if not Path(mpv).is_file():
        pytest.skip(f"no mpv at {mpv} (set LUXACRIS_MPV)")
    pipe = rf"\\.\pipe\luxacris-test-{uuid.uuid4().hex}"
    proc = subprocess.Popen([mpv, "--no-config", "--idle=yes", "--vo=null", "--ao=null", "--force-window=no",
                             "--media-controls=no", "--terminal=no", f"--input-ipc-server={pipe}"],
                            creationflags=0x08000000)

    def becomes(want, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if lr.mpv_playing(pipe, max_age=0) is want:
                return True
            time.sleep(0.1)
        return False
    try:
        assert becomes(False)                                        # idle
        with open(pipe, "r+b", buffering=0) as ipc:
            ipc.write(b'{"command": ["loadfile", "av://lavfi:testsrc=size=320x240:rate=24:duration=60"]}\n')
            assert becomes(True)
            ipc.write(b'{"command": ["set_property", "pause", true]}\n')
            assert becomes(False)
    finally:
        proc.kill()
        proc.wait(10)


def test_resets_since_a_jobs_start_reach_back_past_the_hold(lr, monkeypatch):
    """A job that died across a reset is judged after the hold, when last_gpu_reset no longer sees it."""
    import time
    calls = wer_log(lr, monkeypatch, livedump("WATCHDOG", 30) + livedump("AMD_WATCHDOG", 90))
    got = lr.gpu_resets_since(time.time() - 60 * 60)
    assert len(got) == 1 and abs(got[0] - (time.time() - 30 * 60)) < 120
    import re
    span = int(re.search(r"timediff\(@SystemTime\) <= (\d+)", calls[0][3]).group(1))
    assert span >= 3_900_000, "the query reaches back to the start (plus 5 min)"
    assert lr.gpu_resets_since(time.time() - 10 * 60) == []
    wer_log(lr, monkeypatch, "", code=5)
    assert lr.gpu_resets_since(time.time() - 60) is None


# ---- player_on_screen
def code_in_front(lr, monkeypatch):
    front(lr, monkeypatch, "notepad.exe", "notes", sessions=[])


def test_our_window_without_an_mpv_never_counts(lr, monkeypatch):
    """After a display-driver reset the player says "mpv exited ... Restart the player." and its window
    stays open without an mpv: it must not hold every GPU job until the user closes it."""
    code_in_front(lr, monkeypatch)
    screen(lr, monkeypatch, [youtube_overlay(lr)], children={0x5000: {(0x5001, 100)}},
           cmdlines={100: "pythonw.exe -m luxacris"})
    assert not lr.player_in_front() and not lr.player_on_screen()
    overlay_desktop(lr, monkeypatch, None)                          # over the browser too
    lr._IPC_PIPE_CACHE.clear()
    monkeypatch.setattr(lr, "_window_pids", lambda hwnd: {(0x5001, 100)})
    assert not lr.player_over_browser(0x1)


def test_a_warm_up_mpv_in_a_small_child_does_not_make_an_idle_player_count(lr, monkeypatch):
    """RcaWarmup plays its own mpv (unpaused, --loop-file=inf, with IPC) in a 16x16 child of the video surface."""
    warm = r"\\.\pipe\luxacris-warm-1"
    code_in_front(lr, monkeypatch)
    kids = {0x5000: {(0x5002, 101), (0x5003, 102)}}
    lines = {101: f"mpv.exe --input-ipc-server={YT_PIPE}", 102: f"mpv.exe --loop-file=inf --input-ipc-server={warm}"}
    areas = {0x5002: 1920 * 1080, 0x5003: 16 * 16}
    screen(lr, monkeypatch, [youtube_overlay(lr)], kids, lines, {YT_PIPE: IDLE, warm: PLAYING}, areas=areas)
    assert not lr.player_in_front()
    screen(lr, monkeypatch, [youtube_overlay(lr)], kids, lines, {YT_PIPE: PLAYING, warm: PLAYING}, areas=areas)
    assert lr.player_in_front()
    overlay_desktop(lr, monkeypatch, IDLE)                          # over the browser as well
    screen(lr, monkeypatch, [youtube_overlay(lr)], kids, lines, {YT_PIPE: IDLE, warm: PLAYING}, areas=areas)
    assert not lr.player_over_browser(0x1)


def test_a_player_whose_video_surface_shows_nothing_does_not_count_by_its_warm_up(lr, monkeypatch):
    """Every child hidden (area 0): which mpv is the main one cannot be told, so none counts."""
    warm = r"\\.\pipe\luxacris-warm-1"
    code_in_front(lr, monkeypatch)
    kids = {0x5000: {(0x5002, 101), (0x5003, 102)}}
    lines = {101: f"mpv.exe --input-ipc-server={YT_PIPE}", 102: f"mpv.exe --loop-file=inf --input-ipc-server={warm}"}
    screen(lr, monkeypatch, [youtube_overlay(lr)], kids, lines, {YT_PIPE: IDLE, warm: PLAYING}, areas={0x5002: 0, 0x5003: 0})
    assert not lr.player_in_front() and lr._main_pipes(0x5000, 100) == []


def test_a_minimized_player_never_counts_seen_before_or_not(lr, monkeypatch):
    """One rule for every guard, whatever each one saw before."""
    import time
    code_in_front(lr, monkeypatch)
    monkeypatch.setattr(lr, "_minimized", lambda hwnd: True)
    monkeypatch.setattr(lr, "_window_pid", lambda hwnd: 100 if hwnd == 0x5000 else 0)
    lr._SEEN[0x5000] = lr.Seen(100, (YT_PIPE,), None, time.monotonic())   # it played, then it was minimized
    screen(lr, monkeypatch, [], mpv={YT_PIPE: PLAYING})              # minimized: it shows nothing
    assert not lr.player_in_front() and not lr._SEEN
    monkeypatch.setattr(lr, "_minimized", lambda hwnd: False)
    overlay_desktop(lr, monkeypatch, PLAYING)
    assert lr.player_in_front() and 0x5000 in lr._SEEN              # seen playing
    hide_overlay(lr, monkeypatch, PLAYING, front_exe="notepad.exe")
    monkeypatch.setattr(lr, "_minimized", lambda hwnd: True)
    assert not lr.player_in_front() and not lr._SEEN


def test_a_window_in_the_empty_corner_of_an_l_shaped_layout_is_off_screen(lr, monkeypatch):
    """A monitor at negative x, one at the origin, and nothing below the left one."""
    code_in_front(lr, monkeypatch)
    monkeypatch.setattr(lr, "_monitor_rects", lambda: [(-1920, 0, 0, 1080), (0, 0, 3840, 2160)])
    kids, lines = {0x5000: {(0x5002, 101)}}, {101: f"mpv.exe --input-ipc-server={YT_PIPE}"}
    screen(lr, monkeypatch, [youtube_overlay(lr, rect=(-1900, 1200, -100, 2000))], kids, lines, {YT_PIPE: PLAYING})
    assert not lr.player_on_screen()
    screen(lr, monkeypatch, [youtube_overlay(lr, rect=(-1900, 100, -100, 1000))], kids, lines, {YT_PIPE: PLAYING})
    assert lr.player_on_screen()


def test_a_browser_behind_other_windows_never_counts_on_screen(lr, monkeypatch):
    """A Playing session cannot tell a background tab's music from video, and a browser window title
    that looks like a file name is a page ("clip.mp4 - Google Drive")."""
    front(lr, monkeypatch, "notepad.exe", "notes", sessions=[("MSEdge", "Playing")])
    screen(lr, monkeypatch, [lr.Win(0x9000, 600, "msedge.exe", "clip.mp4 - Google Drive - Microsoft Edge", MONITOR)])
    assert not lr.player_on_screen() and not lr.player_in_front()


def test_other_players_without_ipc_and_editors_do_not_start_a_session_query_on_screen(lr, monkeypatch):
    """An idle PotPlayer, VS Code on content.ts, a terminal running ffmpeg on a .mkv: no PowerShell
    media-session query per poll from player_on_screen."""
    asked = []
    front(lr, monkeypatch, "notepad.exe", "notes", sessions=[])
    monkeypatch.setattr(lr, "media_sessions", lambda max_age=3.0: asked.append(1) or [("PotPlayerMini64", "Playing")])
    screen(lr, monkeypatch, [lr.Win(0xA000, 700, "potplayermini64.exe", "PotPlayer", MONITOR),
                             lr.Win(0xA100, 701, "code.exe", "content.ts - Visual Studio Code", MONITOR),
                             lr.Win(0xA200, 702, "windowsterminal.exe", "ffmpeg -i film.mkv", MONITOR)])
    assert not lr.player_on_screen() and asked == []
    assert not lr._is_player(lr.Win(0xA100, 701, "code.exe", "content.ts - Visual Studio Code", MONITOR))


def test_one_window_list_per_poll_with_a_browser_in_front(lr, monkeypatch):
    """player_over_browser and player_on_screen share the poll's window list."""
    overlay_desktop(lr, monkeypatch, PAUSED)
    calls, windows = [], lr._windows
    monkeypatch.setattr(lr, "_windows", lambda: calls.append(1) or windows())
    assert not lr.player_in_front() and len(calls) == 1


def test_both_reset_readers_say_their_own_failure(lr, monkeypatch, capsys):
    """One message must not hide the other."""
    import time
    wer_log(lr, monkeypatch, "", code=5)
    assert lr.gpu_reset_hold() == "" and lr.gpu_resets_since(time.time() - 60) is None
    err = capsys.readouterr().err
    assert "GPU work does not wait after a GPU timeout, and a job on the GPU at one is not stopped" in err
    assert "not restarted for a lost GPU context" in err


def test_resets_since_an_old_start_read_every_event_back_to_it(lr, monkeypatch):
    """The newest 200 WER events can end before an old t0."""
    import time
    calls = wer_log(lr, monkeypatch, "")
    lr.gpu_resets_since(time.time() - 6 * 3600)
    lr.gpu_resets_since(time.time() - 60)
    assert "/c:20000" in calls[0] and "/c:200" in calls[1]
    assert all("EventData[Data='LiveKernelEvent']" in c[3] for c in calls), "only live-kernel reports are read"


def test_a_dump_in_the_repeated_hour_counts_from_the_later_instant(lr, monkeypatch):
    """When daylight-saving time ends the local hour repeats; the later instant holds GPU work longer. The
    module's clock is a fake zone (UTC+2, then UTC+1 from 2026-10-25 01:00 UTC), so 02:00-03:00 local repeats
    on every machine, whatever its own zone."""
    import calendar
    import time
    import types
    end = calendar.timegm((2026, 10, 25, 1, 0, 0))

    def localtime(t):
        return time.gmtime(t + (7200 if t < end else 3600))

    def mktime(fields):
        return float(calendar.timegm(tuple(fields[:6])) - (7200 if fields[8] == 1 else 3600))

    monkeypatch.setattr(lr, "time", types.SimpleNamespace(strptime=time.strptime, mktime=mktime, localtime=localtime))
    first, later = calendar.timegm((2026, 10, 25, 0, 30, 0)), calendar.timegm((2026, 10, 25, 1, 30, 0))
    assert lr._local_minute("20261025-0230") == later == first + 3600
    assert lr._local_minute("20261025-0130") == first - 3600          # before the repeat: one instant only
    assert lr._local_minute("20261025-0330") == later + 3600          # after it: one instant only
    assert lr._local_minute("20261025-0230") - lr._local_minute("20261025-0130") == 7200


# ---- the lock's owner: the pid before ' since' (the name is free text), alive only if created before the lock

def test_a_job_name_that_reads_pid_and_a_number_does_not_hide_the_owner(lr):
    import re
    line = lr.owner_line("rapid 4k timing")
    assert line.startswith("rapid-4k timing pid ") and lr.parse_owner(line)[0] == os.getpid()
    assert int(re.search(r"pid (\d+)", line).group(1)) == os.getpid()      # other checkouts' first-match readers
    assert lr.parse_owner("stupid 4 pid 1234 since 2026-10-03 12:00:00\n")[0] == 1234   # an older writer's line
    assert lr.parse_owner("x pid 77\n") == (77, None) and lr.parse_owner(None) == (None, None)
    lr.LOCK.parent.mkdir(parents=True, exist_ok=True)
    assert lr.try_take("rapid 4k")
    lr.release()
    assert not lr.LOCK.exists(), "its own lock was not released"


def test_a_lock_whose_owner_pid_now_names_a_newer_process_is_cleared(lr, monkeypatch):
    """A killed locked_run left its lock, and Windows gave its pid to a process started later: that process is not
    the owner (the rule jobs/gpulock.py has), so the lock is cleared once it is a minute old."""
    import time
    import psutil
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    monkeypatch.setattr(lr, "_older_waiter", lambda since=None, lock=None: False)
    lock = lr.LOCK
    lock.mkdir(parents=True)
    taken = psutil.Process().create_time() - 3600              # an hour before this process (the 'new' one) began
    (lock / "owner.txt").write_text(f"old job pid {os.getpid()} since then epoch {taken:.0f}\n")
    t = time.time() - 120
    os.utime(lock, (t, t))
    assert lr._take_once("next", {}) is None and not lock.exists()
    assert lr.owner_alive(os.getpid(), time.time()) and not lr.owner_alive(os.getpid(), taken)


def test_a_live_owner_survives_a_clock_step_and_the_repeated_hour(lr):
    """The clock set back a little after the owner started (a time sync), or an older writer's local time in the
    hour the clocks go back (it repeats): the live owner keeps its lock."""
    import time
    import psutil
    started = psutil.Process().create_time()
    assert lr.owner_alive(os.getpid(), started - 30)                     # the lock's time 30 s before the start
    local = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started - 1800))
    since = lr.parse_owner(f"old pid {os.getpid()} since {local}\n")[1]
    assert since >= started + 1800 - 1 and lr.owner_alive(os.getpid(), since)   # read as its latest meaning


# ---- page titles are not players; browsers and media-session app IDs by whole names

@pytest.mark.parametrize("exe, title", [("msedge.exe", "app.config.ts at main · someone/repo · GitHub - Microsoft Edge"),
                                        ("chrome.exe", "Film.2160p.mkv - Google Search - Google Chrome"),
                                        ("firefox.exe", "Lux Acris")])
def test_a_browser_page_titled_like_a_video_is_not_a_player(lr, monkeypatch, exe, title):
    front(lr, monkeypatch, exe, title, sessions=[])
    assert not lr.player_title(exe, [title])
    assert not lr.player_in_front()


def test_browsers_and_their_sessions_are_known_by_whole_names(lr):
    assert lr._is_browser("msedge.exe") and lr._is_browser("Arc.exe")
    assert not lr._is_browser("archiver.exe") and not lr._is_browser("operator.exe")
    assert lr._app_is("ChromeBeta", ("chrome",)) and lr._app_is("Microsoft.MicrosoftEdge.Stable_8wekyb3d8bbwe!App",
                                                                   ("msedge", "microsoftedge"))
    assert lr._app_is("TheBrowserCompany.Arc_ttt!Arc", ("arc",)) and not lr._app_is("Windows.Search", ("arc",))
    assert lr._app_is("mpc-hc64.exe", ("mpc-hc64",)) and not lr._app_is("vlcx", ("vlc",))
    assert not lr.browser_playing("operator.exe", 1, sessions=[("Opera", "Playing")], windows=[])


# ---- other apps in front that play: a Playing media session of their own

@pytest.mark.parametrize("exe, app, playing", [("Plex.exe", "tv.plex.desktop", True), ("Plex.exe", "Plex.exe", True),
                                               ("Plex.exe", "tv.plex.desktop", False),
                                               ("Code.exe", "Code.exe", True),     # an editor never counts
                                               ("Notes.exe", "Spotify.exe", True)])   # another app's session
def test_an_app_in_front_playing_media_of_its_own_counts_as_a_player(lr, monkeypatch, exe, app, playing):
    front(lr, monkeypatch, exe, "Home", sessions=[(app, "Playing" if playing else "Paused")])
    expected = playing and exe == "Plex.exe"
    assert lr.player_in_front() is expected


def test_a_store_app_in_its_frame_counts_by_its_model_id(lr, monkeypatch):
    """Netflix or Movies & TV run in ApplicationFrameHost.exe's window; the app is the process of its child
    window, and its session's app ID is that process's model ID."""
    app = "4DF9E0F8.Netflix_mcm4njqhnhss8!Netflix.App"
    front(lr, monkeypatch, "ApplicationFrameHost.exe", "Netflix", sessions=[(app, "Playing")])
    monkeypatch.setattr(lr.u32, "GetForegroundWindow", lambda: 5)
    monkeypatch.setattr(lr, "_window_pids", lambda hwnd: {(6, 777)} if hwnd == 5 else set())
    monkeypatch.setattr(lr, "_app_model_id", lambda pid: app if pid == 777 else "")
    assert lr.app_playing("applicationframehost.exe", 1, 5, sessions=[(app, "Playing")])
    assert not lr.app_playing("applicationframehost.exe", 1, 5, sessions=[(app, "Paused")])
    assert not lr.app_playing("applicationframehost.exe", 1, 5, sessions=[("Spotify.exe", "Playing")])


def test_media_sessions_are_shared_by_the_guards_of_the_machine(lr, monkeypatch):
    """One PowerShell call serves every waiting job: the sessions go to a file beside the lock."""
    calls = []
    lr.LOCK.parent.mkdir(parents=True, exist_ok=True)

    def run(*a, **k):
        calls.append(1)
        return type("R", (), {"stdout": "Plex.exe|Playing\nok\n"})()
    monkeypatch.setattr(lr.subprocess, "run", run)
    assert lr.media_sessions() == [("Plex.exe", "Playing")] and len(calls) == 1
    lr._MEDIA_CACHE[:] = [0.0, None]                           # another process: its own cache is empty
    assert lr.media_sessions() == [("Plex.exe", "Playing")] and len(calls) == 1
    assert lr.media_sessions(max_age=0.0) == [("Plex.exe", "Playing")] and len(calls) == 2   # too old: read again
    import json
    import time
    lr._shared_sessions_path().write_text(json.dumps({"at": time.time() - 8, "sessions": [["Vlc.exe", "Playing"]]}))
    lr._MEDIA_CACHE[:] = [0.0, None]
    assert lr.media_sessions(max_age=10.0) == [("Vlc.exe", "Playing")] and len(calls) == 2
    assert lr._MEDIA_CACHE[0] <= time.monotonic() - 7.5       # kept as old as the reading: 2 s more, not 10


# ---- the job's processes: a kill-on-close Job object

def test_a_worker_whose_parent_exited_is_ended_with_the_job(lr, monkeypatch, tmp_path, capsys):
    """Before the Job object only parent links found the job's processes: a worker left by a launcher that
    returned ran on, unlocked, after locked_run had released the lock."""
    import psutil
    monkeypatch.setattr(lr, "player_in_front", lambda: False)
    monkeypatch.setattr(lr, "POLL", 0.05)
    pid_file = tmp_path / "worker.pid"
    code = lr.run(orphan_job(pid_file), "test")
    assert code == 0, f'orphan launcher exited {code}: {pid_file} held {pid_text(pid_file)!r}'
    pid = int(pid_file.read_text())
    try:
        psutil.Process(pid).wait(10)
    except psutil.NoSuchProcess:
        pass
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    assert "processes the job left running" in capsys.readouterr().err


def test_the_tree_has_the_jobs_processes_whose_parent_exited(lr, monkeypatch):
    """Paused and ended with the job: the processes of its Job object, not only root's descendants."""
    import subprocess
    import sys
    import psutil
    root = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], creationflags=0x08000000)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], creationflags=0x08000000)
    try:
        fake = type("Job", (), {"pids": lambda self: [root.pid, other.pid, os.getpid()]})()
        monkeypatch.setattr(lr, "_TREE", [lr._winjob().Tree(root.pid, fake)])
        pids = [p.pid for p in lr._tree(psutil.Process(root.pid))]
        assert pids[0] == root.pid and other.pid in pids and os.getpid() not in pids   # never locked_run itself
    finally:
        for p in (root, other):
            p.kill()
            p.wait()


def test_a_release_waits_out_a_reader_holding_the_owner_file(lr, monkeypatch, tmp_path):
    """A scanner or another job's reader keeps owner.txt open for a moment: release waits it out (a few seconds)
    instead of leaving a lock that blocks every job until this process exits."""
    import threading
    import time
    lock = tmp_path / "gpu-bench.lock"
    monkeypatch.setattr(lr, "LOCK", lock)
    lock.mkdir()
    (lock / "owner.txt").write_text(lr.owner_line("x"))
    opened = threading.Event()

    def reader():
        with open(lock / "owner.txt") as f:
            opened.set()
            time.sleep(1.5)
            f.read()
    thread = threading.Thread(target=reader)
    thread.start()
    opened.wait(5)
    lr.release()
    thread.join()
    assert not lock.exists()


@pytest.mark.parametrize("in_a_job", [True, False])
def test_a_second_ctrl_c_ends_the_job_before_the_lock_is_released(lr, monkeypatch, tmp_path, capsys, in_a_job):
    """The first Ctrl+C reaches the job (it shares the console) and locked_run waits for it; a second one ends
    the job before the lock is released, never leaving it running without the lock. Also when Windows gave no Job object (whose
    closing would end it anyway)."""
    import subprocess
    import sys
    import psutil
    started = {}
    real_start = lr._winjob().start

    def start(cmd, **kw):
        if in_a_job:
            child, job, why = real_start(cmd, **kw)
        else:
            child, job, why = subprocess.Popen(cmd, **kw), None, 'no Job object (a test)'
        started['pid'] = child.pid
        waits = [0]
        real_wait = child.wait

        def wait(timeout=None):
            waits[0] += 1
            if waits[0] == 1:
                raise KeyboardInterrupt                  # the second Ctrl+C, while waiting for the job
            return real_wait(timeout)
        child.wait = wait
        return child, job, why
    monkeypatch.setattr(lr._winjob(), "start", start)
    polls = iter([False, False])

    def first_interrupt():
        if next(polls, None) is None:
            raise KeyboardInterrupt                      # the first Ctrl+C, in the poll loop
        return False
    monkeypatch.setattr(lr, "player_in_front", first_interrupt)
    monkeypatch.setattr(lr, "POLL", 0.05)
    with pytest.raises(KeyboardInterrupt):
        lr.run([sys.executable, "-c", "import time; time.sleep(60)"], "test")
    assert not psutil.pid_exists(started['pid']) or psutil.Process(started['pid']).status() == psutil.STATUS_ZOMBIE
    assert "interrupted again: ending the job" in capsys.readouterr().err
