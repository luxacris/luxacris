# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Launcher build swap and registration helpers, without the registry; the compiler only for the
startup report's scrub, where it is installed."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from luxacris import brand
from scripts import build_native_host, register_browser

ROOT = Path(__file__).resolve().parents[1]
KEY = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))['key']   # the public key
ORIGIN = 'chrome-extension://hngamgidfblpfhbdfbmfajahnjcmamhf/'


def checkout(tmp_path, name='Мой плеер с пробелом'):
    """A checkout under a path with spaces and non-ASCII text, UTF-8 manifest."""
    root = tmp_path / name
    (root / 'edge-extension').mkdir(parents=True)
    manifest = {'name': 'Lux Acris', 'description': 'Смотрите YouTube в Lux Acris', 'key': KEY}
    (root / 'edge-extension/manifest.json').write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
    return root


class FakeRegistry(SimpleNamespace):
    """Just enough winreg for HKCU default values."""

    def __init__(self):
        super().__init__(HKEY_CURRENT_USER=1, KEY_READ=1, KEY_SET_VALUE=2, REG_SZ=1, keys={})

    def OpenKey(self, root, name, *_):
        if name not in self.keys:
            raise FileNotFoundError(name)
        return _Key(self.keys[name])

    def CreateKey(self, root, name):
        return _Key(self.keys.setdefault(name, {}))

    def QueryValueEx(self, key, name):
        if name not in key.values:
            raise FileNotFoundError(name)
        return key.values[name], 1

    def SetValueEx(self, key, name, reserved, kind, value):
        key.values[name] = value

    def DeleteValue(self, key, name):
        del key.values[name]

    def QueryInfoKey(self, key):
        return 0, len(key.values), 0

    def DeleteKey(self, root, name):
        del self.keys[name]


class _Key:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def registry(monkeypatch):
    fake = FakeRegistry()
    monkeypatch.setitem(sys.modules, 'winreg', fake)
    return fake


def test_manifest_is_utf8_and_keeps_unusual_paths(tmp_path):
    # 'с' encodes to a byte that the Windows-1252 code page cannot decode.
    root = checkout(tmp_path)
    manifest = register_browser.host_manifest(root)
    assert manifest['allowed_origins'] == [ORIGIN]
    assert Path(json.loads(json.dumps(manifest))['path']) == root / '.tools/native-host.exe'
    assert Path(manifest['path']).is_absolute()


def test_registration_is_idempotent_and_reports_a_replaced_connection(tmp_path, registry):
    root = checkout(tmp_path)
    key = register_browser.KEYS['chrome']
    installed = str(tmp_path / 'Program Files/LuxAcris/chrome-native-host.json')
    registry.keys[key] = {'': installed}
    path = register_browser.manifest_path('chrome', root)
    manifest = register_browser.host_manifest(root)
    built = []
    assert register_browser.register(key, path, manifest, builder=lambda: built.append(1)) == installed
    assert registry.keys[key][''] == str(path) and built
    assert json.loads(path.read_text(encoding='utf-8')) == manifest
    # Rerunning (e.g. after an update) changes nothing and replaces nothing.
    assert register_browser.register(key, path, manifest, builder=lambda: None) is None
    assert registry.keys[key] == {'': str(path)}
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # no staging file left


def test_unregistration_removes_only_its_own_connection(tmp_path, registry):
    root = checkout(tmp_path)
    edge, chrome = register_browser.KEYS['edge'], register_browser.KEYS['chrome']
    path = register_browser.manifest_path('edge', root)
    register_browser.register(edge, path, register_browser.host_manifest(root), builder=lambda: None)
    registry.keys[chrome] = {'': 4}  # damaged foreign value must not crash removal
    assert register_browser.unregister(chrome, register_browser.manifest_path('chrome', root)) is False
    assert registry.keys[chrome] == {'': 4}
    assert register_browser.unregister(edge, path) is True
    assert edge not in registry.keys and not path.exists()
    assert register_browser.unregister(edge, path) is False


def test_native_host_reads_the_extension_manifest_as_utf8(tmp_path, monkeypatch):
    from luxacris import native_host
    monkeypatch.setattr(native_host, 'ROOT', checkout(tmp_path))
    monkeypatch.setattr(sys, 'argv', ['native_host', 'chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/'])
    assert native_host.main() == 1  # wrong origin, rejected after decoding the key


def newer(source, output):
    stamp = output.stat().st_mtime + 10
    os.utime(source, (stamp, stamp))


