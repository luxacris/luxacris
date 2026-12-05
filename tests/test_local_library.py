# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import json
import os

import pytest

from luxacris import local_library
from luxacris.local_library import DEFAULT_PATH, Entry, Library, is_finished, should_resume


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        self.now += 1
        return self.now


@pytest.fixture
def library(tmp_path):
    return Library(tmp_path / 'store' / 'library.json', clock=Clock())


def video(folder, name='movie.mkv', size=10):
    path = folder / name
    path.write_bytes(b'x' * size)
    return path


def test_default_path():
    assert DEFAULT_PATH.parts[-3:] == ('LuxAcris', 'Local', 'library.json')


@pytest.mark.parametrize('position, duration, finished', [
    (0, 0, False), (100, 0, False), (0, 7200, False), (6839, 7200, False), (6840, 7200, True),
    (7140, 7200, True), (7200, 7200, True), (900, 1000, False), (939, 1000, False),
    (940, 1000, True), (9499, 10000, False), (9500, 10000, True), (None, 50, False),
    (None, 100, False), (float('nan'), 7200, False),
    # A short video is watched only near its end: a 45 s trailer left at 0:02 is not.
    (2, 45, False), (31, 90, False), (43, 45, True), (86, 90, True),
])
def test_is_finished(position, duration, finished):
    assert is_finished(position, duration) is finished


@pytest.mark.parametrize('position, duration, resume', [
    (29.9, 7200, False), (30, 7200, True), (3600, 7200, True), (7150, 7200, False),
    (30, 0, True), (None, 7200, False),
])
def test_should_resume(position, duration, resume):
    assert should_resume(position, duration) is resume


def test_thresholds_are_patchable(monkeypatch):
    monkeypatch.setattr(local_library, 'RESUME_SECONDS', 1)
    monkeypatch.setattr(local_library, 'END_SECONDS', 1)
    assert should_resume(6, 10) and not is_finished(6, 10) and is_finished(9.5, 10)


def test_record_and_entry_round_trip(library, tmp_path):
    path = video(tmp_path)
    entry = library.record(path, 1234.5, 7200, aid=2, sid=5, external_subs=['a.srt', 'a.srt', 'b.ass'],
                           sid_external='b.ass')
    assert entry.position == 1234.5 and entry.aid == 2 and entry.sid == 5
    assert entry.external_subs == ['a.srt', 'b.ass'] and entry.sid_external == 'b.ass'
    loaded = Library(library.path).entry(path)
    assert loaded == entry and loaded.size == 10 and not loaded.watched
    assert loaded.remaining == 7200 - 1234.5


def test_finished_marks_watched_and_clears_tracks(library, tmp_path):
    path = video(tmp_path)
    library.record(path, 3000, 7200, aid=2, sid=3)
    entry = library.record(path, 7190, 7200, aid=2, sid=3, external_subs=['x.srt'], sid_external='x.srt')
    assert entry.watched and entry.position == 0
    assert (entry.aid, entry.sid, entry.external_subs, entry.sid_external) == (None, None, [], None)
    assert library.entry(path) == entry
    # A short peek keeps it watched; a real rewatch clears the flag.
    assert library.record(path, 10, 7200).watched
    assert not library.record(path, 600, 7200).watched


def test_entry_is_none_for_unknown_missing_or_resized(library, tmp_path):
    path = video(tmp_path)
    assert library.entry(path) is None
    library.record(path, 100, 7200)
    path.write_bytes(b'y' * 11)
    assert library.entry(path) is None
    path.write_bytes(b'z' * 10)
    assert library.entry(path) is not None
    path.unlink()
    assert library.entry(path) is None


def test_key_is_case_insensitive_and_absolute(library, tmp_path, monkeypatch):
    path = video(tmp_path, 'Movie.MKV')
    library.record(path, 100, 7200)
    upper = str(path).upper() if os.name == 'nt' else str(path)
    assert Library.key(upper) == Library.key(path)
    assert library.entry(upper).position == 100
    monkeypatch.chdir(tmp_path)
    assert Library.key('Movie.MKV') == Library.key(path)
    library.record('Movie.MKV', 200, 7200)
    assert [e.position for e in library.recent()] == [200]


