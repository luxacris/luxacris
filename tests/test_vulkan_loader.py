# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The Vulkan loader mpv uses: Windows' own (System32) wherever there is one, the player's mpv build's own
(vulkan-loader beside mpv.exe) only where Windows has none, and then said on the Renderer line; one of Windows' that
lacks a function the build imports stops mpv's start with the reason. Tested on the choice, the import and export
tables of stand-in files and the environment mpv inherits; mpv is not run."""
import ctypes
import os
import struct
import types
from pathlib import Path

import pytest

from luxacris import gpu_api, matrix_cores, vulkan_loader
from luxacris.player_events import EventsMixin
from luxacris.vulkan_loader import DLL, FOLDER, Loader

NOTE = "Vulkan loader: the player's own (Windows has none)"
NEEDS = ['vkGetInstanceProcAddr', 'vkGetPhysicalDeviceProperties2', 'vkGetPhysicalDeviceQueueFamilyProperties2']


X64, X86 = 0x8664, 0x14C


def pe(imports=None, exports=None, dll=DLL, delay=None, machine=X64):
    """A minimal PE image for `machine`: one section holding an import table (the `imports` names, from `dll`), a
    delay-load import table (the `delay` names, from `dll`) and/or an export table (the `exports` names)."""
    base, body = 0x1000, bytearray()

    def put(data, align=1):
        while len(body) % align:
            body.append(0)
        body.extend(data)
        return base + len(body) - len(data)
    directories = [(0, 0)] * 16
    if exports is not None:
        names = put(struct.pack(f'<{len(exports)}I', *[put(name.encode() + b'\0') for name in exports]), 4)
        directories[0] = (put(struct.pack('<IIHHIIIIIII', 0, 0, 0, 0, 0, 1, len(exports), len(exports), 0, names, 0),
                              4), 40)
    if imports is not None:
        library = put(dll.encode() + b'\0')
        hints = [put(b'\0\0' + name.encode() + b'\0', 2) for name in imports]
        thunks = put(struct.pack(f'<{len(hints) + 1}Q', *hints, 0), 8)
        directories[1] = (put(struct.pack('<IIIII', thunks, 0, 0, library, thunks) + bytes(20), 4), 40)
    if delay is not None:
        library = put(DLL.encode() + b'\0')
        hints = [put(b'\0\0' + name.encode() + b'\0', 2) for name in delay]
        thunks = put(struct.pack(f'<{len(hints) + 1}Q', *hints, 0), 8)
        directories[13] = (put(struct.pack('<8I', 1, library, 0, thunks, thunks, 0, 0, 0) + bytes(32), 4), 64)
    optional = bytearray(240)
    struct.pack_into('<H', optional, 0, 0x20B)
    struct.pack_into('<I', optional, 108, 16)
    for i, (rva, size) in enumerate(directories):
        struct.pack_into('<II', optional, 112 + 8 * i, rva, size)
    header = bytearray(0x200)
    header[:2] = b'MZ'
    struct.pack_into('<I', header, 0x3C, 0x40)
    header[0x40:0x44] = b'PE\0\0'
    struct.pack_into('<HHIIIHH', header, 0x44, machine, 1, 0, 0, 0, len(optional), 0x22)
    header[0x58:0x58 + len(optional)] = optional
    struct.pack_into('<8sIIII', header, 0x58 + len(optional), b'.data', len(body), base, len(body), 0x200)
    return bytes(header) + bytes(body)


def mpv_build(folder, loader=True, needs=NEEDS):
    """A stand-in for the player's mpv build: mpv.exe importing `needs` from the loader, and its own loader (with
    them all) in vulkan-loader, not beside mpv.exe."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'mpv.exe').write_bytes(pe(imports=needs))
    (folder / 'libplacebo-372.dll').write_bytes(pe(imports=['vkGetInstanceProcAddr']))
    if loader:
        (folder / FOLDER).mkdir(exist_ok=True)
        (folder / FOLDER / DLL).write_bytes(pe(exports=NEEDS))
    return folder / 'mpv.exe'


@pytest.fixture
def system(tmp_path):
    """An empty System32 stand-in; `system / DLL` gives it a loader."""
    folder = tmp_path / 'System32'
    folder.mkdir()
    return folder


def only(system):
    """The folders Windows searches before PATH, as choose() takes them: here System32 alone."""
    return [('system', system)]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(vulkan_loader, '_CHOSEN', {})
    monkeypatch.setattr(vulkan_loader, '_LAST', [])