@pytest.fixture
def fake_compiler(tmp_path, monkeypatch):
    system = tmp_path / 'Windows'
    csc = system / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    csc.parent.mkdir(parents=True)
    csc.write_bytes(b'')
    monkeypatch.setenv('SystemRoot', str(system))
    runs = []

    def run(command, check, creationflags):
        runs.append(command)
        out = Path(next(arg for arg in command if arg.startswith('/out:'))[5:])
        if runs and getattr(run, 'fail', False):
            out.write_bytes(b'partial')
            raise subprocess.CalledProcessError(1, command)
        out.write_bytes(b'new')
    monkeypatch.setattr(build_native_host.subprocess, 'run', run)
    return run, runs


def test_build_replaces_an_idle_copy_without_leaving_old_files(tmp_path, fake_compiler):
    source, output = tmp_path / 'launcher.cs', tmp_path / 'bundle/native-host.exe'
    output.parent.mkdir()
    output.write_bytes(b'old')
    source.write_text('// newer')
    newer(source, output)
    build_native_host.build(output, source)
    # A bundle is packaged right after this: it must hold only the new copy.
    assert output.read_bytes() == b'new'
    assert sorted(p.name for p in output.parent.iterdir()) == ['native-host.exe']


def test_build_moves_a_running_copy_aside_and_cleans_it_later(tmp_path, fake_compiler, monkeypatch):
    source, output = tmp_path / 'launcher.cs', tmp_path / '.tools/native-host.exe'
    output.parent.mkdir()
    output.write_bytes(b'running')
    source.write_text('// newer')
    newer(source, output)
    unlink = Path.unlink

    def locked(path, missing_ok=False):
        if path == output:
            raise PermissionError('in use')  # a running image cannot be deleted
        unlink(path, missing_ok=missing_ok)
    monkeypatch.setattr(Path, 'unlink', locked)
    build_native_host.build(output, source)
    monkeypatch.setattr(Path, 'unlink', unlink)
    aside = [p for p in output.parent.iterdir() if p != output]
    assert output.read_bytes() == b'new'
    assert len(aside) == 1 and aside[0].name.startswith('native-host.old-')
    assert aside[0].read_bytes() == b'running'
    # Even an up-to-date build (no compile) removes copies nothing runs any more.
    run, runs = fake_compiler
    compiled = len(runs)
    stamp = output.stat().st_mtime - 10
    os.utime(source, (stamp, stamp))
    build_native_host.build(output, source)
    assert len(runs) == compiled
    assert [p.name for p in output.parent.iterdir()] == ['native-host.exe']


def test_failed_build_keeps_the_current_copy_and_no_partial_file(tmp_path, fake_compiler):
    source, output = tmp_path / 'launcher.cs', tmp_path / '.tools/native-host.exe'
    output.parent.mkdir()
    output.write_bytes(b'current')
    source.write_text('// broken edit')
    newer(source, output)
    run, _ = fake_compiler
    run.fail = True
    with pytest.raises(subprocess.CalledProcessError):
        build_native_host.build(output, source)
    assert output.read_bytes() == b'current'
    assert [p.name for p in output.parent.iterdir()] == ['native-host.exe']


def test_build_passes_conditional_symbols_and_never_reuses_a_variant(tmp_path, fake_compiler):
    run, runs = fake_compiler
    source, output = tmp_path / 'app_launcher.cs', tmp_path / 'bundle/LuxAcris.exe'
    source.write_text('// launcher')
    build_native_host.build(output, source, defines=('LOCAL_PLAYER',))
    assert '/define:LOCAL_PLAYER' in runs[-1] and runs[-1][-1] == str(source)
    build_native_host.build(output, source, defines=['LOCAL_PLAYER', 'EXTRA'])
    assert '/define:LOCAL_PLAYER;EXTRA' in runs[-1]
    # A variant build always compiles: the timestamp only covers the source.
    assert len(runs) == 2
    # Nor can a later plain build of the same path take the variant as up to date.
    build_native_host.build(output, source)
    assert len(runs) == 3 and not any(arg.startswith('/define') for arg in runs[-1])
    build_native_host.build(output, source)
    assert len(runs) == 3  # the plain copy is now current
    assert [p.name for p in output.parent.iterdir()] == ['LuxAcris.exe']
    # An icon is a variant too: always compiled, never mistaken for a plain copy.
    icon = tmp_path / 'icons/LuxAcris.ico'
    build_native_host.build(output, source, defines=('LOCAL_PLAYER',), icon=icon)
    assert runs[-1][-3:] == ['/win32icon:' + str(icon), '/out:' + runs[-1][-2][5:], str(source)]
    assert '/define:LOCAL_PLAYER' in runs[-1] and len(runs) == 4
    build_native_host.build(output, source, icon=icon)
    assert len(runs) == 5
    build_native_host.build(output, source)
    assert len(runs) == 6 and not any(arg.startswith('/win32icon') for arg in runs[-1])