def test_recent_order_limit_dedupe_and_missing(library, tmp_path):
    paths = [video(tmp_path, f'e{i}.mkv') for i in range(5)]
    for i, path in enumerate(paths):
        library.record(path, 100 + i, 7200)
    library.record(paths[1], 500, 7200)          # updated again → first, once
    paths[3].unlink()
    recent = library.recent()
    assert [os.path.basename(e.path) for e in recent] == ['e1.mkv', 'e4.mkv', 'e2.mkv', 'e0.mkv']
    assert [os.path.basename(e.path) for e in library.recent(limit=2)] == ['e1.mkv', 'e4.mkv']
    assert library.recent(limit=0) == []


def test_forget_and_clear(library, tmp_path):
    a, b = video(tmp_path, 'a.mkv'), video(tmp_path, 'b.mkv')
    library.record(a, 100, 7200)
    library.record(b, 100, 7200)
    library.forget(str(a).upper() if os.name == 'nt' else a)
    assert [os.path.basename(e.path) for e in library.recent()] == ['b.mkv']
    library.forget(tmp_path / 'never.mkv')
    library.clear()
    assert library.recent() == [] and library.path.exists()


def test_take_gives_back_what_it_forgot_and_put_back_restores_it(library, tmp_path):
    a, b, c = video(tmp_path, 'a.mkv'), video(tmp_path, 'b.mkv'), video(tmp_path, 'c.mkv')
    library.record(a, 100, 7200, aid=2)
    library.record(b, 200, 7200)
    library.record(c, 300, 7200)
    taken = library.take([a, str(b).upper() if os.name == 'nt' else b, tmp_path / 'never.mkv'])
    assert len(taken) == 2 and [os.path.basename(e.path) for e in library.recent()] == ['c.mkv']
    # b is played again before the Undo: its newer entry stays, a's comes back as it was.
    library.record(b, 900, 7200)
    library.put_back(taken)
    assert library.entry(a).position == 100 and library.entry(a).aid == 2
    assert library.entry(b).position == 900 and library.entry(c).position == 300
    assert library.take([tmp_path / 'never.mkv']) == {}
    library.put_back({})


def test_writes_are_atomic(library, tmp_path, monkeypatch):
    path = video(tmp_path)
    library.record(path, 100, 7200)
    before = library.path.read_bytes()

    def fail(src, dst):
        raise OSError('disk full')
    with monkeypatch.context() as patch:
        patch.setattr(local_library.os, 'replace', fail)
        library.record(path, 900, 7200)  # never raises
        assert library.path.read_bytes() == before
        assert sorted(p.name for p in library.path.parent.iterdir()) == ['library.json']
    library.record(path, 900, 7200)
    assert json.loads(library.path.read_text(encoding='utf-8'))['version'] == 1
    assert sorted(p.name for p in library.path.parent.iterdir()) == ['library.json']


@pytest.mark.parametrize('content', ['{not json', '[1, 2]', '{"entries": []}', '"text"', ''])
def test_corrupt_store_is_set_aside(library, tmp_path, content):
    library.path.parent.mkdir(parents=True)
    library.path.write_text(content, encoding='utf-8')
    path = video(tmp_path)
    assert library.recent() == []
    bad = library.path.with_name('library.json.bad')
    assert bad.read_text(encoding='utf-8') == content and not library.path.exists()
    library.record(path, 100, 7200)
    assert library.entry(path).position == 100


def test_invalid_entries_are_skipped_individually(library, tmp_path):
    path = video(tmp_path)
    library.record(path, 100, 7200)
    data = json.loads(library.path.read_text(encoding='utf-8'))
    data['entries']['junk'] = {'path': 5}
    data['entries']['other'] = 'nope'
    data['entries'][Library.key(path)]['aid'] = 'x'
    library.path.write_text(json.dumps(data), encoding='utf-8')
    entry = library.entry(path)
    assert entry.position == 100 and entry.aid is None
    assert len(library.recent()) == 1 and not library.path.with_name('library.json.bad').exists()


def test_prunes_oldest_beyond_limit(library, tmp_path, monkeypatch):
    monkeypatch.setattr(local_library, 'LIMIT', 3)
    paths = [video(tmp_path, f'e{i}.mkv') for i in range(5)]
    for path in paths:
        library.record(path, 100, 7200)
    stored = json.loads(library.path.read_text(encoding='utf-8'))['entries']
    assert sorted(os.path.basename(e['path']) for e in stored.values()) == ['e2.mkv', 'e3.mkv', 'e4.mkv']
    assert library.entry(paths[0]) is None and library.entry(paths[4]) is not None


