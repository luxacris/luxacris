# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The player's own mpv build (luxacris/mpv_build.py): the one list of patch marks that build-mpv.sh, the mpv
updater and the players check, the build's layout, and the players' check of the mpv they start."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest

from luxacris import mpv_build
from test_mpv_updates import own_build, sha

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / 'installer' / 'mpv-patches'


def folder(path, files):
    for name, data in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    return path


# ------------------------------------------------------------------ one list

def test_every_patch_of_the_build_has_its_mark_and_every_mark_its_patch():
    """A new patch in installer/mpv-patches adds its mark to MARKS: the build, the updater and the players
    then check it."""
    patches = {path.name for path in PATCHES.glob('*.patch')}
    assert patches and {mark.patch for mark in mpv_build.MARKS} == patches and mpv_build.unmarked() == []
    assert len({mark.patch for mark in mpv_build.MARKS}) == len(mpv_build.MARKS)
    # the HDR Warning's changes: the frame average, the black, the enhancement layer, MaxCLL
    assert [mark.patch[:15] for mark in mpv_build.MARKS if mark.effect] == [
        'libplacebo-0001', 'libplacebo-0002', 'libplacebo-0005', 'libplacebo-0006']
    for mark in mpv_build.MARKS:
        assert mark.file in ('mpv.exe', 'libplacebo', 'avcodec') and mark.text.isascii() and mark.change
        # each tree's patches by their names (build-mpv.sh), each mark in that tree's file
        assert mark.file == {'ffmpeg': 'avcodec', 'libplacebo': 'libplacebo'}.get(mark.patch.split('-')[0], 'mpv.exe')
        assert mark.file == 'libplacebo' or mark.effect is None    # mpv.exe's option: the player asks mpv
        # the mark is a line the patch adds (its text in the built file)
        added = [line[1:] for line in (PATCHES / mark.patch).read_text(encoding='utf-8').splitlines()
                 if line.startswith('+') and not line.startswith('+++')]
        assert any(mark.text in line for line in added), mark


def test_a_patch_without_a_mark_stops_the_build(tmp_path):
    for mark in mpv_build.MARKS:
        (tmp_path / mark.patch).write_text('', encoding='utf-8')
    assert mpv_build.unmarked(tmp_path) == []
    (tmp_path / 'libplacebo-0099-something-new.patch').write_text('', encoding='utf-8')
    assert mpv_build.unmarked(tmp_path) == ['libplacebo-0099-something-new.patch']


def test_build_mpv_checks_the_marks_through_the_one_list_only():
    build = (PATCHES / 'build-mpv.sh').read_text(encoding='utf-8')
    assert '(cd "$REPO" && python -m luxacris.mpv_build marks "$(cygpath -w "$OUT")")' in build
    assert '(cd "$REPO" && python -m luxacris.mpv_build build "$(cygpath -w "$OUT")" "$RELEASE")' in build
    # the layout check runs once SHA256SUMS and luxacris-install.json are written
    assert build.index('python -m luxacris.mpv_build build') > build.index('cat > "$OUT/luxacris-install.json"')
    for mark in mpv_build.MARKS:
        assert mark.text not in build, f'build-mpv.sh names {mark.text} itself: MARKS is the one list'