def test_the_tables_name_what_a_file_imports_from_the_loader_and_what_a_loader_exports(tmp_path):
    (tmp_path / 'mpv.exe').write_bytes(pe(imports=NEEDS))
    (tmp_path / 'loader.dll').write_bytes(pe(exports=['vkCreateInstance', 'vkGetInstanceProcAddr']))
    (tmp_path / 'other.dll').write_bytes(pe(imports=['CreateFileW'], dll='kernel32.dll'))
    assert vulkan_loader.imported(tmp_path / 'mpv.exe') == set(NEEDS)
    assert vulkan_loader.imported(tmp_path / 'other.dll') is None
    assert vulkan_loader.exported(tmp_path / 'loader.dll') == {'vkCreateInstance', 'vkGetInstanceProcAddr'}
    # a delay-load import (loaded at the first call, from the same folders) counts as well
    (tmp_path / 'late.dll').write_bytes(pe(imports=['CreateFileW'], dll='kernel32.dll', delay=['vkCreateInstance']))
    assert vulkan_loader.imported(tmp_path / 'late.dll') == {'vkCreateInstance'}
    assert vulkan_loader.machine(tmp_path / 'late.dll') == X64 and vulkan_loader.machine(tmp_path / 'none') is None
    (tmp_path / 'junk.dll').write_bytes(b'MZ junk')
    with pytest.raises(ValueError):
        vulkan_loader.exported(tmp_path / 'junk.dll')
    # the build's needs: mpv.exe's and every DLL's beside it (libplacebo's), not the loader's own folder
    mpv = mpv_build(tmp_path / 'mpv')
    assert vulkan_loader.needed(mpv) == frozenset(NEEDS) and vulkan_loader.needed(None) == frozenset()


def test_windows_own_loader_wins_wherever_system32_has_one(tmp_path, system):
    mpv = mpv_build(tmp_path / 'mpv')
    (system / DLL).write_bytes(pe(exports=NEEDS + ['vkCreateInstance']))
    assert vulkan_loader.choose(mpv, only(system)) == Loader('system', str(system / DLL))
    vulkan_loader.prepare(mpv, only(system))
    assert vulkan_loader.library() == str(system / DLL)
    assert vulkan_loader.describe(mpv) == f"Windows' own ({system / DLL})" and vulkan_loader.problem(mpv) == ''


def test_an_old_or_damaged_windows_loader_stops_mpv_with_the_reason(tmp_path, system, monkeypatch):
    """Windows loads the first vulkan-1.dll it finds and does not look further when it lacks a function mpv.exe
    imports, so mpv would not start at all (Direct3D 11 included): the player says why instead."""
    mpv = mpv_build(tmp_path / 'mpv')
    (system / DLL).write_bytes(pe(exports=['vkGetInstanceProcAddr']))           # a Vulkan 1.0 loader
    monkeypatch.setenv('PATH', r'C:\Tools')
    loader = vulkan_loader.prepare(mpv, only(system))
    assert loader == Loader('unusable', str(system / DLL), ('vkGetPhysicalDeviceProperties2',
                                                              'vkGetPhysicalDeviceQueueFamilyProperties2'))
    assert os.environ['PATH'] == r'C:\Tools'          # the build's own could not win over it: not put on PATH
    assert vulkan_loader.problem(mpv) == (
        f"The Vulkan loader Windows gives the video renderer ({system / DLL}) is too old: it lacks "
        "vkGetPhysicalDeviceProperties2 and 1 more, so the renderer cannot start. Update the graphics driver, then "
        "restart the player.")
    assert 'unusable (lacks vkGetPhysicalDeviceProperties2' in vulkan_loader.describe(mpv)
    (system / DLL).write_bytes(b'MZ not a loader')
    assert vulkan_loader.prepare(mpv, only(system)) == Loader('unusable', str(system / DLL),
                                                              damage='is no readable DLL')
    assert 'is damaged: it is no readable DLL' in vulkan_loader.problem(mpv)
    # a 32-bit loader in System32 (a broken install) has every function but cannot load into a 64-bit mpv
    (system / DLL).write_bytes(pe(exports=NEEDS, machine=X86))
    assert vulkan_loader.prepare(mpv, only(system)).damage == 'is for another processor type'
    assert 'is damaged: it is for another processor type, so the renderer cannot start' in vulkan_loader.problem(mpv)
    # a build that imports nothing of the loader does not care which one Windows has
    bare = tmp_path / 'static'
    bare.mkdir()
    (bare / 'mpv.exe').write_bytes(pe(imports=['CreateFileW'], dll='kernel32.dll'))
    assert vulkan_loader.choose(bare / 'mpv.exe', only(system)).kind == 'system'


