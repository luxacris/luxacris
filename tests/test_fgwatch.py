# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import re
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Win32 foreground watcher')


@pytest.fixture(scope='module')
def fgwatch():
    from scripts import fgwatch
    return fgwatch


def test_a_reused_pid_is_not_the_test_process(fgwatch):
    ours = {100: 5, 200: None}
    assert fgwatch.is_ours(100, ours, created=lambda pid: 5)
    assert not fgwatch.is_ours(100, ours, created=lambda pid: 9)   # the test process exited, a user app got its pid
    assert not fgwatch.is_ours(100, ours, created=lambda pid: fgwatch.GONE)
    assert not fgwatch.is_ours(300, ours, created=lambda pid: 5)
    # recorded unreadable (access denied): ours only while the pid is still unreadable
    assert fgwatch.is_ours(200, ours, created=lambda pid: None)
    assert not fgwatch.is_ours(200, ours, created=lambda pid: 9)


def test_exited_children_are_forgotten_and_never_recorded(fgwatch):
    """A child that has exited leaves the tree, so a program that later gets its pid (a Task Manager)
    never counts as the tests' window. A child whose time cannot be read because it is gone is not
    recorded at all, and one that exits later is dropped."""
    times = {1: 100, 10: 200, 11: fgwatch.GONE, 12: 300}
    tree = {10: 1, 11: 1, 12: 10, 13: 99}
    found = fgwatch.descendants(1, tree, created=times.get, root_created=100)
    assert found == {1: 100, 10: 200, 12: 300}
    times[12] = fgwatch.GONE                     # the grandchild exits
    fgwatch.refresh(found, 1, 100, created=times.get, parent={10: 1})
    assert found == {1: 100, 10: 200}
    times[12] = 900                              # a user app gets its pid: not a child of 10, not ours
    fgwatch.refresh(found, 1, 100, created=times.get, parent={10: 1, 12: 4})
    assert 12 not in found and not fgwatch.is_ours(12, found, created=times.get)


def test_a_window_whose_process_exits_at_once_is_judged_by_the_tree_it_was_in(fgwatch):
    """The window's process time is read the moment the window is seen; the tree it is judged
    against is the one before the refresh that would drop the exited process."""
    G = fgwatch.GONE
    ours = {1: 100, 10: 200}
    times = {1: 100, 10: G, 4: 50}               # 10 showed a window and exited before the refresh
    assert fgwatch.belongs(10, 200, ours, {10: 1}, created=times.get)
    assert fgwatch.belongs(10, G, ours, {}, created=times.get)      # exited before its time was read
    assert not fgwatch.belongs(10, 900, ours, {10: 4}, created=times.get)    # a user app now has pid 10
    fgwatch.refresh(ours, 1, 100, created=times.get, parent={})
    assert 10 not in ours                        # the refresh forgets it: hence judged before
    # a child started after the last refresh (not recorded yet), seen through the snapshot
    times.update({20: 300, 21: 310})
    assert fgwatch.belongs(21, 310, ours, {21: 20, 20: 1}, created=times.get)
    assert not fgwatch.belongs(21, 310, ours, {21: 20, 20: 4}, created=times.get)   # the user's tree
    times[20] = 400                              # 'parent' newer than the child: pid 20 was reused
    assert not fgwatch.belongs(21, 310, ours, {21: 20, 20: 1}, created=times.get)
    assert not fgwatch.belongs(30, G, ours, {30: 1}, created=times.get)     # unknown and gone: can't say


def test_a_recorded_pid_whose_process_cannot_be_read_now_is_not_the_tests(fgwatch):
    """The tests' own processes can be read: a recorded pid whose process cannot be read when its window is seen
    (access denied) is another process's now. One that has exited still counts (a window of a process that ends
    at once), and so does a pid recorded unreadable."""
    ours = {10: 200}
    assert not fgwatch.belongs(10, None, ours, {}, created={}.get)
    assert fgwatch.belongs(10, fgwatch.GONE, ours, {}, created={}.get)
    assert fgwatch.belongs(10, None, {10: None}, {}, created={}.get)


