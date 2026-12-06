# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The IDs Windows, the browsers and the user's profile know the players by: one source each, the
same value wherever another file must name it (luxacris.app_ids, docs/dev/names.md).

Nothing here reads or writes the registry, installs anything or starts a player: the data paths
are computed in a child Python whose LOCALAPPDATA and TEMP point at a temporary folder.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from luxacris import app_ids, app_identity, browser_protocol, config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    import build_installer as bi
    import register_browser
finally:
    sys.path.remove(str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
try:
    from test_installer_build import IDS, ISS, section
finally:
    sys.path.remove(str(ROOT / 'tests'))

BUILD = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
LAUNCHER = (ROOT / 'scripts/app_launcher.cs').read_text(encoding='utf-8')


def test_the_browser_host_name_is_one_value_everywhere(tmp_path):
    host = browser_protocol.HOST_NAME
    assert host == 'com.luxacris.player'
    background = (ROOT / 'edge-extension/background.js').read_text(encoding='utf-8')
    assert re.findall(r'^const HOST = "([^"]+)";', background, re.M) == [host]
    assert register_browser.NAME == host
    assert register_browser.host_manifest(ROOT)['name'] == host
    from luxacris.brand import HOST_DESCRIPTION
    assert HOST_DESCRIPTION == 'Lux Acris browser connection'
    assert register_browser.host_manifest(ROOT)['description'] == HOST_DESCRIPTION
    # The built bundle's host manifest (build_installer) and the installer's registration.
    bi.write_hosts(tmp_path, 'id')
    for browser in ('edge', 'chrome', 'firefox'):
        built = json.loads((tmp_path / f'{browser}-native-host.json').read_bytes())
        assert (built['name'], built['description'], built['path']) == (host, HOST_DESCRIPTION, bi.HOST_EXE)
    assert bi.HOST_EXE == 'native-host.exe' and bi.host_version_strings('1.2.3')['FileDescription'] == HOST_DESCRIPTION
    assert IDS['HostName'] == host
    keys = [line for line in section('Registry') if 'NativeMessagingHosts' in line]
    assert len(keys) == 3 and all(rf'NativeMessagingHosts\{host}"' in line for line in keys)
    assert "Key := 'Software\\' + Vendor + '\\NativeMessagingHosts\\' + HostName;" in ISS


def test_the_allowed_origin_is_the_extension_keys_id(tmp_path):
    manifest = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    origin = f"chrome-extension://{bi.extension_id(manifest['key'])}/"
    assert register_browser.extension_id(ROOT) == bi.extension_id(manifest['key'])
    bi.write_hosts(tmp_path, bi.extension_id(manifest['key']))
    for browser in ('edge', 'chrome'):
        assert json.loads((tmp_path / f'{browser}-native-host.json').read_bytes())['allowed_origins'] == [origin]
    sys.path.insert(0, str(ROOT / 'scripts'))
    try:
        import check_installer
    finally:
        sys.path.remove(str(ROOT / 'scripts'))
    assert check_installer.ORIGIN == origin
    assert r'Software\Mozilla\NativeMessagingHosts\com.luxacris.player' in check_installer.KEYS


def test_the_exe_names_and_the_registry_root_are_app_ids():
    assert (app_ids.BROWSER_EXE, app_ids.LOCAL_EXE, app_ids.CORE_EXE) == \
        ('LuxAcris-Browser.exe', 'LuxAcris.exe', 'luxacris-core.exe')
    assert (IDS['BrowserExe'], IDS['LocalExe']) == (app_ids.BROWSER_EXE, app_ids.LOCAL_EXE)
    assert IDS['Organization'] == app_ids.ORGANIZATION == 'LuxAcris'
    assert IDS['RegistryRoot'] == rf'Software\{app_ids.ORGANIZATION}'
    assert IDS['LocalProgId'] == 'LuxAcris.LocalPlayer.Video'
    assert IDS['LocalFolderVerb'] == r'Software\Classes\Directory\shell\LuxAcris.LocalPlayer.Play'
    # The build names the bundle's files the same.
    assert bi.FROZEN_CORE[0] == app_ids.CORE_EXE
    assert set(bi.LAUNCHER_NAMES) == {app_ids.BROWSER_EXE, app_ids.LOCAL_EXE}
    assert set(bi.SIGNED) == {app_ids.CORE_EXE, 'native-host.exe', app_ids.BROWSER_EXE, app_ids.LOCAL_EXE}
    assert "(bundle / 'LuxAcris.exe').rename(bundle / 'luxacris-core.exe')" in BUILD
    assert "'--name', 'LuxAcris', '--console'" in BUILD and "ROOT / 'dist/bundle/LuxAcris'" in BUILD
    assert '#define BundleDir "..\\dist\\bundle\\LuxAcris"' in ISS
    # The launchers start the core and keep their logs and markers under the same folder.
    assert f'private const string Organization = "{app_ids.ORGANIZATION}";' in LAUNCHER
    assert f'private const string Core = "{Path(app_ids.CORE_EXE).stem}";' in LAUNCHER
    assert (f'private static readonly string[] Launchers = {{ "{Path(app_ids.BROWSER_EXE).stem}", '
            f'"{Path(app_ids.LOCAL_EXE).stem}" }};') in LAUNCHER
    host = (ROOT / 'scripts/native_host_launcher.cs').read_text(encoding='utf-8')
    assert host.count(f'"{app_ids.CORE_EXE}"') == 2
    # The local player's command line is named after its launcher.
    assert 'argparse.ArgumentParser(prog=Path(app_ids.LOCAL_EXE).stem,' in \
        (ROOT / 'luxacris/local_app.py').read_text(encoding='utf-8')


def test_each_launcher_keeps_its_own_meaning():
    """Each launcher keeps its meaning: LuxAcris.exe is the local-files player,
    LuxAcris-Browser.exe the browser player. Pinned by what each one is: its version
    resource's FileDescription, its shortcuts' AppUserModelID and the command "Open with" runs."""
    from luxacris.brand import LOCAL_PLAYER_NAME, PLAYER_NAME
    assert bi.LAUNCHER_NAMES == {app_ids.BROWSER_EXE: PLAYER_NAME, app_ids.LOCAL_EXE: LOCAL_PLAYER_NAME}
    for exe, name in bi.LAUNCHER_NAMES.items():
        assert bi.launcher_version_strings(exe, '1.2.3')['FileDescription'] == name
    # Only the local launcher is built with LOCAL_PLAYER (it starts the core with --local).
    assert ("build(bundle / 'LuxAcris.exe', ROOT / 'scripts/app_launcher.cs', defines=('LOCAL_PLAYER',),") in BUILD
    assert ("build(bundle / 'LuxAcris-Browser.exe', ROOT / 'scripts/app_launcher.cs', icon=") in BUILD
    shortcuts = {}
    for line in section('Icons'):
        exe = re.search(r'Filename: "\{app\}\\([^"]+)"', line)[1]
        app_id = re.search(r'AppUserModelID: "([^"]+)"', line)
        shortcuts.setdefault(exe, set()).add(app_id[1] if app_id else None)
    assert shortcuts == {app_ids.BROWSER_EXE: {app_identity.PLAYER_APP_ID, None},       # None: Browser setup
                         app_ids.LOCAL_EXE: {app_identity.LOCAL_APP_ID}}
    assert (app_identity.PLAYER_APP_ID, app_identity.LOCAL_APP_ID) == ('LuxAcris.BrowserPlayer', 'LuxAcris.LocalPlayer')
    # "Open with", the folder entry and the Applications entry all start the local player.
    commands = [line for line in section('Registry') if re.search(r'\\command"; ValueType', line)]
    assert len(commands) == 3
    assert all(r'ValueData: """{app}\LuxAcris.exe"" ""%1"""' in line for line in commands)
    # The installer's own calls: the browser launcher shuts both players down, the setup guide is its.
    assert "Launcher := ExpandConstant('{app}\\') + BrowserLauncher;" in ISS
    assert r'Filename: "{app}\LuxAcris-Browser.exe"; Parameters: "--extension-setup"' in '\n'.join(section('Run'))


PATHS = r'''
import json, os
from luxacris import (app_ids, component_updates, config, deno_runtime, local_features, local_hdr, local_library,
                      local_previews, local_refresh, mpv_updates, player_log, quality_tiers, signin)
print(json.dumps({
    'local_data': str(app_ids.local_data()), 'temp_data': str(app_ids.temp_data()),
    'library': str(local_library.DEFAULT_PATH), 'local': str(local_features.LOCAL_DATA),
    'hdr_marker': str(local_hdr.MARKER), 'display_marker': str(local_refresh.MARKER),
    'previews': str(local_previews.CACHE), 'logs': str(player_log.folder()),
    'gpu_fit': str(quality_tiers.cache_path()), 'updates': str(component_updates.cache_root()),
    'mpv_updates': str(mpv_updates.cache_root()), 'shaders': str(config.SHADER_CACHE),
    'gpu_shaders': str(config.GPU_SHADER_CACHE), 'signin': str(signin.DIRECTORY),
}))
'''


def test_every_data_and_cache_path_is_under_luxacris(tmp_path):
    local, temp = tmp_path / 'Local', tmp_path / 'Temp'
    local.mkdir(), temp.mkdir()
    env = {key: value for key, value in os.environ.items() if not key.startswith('LUXACRIS_')}
    env.update(LOCALAPPDATA=str(local), TEMP=str(temp), TMP=str(temp), QT_QPA_PLATFORM='offscreen')
    out = subprocess.run([sys.executable, '-c', PATHS], cwd=ROOT, env=env, capture_output=True, text=True,
                         timeout=120, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    paths = {name: Path(value) for name, value in json.loads(out.stdout.strip().splitlines()[-1]).items()}
    assert paths.pop('local_data') == local / 'LuxAcris' and paths.pop('temp_data') == temp / 'LuxAcris'
    under_temp = {'shaders', 'gpu_shaders', 'signin'}
    for name, path in paths.items():
        base = temp / 'LuxAcris' if name in under_temp else local / 'LuxAcris'
        assert path.is_relative_to(base), (name, path)
    assert paths['library'] == local / 'LuxAcris/Local/library.json'
    assert paths['logs'] == local / 'LuxAcris/Logs' and paths['gpu_fit'] == local / 'LuxAcris/gpu-fit.json'
    assert paths['updates'] == local / 'LuxAcris/Updates'
    assert (paths['shaders'], paths['gpu_shaders']) == (temp / 'LuxAcris/Shaders', temp / 'LuxAcris/GpuShaders')
    assert not list(tmp_path.rglob('*.json'))          # nothing was written


def test_each_launcher_is_started_by_its_own_name(tmp_path, monkeypatch):
    """Each name at run time: the native host starts the browser player's launcher, the jump list and
    "Open with" the local player's, both from app_ids (no exe name spelled in either module)."""
    from luxacris import local_shell, native_host
    core = tmp_path / app_ids.CORE_EXE
    core.write_bytes(b'')
    (tmp_path / app_ids.LOCAL_EXE).write_bytes(b'')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(core))
    monkeypatch.setattr(native_host, 'ROOT', tmp_path)
    assert native_host.player_command() == [str(tmp_path / 'LuxAcris-Browser.exe'), '--browser']
    assert local_shell.launcher()[0] == str(tmp_path / 'LuxAcris.exe')
    for module in (native_host, local_shell):
        source = Path(module.__file__).read_text(encoding='utf-8')
        assert not re.search(r'["\']LuxAcris(-Browser)?\.exe["\']', source), module.__name__


def test_the_settings_scopes_are_under_one_root():
    from luxacris import app, local_app, preset_player, user_shaders
    scopes = {app.PlayerWindow.SETTINGS_SCOPE, local_app.LocalPlayerWindow.SETTINGS_SCOPE, preset_player.SHARED_SCOPE,
              user_shaders.SHARED_SCOPE, app_ids.MAINTENANCE_SCOPE, app_ids.PICTURE_SCOPE}
    assert scopes == {('LuxAcris', 'BrowserPlayer'), ('LuxAcris', 'LocalPlayer'), ('LuxAcris', 'Presets'),
                      ('LuxAcris', 'YourShaders'), ('LuxAcris', 'Maintenance'), ('LuxAcris', 'Picture')}
    owners = {path.relative_to(ROOT / 'luxacris').as_posix() for path in (ROOT / 'luxacris').rglob('*.py')
              if re.search(r'\bQSettings\(', path.read_text(encoding='utf-8'))}
    assert owners == {'settings_check.py'}


def test_every_vulkan_application_and_engine_name_is_the_lower_case_id():
    """The Vulkan instances the player creates (gpu_api's probe, matrix_cores' probe) name themselves
    luxacris or luxacris-probe: never an old name a driver profile could still key on."""
    names = []
    for path in sorted((ROOT / 'luxacris').rglob('*.py')):
        for call in re.findall(r'AppInfo\(0, None, ([^,]+), 1, ([^,]+), 1,', path.read_text(encoding='utf-8')):
            names += [(path.name, name.strip()) for name in call]
    assert {file for file, _ in names} == {'gpu_api.py', 'matrix_cores.py'}, names
    assert sorted(set(n for _, n in names)) == ["VULKAN_NAME", "b'luxacris'", "b'luxacris-probe'"], names


@pytest.mark.user_shader_folder
def test_the_other_windows_ids():
    from luxacris import local_instance
    assert browser_protocol.SERVER_NAME.startswith('luxacris-browser-')
    assert local_instance.SERVER.startswith('luxacris-local-')
    assert "pipe_name('local', ROOT)" in (ROOT / 'luxacris/local_instance.py').read_text(encoding='utf-8')
    assert "f'luxacris-{kind}-{session}-{digest}'" in (ROOT / 'luxacris/local_pipes.py').read_text(encoding='utf-8')
    assert "b'luxacris-probe', 1, b'luxacris'" in (ROOT / 'luxacris/matrix_cores.py').read_text(encoding='utf-8')
    from luxacris import gpu_api
    assert gpu_api.VULKAN_NAME == b'luxacris'
    assert 'name = f"luxacris-{uuid.uuid4().hex}"' in (ROOT / 'luxacris/backend.py').read_text(encoding='utf-8')
    assert "'User-Agent': 'LuxAcris-component-updater'" in (ROOT / 'luxacris/component_updates.py').read_text(encoding='utf-8')
    assert json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['name'] == 'luxacris-extension-tests'
    assert config.SHADER_CACHE.parent.name == 'LuxAcris'


def test_no_old_label_is_read():
    """A saved or sent label the player does not know is not mapped: the default runs."""
    for path in (ROOT / 'luxacris').rglob('*.py'):
        assert not re.search(r'\b(RENAMED|RETIRED)_[A-Z]+', path.read_text(encoding='utf-8')), path.name


def test_the_launchers_error_box_is_for_a_users_start_only():
    """Each MessageBox.Show is the else of `if (unattended)`, whose branch writes stderr; Unattended() is
    the two check modes check_installer runs (tests/test_launcher_unattended_desktop.py runs them)."""
    source = LAUNCHER.replace('\r\n', '\n')
    assert 'return args.Length > 0 && (args[0] == "--package-check" || args[0] == "--self-check");' in source
    assert 'bool unattended = Unattended(args);' in source
    boxes = [m.start() for m in re.finditer(r'MessageBox\.Show\(', source)]
    assert len(boxes) == 2
    for at in boxes:
        before = source[:at].rstrip()
        assert before.endswith('else'), source[at - 200:at]
        branch = before[:-4][before[:-4].rindex('if (unattended)'):]
        assert 'Console.Error.Write' in branch and branch.count(';') == 1, branch