def test_the_backend_does_not_start_an_mpv_its_loader_would_stop(tmp_path, system, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from luxacris.backend import MpvBackend
    mpv = mpv_build(tmp_path / 'mpv')
    (system / DLL).write_bytes(pe(exports=['vkGetInstanceProcAddr']))
    monkeypatch.setenv('LUXACRIS_MPV', str(mpv))
    monkeypatch.setattr(vulkan_loader, 'search_folders', lambda mpv: only(system))
    app = QApplication.instance() or QApplication([])  # noqa: F841
    backend = MpvBackend()
    errors = []
    backend.error.connect(errors.append)
    backend.start(0)
    assert backend.failed and len(errors) == 1 and 'is too old' in errors[0] and 'Update the graphics driver' in errors[0]
    assert backend.process.processId() == 0


def test_a_loader_windows_finds_before_system32_or_after_it_is_the_one_named(tmp_path, system, monkeypatch):
    """The Windows folder and the working folder come before PATH too: their loader is the one mpv loads."""
    mpv = mpv_build(tmp_path / 'mpv')
    windows = tmp_path / 'Windows'
    windows.mkdir()
    (windows / DLL).write_bytes(pe(exports=NEEDS))
    loader = vulkan_loader.prepare(mpv, [*only(system), ('other', windows)])
    assert loader == Loader('other', str(windows / DLL))
    assert vulkan_loader.note(mpv) == f"Vulkan loader: {windows / DLL} (not Windows' own)"
    folders = [kind_folder[1] for kind_folder in vulkan_loader.search_folders(mpv)]
    assert folders[0] == mpv.parent and folders[-1] == Path.cwd()
    if os.name == 'nt':
        assert folders[1:4] == [vulkan_loader.system_folder(), vulkan_loader.system_folder().parent / 'System',
                                vulkan_loader.windows_folder()]
    # with SafeDllSearchMode off (a registry value) the working folder comes right after mpv.exe's
    monkeypatch.setattr(vulkan_loader, 'safe_search', lambda: False)
    folders = [kind_folder[1] for kind_folder in vulkan_loader.search_folders(mpv)]
    assert folders[:2] == [mpv.parent, Path.cwd()] and Path.cwd() not in folders[2:]


def test_the_builds_loader_only_where_windows_has_none(tmp_path, system):
    mpv = mpv_build(tmp_path / 'mpv')
    assert vulkan_loader.choose(mpv, only(system)) == Loader('bundled', str(mpv.parent / FOLDER / DLL))
    # the probes of this process load the one prepare() chose
    vulkan_loader.prepare(mpv, only(system))
    assert vulkan_loader.library() == str(mpv.parent / FOLDER / DLL)
    # a build without the folder (a stock mpv build), and no mpv at all
    bare = mpv_build(tmp_path / 'bare', loader=False)
    assert vulkan_loader.choose(bare, only(system)) == Loader('none', '')
    assert vulkan_loader.choose(None, only(system)) == Loader('none', '')
    vulkan_loader.prepare(bare, only(system))
    assert vulkan_loader.library() == '' and vulkan_loader.describe(bare) == 'none'


def test_the_builds_loader_goes_first_on_the_path_mpv_inherits_once(tmp_path, system, monkeypatch):
    mpv = mpv_build(tmp_path / 'mpv')
    folder = str(mpv.parent / FOLDER)
    monkeypatch.setenv('PATH', os.pathsep.join([r'C:\Tools', folder, r'C:\Other']))
    assert vulkan_loader.prepare(mpv, only(system)).kind == 'bundled'
    assert os.environ['PATH'].split(os.pathsep) == [folder, r'C:\Tools', r'C:\Other']
    vulkan_loader.prepare(mpv, only(system))
    assert os.environ['PATH'].split(os.pathsep) == [folder, r'C:\Tools', r'C:\Other']
    assert vulkan_loader.chosen(mpv).kind == 'bundled' and vulkan_loader.note(mpv) == NOTE


def test_with_windows_own_loader_the_path_is_left_alone_and_nothing_is_said(tmp_path, system, monkeypatch):
    mpv = mpv_build(tmp_path / 'mpv')
    (system / DLL).write_bytes(pe(exports=NEEDS))
    monkeypatch.setenv('PATH', r'C:\Tools')
    assert vulkan_loader.prepare(mpv, only(system)).kind == 'system'
    assert os.environ['PATH'] == r'C:\Tools' and vulkan_loader.note(mpv) == ''
    assert vulkan_loader.note(tmp_path / 'never-prepared.exe') == '' and vulkan_loader.note(None) == ''


def test_finding_mpv_chooses_its_loader(tmp_path, system, monkeypatch):
    """config.executable('mpv') is where every mpv the player starts comes from: it prepares the loader."""
    from luxacris.config import executable
    mpv = mpv_build(tmp_path / 'mpv')
    monkeypatch.setenv('LUXACRIS_MPV', str(mpv))
    monkeypatch.setenv('PATH', r'C:\Tools')
    monkeypatch.setattr(vulkan_loader, 'search_folders', lambda mpv: only(system))
    found = executable('mpv')
    assert vulkan_loader.note(found) == NOTE
    assert os.environ['PATH'].split(os.pathsep)[0] == str(Path(found).parent / FOLDER)


def test_the_renderer_line_and_the_stats_say_when_the_builds_loader_stands_in(tmp_path, system):
    mpv = mpv_build(tmp_path / 'mpv')
    window = types.SimpleNamespace(gpu_context='d3d11', hwdec='d3d11va',
                                   gpu_fallback='Vulkan could not start: no Vulkan driver for this GPU',
                                   decoder_notes=lambda: '', backend=types.SimpleNamespace(mpv_path=str(mpv)))
    vulkan_loader.prepare(mpv, only(system))
    line = EventsMixin.renderer_line(window)
    assert line == ('Renderer: Direct3D 11 · Vulkan could not start: no Vulkan driver for this GPU · '
                    f'decoder d3d11va (zero-copy) · {NOTE}')
    (system / DLL).write_bytes(pe(exports=NEEDS))
    vulkan_loader.prepare(mpv, only(system))
    assert NOTE not in EventsMixin.renderer_line(window)


def test_the_reports_name_the_loader(tmp_path, system, monkeypatch):
    """The diagnostics report (its text too) and the package check name the loader mpv loads."""
    from luxacris import diagnostics
    mpv = mpv_build(tmp_path / 'mpv')
    monkeypatch.setenv('LUXACRIS_MPV', str(mpv))
    monkeypatch.setattr(vulkan_loader, 'search_folders', lambda mpv: only(system))
    monkeypatch.setattr(diagnostics, 'collect', lambda parts, limit=None: ({}, {}))     # no part is run
    info = diagnostics.report(check=False)
    expected = f"the player's own ({mpv.parent / FOLDER / DLL}; Windows has none)"
    assert info['vulkan_loader'] == expected
    assert f'Vulkan loader: {expected}' in diagnostics.system_lines(info)
    # the package check's bundle check (it runs `mpv --version`, here a stand-in's answer)
    from luxacris import package_check
    monkeypatch.setattr(package_check, 'ROOT', tmp_path)
    monkeypatch.setattr(package_check.subprocess, 'run',
                        lambda *a, **k: types.SimpleNamespace(returncode=0, stdout='mpv v0.41.0\n', stderr=''))
    report = {'runtimes': {}}
    package_check.check_bundle(report)
    assert report['vulkan_loader'] == expected


def unusable_build(tmp_path, system, monkeypatch):
    """A stand-in mpv build whose System32 loader is too old, as config.executable('mpv') finds it."""
    mpv = mpv_build(tmp_path / 'mpv')
    (system / DLL).write_bytes(pe(exports=['vkGetInstanceProcAddr']))
    monkeypatch.setenv('LUXACRIS_MPV', str(mpv))
    monkeypatch.setattr(vulkan_loader, 'search_folders', lambda mpv: only(system))
    return mpv


def refuse_to_run(*args, **kwargs):
    raise AssertionError(f'an mpv was started: {args}')


def test_diagnostics_and_the_test_pack_start_no_mpv_the_loader_would_stop(tmp_path, system, monkeypatch):
    """Each would fail at load (and Windows might show its Entry Point Not Found box): the reason stands instead."""
    from luxacris import diagnostics, test_pack
    unusable_build(tmp_path, system, monkeypatch)
    started = []
    monkeypatch.setattr(diagnostics, 'collect', lambda parts, limit=None: (started.extend(parts), ({}, {}))[1])
    info = diagnostics.report(check=True)
    assert not {'mpv_version', 'compiled_gpu_backends', 'playback_check'} & set(started)
    for name in ('mpv_version', 'compiled_gpu_backends', 'playback_check'):
        assert info[name]['ok'] is False and 'is too old' in info[name]['output']
    monkeypatch.setattr(test_pack.diagnostics, 'report', lambda check=True: {'errors': {}})
    for name in ('make_clip', 'decode_run', 'processing_run'):
        monkeypatch.setattr(test_pack, name, refuse_to_run)
    results = test_pack.run(tmp_path / 'pack.zip', quick=True, progress=lambda line: None)
    assert results['clip_errors'] and all('is too old' in why for why in results['clip_errors'].values())
    assert results['decoding'] == [] and results['processing'] == []


def test_the_package_check_starts_no_mpv_the_loader_would_stop(tmp_path, system, monkeypatch):
    from luxacris import package_check
    mpv = unusable_build(tmp_path, system, monkeypatch)
    monkeypatch.setattr(package_check, 'ROOT', tmp_path)
    monkeypatch.setattr(package_check.subprocess, 'run', refuse_to_run)
    report = {'runtimes': {}}
    with pytest.raises(AssertionError, match='is too old'):
        package_check.check_bundle(report)
    assert report['vulkan_loader'].startswith(f'{system / DLL}: unusable (lacks ')
    assert vulkan_loader.chosen(str(mpv.resolve())) is not None


@pytest.mark.skipif(os.name != 'nt', reason='Windows only')
def test_the_vulkan_probe_loads_the_loader_mpv_loads(monkeypatch, tmp_path):
    """Where Windows has no loader the probe tries the build's (so its reason is the driver's, not 'no runtime')."""
    loaded = []

    def refuse(name, *args, **kwargs):
        loaded.append(name)
        raise OSError('stand-in')
    own = str(tmp_path / FOLDER / DLL)
    monkeypatch.setattr(vulkan_loader, 'library', lambda: own)
    monkeypatch.setattr(ctypes, 'WinDLL', refuse)
    assert gpu_api._probe_vulkan()[0] == 'no Vulkan runtime is installed (vulkan-1.dll)'
    assert loaded == [own]


def test_the_device_probes_child_is_told_the_loader(tmp_path, monkeypatch):
    """matrix_cores probes in a child process, which chooses no mpv itself: it gets this process's choice."""
    own = str(tmp_path / FOLDER / DLL)
    monkeypatch.setattr(vulkan_loader, 'library', lambda: own)
    started = []

    class Child:
        returncode = 0

        def __init__(self, cmd, **kwargs):
            started.append(cmd)

        def communicate(self, timeout=None):
            return b'[]\n', b''
    monkeypatch.setattr(matrix_cores.subprocess, 'Popen', Child)
    monkeypatch.setattr(matrix_cores, '_contain', lambda proc: None)
    assert matrix_cores.probe_vulkan() == []
    assert started[0][-2:] == [matrix_cores.LOADER_ARG, own]
    seen = []
    monkeypatch.setattr(matrix_cores, '_vulkan_devices', lambda loader='': seen.append(loader) or [])
    matrix_cores.probe_main([matrix_cores.LOADER_ARG, own])
    matrix_cores.probe_main([])
    assert seen == [own, '']


@pytest.mark.skipif(os.name != 'nt', reason='Windows only')
def test_this_pc_has_windows_own_loader_and_it_has_what_the_build_imports():
    """A PC whose GPU driver installed the loader: System32's is the one chosen, and it
    exports every function the player's mpv build imports from it (its real import tables)."""
    system = vulkan_loader.system_folder()
    if not (system / DLL).is_file():
        pytest.skip('this PC has no Vulkan loader in System32')
    assert vulkan_loader.choose(None).kind == 'system'
    mpv = Path(os.environ.get('LUXACRIS_MPV') or Path(__file__).resolve().parents[1] / '.tools' / 'mpv-patched'
               / 'mpv.exe')
    if not mpv.is_file():
        pytest.skip(f'no mpv build at {mpv}')
    needs = vulkan_loader.needed(mpv)
    assert {'vkGetInstanceProcAddr', 'vkGetPhysicalDeviceProperties2'} <= needs
    assert needs <= vulkan_loader.exported(system / DLL)