def test_the_module_runs_with_the_standard_library_alone(tmp_path):
    """build-mpv.sh runs it with MSYS2's Python, where none of the player's packages are installed."""
    source = (ROOT / 'luxacris' / 'mpv_build.py').read_text(encoding='utf-8')
    imported = set(re.findall(r'^(?:from|import) ([\w.]+)', source, re.M))
    assert imported <= {'collections', 'functools', 'hashlib', 'json', 'os', 'pathlib', 're', 'sys', 'time'}, imported
    good = folder(tmp_path / 'good', own_build('20261015'))
    stock = folder(tmp_path / 'stock', {'mpv.exe': b'stock'})

    def run(*args):
        return subprocess.run([sys.executable, '-I', '-c', 'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); '
                               'runpy.run_module("luxacris.mpv_build", run_name="__main__")', str(ROOT), *args],
                              capture_output=True, text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert run('marks', str(good)).returncode == 0
    assert run('build', str(good), '20261015').returncode == 0
    result = run('marks', str(stock))
    assert result.returncode == 1 and all(mark.text in result.stderr for mark in mpv_build.MARKS)
    result = run('build', str(good), '20261022')
    assert result.returncode == 1 and 'luxacris-install.json is for another build' in result.stderr
    assert run('other').returncode == 2


@pytest.mark.skipif(not (ROOT / '.tools' / 'mpv-patched' / 'mpv.exe').is_file(), reason='no .tools/mpv-patched')
def test_the_players_own_build_in_this_checkout_is_its_own_build():
    path = ROOT / '.tools' / 'mpv-patched'
    release = json.loads((path / mpv_build.RECORD).read_text(encoding='utf-8'))['release']
    tree = re.search(r"^MPV_RELEASE, MPV_COMMIT = '(\d+)'", (ROOT / 'scripts' / 'build_installer.py').read_text(
        encoding='utf-8'), re.M)[1]
    if release != tree:
        pytest.skip(f'.tools/mpv-patched is build {release}, not this tree\'s {tree} (its marks are fewer)')
    mpv_build.own_build(path, mpv_build.build_files(path), release)
    assert mpv_build.running_lacks(path / 'mpv.exe') == () and mpv_build.hdr_notice(path / 'mpv.exe') == ''


# ------------------------------------------------------------------ the layout

def test_the_build_layout_and_its_reasons(tmp_path):
    good = folder(tmp_path / 'good', own_build('20261015'))
    files = mpv_build.build_files(good)
    assert set(files) == set(own_build('20261015')) and files['mpv.exe'] == sha(own_build('20261015')['mpv.exe'])
    mpv_build.own_build(good, files, '20261015')
    with pytest.raises(mpv_build.NotOwnBuild, match='is for another build'):
        mpv_build.own_build(good, files, '20261022')
    assert mpv_build.names_problem(['mpv.exe']) == ("it is not the player's own build: it has no "
                                                    'luxacris-install.json and no SHA256SUMS')
    assert mpv_build.names_problem(['mpv.exe', 'SHA256SUMS', 'luxacris-install.json']) == (
        "it is not the player's own build: it has no libplacebo DLL")
    assert mpv_build.names_problem(['mpv.exe', 'SHA256SUMS', 'luxacris-install.json', 'LIBPLACEBO-372.DLL']) == ''
    assert mpv_build.names_problem(['mpv.exe', 'SHA256SUMS', 'luxacris-install.json', 'sub/libplacebo-372.dll']) \
        == "it is not the player's own build: it has no libplacebo DLL"      # only the one beside mpv.exe loads
    both = folder(tmp_path / 'both', own_build('20261015', without=[m.text for m in mpv_build.MARKS]))
    with pytest.raises(mpv_build.NotOwnBuild) as refused:
        mpv_build.own_build(both, mpv_build.build_files(both), '20261015')
    changes = {kind: ' and '.join(m.change for m in mpv_build.MARKS if m.file == kind)
               for kind in ('mpv.exe', 'libplacebo', 'avcodec')}
    assert str(refused.value) == (f"its mpv.exe lacks the player's change for {changes['mpv.exe']} and its libplacebo "
                                  f"lacks the player's change for {changes['libplacebo']} and its FFmpeg lacks the "
                                  f"player's change for {changes['avcodec']}")
    # FFmpeg's mark alone: the libavcodec DLL beside mpv.exe is read
    ffmpeg = [m.text for m in mpv_build.MARKS if m.file == 'avcodec']
    alone = folder(tmp_path / 'ffmpeg', own_build('20261015', without=ffmpeg))
    with pytest.raises(mpv_build.NotOwnBuild) as refused:
        mpv_build.own_build(alone, mpv_build.build_files(alone), '20261015')
    assert str(refused.value) == f"its FFmpeg lacks the player's change for {changes['avcodec']}"
    assert changes['avcodec'] == ('H.264 hardware decoding without repeated pictures after a seek and Blu-ray '
                                 "image subtitles' palettes converted with the video's colour matrix and Direct3D 11 "
                                 "decoding submitted with each frame, so drawing it does not wait for the decoder "
                                 "and the picture sizes AMD's encoder takes, named where it refuses one")
    assert changes['mpv.exe'].startswith("styled subtitles' colour space on an HDR output and ")
    assert changes['mpv.exe'].endswith(" and libplacebo's messages at the level mpv's log asks for now, not only at "
                                       "the video output's start and the next frame rendered ahead, as an option and "
                                       "Dolby Vision's offsets and trims, as options and Dolby Vision's scene black, "
                                       "source gamut and static light levels, as options and each HDR10 scene's peak "
                                       "and average measured ahead of playback, as an option and the renderer's "
                                       "picture written to a file, as a video output and a picture change's options "
                                       "set together, all or nothing, and reaching the renderer in one update and a "
                                       "screenshot's own options of the renderer, for its render only")
    assert changes['libplacebo'].startswith("the HDR frame average weighted by picture area and the video's black "
                                            "kept on a PQ output and ")


# ------------------------------------------------------------------ the players' check at start

def test_the_start_check_reads_only_the_libplacebo_dll_once(tmp_path, monkeypatch):
    good = folder(tmp_path / 'good', own_build('20261015'))
    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, 'read_bytes', lambda self: reads.append(self.name) or real(self))
    mpv_build._lacking_at.cache_clear()
    assert mpv_build.running_lacks(good / 'mpv.exe') == ()
    assert mpv_build.running_lacks(good / 'mpv.exe') == ()
    assert reads == ['libplacebo-372.dll']           # never mpv.exe (a stock one is 120 MB), once per file
    (good / 'libplacebo-372.dll').write_bytes(b'stock libplacebo, rebuilt')
    lacks = mpv_build.running_lacks(good / 'mpv.exe')
    assert [mark.text for mark in lacks] == [mark.text for mark in mpv_build.MARKS if mark.file == 'libplacebo']
    assert mpv_build.running_lacks(None) == () and mpv_build.hdr_notice(None) == ''