def test_a_test_verdict_names_the_ancestors_behind_it(fgwatch):
    """Each link from the window's process up to the first process of the tree: pid, exe and creation time,
    through the links Births recorded or the snapshot of the moment."""
    T = fgwatch.filetime_now()
    born = {(9102, T + 2): (9101, T + 1), (9101, T + 1): (9001, None)}
    lives = fgwatch.Lifetimes()
    lives.spans[(9001, T)] = None                # held by the tree when 9101 started
    exe = {9102: 'msrdc.exe', 9101: 'cmd.exe'}.get
    assert (fgwatch.ancestry(9102, T + 2, {}, born, {}, {}, created={}.get, lives=lives, exe=exe)
            == f'9102 msrdc.exe {fgwatch.clock(T + 2)} <- 9101 cmd.exe {fgwatch.clock(T + 1)} '
               f'<- 9001 ? time not known tree')
    assert (fgwatch.ancestry(21, T + 310, {21: 20, 20: 1}, {}, {1: T + 100}, {}, created={20: T + 300, 1: T + 100}.get,
                             exe=lambda pid: 'python.exe')
            == ' <- '.join(f'{p} python.exe {fgwatch.clock(t)}'
                           for p, t in ((21, T + 310), (20, T + 300), (1, T + 100)))
            + ' tree')
    # a chain that reaches no process of the tree is printed up to where it ends
    assert fgwatch.ancestry(30, T + 310, {30: 4}, {}, {}, {}, created={4: fgwatch.GONE}.get,
                            exe=lambda pid: '') == f'30 ? {fgwatch.clock(T + 310)} <- 4 ? exited'
    assert re.fullmatch(r'\d\d:\d\d:\d\d\.\d{3}', fgwatch.clock(T))


def test_a_child_older_than_its_parent_is_not_its_child(fgwatch):
    times = {1: 100, 10: 50}
    assert fgwatch.descendants(1, {10: 1}, created=times.get, root_created=100) == {1: 100}


def test_the_test_tree_is_found_with_creation_times(fgwatch):
    import os
    tree = fgwatch.descendants(os.getppid())
    assert os.getpid() in tree and tree[os.getpid()] == fgwatch.created(os.getpid())


def test_an_exited_process_reads_as_gone(fgwatch):
    child = subprocess.Popen([sys.executable, '-c', 'pass'])
    assert fgwatch.created(child.pid) != fgwatch.GONE or child.poll() is not None
    child.wait()
    assert fgwatch.created(child.pid) == fgwatch.GONE     # exited (its handle is still open here)
    del child
    assert fgwatch.created(0xFFFFFFF0) == fgwatch.GONE    # no process has this pid


