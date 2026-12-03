# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""luxacris/shader_write.py: two writers of one generated shader never share a temporary file."""
import threading

import pytest

from luxacris import shader_write
from luxacris.shader_write import write_once


def test_concurrent_writers_leave_one_whole_file_and_no_temporaries(tmp_path):
    path = tmp_path / 'luxacris-x-0123.glsl'
    text = '// shader\n' * 2000
    start = threading.Barrier(8)

    def writer():
        start.wait()
        write_once(path, text)
    threads = [threading.Thread(target=writer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert path.read_text(encoding='utf-8') == text
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_a_lost_replace_is_fine_only_when_the_other_writers_file_is_there(tmp_path, monkeypatch):
    path = tmp_path / 'luxacris-x-0123.glsl'

    def lose(self, target):
        raise PermissionError('in use')
    monkeypatch.setattr(shader_write.Path, 'replace', lose)
    with pytest.raises(PermissionError):
        write_once(path, 'mine')                    # nobody else wrote it: the failure stands
    path.write_text('theirs', encoding='utf-8')
    write_once(path, 'mine')                        # the other writer's file is there
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_a_write_that_fails_leaves_no_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / 'luxacris-x-0123.glsl'

    def full(self, *args, **kwargs):
        open(self, 'w').close()             # the temporary file is made, then the disk is full
        raise OSError(28, 'No space left on device')
    monkeypatch.setattr(shader_write.Path, 'write_text', full)
    with pytest.raises(OSError):
        write_once(path, 'mine')
    assert list(tmp_path.iterdir()) == []


def test_a_shader_marked_used_gets_its_time_off_the_calling_thread(tmp_path, monkeypatch):
    """apply_picture marks the shaders it loads on the GUI thread; their times are set on another thread, in
    order, to the time of each call (a write to the disk held the GUI thread 20-90 ms at a file change)."""
    import os
    import time
    first, second = tmp_path / 'a.glsl', tmp_path / 'b.glsl'
    for path in (first, second):
        path.write_text('x')
        os.utime(path, (1000.0, 1000.0))
    set_on, times = [], []
    real = os.utime

    def utime(p, value=None, *a, **k):
        set_on.append(threading.current_thread())
        times.append((p, value))
        return real(p, value, *a, **k)
    monkeypatch.setattr(shader_write.os, 'utime', utime)
    before = time.time()
    shader_write.mark_used(first)
    between = time.time()
    shader_write.mark_used(second)
    after = time.time()
    assert shader_write.marks_set()
    assert set_on and threading.current_thread() not in set_on
    assert [p for p, _ in times] == [first, second]                 # in the order asked
    (_, (a1, m1)), (_, (a2, m2)) = times
    assert a1 == m1 and before <= m1 <= between and a2 == m2 and between <= m2 <= after
    assert abs(first.stat().st_mtime - m1) < 1e-3 and abs(second.stat().st_mtime - m2) < 1e-3


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")    # the SystemExit that ends it
def test_the_marker_goes_on_after_any_error_and_its_wait_never_hangs(tmp_path, monkeypatch):
    """Any error of one mark leaves the thread setting the next; a marker thread that ended is started
    again at the next mark or wait, and marks_set returns instead of waiting for it."""
    import os
    import time
    path = tmp_path / 'a.glsl'
    path.write_text('x')
    os.utime(path, (1000.0, 1000.0))
    real, failures = os.utime, [RuntimeError('any'), SystemExit()]

    def utime(p, value=None, *a, **k):
        if failures:
            raise failures.pop(0)
        return real(p, value, *a, **k)
    monkeypatch.setattr(shader_write.os, 'utime', utime)
    shader_write.mark_used(path)                # RuntimeError: the thread goes on
    assert shader_write.marks_set(timeout=10) and len(failures) == 1
    shader_write.mark_used(path)                # SystemExit: the thread ends
    started = time.monotonic()
    shader_write.marks_set(timeout=10)          # True or False, but no wait for a thread that ended
    assert time.monotonic() - started < 5 and not failures
    shader_write.mark_used(path)                # a new thread sets it
    assert shader_write.marks_set(timeout=10) and path.stat().st_mtime > 1000.0
    assert not shader_write._PENDING


def test_prune_leaves_a_shader_whose_mark_is_still_waiting(tmp_path, monkeypatch):
    """A shader marked used at the start (the first video) whose time the marker has not set yet is not
    removed by the start's prune, whatever its old time says."""
    import os
    now = 1_000_000.0
    old = now - 5 * shader_write.KEEP_S
    used, other = tmp_path / 'a.glsl', tmp_path / 'b.glsl'
    for path in (used, other):
        path.write_bytes(b'x' * 400)
        os.utime(path, (old, old))
    real, release, waiting = os.utime, threading.Event(), threading.Event()

    def utime(p, value=None, *a, **k):
        waiting.set()
        release.wait(10)
        return real(p, value, *a, **k)
    monkeypatch.setattr(shader_write.os, 'utime', utime)
    try:
        shader_write.mark_used(used)
        assert waiting.wait(10)
        assert shader_write.prune(tmp_path, limit=0, now=now) == [other] and used.exists()
    finally:
        release.set()
    assert shader_write.marks_set(timeout=10) and not shader_write._PENDING


def test_the_shader_folder_is_bounded_least_recently_used_first(tmp_path):
    import os
    now = 1_000_000.0
    day = shader_write.KEEP_S

    def made(name, size, age):
        path = tmp_path / name
        path.write_bytes(b'x' * size)
        os.utime(path, (now - age, now - age))
        return path
    oldest = made('a.glsl', 400, 5 * day)
    used = made('b.glsl', 400, 4 * day)
    newer = made('c.glsl', 400, 3 * day)
    recent = made('d.glsl', 400, 60)
    cut = made('e.glsl.1234.tmp', 10, 2 * day)
    fresh_tmp = made('f.glsl.5678.tmp', 10, 60)
    (tmp_path / 'sub').mkdir()
    nested = made('sub/g.glsl', 4000, 9 * day)
    shader_write.mark_used(used)                         # loaded now: the newest
    shader_write.marks_set()
    os.utime(used, (now, now))
    removed = shader_write.prune(tmp_path, limit=900, now=now)
    # over the limit, the least recently used go first, down to the limit; nothing recent, no subfolder
    assert set(removed) == {cut, oldest, newer}
    assert used.exists() and recent.exists() and fresh_tmp.exists() and nested.exists()
    assert shader_write.prune(tmp_path, limit=900, now=now) == []
    shader_write.mark_used(tmp_path / 'gone.glsl')       # a file gone is no error
    shader_write.marks_set()
    # over the limit with only files used in the last KEEP_S left: none goes
    assert shader_write.prune(tmp_path, limit=10, now=now) == [] and used.exists() and recent.exists()
    assert set(shader_write.prune(tmp_path, limit=10, now=now + day)) == {fresh_tmp, used, recent}


def test_a_shader_used_while_the_folder_is_scanned_stays(tmp_path, monkeypatch):
    import os
    now = 1_000_000.0
    old = now - 5 * shader_write.KEEP_S
    first, second = tmp_path / 'a.glsl', tmp_path / 'b.glsl'
    for path in (first, second):
        path.write_bytes(b'x' * 400)
        os.utime(path, (old, old))
    scan = shader_write.Path.iterdir

    def iterdir(self):
        yield from scan(self)
        os.utime(first, (now, now))                     # a player loads it after the scan read its time
    monkeypatch.setattr(shader_write.Path, 'iterdir', iterdir)
    assert shader_write.prune(tmp_path, limit=0, now=now) == [second] and first.exists()


def test_the_player_starts_bounding_its_shader_folder(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris import player_shaders
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    folders = []
    monkeypatch.setattr(shader_write, 'prune_once', folders.append)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    try:
        assert folders == [player_shaders.SHADER_CACHE]
    finally:
        window.close()


def test_the_player_bounds_its_shader_folder_once_and_never_waits_for_it(tmp_path, monkeypatch):
    import threading
    calls = []
    monkeypatch.setattr(shader_write, '_PRUNED', set())
    monkeypatch.setattr(shader_write, 'prune', lambda folder: calls.append(folder))
    shader_write.prune_once(tmp_path)
    shader_write.prune_once(tmp_path)
    for thread in threading.enumerate():
        if thread.name == 'luxacris-shader-prune':
            thread.join(5)
    assert calls == [tmp_path]


def test_plain_reads_a_comment_marker_inside_another_comment_as_text():
    """A '/*' inside a line comment opens no block comment (the code after it stays), and a '//' inside a
    block comment ends nothing; directives stay as they are."""
    text = ('//!HOOK MAIN\n//!DESC x\n// see docs/*.md\nvec4 a = vec4(1.0); // and\n'
            'vec4 b = a; /* one // two */ vec4 c = b;\n    // only a comment\n\nvec4 d = c; // end */\n')
    assert shader_write.plain(text) == ('//!HOOK MAIN\n//!DESC x\nvec4 a = vec4(1.0);\nvec4 b = a;  vec4 c = b;\n'
                                        '\nvec4 d = c;\n')


def test_neutral_names_leave_a_buffers_data_as_it_is():
    """The hex lines after a //!BUFFER block's directives are its data, as after a //!TEXTURE's: never renamed."""
    text = ('//!BUFFER table\n//!VAR float weights[2]\n//!STORAGE\nbeefcafe0000803f\n\n'
            '//!HOOK MAIN\n//!BIND table\nvec4 hook() { return vec4(weights[0]); }\n')
    out = shader_write.neutral_names(text).split('\n')
    assert out[3] == 'beefcafe0000803f' and out[1] == '//!VAR float n0[2]'
    assert out[7] == 'vec4 hook() { return vec4(n0[0]); }'


def test_neutral_names_keep_a_parameters_name():
    """mpv sets a //!PARAM by its name (glsl-shader-opts), so the name is the file's interface: it stays in its
    block and in the code, with the block's value line, while the shader's own names go."""
    text = ('//!PARAM my_size\n//!TYPE DYNAMIC int\n//!MINIMUM 1\n//!MAXIMUM 9\n4\n\n'
            '//!HOOK LUMA\n//!BIND HOOKED\nint twice(int value) { return 2 * value; }\n'
            'vec4 hook() { return vec4(float(twice(my_size))); }\n')
    out = shader_write.neutral_names(text)
    assert out.startswith('//!PARAM my_size\n//!TYPE DYNAMIC int\n//!MINIMUM 1\n//!MAXIMUM 9\n4\n\n')
    assert out.endswith('int n0(int n1) { return 2 * n1; }\nvec4 hook() { return vec4(float(n0(my_size))); }\n')
    assert shader_write.own_names(text) == {'twice', 'value'} and shader_write.own_names(out) == {'n0', 'n1'}
    # a name that is no parameter's goes, also where a parameter of another text has it
    assert 'my_size' not in shader_write.neutral_names(text.replace('//!PARAM my_size', '//!PARAM other'))


def test_neutral_names_refuse_a_parameter_named_like_their_own():
    """A parameter keeps its name and the shader's own names become prefix + a number: a parameter named so
    would share its name with one of them (twice(n0) became n0(n0)). It is refused; with another prefix nothing
    clashes."""
    text = ('//!PARAM n0\n//!TYPE DYNAMIC int\n//!MINIMUM 1\n//!MAXIMUM 9\n4\n\n'
            '//!HOOK LUMA\n//!BIND HOOKED\nint twice(int value) { return 2 * value; }\n'
            'vec4 hook() { return vec4(float(twice(n0))); }\n')
    with pytest.raises(ValueError, match='n0'):
        shader_write.neutral_names(text)
    with pytest.raises(ValueError, match='n10'):        # the eleventh name given
        shader_write.neutral_names(text.replace('n0', 'n10'))
    out = shader_write.neutral_names(text, prefix='q')
    assert out.endswith('int q0(int q1) { return 2 * q1; }\nvec4 hook() { return vec4(float(q0(n0))); }\n')
    # a number alone decides: a parameter that only starts like the new names keeps its name
    assert 'twice' not in shader_write.neutral_names(text.replace('n0', 'n0_size'))