def test_app_launcher_source_has_a_local_player_variant():
    source = (Path(__file__).parents[1] / 'scripts/app_launcher.cs').read_text(encoding='utf-8')
    variant = source[source.index('#if LOCAL_PLAYER'):source.index('#endif')]
    assert 'const string Mode = "--local";' in variant and 'const string Title = "Lux Acris";' in variant
    plain = variant[variant.index('#else'):]
    assert 'const string Mode = null;' in plain and 'const string Title = "Lux Acris for the browser";' in plain
    assert 'if (Mode != null) arguments.Append(Quote(Mode))' in source
    # Captions follow the variant; the YouTube build keeps its exact texts.
    assert '"Lux Acris for the browser", MessageBoxButtons' not in source and source.count('Title, MessageBoxButtons') == 2
    # --shutdown (run by the installer through LuxAcris-Browser.exe) waits for both apps' launchers.
    shutdown = source[source.index('private static int Shutdown'):source.index('private static string Quote')]
    assert 'foreach (string name in Launchers)' in shutdown and 'launcher.Id == self' in shutdown
    # Separate startup logs; an unwritable log never becomes "reinstall".
    assert 'LogName = "startup-error-local.txt";' in variant and 'LogName = "startup-error.txt";' in plain
    save = source[source.index('private static string SaveLog'):source.index('[STAThread]')]
    assert 'Path.Combine(folder, LogName)' in save and 'catch (Exception' in save
    # The report is scrubbed first (test_the_startup_error_report_is_scrubbed_as_diagnostics_are), and
    # one that cannot be is not kept.
    assert 'MessageBox.Show(problem + SaveLog(Private(detail, root)),' in source
    keep = source[source.index('private static string Private'):source.index('private static string SaveLog')]
    assert 'return Scrub(detail, root);' in keep and 'catch (Exception) { return "The details' in keep
    # The core runs in the app folder; the caller's folder travels in the environment.
    assert 'start.EnvironmentVariables["LUXACRIS_LAUNCH_CWD"] = Environment.CurrentDirectory;' in source
    assert 'WorkingDirectory = root' in source


def run_entry(monkeypatch, argv, runner):
    import luxacris.app
    import luxacris.package_check
    seen = {}

    def fake(name):
        return lambda: seen.update({name: sys.argv[1:]}) or 7
    monkeypatch.setitem(sys.modules, 'luxacris.local_app', SimpleNamespace(main=fake('local')))
    monkeypatch.setattr(luxacris.app, 'main', fake('youtube'))
    monkeypatch.setattr(luxacris.package_check, 'local_self_check', fake('local self-check'))
    monkeypatch.setattr(sys, 'argv', argv)
    with pytest.raises(SystemExit) as exit:
        runner()
    return seen, exit.value.code


def test_frozen_entry_starts_the_local_player(monkeypatch):
    import runpy
    entry = str(Path(__file__).parents[1] / 'scripts/frozen_entry.py')
    run = lambda: runpy.run_path(entry, run_name='__main__')
    assert run_entry(monkeypatch, ['luxacris-core.exe', '--local', 'C:/a b/movie.mkv'], run) == (
        {'local': ['C:/a b/movie.mkv']}, 7)
    assert run_entry(monkeypatch, ['luxacris-core.exe', 'https://youtu.be/x'], run) == (
        {'youtube': ['https://youtu.be/x']}, 7)
    # LuxAcris.exe --self-check <report> arrives as --local --self-check <report>.
    assert run_entry(monkeypatch, ['luxacris-core.exe', '--local', '--self-check', 'r.json'], run) == (
        {'local self-check': ['--self-check', 'r.json']}, 7)
    assert run_entry(monkeypatch, ['luxacris-core.exe', '--self-check', 'r.json'], run) == (
        {'youtube': ['--self-check', 'r.json']}, 7)


def test_local_self_check_reports_the_local_player_without_a_window(tmp_path, monkeypatch):
    from luxacris import package_check
    from PySide6.QtWidgets import QApplication
    before = len(QApplication.topLevelWidgets()) if QApplication.instance() else 0
    report = tmp_path / 'nested dir/local.json'
    monkeypatch.setattr(sys, 'argv', ['luxacris-core.exe', '--self-check', str(report)])
    monkeypatch.setenv('LUXACRIS_LAUNCH_CWD', str(tmp_path))
    assert package_check.local_self_check() == 0
    result = json.loads(report.read_text(encoding='utf-8'))
    assert result['ok'] and result['mode'] == 'local' and result['window'] == 'LocalPlayerWindow'
    assert result['launch_cwd'] == str(tmp_path) and result['frozen'] is False
    assert (len(QApplication.topLevelWidgets()) if QApplication.instance() else 0) == before


def test_python_module_starts_the_local_player(monkeypatch):
    import runpy
    run = lambda: runpy.run_module('luxacris', run_name='__main__')
    assert run_entry(monkeypatch, ['luxacris', '--local', 'movie.mkv'], run) == ({'local': ['movie.mkv']}, 7)