def counted_scans(monkeypatch):
    scans = []
    real = os.scandir
    monkeypatch.setattr(os, 'scandir', lambda path: scans.append(path) or real(path))
    mpv_build._files_at.cache_clear()
    return scans


def settled(path, minutes=2):
    """`path`'s time set `minutes` back, as an installed mpv's folder is."""
    os.utime(path, ns=(time.time_ns() - minutes * 60 * 10 ** 9,) * 2)


def test_the_build_folder_is_listed_once_until_a_file_comes_or_goes(tmp_path, monkeypatch):
    """The players ask whether their mpv carries a patch at every picture change: a folder that has not changed
    for a while is listed once, and again after a DLL is added or removed, so a second DLL still makes it no
    build."""
    good = folder(tmp_path / 'good', own_build('20261015'))
    settled(good)
    scans = counted_scans(monkeypatch)
    assert mpv_build.placebo_dll(good) == good / 'libplacebo-372.dll'
    for _ in range(5):
        assert mpv_build.placebo_dll(good) == good / 'libplacebo-372.dll'
        mpv_build.carries(good / 'mpv.exe', mpv_build.MARKS[0].patch)
    assert len(scans) == 1
    (good / 'libplacebo-373.dll').write_bytes(b'')
    assert mpv_build.placebo_dll(good) is None and len(scans) == 2
    settled(good, 1)                            # settled again: listed once more, at its new time
    assert mpv_build.placebo_dll(good) is None and mpv_build.placebo_dll(good) is None and len(scans) == 3
    (good / 'libplacebo-373.dll').unlink()
    assert mpv_build.placebo_dll(good) == good / 'libplacebo-372.dll' and len(scans) == 4


def test_a_folder_changed_just_now_is_listed_at_every_question(tmp_path, monkeypatch):
    """Changes within one tick of the clock can leave a folder's time as it was: a folder whose time is within
    two seconds of now (here: of an hour, whatever this machine's speed) is listed again each time, so a DLL
    added in the same tick is seen; so is a folder whose time is ahead of the clock."""
    monkeypatch.setattr(mpv_build, 'SETTLED_NS', 3600 * 10 ** 9)
    good = folder(tmp_path / 'good', own_build('20261015'))
    scans = counted_scans(monkeypatch)
    mtime = os.stat(good).st_mtime_ns
    assert mpv_build.placebo_dll(good) == good / 'libplacebo-372.dll'
    (good / 'libplacebo-373.dll').write_bytes(b'')
    os.utime(good, ns=(mtime, mtime))           # the same tick: the folder's time as before the add
    assert mpv_build.placebo_dll(good) is None and len(scans) == 2
    ahead = time.time_ns() + 7200 * 10 ** 9
    os.utime(good, ns=(ahead, ahead))
    assert mpv_build.placebo_dll(good) is None and mpv_build.placebo_dll(good) is None and len(scans) == 4


def test_an_mpv_that_is_not_the_players_build_gets_the_hdr_warning(tmp_path):
    stock = folder(tmp_path / 'stock', {'mpv.exe': b'one static mpv.exe, libplacebo inside', 'd3dcompiler_43.dll': b''})
    effects = [mark.effect for mark in mpv_build.MARKS if mark.file == 'libplacebo' and mark.effect]
    expected = ("This mpv is not the player's own build, so HDR video can look different: " + '; '.join(effects) + '.')
    assert mpv_build.hdr_notice(stock / 'mpv.exe') == expected
    unmarked = folder(tmp_path / 'unmarked', own_build('20261015', without=('frame_px_active',)))
    assert 'letterbox bars' in mpv_build.hdr_notice(unmarked / 'mpv.exe')
    assert mpv_build.hdr_notice(folder(tmp_path / 'good', own_build('20261015')) / 'mpv.exe') == ''
    two = folder(tmp_path / 'two', {**own_build('20261015'), 'libplacebo-373.dll': b''})
    assert mpv_build.hdr_notice(two / 'mpv.exe') == expected           # which one loads is not known


@pytest.mark.skipif(not (ROOT / '.tools' / 'mpv' / 'mpv.exe').is_file(), reason='no .tools/mpv')
def test_the_stock_mpv_of_the_checkout_gets_the_warning():
    """An older checkout's .tools/mpv is shinchiro's stock build: the HDR pages say what differs."""
    if (ROOT / '.tools' / 'mpv' / mpv_build.SUMS).is_file():
        pytest.skip('.tools/mpv is the player\'s own build here')
    assert mpv_build.hdr_notice(ROOT / '.tools' / 'mpv' / 'mpv.exe')