def test_second_instance_writes_are_kept(tmp_path):
    first = Library(tmp_path / 'library.json', clock=Clock())
    second = Library(tmp_path / 'library.json', clock=Clock())
    a, b = video(tmp_path, 'a.mkv'), video(tmp_path, 'b.mkv')
    first.record(a, 100, 7200)
    second.record(b, 200, 7200)
    assert first.entry(a).position == 100 and first.entry(b).position == 200


def test_entry_from_dict_rejects_garbage():
    assert Entry.from_dict(None) is None and Entry.from_dict({'path': ''}) is None
    entry = Entry.from_dict({'path': 'x', 'size': True, 'position': -5, 'watched': 'yes',
                             'external_subs': ['a', 3, ''], 'sid_external': 4, 'aid': 0})
    assert (entry.size, entry.position, entry.watched, entry.external_subs, entry.sid_external,
            entry.aid) == (-1, 0.0, False, ['a'], None, None)
    assert Entry.from_dict({'path': 'x', 'sid': 0}).sid == 0
    assert Entry.from_dict({'path': 'x', 'sid': -1}).sid is None


# ---------------------------------------------------------------- robustness

def test_locked_store_is_never_overwritten(library, tmp_path, monkeypatch):
    a, b = video(tmp_path, 'a.mkv'), video(tmp_path, 'b.mkv')
    library.record(a, 100, 7200)
    before = library.path.read_bytes()
    monkeypatch.setattr(local_library, 'READ_RETRY_DELAY', 0)
    real = type(library.path).read_bytes
    calls = []

    def locked(self):
        if self == library.path:
            calls.append(1)
            raise PermissionError(32, 'sharing violation')
        return real(self)
    with monkeypatch.context() as patch:
        patch.setattr(type(library.path), 'read_bytes', locked)
        entry = library.record(b, 200, 7200)           # still returns what would be stored
        assert entry.position == 200 and len(calls) == local_library.READ_ATTEMPTS
        library.forget(a)
        assert library.recent() == [] and library.entry(a) is None
    assert library.path.read_bytes() == before
    assert [os.path.basename(e.path) for e in library.recent()] == ['a.mkv']


def test_transient_lock_is_retried(library, tmp_path, monkeypatch):
    a, b = video(tmp_path, 'a.mkv'), video(tmp_path, 'b.mkv')
    library.record(a, 100, 7200)
    monkeypatch.setattr(local_library, 'READ_RETRY_DELAY', 0)
    real = type(library.path).read_bytes
    failures = [PermissionError(32, 'sharing violation')]

    def flaky(self):
        if self == library.path and failures:
            raise failures.pop()
        return real(self)
    monkeypatch.setattr(type(library.path), 'read_bytes', flaky)
    library.record(b, 200, 7200)
    assert sorted(os.path.basename(e.path) for e in library.recent()) == ['a.mkv', 'b.mkv']


def test_undecodable_store_is_set_aside(library, tmp_path):
    library.path.parent.mkdir(parents=True)
    library.path.write_bytes(b'\xff\xfe{"entries": {}}')
    assert library.recent() == []
    assert library.path.with_name('library.json.bad').exists()
    library.record(video(tmp_path), 100, 7200)
    assert len(library.recent()) == 1


def test_bad_paths_never_raise(library, tmp_path):
    good = video(tmp_path)
    library.record(good, 100, 7200)
    data = json.loads(library.path.read_text(encoding='utf-8'))
    data['entries']['nul'] = {'path': 'C:\\bad\x00name.mkv', 'size': 1}
    library.path.write_text(json.dumps(data), encoding='utf-8')
    assert [e.position for e in library.recent()] == [100]       # NUL entry skipped
    assert library.entry('C:\\x\x00y.mkv') is None
    entry = library.record('C:\\x\x00y.mkv', 100, 7200)           # not stored, no exception
    assert entry.position == 100 and len(library.recent()) == 1
    library.forget('C:\\x\x00y.mkv')
    surrogate = str(tmp_path / 'bad\udc80name.mkv')
    library.record(surrogate, 100, 7200)                           # no UnicodeEncodeError
    assert library.entry(good).position == 100