def test_the_watcher_runs_a_command_and_passes_on_its_status():
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / 'scripts' / 'fgwatch.py'
    result = subprocess.run([sys.executable, str(script), '--', sys.executable, '-c', 'raise SystemExit(5)'],
                            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert result.returncode == 5, result.stdout + result.stderr
    assert 'caused by the test process tree' in result.stdout


def test_a_window_from_the_child_of_an_exited_test_process_is_the_tests(fgwatch):
    """A test process that started a child and exited: the child keeps its pid as its parent's, and the tree
    remembers every process it has seen (ever), so the child's window is the tests', even under a pid Windows has
    given to a newer process since."""
    G = fgwatch.GONE
    ever = {1: 100, 10: 200}                     # 10: an intermediate seen in the tree, exited since
    lives = fgwatch.Lifetimes()
    lives.spans = {(1, 100): None, (10, 200): 350}    # 10 was held until 350
    times = {1: 100, 10: G, 11: 300}
    assert fgwatch.lineage(11, 300, {11: 10}, ever, 100, times.get, lives=lives) == 'ours'
    times[10] = 900                              # pid 10 reused by a process started after the child
    assert fgwatch.lineage(11, 300, {11: 10}, ever, 100, times.get, lives=lives) == 'ours'
    times.update({10: 250, 4: 50})               # pid 10 is another process, older than the child: its parent
    assert fgwatch.lineage(11, 300, {11: 10, 10: 4}, ever, 100, times.get, lives=lives) == ''


def test_a_pid_the_tree_once_had_leads_to_it_only_while_it_was_the_trees(fgwatch):
    """A process started during the run (msrdc.exe, 'Remote Desktop': a Windows service starts it for WSLg
    when any program runs WSL, or the user opens it) whose parent has exited: its parent pid had once been a test
    process's, which exited before; Windows gave the pid to another program. Not traced to the tests: the span in
    which the pid was the tree's ended before the process started. It is listed apart ('started'), not counted.
    Without the spans (a pid alone), nothing says whose it was."""
    G = fgwatch.GONE
    ever = {1: 100, 10: 200}
    lives = fgwatch.Lifetimes()
    lives.spans = {(1, 100): None, (10, 200): 250}
    times = {1: 100, 10: G, 11: 300, 12: 240}
    assert fgwatch.lineage(11, 300, {11: 10}, ever, 100, times.get, lives=lives) == ''
    assert fgwatch.lineage(12, 240, {12: 10}, ever, 100, times.get, lives=lives) == 'ours'   # while it was
    assert fgwatch.lineage(12, 240, {12: 10}, ever, 100, times.get) == ''
    ours = {1: 100, 10: 200}                     # 10 not refreshed out yet
    assert not fgwatch.belongs(11, 300, ours, {11: 10}, times.get, lives)
    assert fgwatch.belongs(12, 240, ours, {12: 10}, times.get, lives)
    assert not fgwatch.belongs(12, 240, ours, {12: 10}, times.get)
    assert fgwatch.judge(11, 300, 'msrdc.exe', ours, {11: 10}, ever, 100, {}, times.get, lives) == 'started'


def test_a_parent_pid_of_a_process_older_than_the_test_process_with_that_pid_is_not_the_tests(fgwatch):
    """A program of the user's running since before the run, whose parent exited long ago: its parent pid
    is a test process's now. Not the tests', whether that test process still runs or has just exited, and
    whatever lies between: a process whose time cannot be read (a service, access denied) ends the chain."""
    G = fgwatch.GONE
    lives = fgwatch.Lifetimes()
    lives.spans = {(1, 100): None, (7, 300): None}
    ours = {1: 100, 7: 300}
    times = {1: 100, 7: 300, 50: 40, 60: None}
    assert not fgwatch.belongs(50, 40, ours, {50: 7}, times.get, lives)
    times[7] = G                                 # the test process has just exited
    assert not fgwatch.belongs(50, 40, ours, {50: 7}, times.get, lives)
    times[7] = 300
    assert not fgwatch.belongs(50, 40, ours, {50: 60, 60: 7}, times.get, lives)    # through an unreadable one
    assert fgwatch.lineage(50, 40, {50: 7}, {1: 100, 7: 300}, 100, times.get, lives=lives) == ''
    assert fgwatch.judge(50, 40, 'msrdc.exe', ours, {50: 60, 60: 7}, {1: 100, 7: 300}, 100, {}, times.get,
                         lives) == ''


def test_births_read_the_parent_as_it_is_now(fgwatch):
    """A test process exits and Windows gives its pid to a program of the user's between two looks, and that
    program starts another: the link names the user's program, not the test process that had the pid."""
    times = {1: 100, 4: 10, 10: 200}
    births = fgwatch.Births(run_start=100, created=times.get)
    births.look({1: 4, 4: 0, 10: 1})
    times.update({10: 260, 11: 270})
    births.look({1: 4, 4: 0, 10: 4, 11: 10})
    assert births.born[(11, 270)] == (10, 260)
    lives = fgwatch.Lifetimes()
    lives.spans = {(1, 100): None, (10, 200): 255}
    assert fgwatch.lineage(11, 270, {11: 10}, {1: 100, 10: 200}, 100, times.get, births.born, lives) == ''


def test_the_tree_is_held_open_until_it_has_exited(fgwatch):
    """A process of the tree keeps its pid while it is held; once it has exited it is let go, and its span ends."""
    child = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    lives = fgwatch.Lifetimes()
    try:
        t = fgwatch.created(child.pid)
        lives.update({child.pid: t, 0xFFFFFFF0: 5, child.pid + 1: fgwatch.GONE})
        assert lives.spans == {(child.pid, t): None} and lives.covers(child.pid, fgwatch.filetime_now())
        assert not lives.covers(child.pid, t - 1)
        child.stdin.close()
        child.wait(30)
        lives.update({})
        end = lives.spans[(child.pid, t)]
        assert end is not None and not lives.handles
        assert lives.covers(child.pid, end) and not lives.covers(child.pid, end + 1)
        lives.update({child.pid: t + 1})         # not the process with that time: not held
        assert (child.pid, t + 1) not in lives.spans
    finally:
        lives.close()
        if child.poll() is None:
            child.kill()


def test_a_window_through_an_exited_launcher_is_the_tests_by_the_recorded_links(fgwatch):
    """`cmd /c start x` from a test: the cmd exits before the tree is refreshed. Births recorded its parent while it
    ran, so x leads to the tests. A process another program started during the run (another test run, an
    updater) whose parent has exited is not the tests': no recorded link leads to the tree."""
    G = fgwatch.GONE
    times = {1: 100, 30: 290, 31: 300, 32: 310, 4: 10, 50: 295, 51: 305}
    births = fgwatch.Births(run_start=100, created=times.get)
    births.look({1: 4, 30: 1, 31: 30, 50: 4, 51: 50})        # the cmd (30) and x (31) seen while the cmd ran
    times.update({30: G, 50: G})                             # both launchers exit
    ever = {1: 100}
    assert fgwatch.lineage(31, 300, {31: 30}, ever, 100, times.get, births.born) == 'ours'
    assert fgwatch.lineage(31, 300, {31: 30}, ever, 100, times.get) == ''        # no record: not the tests'
    assert fgwatch.lineage(51, 305, {51: 50}, ever, 100, times.get, births.born) == ''
    times[32] = 310                                          # a child of x, started later, through the live x
    assert fgwatch.lineage(32, 310, {32: 31, 31: 30}, ever, 100, times.get, births.born) == 'ours'
    assert fgwatch.lineage(31, G, {31: 30}, ever, 100, times.get, births.born) == ''     # gone: can't say


def test_births_keep_the_links_of_processes_that_have_exited(fgwatch):
    times = {1: 100, 4: 10, 30: 200, 31: 210}
    births = fgwatch.Births(run_start=100, created=times.get)
    births.look({1: 4, 4: 0})
    assert births.born == {}                                 # running before the run: no record needed
    births.look({1: 4, 4: 0, 30: 1, 31: 30})
    births.look({1: 4, 4: 0, 31: 30})                        # 30 has exited
    assert births.born == {(30, 200): (1, 100), (31, 210): (30, 200)} and 30 not in births.known


def test_a_terminal_window_is_listed_and_never_counted(fgwatch):
    """Windows Terminal shows a console program's window with no parent link to it. Both ways round it is listed
    ('terminal') and judged neither the tests' nor the user's: a Win+R cmd of the user's that starts a new
    Windows Terminal while the tests start (hidden) console hosts, and a console of the tests' that opens as a tab
    in a Windows Terminal running since before the run. One the tests started themselves is theirs; a window
    whose window and thread are both gone cannot be traced ("TEST?")."""
    times = {1: 100, 4: 10, 5: 250, 6: 295, 8: 50, 9: 260, 10: 296, 11: 300, 12: 310}
    births = fgwatch.Births(run_start=100, created=times.get)
    # 5: a test process, 6: the hidden console host it started; 9, 10: the user's cmd and its host; 11: the
    # Windows Terminal that cmd opened (started by the system's 4); 8: one running before the run; 12: started
    # by a test process
    births.look({1: 4, 4: 0, 8: 4, 5: 1, 6: 5, 9: 4, 10: 9, 11: 4, 12: 5})
    ever = {1: 100}

    def judge(pid, exe):
        return fgwatch.judge(pid, times.get(pid), exe, {1: 100}, {}, ever, 100, births.born, times.get)
    assert judge(11, 'WindowsTerminal.exe') == 'terminal' and judge(11, 'OpenConsole.exe') == 'terminal'
    assert judge(8, 'WindowsTerminal.exe') == 'terminal'     # a tab in a terminal running before the run
    assert judge(12, 'WindowsTerminal.exe') == 'ours'
    assert judge(8, 'notepad.exe') == ''                      # running before the run: the user's
    assert judge(11, 'notepad.exe') == 'started'              # started during the run, not traced to the tests
    assert judge(0, '') == fgwatch.WINDOW_GONE
    assert fgwatch.thread_process(0) == 0


def test_the_report_exits_97_on_a_violation_and_the_status_otherwise(fgwatch, capsys):
    assert fgwatch.report(0, [], 5) == 5
    assert fgwatch.report(0, [(0.0, '', 'hwnd=1')], 5) == 5
    for how in ('ours', fgwatch.WINDOW_GONE):
        assert fgwatch.report(0, [(0.0, how, 'hwnd=1')], 5) == 97
    assert 'exit 97' in capsys.readouterr().out
    assert fgwatch.report(0, [(0.0, 'terminal', 'hwnd=1')], 5) == 5          # listed, not counted
    out = capsys.readouterr().out
    assert 'TERMINAL? ' in out and '1 terminal windows not traced' in out and 'exit 97' not in out
    assert fgwatch.report(0, [(0.0, 'started', 'hwnd=1; via 1 a.exe 01:00:00.000 <- 4 System 00:00:00.000')], 5) == 5
    out = capsys.readouterr().out
    assert 'UNATTRIBUTED? (started during the run' in out and '; via 1 a.exe' in out and 'exit 97' not in out
    assert '1 windows of processes started during the run and not traced' in out


def _main_with_a_window(fgwatch, monkeypatch, capsys, times, links, hwnd, tid=0, before=None):
    """Run main on a short command while a stand-in hook brings window hwnd (its thread tid) to the front once the
    command runs, calling before() first. times, links: creation times and parent links that stand in for (or
    add to) the real ones; the refreshed tree also remembers 9001, a test process seen earlier that has exited
    (and still held)."""
    import threading
    import time
    real_created, real_refresh, real_parents = fgwatch.created, fgwatch.refresh, fgwatch.parents

    def hook_thread(seen, ready):
        ready.ok, ready.tid = True, 0
        ready.set()

        def later():
            time.sleep(0.6)                                  # the command runs by now
            if before:
                before()
            seen(hwnd, tid)
        thread = threading.Thread(target=later, daemon=True)
        thread.start()
        return thread

    def refresh(ours, root, root_created, created=None, parent=None, ever=None, lives=None):
        real_refresh(ours, root, root_created, ever=ever, lives=lives)
        if ever is not None:
            ever[9001] = 50
        if lives is not None:
            lives.spans[(9001, 50)] = None       # held: it had pid 9001 since
    monkeypatch.setattr(fgwatch, 'hook_thread', hook_thread)
    monkeypatch.setattr(fgwatch, 'refresh', refresh)
    monkeypatch.setattr(fgwatch, 'created', lambda pid: times.get(pid) or real_created(pid))
    monkeypatch.setattr(fgwatch, 'parents', lambda: {**real_parents(), **links})
    code = fgwatch.main(['fgwatch.py', '--', sys.executable, '-c', 'import time; time.sleep(1.5)'])
    return code, capsys.readouterr().out


def test_main_judges_a_window_by_the_tree_it_remembers(fgwatch, monkeypatch, capsys):
    """main hears a window whose parent was a process of the tree that has exited: the remembered tree makes it
    the tests', and the run exits 97."""
    T = fgwatch.filetime_now() + 10 ** 8
    monkeypatch.setattr(fgwatch, 'window_process', lambda hwnd, tid=0: 9002 if hwnd == 4242 else 0)
    code, out = _main_with_a_window(fgwatch, monkeypatch, capsys, {9001: fgwatch.GONE, 9002: T}, {9002: 9001}, 4242)
    assert code == 97, out
    assert '1 caused by the test process tree' in out


def test_main_lists_a_window_started_during_the_run_and_not_traced_with_its_chain(fgwatch, monkeypatch, capsys):
    """A process started during the run by one running before it (here pid 4, the system's, as a service that
    starts programs for others would): listed apart with its chain as far as it goes, not counted."""
    T = fgwatch.filetime_now() + 10 ** 8
    monkeypatch.setattr(fgwatch, 'window_process', lambda hwnd, tid=0: 9202 if hwnd == 4244 else 0)
    code, out = _main_with_a_window(fgwatch, monkeypatch, capsys, {9202: T}, {9202: 4}, 4244)
    assert code == 0, out
    assert 'UNATTRIBUTED? (started during the run, not traced to the tests: not counted) hwnd=4244 pid=9202' in out
    assert '; via 9202 ' in out and ' <- 4 ' in out and '0 caused by the test process tree' in out


def test_a_failure_while_naming_the_chain_still_counts_the_window(fgwatch, monkeypatch, capsys):
    """The chain is only words: a failure while building it (a creation time the C library cannot read)
    leaves the change counted."""
    T = fgwatch.filetime_now() + 10 ** 8

    def fails(*args, **kwargs):
        raise OSError('a time it cannot read')
    monkeypatch.setattr(fgwatch, 'ancestry', fails)
    monkeypatch.setattr(fgwatch, 'window_process', lambda hwnd, tid=0: 9002 if hwnd == 4245 else 0)
    code, out = _main_with_a_window(fgwatch, monkeypatch, capsys, {9001: fgwatch.GONE, 9002: T}, {9002: 9001}, 4245)
    assert code == 97, out
    assert 'TEST hwnd=4245 pid=9002' in out and '; via ?' in out
    assert fgwatch.clock(0) == 'time 0'          # before 1970: Windows' C library refuses it


def test_main_follows_the_links_births_recorded(fgwatch, monkeypatch, capsys):
    """A launcher (9101) started during the run, under the remembered test process, starts the window's process
    and exits before the window comes up: only the links Births recorded while it ran lead to the tests."""
    T = fgwatch.filetime_now() + 10 ** 8
    times = {9001: fgwatch.GONE, 9101: T, 9102: T + 1}
    links = {9101: 9001, 9102: 9101}

    def launcher_exits():
        times[9101] = fgwatch.GONE
        del links[9101]
    monkeypatch.setattr(fgwatch, 'window_process', lambda hwnd, tid=0: 9102 if hwnd == 4243 else 0)
    code, out = _main_with_a_window(fgwatch, monkeypatch, capsys, times, links, 4243, before=launcher_exits)
    assert code == 97, out
    assert 'TEST hwnd=4243 pid=9102' in out
    via = out.split('; via ', 1)[1].splitlines()[0]
    assert via.startswith('9102 ') and ' <- 9101 ' in via and ' <- 9001 ' in via and via.endswith(' tree'), via


def test_main_lists_a_terminal_window_without_counting_it(fgwatch, monkeypatch, capsys):
    """A Windows Terminal (9202, started by a process of the system's) in front while a test process (9201) runs:
    main lists it and exits with the command's status."""
    T = fgwatch.filetime_now() + 10 ** 8
    real_exe = fgwatch.exe_of
    monkeypatch.setattr(fgwatch, 'exe_of',
                        lambda pid: {9201: 'conhost.exe', 9202: 'WindowsTerminal.exe'}.get(pid) or real_exe(pid))
    monkeypatch.setattr(fgwatch, 'window_process', lambda hwnd, tid=0: 9202 if hwnd == 4244 else 0)
    code, out = _main_with_a_window(fgwatch, monkeypatch, capsys, {9001: fgwatch.GONE, 9201: T, 9202: T + 1},
                                    {9201: 9001, 9202: 4}, 4244)
    assert code == 0, out
    assert 'TERMINAL? ' in out and '0 caused by the test process tree' in out


def test_main_traces_a_window_gone_by_its_events_thread(fgwatch, monkeypatch, capsys):
    """A window gone before it is read: main reads its process through the thread of the event."""
    T = fgwatch.filetime_now() + 10 ** 8
    real_thread = fgwatch.thread_process
    monkeypatch.setattr(fgwatch, 'thread_process', lambda tid: 9002 if tid == 777 else real_thread(tid))
    hwnd = 0x7ffffff0                                        # no such window
    code, out = _main_with_a_window(fgwatch, monkeypatch, capsys, {9001: fgwatch.GONE, 9002: T}, {9002: 9001},
                                    hwnd, tid=777)
    assert code == 97, out
    assert f'TEST hwnd={hwnd} pid=9002' in out


def test_the_tree_remembers_every_process_it_has_seen(fgwatch):
    times = {1: 100, 10: 200}
    ours, ever = {1: 100}, {}
    fgwatch.refresh(ours, 1, 100, created=times.get, parent={10: 1}, ever=ever)
    assert ours == ever == {1: 100, 10: 200}
    times[10] = fgwatch.GONE
    fgwatch.refresh(ours, 1, 100, created=times.get, parent={}, ever=ever)
    assert ours == {1: 100} and ever == {1: 100, 10: 200}


def test_the_foreground_hook_is_set_and_stops(fgwatch):
    """Changes are heard from Windows (EVENT_SYSTEM_FOREGROUND), not sampled: a window in front for a few
    milliseconds is seen. Nothing here changes the foreground."""
    import threading
    ready = threading.Event()
    thread = fgwatch.hook_thread(lambda hwnd, tid: None, ready)
    assert ready.wait(5) and ready.ok and ready.tid
    fgwatch.user.PostThreadMessageW(ready.tid, fgwatch.WM_QUIT, 0, 0)
    thread.join(5)
    assert not thread.is_alive()


def test_the_watcher_without_a_command_prints_its_usage():
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / 'scripts' / 'fgwatch.py'
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60,
                            stdin=subprocess.DEVNULL)
    assert result.returncode == 2 and 'usage: fgwatch.py -- <command...>' in result.stderr
    assert 'Traceback' not in result.stderr