def test_icon_container_holds_png_images_at_their_sizes():
    import struct
    from scripts import app_icon
    png = b'\x89PNG\r\n\x1a\nbody'
    data = app_icon.ico([(16, png), (256, png + b'!')])
    assert struct.unpack_from('<HHH', data) == (0, 1, 2)
    entries = [struct.unpack_from('<BBBBHHII', data, 6 + 16 * i) for i in range(2)]
    assert [(e[0], e[1], e[4], e[5]) for e in entries] == [(16, 16, 1, 32), (0, 0, 1, 32)]  # 0 = 256
    for (*_, size, offset), image in zip(entries, (png, png + b'!')):
        assert data[offset:offset + size] == image
    with pytest.raises(ValueError, match="PNG of 1 to 256 px"):
        app_icon.ico([(16, b'not a png')])


def test_launcher_icons_render_offscreen(tmp_path):
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from scripts import app_icon
    app = QApplication.instance() or QApplication([])
    before = len(app.topLevelWidgets())
    icons = app_icon.write_icons(tmp_path / 'icons')
    assert set(icons) == {'LuxAcris-Browser.exe', 'LuxAcris.exe'}
    # One icon for every launcher: the local player's is the same Breakout mark, no folder.
    assert icons['LuxAcris-Browser.exe'].read_bytes() == icons['LuxAcris.exe'].read_bytes()
    for size in app_icon.SIZES:
        image = QImage.fromData(app_icon.render(size))
        assert (image.width(), image.height()) == (size, size)
        assert image.pixelColor(0, 0).alpha() < 16                         # rounded corner
        assert image.pixelColor(size // 8 if size > 16 else 2, size // 2).name() == '#111113'   # the tile
        assert image.pixelColor(int(size * .12), int(size * .9)).name() == '#ff6b1a' or size == 20  # the ray
        assert image.pixelColor(int(size * .8), int(size * .15)).name() in ('#ffd60a', '#fff0a0')  # the beam
    data = icons['LuxAcris-Browser.exe'].read_bytes()
    assert data[:4] == b'\0\0\1\0' and struct_count(data) == len(app_icon.SIZES)
    assert len(app.topLevelWidgets()) == before


def struct_count(ico):
    import struct
    return struct.unpack_from('<HHH', ico)[2]


def INTEGRATION(test):
    """Opt-in Windows launcher compile check (the real-GPU tier, LUXACRIS_INTEGRATION=1)."""
    return pytest.mark.integration(pytest.mark.skipif(os.name != 'nt', reason='Windows launchers')(test))


# Stands in for luxacris-core.exe / pythonw.exe: records how it was started, next to itself.
RECORDER = r'''
using System; using System.IO; using System.Text;
internal static class Recorder {
    private static int Main(string[] args) {
        File.WriteAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "record.txt"),
            Environment.CommandLine + "\n" + Environment.GetEnvironmentVariable("LUXACRIS_LAUNCH_CWD") + "\n" +
            Environment.CurrentDirectory + "\n", new UTF8Encoding(false));
        return 0;
    }
}
'''
UNUSUAL = 'Папка с пробелом'


def recorder(tmp_path, output):
    source = tmp_path / 'recorder.cs'
    source.write_text(RECORDER, encoding='utf-8')
    return build_native_host.build(output, source)


def read_record(path, timeout=15):
    import time
    deadline = time.monotonic() + timeout
    while True:
        data = path.read_bytes() if path.is_file() else b''
        fields = data.split(b'\n', 3)
        if len(fields) == 4:
            if fields[-1]:
                pytest.fail(f'malformed launcher record in {path}: {data!r}')
            return [field.decode('utf-8') for field in fields[:3]]
        if time.monotonic() >= deadline:
            pytest.fail(f'incomplete launcher record in {path}: {data!r}')
        time.sleep(.05)


@INTEGRATION
@pytest.mark.parametrize('local', [False, True])
def test_app_launcher_starts_its_core_mode_from_the_callers_folder(tmp_path, local):
    import ctypes
    import struct
    from PySide6.QtWidgets import QApplication
    from scripts import app_icon
    QApplication.instance() or QApplication([])
    name = 'LuxAcris.exe' if local else 'LuxAcris-Browser.exe'
    icon = app_icon.write_icons(tmp_path / 'icons')[name]
    root = tmp_path / UNUSUAL
    launcher = build_native_host.build(root / name, Path(__file__).parents[1] / 'scripts/app_launcher.cs',
                                       defines=('LOCAL_PLAYER',) if local else (), icon=icon)
    data = launcher.read_bytes()
    pe = struct.unpack_from('<I', data, 0x3c)[0]
    assert struct.unpack_from('<H', data, pe + 24 + 68)[0] == 2  # Windows GUI subsystem
    assert ('Lux Acris for the browser'.encode('utf-16-le') in data) == (not local)
    assert ctypes.windll.shell32.ExtractIconExW(str(launcher), -1, None, None, 0) >= 1
    # Nothing of this folder runs, so --shutdown has nothing to close: exit 0, no UI.
    assert subprocess.run([str(launcher), '--shutdown'], timeout=30,
                          creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
    recorder(tmp_path, root / 'luxacris-core.exe')
    caller = tmp_path / 'caller & co\u2028folder'
    caller.mkdir()
    # The Local launcher restores a refresh-rate switch after its core exits: never
    # from the user's real marker here. This one belongs to a running player (this
    # test), so it is left alone and no display API is called.
    from luxacris.display_mode import Mode, read_marker, write_marker
    marker = tmp_path / 'display-restore.json'
    written = write_marker(marker, r'\\.\LUXACRIS-TEST-NO-DISPLAY', Mode(640, 480, 32, 60))
    env = {**os.environ, 'LUXACRIS_DISPLAY_MARKER': str(marker)}
    # The stand-in core exits 0, so the launcher shows no error box.
    assert subprocess.run([str(launcher), 'movie 1.mkv', r'sub\a"b.srt'], cwd=caller, timeout=30, env=env,
                          creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
    assert read_marker(marker) == written
    command, launch_cwd, cwd = read_record(root / 'record.txt')
    arguments = '"movie 1.mkv" "sub\\a\\"b.srt"'
    assert command.endswith(('"--local" ' if local else '') + arguments + ' '), command
    assert ('--local' in command) == local
    assert os.path.samefile(launch_cwd, caller) and os.path.samefile(cwd, root)


@INTEGRATION
def test_local_cmd_keeps_awkward_paths_and_the_callers_folder(tmp_path):
    import shutil
    checkout = tmp_path / 'R&D ^ (copy)'
    (checkout / '.venv/Scripts').mkdir(parents=True)
    shutil.copy2(Path(__file__).parents[1] / 'LuxAcris.cmd', checkout / 'LuxAcris.cmd')
    recorder(tmp_path, checkout / '.venv/Scripts/pythonw.exe')
    caller = tmp_path / 'caller & co'
    caller.mkdir()
    argument = 'clip & 1^2 (x).mkv'
    # cmd /s /c ""script" "arg"": exactly how a quoted path reaches the script.
    subprocess.run(f'cmd.exe /d /s /c ""{checkout / "LuxAcris.cmd"}" "{argument}""', cwd=caller,
                   timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    command, launch_cwd, _ = read_record(checkout / '.venv/Scripts/record.txt')
    assert command.endswith(f' -m luxacris --local "{argument}"'), command
    assert os.path.samefile(launch_cwd, caller)


# --- The startup error report: scrubbed as Save diagnostics' file is ---

LAUNCHER = ROOT / 'scripts/app_launcher.cs'
# The launcher's scrub patterns and their diagnostics/player_log counterparts.
SCRUB_PATTERNS = {'Secret': 'player_log._SECRET', 'UrlRest': 'player_log._URL_REST', 'FileUrl': '_FILE_URL',
                  'PathStart': '_PATH_START', 'Drive': '_DRIVE', 'Stop': '_STOP',
                  'ClosingDouble': '_CLOSING[\'"\']', 'ClosingSingle': '_CLOSING["\'"]', 'TypeAt': '_TYPE_AT',
                  'TailAt': '_TAIL', 'Word': '_WORD', 'WordType': '_WORD_TYPE', 'BackslashPath': '_BACKSLASH_PATH',
                  'SlashPath': '_SLASH_PATH', 'Known': '_KNOWN', 'Quoted': '_QUOTED', 'MpvPrefix': '_MPV_PREFIX',
                  'ExtractorAt': '_EXTRACTOR_AT', 'ElevenId': '_ELEVEN_ID', 'Search': 'player_log._SEARCH',
                  'SearchExtractor': 'player_log._SEARCH_EXTRACTOR'}


def launcher_patterns():
    """{name: (pattern, any case)} of the launcher's scrub regexes, its C# strings joined."""
    import re
    from luxacris import diagnostics
    source = LAUNCHER.read_text(encoding='utf-8')
    names = {'End': diagnostics._END, 'String.Join("|", KnownTypes)': '|'.join(diagnostics.KNOWN_TYPES)}
    found = {}
    for name in SCRUB_PATTERNS:
        start = source.index(f' {name} = new Regex(') + len(f' {name} = new Regex(')
        end = min(i for i in (source.find(', Plain)', start), source.find(', AnyCase)', start)) if i >= 0)
        expression = source[start:end]
        parts = re.findall(r'@"((?:[^"]|"")*)"|"((?:[^"\\]|\\.)*)"|(String\.Join\("\|", KnownTypes\)|End\b)',
                           expression)
        found[name] = (''.join(verbatim.replace('""', '"') if verbatim else plain if plain else names[known]
                               for verbatim, plain, known in parts), source.startswith(', AnyCase)', end))
    return found


def test_the_startup_error_scrub_has_the_diagnostics_rules():
    """The launcher's copy of the rules (scripts/app_launcher.cs, Scrub) is the diagnostics' one: the
    same file types, mpv names, delimiters and patterns, case-blind where they are (\\G anchors
    where Python matches at a place). The functions are held equal by their output
    (test_the_startup_error_report_is_scrubbed_as_diagnostics_are)."""
    import re
    from luxacris import diagnostics, player_log
    source = LAUNCHER.read_text(encoding='utf-8')

    def strings(name):
        block = source[source.index(name):]
        return re.findall(r'"([^"]*)"', block[block.index('{') + 1:block.index('}')])
    assert tuple(strings('KnownTypes =')) == diagnostics.KNOWN_TYPES
    assert set(strings('MpvNames =')) == diagnostics.MPV_NAMES
    assert 'NameDelimiters = "\'\\"=,;|:<>\\t\\u00b7";' in source and diagnostics._NAME_DELIMITERS == '\'"=,;|:<>\t·'
    assert 'Opening = "([{", ClosingBrackets = ")]}";' in source
    assert f'SearchScheme = "{player_log._SEARCH_SCHEME}";' in source
    assert f'ExtractingUrl = "{player_log._EXTRACTING_URL}";' in source
    assert (diagnostics._OPENING, diagnostics._CLOSING_BRACKETS) == ('([{', ')]}')
    scope = {**vars(diagnostics), 'player_log': player_log}
    for name, (pattern, any_case) in launcher_patterns().items():
        expected = eval(SCRUB_PATTERNS[name], scope)
        # A quote escaped in a Python raw string is the quote itself.
        same = [re.sub(r'\\([\'"])', r'\1', text) for text in (pattern.removeprefix(r'\G'), expected.pattern)]
        assert same[0] == same[1], name
        assert any_case == bool(expected.flags & re.I), name


# A traceback of the core and other lines the launcher keeps: what diagnose needs, nothing of the user.
LAUNCHER_ONLY = [
    ('Traceback (most recent call last):', 'Traceback (most recent call last):'),
    ('  File "luxacris\\local_app.py", line 812, in open_path', '  File "luxacris\\local_app.py", line 812, in open_path'),
    ('  File "{root}\\_internal\\PySide6\\__init__.py", line 3, in <module>',
     '  File "<app>\\_internal\\PySide6\\__init__.py", line 3, in <module>'),
    ('Loading {root}\\_internal\\shaders\\dither.glsl', 'Loading <app>\\_internal\\shaders\\dither.glsl'),
    ("FileNotFoundError: [Errno 2] No such file or directory: 'D:\\\\Films\\\\Our Trip.mkv'",
     "FileNotFoundError: [Errno 2] No such file or directory: '<file .mkv>'"),
    ('requests: GET https://example.com/a?token=SECRET failed', 'requests: GET <url> failed'),
    ('header Cookie: SID=abc; HSID=def', 'header Cookie: <hidden>'),
    ('C:\\Users\\Somebody\\AppData\\Roaming\\mpv\\mpv.conf: unknown option', '<file .conf>: unknown option'),
]


def csc():
    """The .NET Framework compiler build_native_host uses, or None (not Windows, not installed)."""
    runtime = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'Microsoft.NET'
    return next((path for path in (runtime / f'{bits}/v4.0.30319/csc.exe' for bits in ('Framework64', 'Framework'))
                 if path.is_file()), None)


# Routine wherever the compiler is (a second to build; no GPU, no mpv, no window): the C# copy of
# the scrub cannot drift from the Python one unnoticed.
@pytest.mark.skipif(csc() is None, reason='no .NET Framework compiler')
def test_the_startup_error_report_is_scrubbed_as_diagnostics_are(tmp_path, monkeypatch):
    """The launcher's Scrub, compiled from scripts/app_launcher.cs, gives what Save diagnostics'
    scrub gives for the mpv and player lines of tests/test_diagnostics.py and for a line of 7000
    quoted paths (in linear time: the launcher scrubs up to 256 KB), and keeps a traceback's module
    names and the app's own folder (<app>)."""
    import tempfile
    import time
    from luxacris import diagnostics
    from test_diagnostics import KEPT, OTHER_FILES
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Somebody')
    source = LAUNCHER.read_text(encoding='utf-8')
    assert source.count('private static int Main(') == 1
    harness = tmp_path / 'scrub_harness.cs'
    harness.write_text(source.replace('private static int Main(', 'private static int LauncherMain(') + r'''
internal static class ScrubHarness {
    private static int Main(string[] args) {
        File.WriteAllText(args[1], AppLauncher.Scrub(File.ReadAllText(args[0], Encoding.UTF8), args[2]),
                          new UTF8Encoding(false));
        return 0;
    }
}
''', encoding='utf-8')
    exe = build_native_host.build(tmp_path / 'scrub-harness.exe', harness)
    root = tmp_path / 'Lux Acris app'
    many = '[' + ', '.join(f"'D:\\\\Videos\\\\Film {i} (2019).mkv'" for i in range(7000)) + ']'
    extractors = ['[ytdl_hook] [youtube] ' * 10000, '[youtube:search] ' * 10000 + 'our wedding: no results',
                  '[ytdl_hook] [youtube] a:' * 10000, '[youtube:search] ' + 'a:' * 100000 + ' x: y']
    shared = ([line for line, _ in OTHER_FILES] + KEPT + extractors
              + [many, rf'{tempfile.gettempdir()}\luxacris\x.log: locked'])
    own = [line.format(root=root) for line, _ in LAUNCHER_ONLY]
    given, out = tmp_path / 'in.txt', tmp_path / 'out.txt'
    given.write_text('\n'.join(shared + own), encoding='utf-8')
    began = time.perf_counter()
    subprocess.run([str(exe), str(given), str(out), str(root) + '\\'], timeout=30, check=True,
                   env={**os.environ}, creationflags=subprocess.CREATE_NO_WINDOW)
    assert time.perf_counter() - began < 10
    lines = out.read_text(encoding='utf-8').split('\n')
    assert lines[:len(shared)] == [diagnostics.scrub(line) for line in shared]
    assert lines[len(shared) - 2] == '[' + ', '.join(["'<file .mkv>'"] * 7000) + ']'
    assert lines[len(shared) - 1] == '<file .log>: locked'
    assert lines[len(shared):] == [expected for _, expected in LAUNCHER_ONLY]

@pytest.mark.skipif(csc() is None, reason='no .NET Framework compiler')
def test_browser_crash_tail_keeps_only_ordinary_stderr(tmp_path):
    source = LAUNCHER.read_text(encoding='utf-8')
    launcher = build_native_host.build(tmp_path / 'browser.exe', LAUNCHER)
    child = tmp_path / 'child.cs'
    child.write_text(r'''using System;
class Child {
    static int Main() {
        var marker = Environment.GetEnvironmentVariable("LUXACRIS_CRASH_LOG_MARKER");
        Console.Error.Write("ordinary" + marker + "private title");
        return 9;
    }
}''', encoding='utf-8')
    build_native_host.build(tmp_path / 'luxacris-core.exe', child)
    report = subprocess.run([str(launcher), '--self-check'], capture_output=True, timeout=15,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    assert report.returncode == 9
    assert b'ordinaryPlayback details <hidden>' in report.stderr and b'private title' not in report.stderr
    harness = tmp_path / 'tail.cs'
    harness.write_text(source.replace('private static int Main(', 'private static int LauncherMain(') + r'''
internal static class TailHarness {
    private static void Main(string[] args) {
        using (var stream = File.OpenRead(args[0]))
            File.WriteAllText(args[1], AppLauncher.Tail(stream, 16384, args[2]).Result);
    }
}
''', encoding='utf-8')
    exe = build_native_host.build(tmp_path / 'tail.exe', harness)
    given, out = tmp_path / 'stderr.bin', tmp_path / 'report.txt'
    marker = '0123456789abcdef'
    # All but the last byte of the first marker fits in the first 8192-byte read. A long private span exceeds the
    # tail's capacity and the final one ends in a crash with no closing boundary.
    given.write_bytes(('A' * (8193 - len(marker)) + marker + 'private' * 9000 + marker + 'ordinary failure' +
                       marker + 'private title').encode())
    subprocess.run([str(exe), str(given), str(out), marker], timeout=15, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    assert out.read_text(encoding='utf-8-sig') == ('A' * (8193 - len(marker)) + 'Playback details <hidden>\n' +
                                                   'ordinary failurePlayback details <hidden>\n')


# --- The GPU tooling's player guard: our players' window titles ---

# Titles of our players' windows, idle or playing, taken from luxacris/brand.py, so a later name
# change fails here at once until the guard knows it: the local player (its name,
# '<file> · <name>', a disc without extension), the browser player; plus video files in any player.
CURRENT_TITLES = [brand.LOCAL_PLAYER_NAME, f'Ep 1.mkv · {brand.BRAND}', f'The Movie · {brand.BRAND}',
                  f'test-streams.mux.dev · x36xhzz · {brand.BRAND}', brand.PLAYER_NAME]
PLAYING_TITLES = [*CURRENT_TITLES, 'clip.m2ts', 'film.ISO']
# Titles that are not our players: their log and guide windows, an editor with this repo's
# docs open, a web search.
IDLE_TITLES = ['Playback log', f'{brand.BRAND}-notes.md - Text Editor',
               f'Browser setup · {brand.PLAYER_NAME}', f'{brand.BRAND} - Search', f'{brand.PLAYER_NAME} - Edge',
               f'About {brand.BRAND}', 'notes.md - Lux Acris - Text Editor']
# Explorer titles a window after its folder: a folder named like a player or a video file
# (Pictures\Lux Acris, a 'clip.m2ts' folder) is never a player, in any naming era.
EXPLORER_TITLES = [brand.BRAND, brand.PLAYER_NAME, 'clip.m2ts']


@pytest.mark.skipif(os.name != 'nt', reason='Win32 foreground window')
def test_locked_run_recognises_our_player_titles():
    from scripts import locked_run
    assert (brand.BRAND, brand.PLAYER_NAME) == ('Lux Acris', 'Lux Acris for the browser')
    for title in PLAYING_TITLES:
        assert locked_run.VIDEO_TITLE.search(title), title
    for title in CURRENT_TITLES:
        assert locked_run.OUR_TITLE.search(title), title   # one of ours, not a video in another player
    for title in IDLE_TITLES:
        assert not locked_run.VIDEO_TITLE.search(title), title
    for title in PLAYING_TITLES:
        assert locked_run.player_title('pythonw.exe', [title]) and locked_run.player_title('luxacris-core.exe', [title])
    for title in EXPLORER_TITLES:
        assert locked_run.VIDEO_TITLE.search(title), title
        assert not locked_run.player_title('explorer.exe', [title]), title
        assert not locked_run.player_title('Explorer.EXE', ['Documents', title]), title


@pytest.mark.skipif(os.name != 'nt', reason='Win32 foreground window')
@pytest.mark.parametrize('title, playing, exe', [('Ep 1.mkv · Lux Acris', True, 'pythonw.exe'),
                                                 ('Lux Acris', True, 'pythonw.exe'),
                                                 ('Lux Acris for the browser', True, 'pythonw.exe'),
                                                 ('Browser setup · Lux Acris for the browser', False, 'pythonw.exe'),
                                                 ('Lux Acris', False, 'explorer.exe'),
                                                 ('The Movie · Lux Acris', True, 'pythonw.exe'),
                                                 ('Playback log', False, 'pythonw.exe'),
                                                 ('Lux Acris for the browser', False, 'explorer.exe')])
def test_gpu_jobs_pause_while_our_player_is_in_front(monkeypatch, title, playing, exe):
    """player_in_front() on a foreground window with this title (the Win32 calls are stood in,
    nothing on the desktop is read or changed). A development run's process is pythonw.exe,
    so only the title can tell; an installed build's luxacris-core.exe matches PLAYER_EXES' 'luxacris'
    whatever its title (test below). An Explorer window titled after a folder named 'Lux Acris'
    is not a player."""
    from scripts import locked_run

    def text(hwnd, buffer, size):
        buffer.value = title
    monkeypatch.setattr(locked_run, 'u32', SimpleNamespace(
        GetForegroundWindow=lambda: 1, GetWindowTextW=text,
        GetWindowThreadProcessId=lambda hwnd, pid: setattr(pid._obj, 'value', 4242)))
    monkeypatch.setattr(locked_run.psutil, 'Process', lambda pid: SimpleNamespace(name=lambda: exe))
    monkeypatch.setattr(locked_run, '_titles', lambda pid: [])
    monkeypatch.setattr(locked_run, 'browser_playing', lambda exe, hwnd, sessions=None, windows=None: False)
    monkeypatch.setattr(locked_run, 'player_on_screen', lambda sessions=None, windows=None: False)
    monkeypatch.setattr(locked_run, 'app_playing', lambda exe, pid, hwnd, sessions=None: False)   # no media session
    assert locked_run.player_in_front() is playing


@pytest.mark.skipif(os.name != 'nt', reason='Win32 foreground window')
def test_an_installed_players_process_pauses_gpu_jobs_whatever_its_title(monkeypatch):
    from scripts import locked_run
    monkeypatch.setattr(locked_run, 'u32', SimpleNamespace(
        GetForegroundWindow=lambda: 1, GetWindowTextW=lambda hwnd, buffer, size: None,
        GetWindowThreadProcessId=lambda hwnd, pid: setattr(pid._obj, 'value', 4242)))
    monkeypatch.setattr(locked_run.psutil, 'Process', lambda pid: SimpleNamespace(name=lambda: 'luxacris-core.exe'))
    monkeypatch.setattr(locked_run, '_titles', lambda pid: [])
    assert locked_run.player_in_front()