def test_network_entries_are_not_checked(library, tmp_path, monkeypatch):
    local = video(tmp_path)
    library.record(local, 100, 7200)
    data = json.loads(library.path.read_text(encoding='utf-8'))
    for index, name in enumerate(('movie.mkv', 'gone.mkv')):   # no real network access
        data['entries'][name] = {'path': rf'\\nas\share\{name}', 'size': 1, 'updated': 2000 + index}
    library.path.write_text(json.dumps(data), encoding='utf-8')
    checked = []
    real = os.path.isfile
    monkeypatch.setattr(local_library.os.path, 'isfile', lambda p: checked.append(p) or real(p))
    recent = library.recent()
    assert [os.path.basename(e.path) for e in recent] == ['gone.mkv', 'movie.mkv', 'movie.mkv']
    assert [e.verified for e in recent] == [False, False, True]
    assert all(not p.startswith('\\\\') for p in checked)
    stored = json.loads(library.path.read_text(encoding='utf-8'))['entries']
    assert 'verified' not in stored[Library.key(local)]


def test_network_drive_detection(monkeypatch):
    assert local_library.is_network(r'\\server\share\a.mkv')
    assert local_library.is_network('//server/share/a.mkv')
    assert not local_library.is_network('relative.mkv')
    if os.name == 'nt':
        import ctypes
        kinds = {'Z:\\': local_library.DRIVE_REMOTE, 'C:\\': 3}
        monkeypatch.setattr(ctypes.windll.kernel32, 'GetDriveTypeW', lambda root: kinds[root])
        assert local_library.is_network(r'Z:\Videos\a.mkv')
        assert not local_library.is_network(r'C:\Videos\a.mkv')


def test_subtitles_off_is_remembered(library, tmp_path):
    path = video(tmp_path)
    assert library.record(path, 100, 7200, sid=0).sid == local_library.SUBS_OFF == 0
    entry = library.entry(path)
    assert entry.sid == 0 and entry.subtitles_off
    assert library.record(path, 100, 7200, sid='no').subtitles_off
    assert library.record(path, 100, 7200, sid=3).sid == 3
    assert not library.entry(path).subtitles_off
    assert library.record(path, 100, 7200, sid=None).sid is None
    assert library.record(path, 100, 7200, sid=False).sid is None
    assert library.record(path, 7190, 7200, sid=0).sid is None     # finished clears it


def test_youtube_history_contains_only_ids_and_resumable_seconds(library):
    import sqlite3
    from contextlib import closing
    video = 'Ab3_dE5-gH7'
    library.record_youtube(video, 75, 600)
    library.record_youtube(video.lower(), 86, 600)
    assert library.has_entries() and not library.recent()
    with closing(sqlite3.connect(library.path.with_suffix('.youtube.sqlite'))) as db:
        cursor = db.execute('SELECT * FROM positions')
        assert [column[0] for column in cursor.description] == ['id', 'seconds']
        assert dict(cursor) == {video: 75, video.lower(): 86}
    library.record_youtube(video, 545, 600)
    assert not library.youtube_position(video) and library.youtube_position(video.lower()) == 86
    library.record_youtube(video.lower(), 29, 600)
    assert not library.has_entries()


@pytest.mark.parametrize('operation', ['finish', 'clear'])
def test_removing_a_youtube_position_erases_its_bytes(library, operation):
    import struct
    video, position = 'Ab3_dE5-gH7', 105.125
    db = library.path.with_suffix('.youtube.sqlite')
    assert library.youtube_position(video) == 0 and not db.exists()
    library.record_youtube(video, position, 600)
    markers = (video.encode(), struct.pack('>d', position))
    assert all(marker in db.read_bytes() for marker in markers)
    if operation == 'clear':
        library.clear()
    else:
        library.record_youtube(video, 598, 600)
    assert not any(marker in db.read_bytes() for marker in markers)
    assert not db.with_name(db.name + '-journal').exists()


def test_clear_leaves_no_youtube_file_or_clear_count(library):
    import sqlite3
    from contextlib import closing
    db = library.path.with_suffix('.youtube.sqlite')
    library.clear()
    assert not db.exists()
    library.record_youtube('Ab3_dE5-gH7', 104, 600)
    with closing(sqlite3.connect(db)) as old:
        old.execute('PRAGMA user_version=3')
    library.clear()
    with closing(sqlite3.connect(db)) as cleared:
        assert cleared.execute('PRAGMA user_version').fetchone() == (0,)
        assert list(cleared.execute('SELECT * FROM positions')) == []
