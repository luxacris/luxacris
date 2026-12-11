# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Installer build pipeline: pure helpers and static checks of the Inno script."""
import ast
import email.message
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import pytest

import old_names

from luxacris import brand

ROOT = Path(__file__).resolve().parents[1]
NEEDS_GIT = pytest.mark.skipif(shutil.which('git') is None, reason='needs git')
NEEDS_REPO = pytest.mark.skipif(shutil.which('git') is None or not (ROOT / '.git').exists(),
                                reason='needs git and this tree as a git checkout')


def _contact():
    """The contact address as NOTICE gives it (written only there and in the source offer)."""
    return re.search(r'<([^<>@\s]+@[^<>\s]+)>', (ROOT / 'NOTICE').read_text(encoding='utf-8'))[1]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    import build_installer as bi
finally:
    sys.path.remove(str(ROOT / 'scripts'))

ISS = (ROOT / 'installer/luxacris.iss').read_text(encoding='utf-8')
PAYLOAD = (ROOT / 'installer/payload.iss').read_text(encoding='utf-8')
# The script's ID defines (its one place for them): the registry root, exe names, AppUserModelIDs, host.
ID_DEFINES = ('Organization', 'RegistryRoot', 'CapabilitiesKey', 'RegisteredName', 'BrowserExe', 'LocalExe',
              'BrowserAppId', 'LocalAppId', 'HostName', 'LocalProgId', 'LocalFolderVerb')


def iss_defines(text=ISS, names=ID_DEFINES):
    """The values of string #defines (string literals and earlier names joined by +)."""
    values = {}
    for name, expression in re.findall(r'^#define (\w+) (.+?)\r?$', text, re.M):
        if name not in names:
            continue
        parts = [part.strip() for part in expression.split('+')]
        values[name] = ''.join(part[1:-1] if part.startswith('"') else values[part] for part in parts)
    return values


IDS = iss_defines()
# The script with the ID defines filled in, as the compiler sees those lines.
ISS_IDS = re.sub(r'\{#(\w+)\}', lambda m: IDS.get(m[1], m[0]), ISS)


def section(name):
    match = re.search(rf'^\[{name}\]\r?\n(.*?)(?=^\[|\Z)', ISS_IDS, re.M | re.S)
    assert match, name
    return [line for line in match[1].splitlines() if line.strip() and not line.startswith(';')]


def test_release_version_is_valid_for_windows_and_chromium():
    assert bi.release_version({'project': {'version': '0.9.0'}}, {'version': '0.9.0'}) == '0.9.0'
    for bad in ('1.0.0rc1', '1.2.3.4.5', '70000.0', '01.2', '', '1..2'):
        with pytest.raises(SystemExit):
            bi.release_version({'project': {'version': bad}}, {'version': bad})
    with pytest.raises(SystemExit, match='must match'):
        bi.release_version({'project': {'version': '0.9.1'}}, {'version': '0.9.0'})


def test_repository_versions_agree():
    import tomllib
    with open(ROOT / 'pyproject.toml', 'rb') as file:
        pyproject = tomllib.load(file)
    manifest = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    assert bi.release_version(pyproject, manifest)


def test_extension_id_matches_the_registered_origin():
    manifest = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    assert bi.extension_id(manifest['key']) == 'hngamgidfblpfhbdfbmfajahnjcmamhf'


def fake_runtime(tools, release='r1'):
    folder = tools / 'mpv'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'mpv.exe').write_bytes(b'mpv')
    (folder / 'luxacris-install.json').write_text(json.dumps({'release': release, 'digest': 'sha256:abc'}))
    return {'mpv': dict(release='r1', digest='sha256:abc', files={'mpv.exe': hashlib.sha256(b'mpv').hexdigest()})}


def test_verify_runtimes_rejects_drift(tmp_path, monkeypatch):
    monkeypatch.setattr(bi, 'RUNTIMES', fake_runtime(tmp_path))
    assert bi.verify_runtimes(tmp_path)['mpv']['release'] == 'r1'
    (tmp_path / 'mpv/mpv.exe').write_bytes(b'locally updated')
    with pytest.raises(SystemExit, match='does not match'):
        bi.verify_runtimes(tmp_path)
    fake_runtime(tmp_path, release='r2')
    with pytest.raises(SystemExit, match='not the pinned r1'):
        bi.verify_runtimes(tmp_path)
    with pytest.raises(SystemExit, match='setup.ps1'):
        bi.verify_runtimes(tmp_path / 'missing')


def test_the_shipped_mpv_is_the_players_own_build_pinned_by_its_sums(tmp_path, monkeypatch):
    """The installer ships the patched mpv of installer/mpv-patches, from
    .tools/mpv-patched as .tools/mpv: every file pinned by the kept SHA256SUMS, whose own digest the
    build's luxacris-install.json records; its library list and the patches are kept beside it."""
    pin, kept = bi.RUNTIMES['mpv'], bi.MPV_PATCHES
    assert pin['folder'] == 'mpv-patched' and re.fullmatch(r'\d{8}', pin['release'])
    assert pin['digest'] == 'sha256:' + bi.sha256(kept / 'SHA256SUMS')
    assert {'mpv.exe', 'mpv.com', 'ffmpeg.exe', 'msys2-packages.txt'} <= set(pin['files'])
    # No Microsoft DLL: mpv and libplacebo load Windows' own d3dcompiler_47.dll (docs/dev/third-party.md)
    assert not [name for name in pin['files'] if name.lower().startswith('d3dcompiler')]
    assert pin['files']['msys2-packages.txt'] == bi.sha256(kept / 'msys2-packages.txt')
    assert all(re.fullmatch(r'[0-9a-f]{64}', digest) for digest in pin['files'].values())
    # libplacebo, FFmpeg, libbluray and libdvdread are the build's own (MSYS2's libbluray 1.5.0 crashed mpv on a
    # clip without an EP map; MSYS2's libdvdread links libdvdcss), every other DLL names its MSYS2 package
    for line in (kept / 'msys2-packages.txt').read_text(encoding='utf-8').splitlines():
        name, source = line.split()[:2]
        if re.match(r'(libplacebo|avcodec|avdevice|avformat|avutil|avfilter|swscale|swresample|libbluray|libdvdread)-',
                    name):
            assert source == 'built-here', line
        else:
            assert source.startswith('mingw-w64-ucrt-x86_64-'), line     # nothing copied from elsewhere
    # and the packages whose code is in the build without a DLL of its own (FFmpeg's libbs2b, the MinGW-w64
    # runtime, the NVIDIA loader headers), so that their licences and sources go with it
    lock = (kept / 'msys2-packages.txt').read_text(encoding='utf-8')
    for package in ('crt', 'libbs2b', 'ffnvcodec-headers'):
        assert re.search(rf'^static mingw-w64-ucrt-x86_64-{package} ', lock, re.M), package
    # No libdvdcss: libdvdread is built without it and loads one only where the viewer has one; nothing of it
    # ships, its licence and source package included
    assert not [name for name in pin['files'] if 'dvdcss' in name.lower()]
    assert 'dvdcss' not in (kept / 'corresponding-source.txt').read_text(encoding='utf-8')
    assert '-Dlibdvdcss=disabled' in (kept / 'build-mpv.sh').read_text(encoding='utf-8')
    # the package drops only libdvdcss (reached through MSYS2's libdvdread alone); any other DLL that mpv.exe does
    # not load stops the build
    prune = (kept / 'build-mpv.sh').read_text(encoding='utf-8')
    assert 'DROPPED=" libdvdcss-2.dll "' in prune
    assert re.search(r'\[\[ \$DROPPED == \*" \$\{name,,\} "\* \]\] \\\n +\|\| \{ echo "[^"]+" >&2; exit 1; \}', prune)
    # The Vulkan loader is not beside mpv.exe, where Windows would take it before its own: it is in the folder
    # the player puts on mpv's PATH only where System32 has none (luxacris.vulkan_loader)
    from luxacris import vulkan_loader
    assert f'{vulkan_loader.FOLDER}/{vulkan_loader.DLL}' in pin['files']
    assert not [name for name in pin['files'] if name.lower() == vulkan_loader.DLL]
    patches = sorted(kept.glob('*.patch'))
    assert patches and all(b'\r\n' not in patch.read_bytes() for patch in patches)
    build = (kept / 'build-mpv.sh').read_text(encoding='utf-8')
    # FFmpeg sees no SPIR-V compiler, so none of its Vulkan compute-shader parts (as the stock build: one reset
    # the display driver, bwdif_vulkan changes Vulkan Video's copy-back), and the build stops on one
    assert 'PATH="$NO_SPIRV:$PATH" "$ROOT/src/ffmpeg/configure"' in build
    assert "grep -vxE 'CONFIG_(AV1|H264|HEVC|VP9)_VULKAN_HWACCEL|CONFIG_(AV1|H264|HEVC)_VULKAN_ENCODER'" in build
    # and, from the build's configuration, on a lost disc library, hardware decoder or protocol, a -dirty
    # mpv tree, or an mpv.exe or libplacebo without a patch's mark (luxacris/mpv_build.py MARKS: a stock mpv);
    # the build never runs mpv (the harness tests below ask it)
    assert not re.search(r'mpv\.(com|exe)"? +--', build)
    feature = build[build.index('step "what the build can do"'):build.index('step "licence texts')]
    calls = {}
    for line in feature.replace('\\\n', ' ').splitlines():
        if line.startswith('configured "'):
            calls.setdefault(line.split()[1], []).extend(line.split()[2:])
    assert calls == {
        '"$ROOT/build/mpv/config.h"': ['HAVE_LIBBLURAY', 'HAVE_DVDNAV', 'HAVE_D3D_HWACCEL', 'HAVE_VULKAN',
                                       'HAVE_VAAPI_WIN32', 'HAVE_FFNVCODEC'],
        '"$ROOT/build/ffmpeg/config.h"': ['CONFIG_D3D11VA', 'CONFIG_DXVA2', 'CONFIG_VULKAN', 'CONFIG_NVDEC',
                                          'CONFIG_VAAPI', 'CONFIG_LIBVPL', 'CONFIG_FFMPEG', 'CONFIG_LIBOPUS'],
        '"$ROOT/build/ffmpeg/config_components.h"': [
            'CONFIG_HEVC_AMF_ENCODER', 'CONFIG_HEVC_NVENC_ENCODER', 'CONFIG_HEVC_QSV_ENCODER',
            'CONFIG_LIBX265_ENCODER', 'CONFIG_FLAC_ENCODER', 'CONFIG_AC3_ENCODER', 'CONFIG_EAC3_ENCODER',
            'CONFIG_AAC_ENCODER', 'CONFIG_SUBRIP_ENCODER', 'CONFIG_MATROSKA_MUXER',
            'CONFIG_LIBSRT_PROTOCOL', 'CONFIG_LIBSSH_PROTOCOL', 'CONFIG_HTTPS_PROTOCOL']}
    assert 'grep -qxF "#define $macro 1" "$header"' in feature
    assert "describe --abbrev=9 --tags --dirty --match 'v0.*')" in feature and '!= *-dirty ]]' in feature
    assert r'grep -qxF "#define VERSION \"$described\"" "$ROOT/build/mpv/common/version.h"' in feature
    assert 'python -m luxacris.mpv_build marks "$(cygpath -w "$OUT")"' in feature    # the patches' marks
    # the licence texts of every shipped package, FFmpeg, libplacebo and mpv ship beside it, pinned
    files = set(pin['files'])
    shipped = {line.split()[1] for line in (kept / 'msys2-packages.txt').read_text(encoding='utf-8').splitlines()
               if line.split()[1].startswith('mingw-w64-ucrt-x86_64-')}
    for part in ({name[len('mingw-w64-ucrt-x86_64-'):] for name in shipped}
                 | {'ffmpeg', 'libplacebo', 'mpv', 'libbluray', 'libdvdread'}):
        assert any(file.startswith(f'licenses/{part}/') for file in files), part
    # with those of the code libplacebo and libbluray compile in from their submodules
    assert {'licenses/libplacebo/fast_float-LICENSE-MIT', 'licenses/libplacebo/glad-LICENSE',
            'licenses/libplacebo/Vulkan-Headers-LICENSE.md', 'licenses/libbluray/COPYING',
            'licenses/libbluray/libudfread-COPYING'} <= files
    assert 'libbluray-4.dll built-here - -' in lock.splitlines()
    assert 'libdvdread-8.dll built-here - -' in lock.splitlines()
    assert 'licenses/libdvdread/COPYING' in files
    # and the record of its corresponding source (each MSYS2 source package and the four trees' archives)
    assert pin['files']['corresponding-source.txt'] == bi.sha256(kept / 'corresponding-source.txt')
    sources = [line.split('  ') for line in (kept / 'corresponding-source.txt').read_text(encoding='utf-8').splitlines()]
    assert all(re.fullmatch(r'[0-9a-f]{64}', digest) and url.startswith(('https://repo.msys2.org/mingw/sources/',
                                                                          'https://github.com/',
                                                                          'https://code.videolan.org/videolan/'))
               for digest, name, url in sources)
    assert len({name for _, name, _ in sources}) == len(sources)        # each file once (libgcc's and libstdc++'s: GCC's)
    commits = dict(re.findall(r'^(MPV|PLACEBO|FFMPEG|LIBBLURAY)_COMMIT=([0-9a-f]{40})$', build, re.M))
    assert commits['MPV'].startswith(bi.MPV_COMMIT)
    assert {f'mpv-{commits["MPV"]}.tar.gz', f'libplacebo-{commits["PLACEBO"]}.tar.gz',
            f'ffmpeg-{commits["FFMPEG"]}.tar.gz', f'libbluray-{commits["LIBBLURAY"]}.tar.gz'} <= {
        name for _, name, _ in sources}
    assert any(name.startswith('libbluray-contrib-libudfread-') for _, name, _ in sources)
    dvdread = re.search(r'^LIBDVDREAD_VERSION=(\S+)$', build, re.M)[1]
    assert [url for _, name, url in sources if name == f'libdvdread-{dvdread}.tar.gz'] == [
        f'https://code.videolan.org/videolan/libdvdread/-/archive/{dvdread}/libdvdread-{dvdread}.tar.gz']
    assert len([name for _, name, _ in sources if name.endswith('.src.tar.zst')]) >= len(shipped) * 0.8
    for path, attribute in (('installer/mpv-patches/SHA256SUMS', 'text: unset'),
                            ('installer/mpv-patches/msys2-packages.txt', 'text: unset'),
                            ('installer/mpv-patches/corresponding-source.txt', 'text: unset'),
                            ('installer/mpv-patches/build-mpv.sh', 'eol: lf')):
        name = attribute.split(':')[0]
        result = subprocess.run(['git', 'check-attr', name, '--', path], cwd=ROOT, capture_output=True, text=True)
        if result.returncode == 0:
            assert result.stdout.strip().endswith(attribute), result.stdout
    # the folder the build reads is the pin's, the one it ships is named after the runtime
    folder = tmp_path / 'mpv-patched'
    folder.mkdir()
    (folder / 'mpv.exe').write_bytes(b'mpv')
    (folder / 'luxacris-install.json').write_text(json.dumps({'release': 'r1', 'digest': 'sha256:abc'}))
    monkeypatch.setattr(bi, 'RUNTIMES', {'mpv': dict(release='r1', folder='mpv-patched', digest='sha256:abc',
                                                     files={'mpv.exe': hashlib.sha256(b'mpv').hexdigest()})})
    assert bi.verify_runtimes(tmp_path)['mpv']['release'] == 'r1'
    script = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
    assert "shutil.copy2(ROOT / '.tools' / pin.get('folder', name) / file, target / file)" in script
    assert "(target / file).parent.mkdir(parents=True, exist_ok=True)" in script      # licenses/<package>/


PLAYERS_BUILD = "The player's mpv build (installer/mpv-patches)"   # luxacris-install.json's repository


def shipped_build():
    """The player's mpv build to ask: LUXACRIS_MPV's folder when it holds one (a build not yet pinned, or the
    pinned one), else the main checkout's .tools/mpv-patched when it is the pinned build, else None."""
    if os.environ.get('LUXACRIS_MPV'):
        folder = Path(os.environ['LUXACRIS_MPV']).parent
        record = folder / 'luxacris-install.json'
        if (folder / 'mpv.com').is_file() and record.is_file() and \
                json.loads(record.read_text(encoding='utf-8')).get('repository') == PLAYERS_BUILD:
            return folder
    common = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=ROOT,
                            capture_output=True, text=True)
    folder = (Path(common.stdout.strip()).parent if common.returncode == 0 else ROOT) / '.tools' / 'mpv-patched'
    sums = folder / 'SHA256SUMS'
    if not (folder / 'mpv.com').is_file() or not sums.is_file() or \
            'sha256:' + bi.sha256(sums) != bi.RUNTIMES['mpv']['digest']:
        return None
    return folder


def test_the_shipped_build_record_names_the_commits_and_patches_build_mpv_pins():
    """The pinned build's luxacris-install.json (shipped beside mpv.exe) names the four commits build-mpv.sh
    builds, libbluray's included, the patches of installer/mpv-patches by SHA-256, the pinned release and the
    digest of the kept SHA256SUMS: the binaries are the script's."""
    folder = shipped_build()
    if folder is None:
        pytest.skip('the pinned mpv build is not in .tools/mpv-patched (INSTALLER.md, "The player\'s mpv build")')
    record = json.loads((folder / 'luxacris-install.json').read_text(encoding='utf-8'))
    assert record['repository'] == PLAYERS_BUILD
    build = (bi.MPV_PATCHES / 'build-mpv.sh').read_text(encoding='utf-8')
    commits = dict(re.findall(r'^(MPV|PLACEBO|FFMPEG|LIBBLURAY)_COMMIT=([0-9a-f]{40})$', build, re.M))
    assert set(commits) == {'MPV', 'PLACEBO', 'FFMPEG', 'LIBBLURAY'}
    assert {key: record[key] for key in ('mpv', 'libplacebo', 'ffmpeg', 'libbluray')} == {
        'mpv': commits['MPV'], 'libplacebo': commits['PLACEBO'], 'ffmpeg': commits['FFMPEG'],
        'libbluray': commits['LIBBLURAY']}
    assert record['libdvdread'] == re.search(r'^LIBDVDREAD_VERSION=(\S+)$', build, re.M)[1]
    assert record['patches'] == {patch.name: bi.sha256(patch) for patch in sorted(bi.MPV_PATCHES.glob('*.patch'))}
    assert record['release'] == record['binaries']
    assert record['digest'] == 'sha256:' + bi.sha256(folder / 'SHA256SUMS')
    if record['digest'] == bi.RUNTIMES['mpv']['digest']:      # the pinned build, else one LUXACRIS_MPV names
        assert record['release'] == bi.MPV_RELEASE
        assert record['digest'] == 'sha256:' + bi.sha256(bi.MPV_PATCHES / 'SHA256SUMS')


def test_the_players_mpv_build_plays_discs_and_has_every_decoder_the_player_offers():
    """The build itself (console queries, no window; shipped_build: the pinned one or LUXACRIS_MPV's): DVDs
    and Blu-rays (local_disc plays dvd:// and bd://), srt://, sftp:// and https://, and every hardware decoder
    LUXACRIS_HWDEC may name on Windows (gpu_api.HWDECS; VideoToolbox is macOS's), as shinchiro's build has
    them; the patch's --sub-ass-color-space, no FFmpeg Vulkan filter, a version that is not -dirty."""
    folder = shipped_build()
    if folder is None:
        pytest.skip('the pinned mpv build is not in .tools/mpv-patched (INSTALLER.md, "The player\'s mpv build")')

    def ask(query):
        return subprocess.run([str(folder / 'mpv.com'), '--no-config', query], capture_output=True, text=True,
                              errors='replace', timeout=60, creationflags=0x08000000).stdout
    protocols = {line.strip() for line in ask('--list-protocols').splitlines()}
    assert {'dvd://', 'dvdnav://', 'bd://', 'bluray://', 'srt://', 'sftp://', 'https://'} <= protocols
    assert re.search(r'^ +--sub-ass-color-space ', ask('--list-options'), re.M)     # the patch's option
    hwdecs = ask('--hwdec=help')
    from luxacris import gpu_api
    for decoder in sorted(gpu_api.HWDECS - {'auto-safe', 'auto-copy-safe', 'no', 'videotoolbox', 'videotoolbox-copy'}):
        assert re.search(rf'^\s+{re.escape(decoder)} \(', hwdecs, re.M), decoder
    assert not re.search(r'^\s+\w+_vulkan\b', ask('--vf=help'), re.M)     # no Vulkan compute-shader filter
    version = ask('--version').splitlines()[0]
    assert version.startswith('mpv v0.41.0-') and '-dirty' not in version


def fake_pe(size=0x400, stamp=0, checksum=0, pe32_plus=True):
    """A minimal PE image: the DOS header's e_lfanew, the signature, a FILE_HEADER with its TimeDateStamp and an
    OPTIONAL_HEADER with its magic and CheckSum, the rest zeros with a pattern."""
    import struct
    data = bytearray(bytes(range(256)) * (size // 256))
    data[0:2] = b'MZ'
    struct.pack_into('<I', data, 0x3C, 0x80)
    data[0x80:0x84] = b'PE\0\0'
    struct.pack_into('<I', data, 0x80 + 8, stamp)                                  # FILE_HEADER.TimeDateStamp
    struct.pack_into('<H', data, 0x80 + 24, 0x20B if pe32_plus else 0x10B)        # OPTIONAL_HEADER.Magic
    struct.pack_into('<I', data, 0x80 + 24 + 64, checksum)                        # OPTIONAL_HEADER.CheckSum
    return bytes(data)


def test_a_repackaged_mpv_build_may_differ_from_its_full_build_only_in_the_pe_time_stamp_and_checksum(tmp_path):
    """build-mpv.sh REPACKAGE=<release> packages the binaries a full build left behind only when each, after
    strip, equals that release's archived one but for FILE_HEADER.TimeDateStamp and OPTIONAL_HEADER.CheckSum
    (same-binaries.py), with the source trees at the pinned commits and the patches as that build recorded
    them; luxacris-install.json names the release whose binaries it carries."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('same_binaries', bi.MPV_PATCHES / 'same-binaries.py')
    same = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(same)
    old = fake_pe(stamp=1, checksum=2)
    for pe32_plus in (True, False):
        assert same.difference(fake_pe(stamp=99, checksum=77, pe32_plus=pe32_plus),
                               fake_pe(stamp=1, checksum=2, pe32_plus=pe32_plus)) is None
    changed = bytearray(fake_pe(stamp=99, checksum=77))
    changed[0x300] ^= 1                                                          # a byte of code
    assert same.difference(bytes(changed), old) == 'differs at byte 0x300'
    changed = bytearray(old)
    changed[0x80 + 4] ^= 1                                                       # FILE_HEADER.Machine, not the stamp
    assert same.difference(bytes(changed), old) == 'differs at byte 0x84'
    assert same.difference(fake_pe(size=0x500), old).startswith('sizes differ')
    assert same.difference(b'not an image' + bytes(0x400), old) == 'not a PE image'
    new_dir, old_dir = tmp_path / 'new', tmp_path / 'old'
    new_dir.mkdir()
    old_dir.mkdir()
    for name in ('mpv.exe', 'avcodec-63.dll'):
        (old_dir / name).write_bytes(old)
        (new_dir / name).write_bytes(fake_pe(stamp=5, checksum=6))
    (new_dir / 'SHA256SUMS').write_text('not a binary')
    assert same.main([str(new_dir), str(old_dir)]) == 0
    (new_dir / 'avcodec-63.dll').write_bytes(bytes(changed))
    assert same.main([str(new_dir), str(old_dir)]) == 1
    (new_dir / 'avcodec-63.dll').unlink()
    assert same.main([str(new_dir), str(old_dir)]) == 1                          # one binary fewer
    build = (bi.MPV_PATCHES / 'build-mpv.sh').read_text(encoding='utf-8')
    assert 'python "$(cygpath -w "$HERE/same-binaries.py")" "$(cygpath -w "$OUT")" "$(cygpath -w "$ARCHIVED")"' in build
    assert '"\\"patches\\": {$patches}"' in build and 'refs/luxacris/upstream..HEAD' in build
    assert '"binaries": "$BINARIES",' in build and '[[ $REPACKAGE =~ ^[0-9]{8}$ && $REPACKAGE != "$RELEASE" ]]' in build


def test_a_build_stops_on_a_file_that_names_a_folder_of_the_build_machine(tmp_path):
    """build-mpv.sh's last check before the pin: machine-folders.py finds each folder of its list (the build
    folder, the checkout, .tools, MSYS2's, the user's profile folder: cygpath -F 40, else USERPROFILE) in any
    file of the result, in any letter case, with forward, single or doubled backslashes, in UTF-8 or UTF-16 LE."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('machine_folders', bi.MPV_PATCHES / 'machine-folders.py')
    machine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(machine)
    folders = tmp_path / 'machine-folders.txt'
    folders.write_text('C:/Builds/mpv-build\n/c/Builds/mpv-build\n', encoding='utf-8')
    out = tmp_path / 'out'
    (out / 'licenses').mkdir(parents=True)
    (out / 'clean.dll').write_bytes(b'MZ /mpv-build/src/a.c /msys64/ucrt64 C:/Builds/other')
    assert machine.main([str(folders), str(out)]) == 0
    for name, data in (('a.dll', b'x c:/builds/MPV-BUILD/src/a.c'),
                       ('b.dll', r'C:\Builds\mpv-build\prefix'.encode('utf-16-le')),
                       ('c.json', rb'"C:\\Builds\\mpv-build"'),
                       ('licenses/d.txt', b'--prefix=/c/Builds/mpv-build/prefix')):
        (out / name).write_bytes(data)
    needles = machine.forms(folders.read_text(encoding='utf-8').splitlines())
    assert [name for name, _ in machine.holders(out, needles)] == ['a.dll', 'b.dll', 'c.json', 'licenses/d.txt']
    assert machine.main([str(folders), str(out)]) == 1
    folders.write_text('C:/\n', encoding='utf-8')
    with pytest.raises(SystemExit, match='too short'):
        machine.main([str(folders), str(out)])
    build = (bi.MPV_PATCHES / 'build-mpv.sh').read_text(encoding='utf-8')
    scan = build[build.index('step "no folder of this machine"'):build.index('step pin')]
    assert 'profile=$(cygpath -F 40 2>/dev/null || true)' in scan
    assert 'profile=${USERPROFILE:+$(cygpath -u "$USERPROFILE")}' in scan and 'exit 2' in scan
    assert 'for dir in "$ROOT" "$REPO" "$MAIN" "$TOOLS" / "$profile"; do' in scan
    assert 'python "$(cygpath -w "$HERE/machine-folders.py")" "$(cygpath -w "$patterns")"' in scan


@NEEDS_GIT
def test_a_build_tree_without_the_upstream_ref_stops_and_asks_for_a_full_build(tmp_path):
    """REPACKAGE and collect-sources.py read mpv's upstream commit from refs/luxacris/upstream, which a full build
    writes; a build tree without it stops both, asking for a full build first."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('collect_sources', bi.MPV_PATCHES / 'collect-sources.py')
    collect = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collect)
    mpv = tmp_path / 'src' / 'mpv'
    mpv.mkdir(parents=True)
    git = ['git', '-C', str(mpv), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid']
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    subprocess.run(['git', 'init', '-q', str(mpv)], check=True, creationflags=flags)
    subprocess.run([*git, 'commit', '-q', '--allow-empty', '-m', 'upstream'], check=True, creationflags=flags)
    with pytest.raises(SystemExit, match='no refs/luxacris/upstream: run a full build first'):
        collect.own_archives(tmp_path / 'src')
    build = (bi.MPV_PATCHES / 'build-mpv.sh').read_text(encoding='utf-8')
    stop = build[build.index('rev-parse -q --verify refs/luxacris/upstream'):]
    assert 'run a full build first' in stop[:300] and 'exit 2' in stop[:300]


def test_the_players_mpv_build_reads_a_dvd_and_a_blu_ray_folder_with_its_disc_libraries(tmp_path):
    """A smoke test of libdvdnav, libdvdread and libbluray in the pinned build, without a disc (no DVD or
    Blu-ray fixture is in the repository): mpv opens a folder laid out as each, with no video or audio
    output (no window), and the disc library itself reports what it read."""
    folder = shipped_build()
    if folder is None:
        pytest.skip('the pinned mpv build is not in .tools/mpv-patched (INSTALLER.md, "The player\'s mpv build")')
    dvd, bd = tmp_path / 'DVD', tmp_path / 'BD'
    (dvd / 'VIDEO_TS').mkdir(parents=True)
    (dvd / 'VIDEO_TS' / 'VIDEO_TS.IFO').write_bytes(b'DVDVIDEO-VMG' + bytes(2036))
    (bd / 'BDMV').mkdir(parents=True)
    (bd / 'BDMV' / 'index.bdmv').write_bytes(b'INDX0200' + bytes(56))

    def play(*args):
        run = subprocess.run([str(folder / 'mpv.com'), '--no-config', '--vo=null', '--ao=null', '--idle=no',
                              '--msg-level=all=debug', *args], capture_output=True, text=True, errors='replace',
                             timeout=60, creationflags=0x08000000)
        return run.stdout + run.stderr
    # libdvdread checks the folder's VIDEO_TS.IFO (a header only, so the disc is refused after it)
    output = play(f'--dvd-device={dvd}', 'dvd://')
    assert '[libdvdnav]' in output and 'ifo_read.c' in output and "Couldn't open DVD device" in output, output[-3000:]
    # libbluray reads the folder's index.bdmv (refused the same way, as shinchiro's build refuses it)
    output = play(f'--bluray-device={bd}', 'bd://')
    assert 'BLURAY initialized!' in output and 'index.bdmv' in output, output[-3000:]
    # libbluray 1.5.1 or later: 1.5.0 (MSYS2's) crashed mpv on a clip without an EP map, as the synthetic discs
    # of tests/disc_fixtures.py have (tests/test_local_disc_integration.py plays them)
    version = re.search(r'libbluray version (\d+)\.(\d+)\.(\d+)', output)
    assert version and tuple(map(int, version.groups())) >= (1, 5, 1), output[-3000:]


def test_vendored_licence_texts_match_their_pins():
    """installer/licenses/ holds each third-party text byte for byte as downloaded: every file there is in
    SOURCES.json with the SHA-256 it was downloaded with, and every entry's file exists (also the ones
    kept elsewhere, such as Material Design Icons' licence beside the extension's icons)."""
    entries = bi.vendored_licences()
    assert entries == bi.LICENSES and len(entries) >= 8
    for name, (path, url, digest) in entries.items():
        assert re.fullmatch(r'[0-9a-f]{64}', digest) and url.startswith('https://'), name
        assert path.is_file() and bi.sha256(path) == digest, f'{name} differs from its pinned download'
    kept = {path.name for path in bi.LICENCE_DIR.iterdir()} - {bi.LICENCE_SOURCES.name}
    made = bi.made_licences()
    assert made == bi.MADE_LICENSES and not set(made) & set(entries)
    for name, (path, script, digest) in made.items():
        assert path.is_file() and bi.sha256(path) == digest and (ROOT / script).is_file(), name
    # Microsoft's document, which its text is made from, is kept here too, pinned ("originals"), and does not ship.
    originals = json.loads(bi.LICENCE_SOURCES.read_text(encoding='utf-8'))['originals']
    for name, entry in originals.items():
        assert bi.sha256(bi.LICENCE_DIR / name) == entry['sha256'] and name not in entries, name
    assert kept == {name for name, (path, *_) in [*entries.items(), *made.items()]
                    if path.parent == bi.LICENCE_DIR} | set(originals)
    # Checked out byte for byte, whatever core.autocrlf says (.gitattributes).
    for path, *_ in [*entries.values(), *made.values()]:
        attributes = subprocess.run(['git', 'check-attr', 'text', '--', path.relative_to(ROOT).as_posix()],
                                    cwd=ROOT, capture_output=True, text=True)
        if attributes.returncode == 0:
            assert attributes.stdout.strip().endswith(': text: unset'), attributes.stdout
    assert bi.MPV_COMMIT in bi.LICENSES['mpv-GPLv2.txt'][1]
    assert bi.RUNTIMES['mpv']['release'] == bi.MPV_RELEASE


def test_bundle_licenses_stops_on_a_changed_text(tmp_path, monkeypatch):
    changed = tmp_path / 'Apache-2.0.txt'
    changed.write_bytes(bi.LICENSES['Apache-2.0.txt'][0].read_bytes().replace(b'Apache', b'Apachy', 1))
    monkeypatch.setitem(bi.LICENSES, 'Apache-2.0.txt', (changed, *bi.LICENSES['Apache-2.0.txt'][1:]))
    with pytest.raises(SystemExit, match=r"\['Apache-2.0.txt'\]"):
        bi.bundle_licenses(tmp_path, inno_folder(tmp_path))


def test_licenses_carries_microsoft_s_runtime_terms_and_the_notice_says_where_the_dlls_came_from(tmp_path):
    """Licenses/ holds the licence terms of the Microsoft Visual C++ 2015 - 2022 Runtime as plain text, and the
    notice names the runtime's DLLs, where they came from, Microsoft's list of distributable files and that text."""
    bi.bundle_licenses(tmp_path, inno_folder(tmp_path))
    licenses = tmp_path / 'Licenses'
    name = 'Microsoft-VC-Runtime-2015-2022-License.txt'
    assert (licenses / name).read_bytes() == bi.MADE_LICENSES[name][0].read_bytes()
    notice = (licenses / 'THIRD-PARTY-NOTICES.txt').read_text(encoding='utf-8')
    # The whole entry, word for word: it says where the DLLs came from and under what, and names the runtime's terms
    # as shipped, never as what lets them be redistributed.
    entry = notice[notice.index('Microsoft Visual C++ runtime:'):].split('\n\n')[0]
    assert ' '.join(entry.split()) == (
        "Microsoft Visual C++ runtime: the VCRUNTIME140*.dll and MSVCP140*.dll files under _internal are Microsoft's "
        "and came with PySide6 and shiboken6, as Microsoft's Distributable Code under the license terms of Visual "
        "Studio 2022 (the files Microsoft lists as distributable: "
        "https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution). The license terms of the "
        f"Microsoft Visual C++ 2015 - 2022 Runtime, as plain text: {name} (from "
        "https://visualstudio.microsoft.com/license-terms/vs2022-cruntime/)")


def test_bundle_licenses_stops_on_a_changed_made_text(tmp_path, monkeypatch):
    path, script, digest = bi.MADE_LICENSES['Qt-third-party.txt']
    changed = tmp_path / 'Qt-third-party.txt'
    changed.write_bytes(path.read_bytes() + b'\n')
    monkeypatch.setitem(bi.MADE_LICENSES, 'Qt-third-party.txt', (changed, script, digest))
    with pytest.raises(SystemExit, match=r"\['Qt-third-party.txt'\]"):
        bi.bundle_licenses(tmp_path, inno_folder(tmp_path))


# What a build of earlier versions shipped and this one must not, and what it
# ships beside them.
NOT_SHIPPED = [r'.tools\yt-dlp\yt-dlp.exe', '.tools/deno/deno.exe', '.tools/deno/luxacris-install.json',
               r'_internal\yt_dlp\__init__.pyc', '_internal/yt_dlp-2026.8.19.dist-info/METADATA',
               '_internal/yt_dlp_ejs/yt/solver/core.min.js', 'Licenses/yt-dlp/LICENSE',
               'Licenses/yt-dlp-ejs/LICENSE', 'Licenses/yt_dlp_ejs-0.3.1.dist-info/licenses/LICENSE', 'yt-dlp.exe']
SHIPPED = ['LuxAcris-Browser.exe', '.tools/mpv/mpv.exe', '_internal/luxacris/mpv_scripts/ytdlp_addresses.lua',
           'Licenses/PySide6/LICENSES/LGPL-3.0-only.txt', 'Licenses/THIRD-PARTY-NOTICES.txt', 'Source/LuxAcris-source.zip',
           'edge-extension/manifest.json']


def test_a_build_ships_no_yt_dlp_and_no_deno():
    """The player ships no yt-dlp, its EJS scripts or Deno: the build's file list is checked before the
    installer is compiled (shipped_ytdlp), and nothing in the build's inputs pulls them in."""
    assert bi.shipped_ytdlp(NOT_SHIPPED) == NOT_SHIPPED
    assert bi.shipped_ytdlp(SHIPPED) == []
    assert set(bi.RUNTIMES) == {'mpv'}
    assert not [name for name in bi.LICENSES if 'yt-dlp' in name or 'deno' in name.lower()]
    assert not {'yt-dlp', 'yt-dlp-ejs'} & set(bi.FROZEN_PACKAGES)
    assert {'yt_dlp', 'yt_dlp_ejs'} <= set(bi.UNUSED_MODULES)
    for name in ('YTDLP_VERSION', 'YTDLP_URL', 'YTDLP_SHA256', 'DENO_VERSION'):
        assert not hasattr(bi, name), name
    source = Path(bi.__file__).read_text(encoding='utf-8')
    assert 'releases/download' not in source and "'.tools/yt-dlp'" not in source
    # The application's own package lists no yt-dlp either (the dev extra does, for the tests).
    import tomllib
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
    assert not [dependency for dependency in project['dependencies'] if 'yt-dlp' in dependency]


def inno_folder(tmp_path, text='Inno Setup License\n'):
    """A stand-in for Inno Setup's folder: the licence file it ships beside ISCC.exe."""
    folder = tmp_path / 'inno'
    folder.mkdir(exist_ok=True)
    (folder / bi.INNO_LICENSE[0]).write_text(text, encoding='utf-8')
    return folder


def test_licence_texts_name_the_shipped_versions():
    """The licence texts come from the releases the build ships: Python, Qt, PyInstaller and mpv."""
    assert f'/v{bi.PYTHON_VERSION}/' in bi.LICENSES['Python-Doc-license.rst'][1]
    assert f'/v{bi.QT_VERSION}/' in bi.LICENSES['Qt-LGPL-3.0-only.txt'][1]
    import tomllib
    build = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['optional-dependencies']['build']
    assert build == [f"pyinstaller=={bi.LICENSES['PyInstaller-COPYING.txt'][1].split('/v')[1].split('/')[0]}"]
    # Distinct names: no text overwrites another in Licenses/.
    names = [*bi.LICENSES, *bi.MADE_LICENSES, bi.INNO_LICENSE[1], *bi.OWN_LICENSES, 'Python-LICENSE.txt']
    assert len({name.lower() for name in names}) == len(names)


def test_check_licensed_versions_stops_on_drift():
    pins = {'PySide6': bi.QT_VERSION, 'PySide6_Essentials': bi.QT_VERSION, 'PySide6_Addons': bi.QT_VERSION,
            'shiboken6': bi.QT_VERSION, 'QtAwesome': bi.QTAWESOME_VERSION, 'pyinstaller': bi.pyinstaller_pin()}
    fonts = set(bi.QTAWESOME_FONTS)
    bi.check_licensed_versions(bi.PYTHON_VERSION, pins.__getitem__, fonts)
    # The build's hooks replace the pinned PyInstaller's own: another PyInstaller stops the build.
    with pytest.raises(SystemExit, match=r'PyInstaller 6\.23\.0, not ' + re.escape(bi.pyinstaller_pin())):
        bi.check_licensed_versions(bi.PYTHON_VERSION, {**pins, 'pyinstaller': '6.23.0'}.__getitem__, fonts)
    with pytest.raises(SystemExit, match='Python 3.13.0'):
        bi.check_licensed_versions('3.13.0', pins.__getitem__, fonts)
    with pytest.raises(SystemExit, match='PySide6_Addons 6.12.0'):
        bi.check_licensed_versions(bi.PYTHON_VERSION, {**pins, 'PySide6_Addons': '6.12.0'}.__getitem__, fonts)
    # A QtAwesome with more fonts builds (they stay out); one without the font the player draws stops.
    bi.check_licensed_versions(bi.PYTHON_VERSION, pins.__getitem__, fonts | {'new-font-1.0.ttf'})
    with pytest.raises(SystemExit, match='materialdesignicons6-webfont-6.9.96.ttf'):
        bi.check_licensed_versions(bi.PYTHON_VERSION, pins.__getitem__, {'new-font-1.0.ttf'})


def test_ci_tests_the_python_qt_and_qtawesome_the_build_ships():
    """The workflow's Python, and the pins of the one file both pip variables of the job's environment name."""
    workflow = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
    job_env = re.search(r'^    env:\n((?: {6}.*\n|\n)+)', workflow, re.M)[1]
    env = dict(re.findall(r'''^ {6}["']?(\w+)["']?: *["']?([^"'\s#]+)''', job_env, re.M))
    assert env['PIP_CONSTRAINT'] == env['PIP_BUILD_CONSTRAINT']
    text = (ROOT / env['PIP_CONSTRAINT']).read_text(encoding='utf-8')
    pins = dict(line.split('==') for line in text.splitlines() if not line.startswith('#'))
    qt = [pins[name] for name in ('PySide6', 'PySide6_Essentials', 'PySide6_Addons', 'shiboken6')]
    assert qt == [bi.QT_VERSION] * 4 and pins['QtAwesome'] == bi.QTAWESOME_VERSION
    assert re.search(r'''^ *python-version: *["']?([^"'\s#]+)''', workflow, re.M)[1] == bi.PYTHON_VERSION


QTAWESOME_HOOK = ROOT / 'installer/pyinstaller-hooks/hook-qtawesome.py'


def test_only_the_icon_font_the_player_draws_ships():
    """The freeze takes Material Design Icons 6 and its charmap, the one font luxacris/icons.py loads:
    the build's qtawesome hook replaces PyInstaller's (all twelve fonts); the build stops on any other."""
    from luxacris import icons
    assert bi.QTAWESOME_FONTS == {icons.MDI6[1]: 'Material Design Icons 6.9.96'}
    assert bi.QTAWESOME_CHARMAPS == {icons.MDI6[1]: icons.MDI6[2]}
    hook = QTAWESOME_HOOK.read_text(encoding='utf-8')
    assert f"SHIPPED = ('fonts/{icons.MDI6[1]}', 'fonts/{icons.MDI6[2]}')" in hook
    assert QTAWESOME_HOOK.parent == bi.HOOKS_DIR
    source = Path(bi.__file__).read_text(encoding='utf-8')
    assert '--collect-data' not in source and ';qtawesome' not in source    # no data but the hook's
    shipped = [f'_internal/qtawesome/fonts/{icons.MDI6[1]}', rf'_internal\qtawesome\fonts\{icons.MDI6[2]}',
               '_internal/qtawesome/iconic_font.pyc', 'Licenses/QtAwesome/LICENSE.txt']
    unused = ['_internal/qtawesome/fonts/codicon-0.0.36.ttf', r'_internal\qtawesome\fonts\phosphor-charmap-1.3.0.json',
              '_internal/qtawesome/fonts/materialdesignicons5-webfont-5.9.55.ttf']
    assert bi.left_out(shipped + unused) == unused
    # No licence text for a font that is not shipped (Font Awesome, Codicons, Phosphor: no longer shipped).
    assert not [name for name in bi.LICENSES if re.match('FontAwesome|Codicons|Phosphor', name)]


def test_the_shipped_icon_font_is_in_the_pinned_qtawesome():
    qtawesome = pytest.importorskip('qtawesome')
    from importlib import metadata
    if metadata.version('QtAwesome') != bi.QTAWESOME_VERSION:
        pytest.skip(f'QtAwesome {metadata.version("QtAwesome")} is not the pinned {bi.QTAWESOME_VERSION}')
    folder = Path(qtawesome.__file__).parent / 'fonts'
    for font, charmap in bi.QTAWESOME_CHARMAPS.items():
        assert (folder / font).is_file() and (folder / charmap).is_file()


HOOK = ROOT / 'installer/pyinstaller-hooks/hook-PySide6.QtGui.py'
PYSIDE6_HOOK = ROOT / 'installer/pyinstaller-hooks/hook-PySide6.py'


def run_hook(monkeypatch, collected):
    """Run the build's QtGui hook with PyInstaller's helper replaced by one returning `collected`."""
    import runpy
    import types
    fake = types.ModuleType('PyInstaller.utils.hooks.qt')
    fake.add_qt6_dependencies = lambda hook_file: (['PySide6.QtCore'], list(collected), [('qt.conf', '.')])
    for name in ('PyInstaller', 'PyInstaller.utils', 'PyInstaller.utils.hooks'):
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name) or types.ModuleType(name))
    monkeypatch.setitem(sys.modules, 'PyInstaller.utils.hooks.qt', fake)
    return runpy.run_path(str(HOOK))


def test_the_freeze_leaves_qt_virtual_keyboard_out(monkeypatch):
    """Qt Virtual Keyboard (GPL-3.0-only) is not frozen: the build's QtGui hook replaces PyInstaller's
    and drops its platform input context plugin, the build passes the hook's folder, and a build
    holding any of its files stops (left_out)."""
    plugins = [(r'C:\py\PySide6\plugins\platforms\qwindows.dll', r'PySide6\plugins\platforms'),
               (r'C:\py\PySide6\plugins\imageformats\qsvg.dll', r'PySide6\plugins\imageformats')]
    keyboard = (r'C:\py\PySide6\plugins\platforminputcontexts\qtvirtualkeyboardplugin.dll',
                r'PySide6\plugins\platforminputcontexts')
    hook = run_hook(monkeypatch, [plugins[0], keyboard, plugins[1]])
    assert hook['binaries'] == plugins
    assert hook['hiddenimports'] == ['PySide6.QtCore'] and hook['datas'] == [('qt.conf', '.')]
    assert bi.HOOKS_DIR == HOOK.parent
    source = Path(bi.__file__).read_text(encoding='utf-8')
    assert "'--additional-hooks-dir', str(HOOKS_DIR)" in source and 'extra = left_out(files)' in source
    keyboard_files = ['_internal/PySide6/Qt6VirtualKeyboard.dll', r'_internal\PySide6\Qt6VirtualKeyboardSettings.dll',
                      '_internal/PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll',
                      '_internal/PySide6/qml/QtQuick/VirtualKeyboard/qmldir']
    others = ['_internal/PySide6/Qt6Gui.dll', '_internal/PySide6/plugins/platforms/qwindows.dll', 'LuxAcris-Browser.exe']
    assert bi.left_out(others + keyboard_files) == keyboard_files


def test_pyinstallers_own_qtgui_hook_is_what_the_build_hook_wraps():
    """The replaced hook does nothing but add_qt6_dependencies(__file__): the build's hook keeps all of
    it but the one plugin (a newer PyInstaller with more in its hook fails here)."""
    PyInstaller = pytest.importorskip('PyInstaller')
    own = Path(PyInstaller.__file__).parent / 'hooks/hook-PySide6.QtGui.py'
    code = [line for line in own.read_text(encoding='utf-8').splitlines() if line.strip() and not line.startswith('#')]
    assert code == ['from PyInstaller.utils.hooks.qt import add_qt6_dependencies',
                    'hiddenimports, binaries, datas = add_qt6_dependencies(__file__)']


def test_pyinstallers_own_pyside6_hook_is_what_the_build_hook_repeats():
    """The replaced PySide6 hook makes the calls the build's hook makes, which then drops one binary (a
    newer PyInstaller with more in its hook fails here)."""
    PyInstaller = pytest.importorskip('PyInstaller')
    own = Path(PyInstaller.__file__).parent / 'hooks/hook-PySide6.py'
    code = [line.strip() for line in own.read_text(encoding='utf-8').splitlines()
            if line.strip() and not line.strip().startswith('#')]
    assert code == ['from PyInstaller.utils.hooks import check_requirement',
                    'from PyInstaller.utils.hooks.qt import pyside6_library_info, ensure_single_qt_bindings_package',
                    'ensure_single_qt_bindings_package("PySide6")',
                    'if pyside6_library_info.version is not None:',
                    "hiddenimports = ['shiboken6', 'inspect']",
                    'if check_requirement("PySide6 >= 6.4.0"):',
                    "hiddenimports += ['PySide6.support.deprecated']",
                    'binaries = pyside6_library_info.collect_extra_binaries()']


def test_pyinstallers_own_qtawesome_hook_is_what_the_build_hook_narrows():
    """The replaced qtawesome hook does nothing but collect_data_files('qtawesome'): the build's hook
    takes two of those files (a newer PyInstaller with more in its hook fails here)."""
    PyInstaller = pytest.importorskip('PyInstaller')
    own = Path(PyInstaller.__file__).parent / 'hooks/hook-qtawesome.py'
    code = [line for line in own.read_text(encoding='utf-8').split('"""')[-1].splitlines()
            if line.strip() and not line.startswith('#')]
    assert code == ['from PyInstaller.utils.hooks import collect_data_files',
                    "datas = collect_data_files('qtawesome')"]


def test_the_build_hooks_collect_only_mdi6_and_no_virtual_keyboard():
    """With no build: PyInstaller's own hooks and the build's, run as PyInstaller runs them. Its own
    take all twelve fonts and the keyboard plugin; the build's only MDI6's two files and no plugin
    of Qt Virtual Keyboard, so left_out finds nothing in what they collect."""
    pytest.importorskip('PyInstaller')
    pytest.importorskip('qtawesome')
    import runpy
    import PyInstaller
    own = Path(PyInstaller.__file__).parent / 'hooks'

    def collected(hook):
        found = runpy.run_path(str(hook))
        return [f'_internal/{target}/{Path(source).name}'
                for source, target in [*found.get('datas', []), *found.get('binaries', [])]]

    theirs = (collected(own / 'hook-qtawesome.py') + collected(own / 'hook-PySide6.QtGui.py')
              + collected(own / 'hook-PySide6.py'))
    ours = collected(QTAWESOME_HOOK) + collected(HOOK) + collected(PYSIDE6_HOOK)
    for name in ('qpdf.dll', 'opengl32sw.dll'):
        assert [path for path in theirs if path.endswith('/' + name)], name
        assert not [path for path in ours if path.lower().endswith(name)], name
    assert len([path for path in theirs if path.endswith('.ttf')]) == 12
    assert [path for path in theirs if 'virtualkeyboard' in path.lower()]
    from luxacris import icons
    assert sorted(Path(path).name for path in ours if 'qtawesome' in path) == sorted(icons.MDI6[1:])
    assert all(Path(path).parent.as_posix().replace('\\', '/').endswith('qtawesome/fonts')
               for path in ours if 'qtawesome' in path)
    assert [path for path in ours if 'platforms' in path.replace('\\', '/')], 'the QtGui plugins still come'
    assert bi.left_out(ours) == [] and bi.left_out(theirs) != []


def run_pyside6_hook(monkeypatch, extra, checked, version=(6, 11, 2)):
    """Run the build's PySide6 hook with PyInstaller's helpers replaced: `extra` is what
    collect_extra_binaries returns, `checked` gets the bindings ensure_single_qt_bindings_package is
    asked for, `version` is PySide6's (None: not installed)."""
    import runpy
    import types
    hooks = types.ModuleType('PyInstaller.utils.hooks')
    hooks.check_requirement = lambda requirement: requirement == 'PySide6 >= 6.4.0'
    qt = types.ModuleType('PyInstaller.utils.hooks.qt')
    qt.ensure_single_qt_bindings_package = lambda name: checked.append(name)
    qt.pyside6_library_info = types.SimpleNamespace(version=version, collect_extra_binaries=lambda: list(extra))
    for name in ('PyInstaller', 'PyInstaller.utils'):
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name) or types.ModuleType(name))
    monkeypatch.setitem(sys.modules, 'PyInstaller.utils.hooks', hooks)
    monkeypatch.setitem(sys.modules, 'PyInstaller.utils.hooks.qt', qt)
    return runpy.run_path(str(PYSIDE6_HOOK))


def test_the_freeze_leaves_qt_pdf_and_software_opengl_out(monkeypatch):
    """Qt PDF's image format plugin (which pulls in Qt6Pdf.dll, PDFium inside) and Mesa's software
    OpenGL are not frozen: the QtGui hook drops the plugin, the PySide6 hook the DLL, and a build
    holding any of their files stops (left_out); near names stay."""
    svg = (r'C:\py\PySide6\plugins\imageformats\qsvg.dll', r'PySide6\plugins\imageformats')
    pdf = (r'C:\py\PySide6\plugins\imageformats\qpdf.dll', r'PySide6\plugins\imageformats')
    assert run_hook(monkeypatch, [svg, pdf])['binaries'] == [svg]
    icu = (r'C:\py\PySide6\icuuc74.dll', 'PySide6')
    checked = []
    hook = run_pyside6_hook(monkeypatch, [(r'C:\py\PySide6\opengl32sw.dll', 'PySide6'), icu], checked)
    assert hook['binaries'] == [icu]
    assert hook['hiddenimports'] == ['shiboken6', 'inspect', 'PySide6.support.deprecated']
    assert checked == ['PySide6'], 'one Qt binding in the freeze, as PyInstaller checks'
    # Without PySide6 the hook collects nothing, as PyInstaller's
    missing = run_pyside6_hook(monkeypatch, [icu], [], version=None)
    assert 'binaries' not in missing and 'hiddenimports' not in missing
    assert PYSIDE6_HOOK.parent == bi.HOOKS_DIR
    unused = ['_internal/PySide6/Qt6Pdf.dll', r'_internal\PySide6\plugins\imageformats\qpdf.dll',
              '_internal/PySide6/opengl32sw.dll', '_internal/PySide6/Qt6PdfWidgets.dll', '_internal/PySide6/QT6PDF.DLL']
    others = ['_internal/PySide6/Qt6Gui.dll', '_internal/PySide6/plugins/imageformats/qsvg.dll',
              '_internal/PySide6/Qt6PrintSupport.dll', '_internal/PySide6/opengl32.dll', '_internal/PySide6/QtGui.pyd',
              '_internal/pdf/readme.txt', 'Licenses/PySide6/LICENSE.txt', '']
    assert bi.left_out(others + unused) == unused


def test_a_player_window_loads_neither_qt_pdf_nor_software_opengl():
    """In a process of its own (the test process holds whatever earlier tests loaded): a window shown
    off-screen without activation, with the player's own pictures drawn by their suffix (SVG, ICO), loads
    no file the freeze leaves out, nor any OpenGL (an OpenGL context loads opengl32.dll, and Qt's software
    one where that fails)."""
    dlls = ('Qt6Gui.dll', 'qsvgicon.dll', 'Qt6Pdf.dll', 'qpdf.dll', 'opengl32sw.dll', 'opengl32.dll')
    assets = ROOT / 'luxacris/assets'
    probe = '\n'.join([
        'import ctypes, json',
        'from PySide6.QtCore import Qt',
        'from PySide6.QtGui import QIcon',
        'from PySide6.QtWidgets import QApplication, QLabel',
        'app = QApplication([])',
        'label = QLabel()',
        'label.setAttribute(Qt.WA_ShowWithoutActivating)',
        'label.setWindowFlags(Qt.Tool | Qt.WindowDoesNotAcceptFocus)',
        'label.setGeometry(-10000, -10000, 64, 64)',
        f'label.setPixmap(QIcon({str(assets / "breakout.svg")!r}).pixmap(48, 48))',
        f'assert not QIcon({str(assets / "breakout.ico")!r}).pixmap(32, 32).isNull()',
        'label.show()',
        'for _ in range(5): app.processEvents()',
        'label.repaint()',
        'kernel32 = ctypes.WinDLL("kernel32")',
        'kernel32.GetModuleHandleW.restype = ctypes.c_void_p',
        'kernel32.GetModuleHandleW.argtypes = (ctypes.c_wchar_p,)',
        f'print(json.dumps({{dll: bool(kernel32.GetModuleHandleW(dll)) for dll in {dlls!r}}}))'])
    done = subprocess.run([sys.executable, '-c', probe], capture_output=True, text=True, timeout=120, cwd=ROOT,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    assert done.returncode == 0, done.stderr
    loaded = json.loads(done.stdout.splitlines()[-1])
    assert loaded.pop('Qt6Gui.dll') and loaded.pop('qsvgicon.dll'), 'the probe drew its pictures'
    assert not [dll for dll, there in loaded.items() if there], loaded


def test_without_the_keyboard_plugin_no_frozen_qt_file_needs_qt_quick():
    """With no build: PyInstaller's own Qt helpers name the plugins the player's Qt modules collect
    through the build's hook, and its import scanner follows their DLLs. Qt Virtual Keyboard's plugin
    was the only way in for Qt6VirtualKeyboard, Qt Quick, Qml and OpenGL."""
    pytest.importorskip('PyInstaller')
    from PyInstaller.depend import bindepend
    from PyInstaller.utils.hooks.qt import get_qt_library_info
    import runpy
    info = get_qt_library_info('PySide6')
    if info.version is None:
        pytest.skip('no PySide6')
    lib_dir = Path(info.qt_lib_dir)
    modules = ('QtCore', 'QtGui', 'QtWidgets', 'QtNetwork', 'QtSvg')    # what luxacris imports from PySide6
    plugins = [source for name in modules
               for source, target in (runpy.run_path(str(HOOK))['binaries'] if name == 'QtGui'
                                      else info.collect_module('PySide6.' + name)[1])]
    assert plugins and not [path for path in plugins if 'virtualkeyboard' in path.lower()]
    assert [path for path in info.collect_module('PySide6.QtGui')[1] if 'virtualkeyboard' in path[0].lower()]
    seen, todo = set(), [str(Path(info.package_location) / f'{name}.pyd') for name in modules] + plugins
    while todo:
        for name, resolved in bindepend.get_imports(todo.pop(), search_paths=[str(lib_dir)]):
            if resolved and Path(resolved).parent == lib_dir and name.lower() not in seen:
                seen.add(name.lower())
                todo.append(resolved)
    assert {'qt6core.dll', 'qt6gui.dll', 'qt6widgets.dll'} <= seen
    assert not {name for name in seen if re.match(r'qt6(virtualkeyboard|quick|qml|opengl|pdf)', name)}, sorted(seen)


def test_bundle_ships_every_licence_the_notice_names(tmp_path):
    """Every frozen distribution's own licence files, the repository's third-party texts and Inno
    Setup's ship in Licenses/, with no network, and the notice names each of them and every bundled
    icon font."""
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    bi.bundle_licenses(bundle, inno_folder(tmp_path, 'Inno Setup License (test)\n'))
    licenses = bundle / 'Licenses'
    assert set(bi.LICENSED_PACKAGES) == set(bi.FROZEN_PACKAGES) - {'pyinstaller'} and 'packaging' in bi.LICENSED_PACKAGES
    for name in bi.LICENSED_PACKAGES:
        assert [path for path in (licenses / name).rglob('*') if path.is_file()], name
    for name, (path, url, digest) in bi.LICENSES.items():
        assert (licenses / name).read_bytes() == path.read_bytes(), name
    assert (licenses / bi.INNO_LICENSE[1]).read_text(encoding='utf-8') == 'Inno Setup License (test)\n'
    notice = (licenses / 'THIRD-PARTY-NOTICES.txt').read_text(encoding='utf-8')
    for entry in licenses.iterdir():
        if entry.name != 'THIRD-PARTY-NOTICES.txt':
            assert (entry.name + '/' if entry.is_dir() else entry.name) in notice, entry.name
    for font in set(bi.QTAWESOME_FONTS.values()):
        family, version = font.rsplit(' ', 1)
        assert family in notice and version in notice, font
    # Without Inno Setup's licence the build stops rather than ship without it.
    (tmp_path / 'inno' / bi.INNO_LICENSE[0]).unlink()
    with pytest.raises(SystemExit, match='license.txt'):
        bi.bundle_licenses(bundle, tmp_path / 'inno')


def test_the_licences_credit_yt_dlp_without_shipping_it(tmp_path):
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    bi.bundle_licenses(bundle, inno_folder(tmp_path))
    files = [str(path.relative_to(bundle)) for path in bundle.rglob('*') if path.is_file()]
    assert bi.shipped_ytdlp(files) == [] and not [file for file in files if 'yt-dlp' in file or 'deno' in file.lower()]
    notice = (bundle / 'Licenses' / 'THIRD-PARTY-NOTICES.txt').read_text(encoding='utf-8')
    assert 'Works with, not included:' in notice and 'Lux Acris does not include yt-dlp' in notice
    assert 'https://github.com/yt-dlp/yt-dlp' in notice
    # Deno is credited the same way: works with, not included (its copy brings its own licence).
    works_with = notice.split('Works with, not included:', 1)[1]
    assert 'Lux Acris does not include Deno' in works_with and 'https://github.com/denoland/deno' in works_with
    assert re.search(r'\bDeno\b', notice.split('Works with, not included:', 1)[0]) is None


class FakeDistribution:
    """A distribution whose RECORD lists `files` (relative to `root`) and whose metadata declares `declared` as
    its License-File entries, as importlib.metadata gives one."""

    def __init__(self, root, files, declared=(), version='1.0'):
        self.root, self.files, self.version = root, [bi.metadata.PackagePath(file) for file in files], version
        self.metadata = email.message.Message()
        self.metadata['Name'] = 'pkg'
        for name in declared:
            self.metadata['License-File'] = name

    def locate_file(self, file):
        return self.root / file


def fake_site(tmp_path, files):
    site = tmp_path / 'site'
    for file in files:
        (site / file).parent.mkdir(parents=True, exist_ok=True)
        (site / file).write_bytes(b'text')
    return site


def test_licences_are_the_declared_and_dist_info_files_without_code(tmp_path, monkeypatch):
    """A distribution's licence files ship: every License-File it declares (beside its metadata or in its
    licenses/ folder, an AUTHORS file too), everything in licenses/, and each .dist-info file named for a licence,
    copying text, notice, authors or copyright. Never code or a compiled cache, nor a licence-named package
    folder (packaging's licenses/ module, whose __pycache__ holds the build machine's paths)."""
    shipped_files = ['pkg-1.0.dist-info/licenses/LICENSE', 'pkg-1.0.dist-info/licenses/sub/NOTES.txt',
                     'pkg-1.0.dist-info/LICENSE.APACHE', 'pkg-1.0.dist-info/COPYING', 'pkg-1.0.dist-info/NOTICE',
                     'pkg-1.0.dist-info/LICENCE.md', 'pkg-1.0.dist-info/AUTHORS.rst',
                     'pkg-1.0.dist-info/COPYRIGHT', 'pkg-1.0.dist-info/CREDITS.md']
    others = ['pkg-1.0.dist-info/METADATA', 'pkg-1.0.dist-info/RECORD', 'pkg-1.0.dist-info/licenses/stub.pyi',
              'pkg-1.0.dist-info/licenses/__pycache__/x.cpython-312.pyc', 'pkg-1.0.dist-info/licenses/ext.pyd',
              'pkg/licenses/__init__.py', 'pkg/licenses/_spdx.py', 'pkg/licenses/__pycache__/__init__.cpython-312.pyc',
              'pkg/licenses/__pycache__/x.opt-1.pyo', 'pkg/licenses/__pycache__/data.txt', 'pkg/LICENSE',
              'pkg/module.py']
    files = shipped_files + others
    site = fake_site(tmp_path, files)
    declared = ['LICENSE', 'CREDITS.md']                  # the first in licenses/, the second beside METADATA
    monkeypatch.setattr(bi.metadata, 'distribution', lambda name: FakeDistribution(site, files, declared))
    bundle = tmp_path / 'bundle'
    bundle.mkdir()
    bi.bundle_licenses(bundle, inno_folder(tmp_path))
    for name in bi.LICENSED_PACKAGES:
        shipped = sorted(path.relative_to(bundle / 'Licenses' / name).as_posix()
                         for path in (bundle / 'Licenses' / name).rglob('*') if path.is_file())
        assert shipped == sorted(shipped_files), name
    listed = [str(path.relative_to(bundle)) for path in bundle.rglob('*') if path.is_file()]
    assert bi.compiled_caches(listed) == []


def test_a_declared_licence_file_missing_stops_the_build(tmp_path, monkeypatch):
    files = ['pkg-1.0.dist-info/licenses/LICENSE', 'pkg-1.0.dist-info/METADATA']
    site = fake_site(tmp_path, files)
    monkeypatch.setattr(bi.metadata, 'distribution',
                        lambda name: FakeDistribution(site, files, ['LICENSE', 'AUTHORS.md']))
    with pytest.raises(SystemExit, match=r"pkg 1\.0 declares licence files .*\['AUTHORS\.md'\]"):
        bi.bundle_licenses(tmp_path, inno_folder(tmp_path))
    # listed in RECORD, but not on disk
    (site / files[0]).unlink()
    monkeypatch.setattr(bi.metadata, 'distribution', lambda name: FakeDistribution(site, files, ['LICENSE']))
    with pytest.raises(SystemExit, match='lists it as a licence file'):
        bi.bundle_licenses(tmp_path, inno_folder(tmp_path))


def test_the_frozen_distributions_ship_their_declared_licence_files():
    """Each frozen distribution's declared License-File entries are among the files that ship (QtPy's and
    pycryptodomex's AUTHORS files, which their licences point to, too)."""
    for name in bi.LICENSED_PACKAGES:
        dist = bi.metadata.distribution(name)
        shipped = {str(file).split('/', 1)[1].removeprefix('licenses/') for file in bi.licence_files(dist)}
        assert set(dist.metadata.get_all('License-File') or []) <= shipped, name


def test_a_build_with_a_compiled_cache_stops():
    """Every loose __pycache__ folder, .pyc or .pyo file in the build's list is found; the build stops on any."""
    caches = [r'Licenses\packaging\packaging\licenses\__pycache__\__init__.cpython-312.pyc',
              '_internal/luxacris/x.pyc', 'Source/y.PYO', r'_internal\pkg\__pycache__\notes.txt']
    others = ['_internal/base_library.zip', 'Licenses/packaging/packaging-26.3.dist-info/licenses/LICENSE',
              '_internal/luxacris/mpv_scripts/guard.lua', 'pycache.txt', 'x.pyd']
    assert bi.compiled_caches(others + caches) == caches
    source = Path(bi.__file__).read_text(encoding='utf-8')
    assert 'cached = compiled_caches(files)' in source and source.index('files = write_manifest(bundle)') < \
        source.index('cached = compiled_caches(files)') < source.index("subprocess.run([str(args.iscc)")


def test_bundle_ships_our_own_licences(tmp_path):
    bi.bundle_licenses(tmp_path, inno_folder(tmp_path))
    licenses = tmp_path / 'Licenses'
    for name, source in bi.OWN_LICENSES.items():
        assert (licenses / name).read_bytes() == (ROOT / source).read_bytes()
    notice = (licenses / 'THIRD-PARTY-NOTICES.txt').read_text(encoding='utf-8')
    assert 'GPL-3.0-or-later; LuxAcris-LICENSE.txt' in notice and 'LuxAcris-NOTICE.txt lists' in notice
    for name in bi.OWN_LICENSES:
        assert name in notice, name
    assert 'Source/LuxAcris-source.zip contains the application source' in notice
    assert set(bi.OWN_LICENSES) == {'LuxAcris-LICENSE.txt', 'LuxAcris-NOTICE.txt', 'LuxAcris-Apache-2.0.txt',
                                    'LuxAcris-CC-BY-4.0.txt', 'LuxAcris-Logo.txt'}
    # Every licence text of LICENSES/ ships but the GPL's copies (LICENSE, for both identifiers) and five that name
    # files of the source tree only: the third-party texts' note, the mpv patch's LGPL and GPL 2 (mpv's own texts
    # ship), and the ReShade add-on headers' BSD-3-Clause and MIT (the add-on is not in the installer).
    shipped = set(bi.OWN_LICENSES.values()) | {'LICENSES/GPL-3.0-or-later.txt', 'LICENSES/GPL-3.0-only.txt',
                                               'LICENSES/LicenseRef-Third-Party-Texts.txt',
                                               'LICENSES/LGPL-2.1-or-later.txt', 'LICENSES/GPL-2.0-or-later.txt',
                                               'LICENSES/BSD-3-Clause.txt', 'LICENSES/MIT.txt'}
    assert {f'LICENSES/{p.name}' for p in (ROOT / 'LICENSES').iterdir()} <= shipped
    assert (ROOT / 'LICENSES/GPL-3.0-or-later.txt').read_bytes() == (ROOT / 'LICENSE').read_bytes()
    assert (ROOT / 'LICENSES/GPL-3.0-only.txt').read_bytes() == (ROOT / 'LICENSE').read_bytes()
    for name in (*bi.OWN_LICENSES, 'THIRD-PARTY-NOTICES.txt'):
        assert (licenses / name).read_text(encoding='utf-8'), name


def test_the_licences_folder_carries_the_gpl_source_offer(tmp_path):
    """Licenses/LuxAcris-SOURCE-OFFER.txt: the source included (the application's) and a written offer,
    valid three years, for the complete corresponding source of the GPL and LGPL parts (mpv with its
    libraries, Qt, the PyInstaller bootloader), with this build's versions; the notice points to it."""
    bi.bundle_licenses(tmp_path, inno_folder(tmp_path), '1.2.3')
    offer = (tmp_path / 'Licenses' / bi.SOURCE_OFFER[0]).read_text(encoding='utf-8')
    assert offer == bi.source_offer('1.2.3', bi.pinned_pyinstaller()) and '$' not in offer
    for words in ('section 6 of the GNU GPL version 3', 'section 3 of the GNU GPL\nversion 2',
                  'For at least three years', 'durable physical medium', 'network server, at no charge',
                  'Lux Acris 1.2.3', f'mpv at commit {bi.MPV_COMMIT}', f"the Lux Acris\n    build {bi.MPV_RELEASE}",
                  f'Qt {bi.QT_VERSION}', f'PyInstaller {bi.pinned_pyinstaller()} bootloader', bi.SOURCE_ARCHIVE.replace('/', '\\')):
        assert words in offer, words
    for name in ('LuxAcris-LICENSE.txt', 'LuxAcris-Apache-2.0.txt', 'LuxAcris-NOTICE.txt', 'Qt-LGPL-3.0-only.txt',
                 'PyInstaller-COPYING.txt'):
        assert name in offer and (tmp_path / 'Licenses' / name).is_file(), name
    notice = (tmp_path / 'Licenses' / 'THIRD-PARTY-NOTICES.txt').read_text(encoding='utf-8')
    assert (tmp_path / 'Licenses' / 'Qt-third-party.txt').read_bytes() == bi.MADE_LICENSES['Qt-third-party.txt'][0].read_bytes()
    assert "each part's copyright and licence: Qt-third-party.txt" in notice
    assert f'GNU GPL and LGPL: {bi.SOURCE_OFFER[0]}' in notice
    assert 'patent' not in offer.lower()
    # The distributor's fields are found whether filled in or not, and none is left.
    assert bi.unfilled('write to [FILL IN: an address]\nby [FILL IN: a\nname].') == [
        '[FILL IN: an address]', '[FILL IN: a\nname]']
    assert bi.unfilled(offer) == []
    # The one address: the release that publishes the same source zip (scripts/build_release.py).
    from luxacris import release_check
    assert re.findall(r'https?://\S+', offer) == [f'https://github.com/{release_check.REPOSITORY}/releases/tag/v1.2.3']
    assert 'LuxAcris-Source-1.2.3.zip' in offer
    # A filled-in field keeps a "$" as written; only the offer's own fields are filled by the build.
    template = bi.SOURCE_OFFER[1].read_text(encoding='utf-8')
    template = template.replace(_contact(), 'Box $5, $versions, $$x')
    filled = bi.OfferTemplate(template).safe_substitute(dict.fromkeys(bi.OFFER_FIELDS, 'v'))
    assert 'Box $5, $versions, $x' in filled and 'Lux Acris v is free software' in filled
    source = Path(bi.__file__).read_text(encoding='utf-8')
    assert 'source_offer_unfilled=offer_unfilled' in source and 'bundle_mpv_source(bundle)' in source


def test_the_patched_mpv_source_slot(tmp_path):
    """MPV_SOURCE, empty until the patched mpv build names its files: each ships in Source/, checked
    against its pin, and the offer then says mpv.exe is changed and where its source is."""
    assert bi.MPV_SOURCE == {} or all(len(pin) == 2 for pin in bi.MPV_SOURCE.values())
    # the shipped build's: its patches as committed (every one: mpv's and libplacebo's), and the archives of mpv
    # and libplacebo, the trees they change, as its corresponding-source.txt records them (the installer build
    # reads those from the runtime archive, INSTALLER.md)
    recorded = dict(line.split('  ')[1::-1] for line in
                    (ROOT / 'installer/mpv-patches/corresponding-source.txt').read_text(encoding='utf-8').splitlines())
    build = (ROOT / 'installer/mpv-patches/build-mpv.sh').read_text(encoding='utf-8')
    placebo = re.search(r'^PLACEBO_COMMIT=([0-9a-f]{40})$', build, re.M)[1]
    ffmpeg = re.search(r'^FFMPEG_COMMIT=([0-9a-f]{40})$', build, re.M)[1]
    assert {name for name in bi.MPV_SOURCE if name.endswith('.patch')} == {
        patch.name for patch in (ROOT / 'installer/mpv-patches').glob('*.patch')}
    for name, (path, digest) in bi.MPV_SOURCE.items():
        if name.endswith('.patch'):
            assert bi.sha256(ROOT / path) == digest and (ROOT / 'installer/mpv-patches' / name).is_file(), name
        else:
            assert (name == f'mpv-{name[4:-7]}.tar.gz' and name[4:-7].startswith(bi.MPV_COMMIT)
                    or name in (f'libplacebo-{placebo}.tar.gz', f'ffmpeg-{ffmpeg}.tar.gz')), name
            assert recorded[name] == digest, name
    assert {name for name in bi.MPV_SOURCE if not name.endswith('.patch')} == {
        f'libplacebo-{placebo}.tar.gz', f'ffmpeg-{ffmpeg}.tar.gz',
        *(name for name in bi.MPV_SOURCE if name.startswith('mpv-'))}
    assert "mpv's, libplacebo's and FFmpeg's source code" in bi.source_offer('1.2.3', '6.22.3')
    plain = bi.source_offer('1.2.3', '6.22.3', {})
    assert 'changed' not in plain
    tarball = tmp_path / 'mpv-src.tar.gz'
    tarball.write_bytes(b'source')
    patch = tmp_path / 'mpv.patch'
    patch.write_bytes(b'diff')
    slot = {'mpv-src.tar.gz': (str(tarball), bi.sha256(tarball)), 'mpv.patch': (str(patch), bi.sha256(patch))}
    changed = bi.source_offer('1.2.3', '6.22.3', slot)
    assert 'Source\\mpv-src.tar.gz, Source\\mpv.patch' in changed and 'with changes made for this player' in changed
    bundle = tmp_path / 'bundle'
    bi.bundle_mpv_source(bundle, slot)
    assert (bundle / 'Source/mpv-src.tar.gz').read_bytes() == b'source' and (bundle / 'Source/mpv.patch').read_bytes() == b'diff'
    patch.write_bytes(b'other diff')
    with pytest.raises(SystemExit, match='mpv.patch'):
        bi.bundle_mpv_source(bundle, slot)


def test_clean_bundle_keeps_only_the_frozen_core(tmp_path):
    bundle = tmp_path / 'LuxAcris'
    for path in ('_internal/PySide6/Qt6Core.dll', 'luxacris-core.exe', 'LuxAcris-Browser.exe', 'LuxAcris-Browser.old-1.exe',
                 'native-host.old-2.exe', 'edge-extension/removed.js', '.tools/mpv-deband/mpv.exe',
                 'Licenses/x.txt', 'Source/LuxAcris-source.zip', 'build-info.json'):
        (bundle / path).parent.mkdir(parents=True, exist_ok=True)
        (bundle / path).write_text('x')
    bi.clean_bundle(bundle)
    assert sorted(p.name for p in bundle.iterdir()) == ['_internal', 'luxacris-core.exe']
    assert (bundle / '_internal/PySide6/Qt6Core.dll').is_file()
    bi.clean_bundle(tmp_path / 'absent')


def _git(repo, *command, **options):
    return subprocess.run(['git', '-C', str(repo), *command], capture_output=True, check=True, **options).stdout


def _zip_files(path):
    """{name: bytes} of a zip's files (none of its entries is a folder)."""
    import zipfile
    with zipfile.ZipFile(path) as archive:
        assert not [entry.filename for entry in archive.infolist() if entry.is_dir()]
        return {entry.filename: archive.read(entry) for entry in archive.infolist()}


@NEEDS_GIT
def test_the_source_zip_holds_the_commits_files_only(tmp_path):
    """Source/LuxAcris-source.zip, in a scratch repository: the commit's files byte for byte, with their
    modes, dated and named by the commit; never a new, ignored, cached or linked file, nor a working-tree
    change. A tree that differs from HEAD stops the build, and a committed link stops the zip."""
    import zipfile
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'main')
    _git(repo, 'config', 'core.autocrlf', 'true')        # a Windows checkout: the zip keeps the committed LF
    tag = b'SPDX-' + b'License-Identifier: GPL-3.0-or-later'     # split, so REUSE reads no tag here
    committed = {'README.md': b'<!-- ' + tag + b' -->\n# Lux Acris\n',
                 'luxacris/app.py': b'# ' + tag + b'\nprint(1)\n',
                 'scripts/run.sh': b'#!/bin/sh\n# ' + tag + b'\n',
                 'docs/Ünï.md': b'non-ASCII name\n',
                 '.gitignore': b'/.venv\n/node_modules\n__pycache__/\n'}
    for name, data in committed.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data)
    _git(repo, 'add', '.')
    _git(repo, 'update-index', '--chmod=+x', 'scripts/run.sh')
    _git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'one')
    head = _git(repo, 'rev-parse', 'HEAD', text=True).strip()
    # What a checkout holds besides the commit: ignored tools, caches, a linked folder.
    (repo / '.venv/Lib').mkdir(parents=True)
    (repo / '.venv/Lib/site.py').write_text('x')
    (repo / 'luxacris/__pycache__').mkdir()
    (repo / 'luxacris/__pycache__/app.cpython-312.pyc').write_bytes(b'\0')
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'package.json').write_text('{}')
    if sys.platform == 'win32':     # a junction, as node_modules may be one linked from another checkout
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(repo / 'node_modules'), str(outside)],
                       capture_output=True, check=True)
    assert bi.source_commit(repo) == head
    first, second = tmp_path / 'a/LuxAcris-source.zip', tmp_path / 'b/LuxAcris-source.zip'
    assert bi.write_source_archive(first, repo) == sorted(committed)
    assert _zip_files(first) == committed
    bi.write_source_archive(second, repo, head)
    assert first.read_bytes() == second.read_bytes()            # one commit, one zip
    when = int(_git(repo, 'show', '-s', '--format=%ct', 'HEAD', text=True))
    with zipfile.ZipFile(first) as archive:
        assert archive.comment.decode() == f'Lux Acris source, commit {head}'
        modes = {entry.filename: entry.external_attr >> 16 for entry in archive.infolist()}
        assert {entry.date_time for entry in archive.infolist()} == {time.gmtime(when - when % 2)[:6]}   # zip times: 2 s steps
    assert modes['scripts/run.sh'] == 0o100755 and modes['README.md'] == 0o100644
    # A change, staged or not, or a new file stops the build; the zip is still the commit's.
    (repo / 'README.md').write_bytes(b'changed\n')
    (repo / 'new.txt').write_text('untracked')
    with pytest.raises(SystemExit, match='differs from commit'):
        bi.source_commit(repo)
    bi.write_source_archive(first, repo)
    assert _zip_files(first) == committed
    (repo / 'new.txt').unlink()
    with pytest.raises(SystemExit, match='1 changes'):
        bi.source_commit(repo)
    _git(repo, 'add', 'README.md')
    with pytest.raises(SystemExit, match='1 changes'):
        bi.source_commit(repo)
    _git(repo, 'mv', 'luxacris/app.py', 'luxacris/main.py')       # a rename is one change
    with pytest.raises(SystemExit, match=r"2 changes, e\.g\. .*luxacris/main\.py \(from luxacris/app\.py\)"):
        bi.source_commit(repo)
    _git(repo, 'mv', 'luxacris/main.py', 'luxacris/app.py')
    # A committed link: what it points to is not in the commit.
    blob = _git(repo, 'hash-object', '-w', '--stdin', input=b'luxacris').decode().strip()
    _git(repo, 'update-index', '--add', '--cacheinfo', f'120000,{blob},linked')
    _git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'two')
    with pytest.raises(SystemExit, match='linked is a link'):
        bi.write_source_archive(tmp_path / 'c.zip', repo)


@NEEDS_GIT
def test_the_bundle_folders_are_the_commits_files_only(tmp_path):
    """The extension and the core's data go into the bundle as the commit holds them (write_commit_folder):
    a git-ignored log or cache beside them stays out, and a committed key stops the build."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'main')
    _git(repo, 'config', 'core.autocrlf', 'true')
    committed = {'edge-extension/manifest.json': b'{"version": "1.0.0"}\n',
                 'edge-extension/icons/app-16.png': b'\x89PNG\r\n\x1a\n\0',
                 'luxacris/mpv_scripts/guard.lua': b'-- guard\nreturn 1\n',
                 '.gitignore': b'*.log\n.cache/\n'}
    for name, data in committed.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data)
    _git(repo, 'add', '.')
    _git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'one')
    (repo / 'edge-extension/debug.log').write_text('a developer log')
    (repo / 'edge-extension/.cache').mkdir()
    (repo / 'edge-extension/.cache/state.json').write_text('{}')
    (repo / 'luxacris/mpv_scripts/run.log').write_text('log')
    assert bi.source_commit(repo)                  # the ignored files leave the tree clean
    out = tmp_path / 'bundle'
    assert bi.write_commit_folder(out / 'edge-extension', 'edge-extension', repo) == ['icons/app-16.png',
                                                                                       'manifest.json']
    bi.write_commit_folder(out / 'data', 'luxacris/mpv_scripts', repo)
    written = {path.relative_to(out).as_posix(): path.read_bytes() for path in out.rglob('*') if path.is_file()}
    assert written == {'edge-extension/manifest.json': committed['edge-extension/manifest.json'],
                       'edge-extension/icons/app-16.png': committed['edge-extension/icons/app-16.png'],
                       'data/guard.lua': committed['luxacris/mpv_scripts/guard.lua']}
    with pytest.raises(SystemExit, match='has no files in nothing/'):
        bi.write_commit_folder(out / 'x', 'nothing', repo)
    (repo / 'edge-extension/signing.pem').write_bytes(b'key')
    _git(repo, 'add', '-f', 'edge-extension/signing.pem')
    _git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'two')
    with pytest.raises(SystemExit, match=r'holds a key .*signing\.pem'):
        bi.write_commit_folder(out / 'y', 'edge-extension', repo)


@NEEDS_GIT
def test_the_bundle_s_extension_folder_carries_its_licence_texts(tmp_path):
    """The extension folder a browser loads from the install holds the text of each licence its files name
    (extension_licences.TEXTS: LICENSES/... and NOTICE), byte for byte as the commit holds them; a file of the
    extension's own where a text goes stops the build."""
    extension_licences = bi.extension_licences
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'main')
    committed = {'edge-extension/manifest.json': b'{"version": "1.0.0"}\n',
                 **{path: f'the text of {path}\n'.encode() for path in extension_licences.TEXTS.values()}}
    for name, data in committed.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_bytes(data)
    _git(repo, 'add', '.')
    _git(repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-q', '-m', 'one')
    (repo / 'NOTICE').write_text('changed, not committed')
    out = tmp_path / 'bundle' / 'edge-extension'
    names = bi.write_commit_folder(out, 'edge-extension', repo)
    assert bi.write_extension_licences(out, repo, 'HEAD', names) == list(extension_licences.TEXTS)
    written = {path.relative_to(out).as_posix(): path.read_bytes() for path in out.rglob('*') if path.is_file()}
    assert written == {'manifest.json': committed['edge-extension/manifest.json'],
                       **{name: committed[path] for name, path in extension_licences.TEXTS.items()}}
    assert {'LICENSES/Apache-2.0.txt', 'LICENSES/GPL-3.0-or-later.txt', 'NOTICE'} <= set(written)
    with pytest.raises(SystemExit, match=r"files of its own at \['NOTICE'\]"):
        bi.write_extension_licences(tmp_path / 'other', repo, 'HEAD', ['manifest.json', 'NOTICE'])
    assert not (tmp_path / 'other').exists()
    shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / 'LICENSES').mkdir()
    (out / 'LICENSES' / 'Apache-2.0.txt').write_text('a file of its own')
    with pytest.raises(SystemExit, match=r"LICENSES/Apache-2\.0\.txt"):       # names default to the folder's
        bi.write_extension_licences(out, repo)
    assert (out / 'LICENSES' / 'Apache-2.0.txt').read_text() == 'a file of its own'


@NEEDS_REPO
def test_the_source_zip_of_this_tree(tmp_path):
    """The zip of this tree's HEAD: its files are `git ls-files` at HEAD, each as `git archive` gives it
    (with no line-ending change), with its SPDX lines; nothing under a linked folder (.venv, .tools,
    node_modules), no cache, no new file, and nothing a checkout may hold outside the product (the names
    tests/test_clean_text.py refuses, tool configuration files, a pin of another checkout, data and logs)."""
    import io
    import tarfile
    import test_clean_text
    names = bi.write_source_archive(tmp_path / 'LuxAcris-source.zip')
    files = _zip_files(tmp_path / 'LuxAcris-source.zip')
    assert sorted(files) == names
    tracked = sorted(_git(ROOT, 'ls-tree', '-r', '-z', '--name-only', '--full-tree', 'HEAD').decode().split('\0')[:-1])
    assert names == tracked and len(names) > 500
    if not _git(ROOT, 'diff', '--cached', '--name-only', 'HEAD'):        # the index is HEAD
        assert names == sorted(_git(ROOT, 'ls-files', '-z').decode().split('\0')[:-1])
    archive = tarfile.open(fileobj=io.BytesIO(_git(ROOT, '-c', 'core.autocrlf=false', 'archive', '--format=tar', 'HEAD')))
    exported = {entry.name: archive.extractfile(entry).read() for entry in archive.getmembers() if entry.isfile()}
    assert files == exported
    spdx = [name for name, data in files.items() if b'SPDX-' + b'License-Identifier:' in data]
    assert len(spdx) > 400 and 'REUSE.toml' in files and 'LICENSES/GPL-3.0-or-later.txt' in files
    for name in names:
        parts = name.split('/')
        assert parts[0] not in ('.venv', '.tools', 'node_modules'), name
        assert not any(part in ('__pycache__', '.pytest_cache', '.cache') for part in parts) and not name.endswith('.pyc'), name
        # no folder on the way is a link in this checkout
        for depth in range(1, len(parts)):
            folder = ROOT.joinpath(*parts[:depth])
            assert not folder.is_symlink() and not folder.is_junction(), name
    found = [name for name in names
             if name.startswith('data/') or 'private' in name.split('/')
             or test_clean_text.private_text(name)]          # tool configuration files among them
    assert not found
    untracked = _git(ROOT, 'ls-files', '-z', '--others', '--exclude-standard').decode().split('\0')[:-1]
    assert not set(untracked) & set(names)


def test_the_build_ships_the_source_of_its_commit():
    """main() takes the commit before the freeze (a dirty tree stops it there), checks it again before the
    zip, and zips that commit; the changed mpv's files (bundle_mpv_source) go into Source/ beside it."""
    source = Path(bi.__file__).read_text(encoding='utf-8')
    main = source[source.index('def main():'):]
    assert main.index('source_commit=source_commit()') < main.index("'-m', 'PyInstaller'")
    assert "if source_commit() != source['source_commit']:" in main
    assert main.index("(bundle / 'Source').mkdir()") < main.index('bundle_mpv_source(bundle)') < main.index(
        "write_source_archive(bundle / SOURCE_ARCHIVE, ROOT, source['source_commit'])") < main.index('write_manifest(bundle)')
    assert 'ls-files' not in source and 'archive.write(' not in source
    assert bi.SOURCE_ARCHIVE.split('/', 1)[1] not in bi.MPV_SOURCE


def test_sign_command_expansion():
    sign, iscc = bi.sign_commands('$qC:\\Program Files\\signtool.exe$q sign /fd sha256 $f')
    assert sign(Path('C:/a b/LuxAcris-Browser.exe')) == f'"C:\\Program Files\\signtool.exe" sign /fd sha256 "{Path("C:/a b/LuxAcris-Browser.exe")}"'
    assert '"' not in iscc and iscc.startswith('$qC:')
    assert bi.sign_commands('"signtool" sign $f')[1] == '$qsigntool$q sign $f'
    with pytest.raises(SystemExit):
        bi.sign_commands('signtool sign')


# sha256 of the AppId and extension ID of the builds before the clean break (tests/old_names.py; not spelled here).
OLD_APP_ID_SHA256 = old_names.DATA['sha256']['app_id']
OLD_EXTENSION_ID_SHA256 = old_names.DATA['sha256']['extension_id']


def test_iss_has_a_new_identity_and_takes_version_from_the_build():
    """The clean break: a new AppId, so no earlier install is upgraded or even recognised."""
    app_ids = re.findall(r'^AppId=\{\{([0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12})\}\r?$', ISS, re.M)
    assert len(app_ids) == 1 and len(re.findall(r'^AppId=', ISS, re.M)) == 1
    assert hashlib.sha256(app_ids[0].encode()).hexdigest() != OLD_APP_ID_SHA256
    # The QA script finds the install's uninstall key by the same AppId.
    sys.path.insert(0, str(ROOT / 'scripts'))
    try:
        import check_installer
    finally:
        sys.path.remove(str(ROOT / 'scripts'))
    assert check_installer.APP_ID == '{' + app_ids[0] + '}'
    assert re.search(r'#ifndef AppVersion\s+#error', ISS)
    # its checks are asserts: under python -O it refuses to run instead of passing everything
    import types
    real = check_installer.sys
    try:
        check_installer.sys = types.SimpleNamespace(flags=types.SimpleNamespace(optimize=1))
        with pytest.raises(SystemExit, match='without -O'):
            check_installer.main()
    finally:
        check_installer.sys = real
    assert 'VersionInfoVersion={#AppVersion}' in ISS
    assert 'PrivilegesRequired=lowest' in ISS and 'CloseApplications=yes' in ISS


def test_iss_upgrade_never_deletes_install_folders_by_name():
    """A user may have installed into a folder that already held their own Source or Licenses folder.
    [InstallDelete] touches nothing in {app}: the upgrade removes the earlier install's files in
    [Code] (installer/payload.iss), over this app's own previous installation only."""
    assert section('InstallDelete') == []          # no shortcut or file of an earlier name either
    assert not [line for line in ISS.splitlines() if '{app}' in line and line.startswith('Type:')]
    assert re.search(r'^\[Code\]\r?\n#include "payload.iss"\r?$', ISS, re.M)
    steps = pascal('CurStepChanged')
    assert ("if (CurStep = ssInstall) and UpgradingInPlace then\n"
            "    RemovePreviousPayload(ExpandConstant('{app}'));") in steps
    assert 'RemovePreviousPayload' not in ISS.replace(steps, '')
    # Only the listed files go: no folder wholesale, no file by its name (no install without a list is
    # an earlier Lux Acris install).
    assert 'DelTree' not in PAYLOAD and 'DeleteFile(' not in PAYLOAD.replace('DeleteFile(AddBackslash(Dir) + Lines[I])', '')
    assert re.search(r"procedure RemovePreviousPayload\(const Dir: String\);\s+begin\s+if RemoveListedPayload\(Dir\) then", PAYLOAD)
    script = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
    assert "for file in (*pin['files'], 'luxacris-install.json'):" in script
    assert 'const HOST = "com.luxacris.player";' in (ROOT / 'edge-extension/background.js').read_text(encoding='utf-8')
    # The shaders, the Vulkan Video guard (gpu_api.GUARD_SCRIPT) and the preparation screen's calibration clips
    # (prepare_screen.CALIBRATIONS, design 11.22) ship with the frozen core, from the commit.
    assert {'luxacris/shaders', 'luxacris/mpv_scripts', 'luxacris/calibration'} <= set(bi.DATA_FOLDERS)
    assert "'--paths', str(ROOT), *add_data," in script
    assert "written = write_commit_folder(bundle / EXTENSION_FOLDER, EXTENSION_FOLDER, ROOT, source['source_commit'])" \
        in script
    assert "write_extension_licences(bundle / EXTENSION_FOLDER, ROOT, source['source_commit'], written)" in script
    # ... as calls of main(), not text: the extension's files, then its licence texts, then the manifest of all
    main = next(node for node in ast.parse(script).body if isinstance(node, ast.FunctionDef) and node.name == 'main')
    calls = sorted((node for node in ast.walk(main) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)),
                   key=lambda node: (node.lineno, node.col_offset))
    names = [node.func.id for node in calls]
    assert names.count('write_extension_licences') == 1 and names.count('write_manifest') == 1
    at = names.index('write_extension_licences')
    assert names[at - 1] == 'write_commit_folder' and at < names.index('write_manifest')
    taken = next(node for node in ast.walk(main) if isinstance(node, ast.Assign) and node.value is calls[at - 1])
    assert [target.id for target in taken.targets] == [calls[at].args[-1].id] == ['written']
    assert 'copytree' not in script


def test_the_manifest_names_agree_between_build_and_installer():
    assert f"PayloadManifest = '{bi.PAYLOAD_MANIFEST}';" in PAYLOAD
    assert f"PayloadManifestHeader = '{bi.MANIFEST_HEADER}';" in PAYLOAD
    assert f'#if !FileExists(AddBackslash(BundleDir) + "{bi.PAYLOAD_MANIFEST}")' in ISS
    script = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
    # Written last, after everything it lists, and the build cleans it with the rest.
    assert script.index('write_manifest(bundle)      # last') > script.index('write_source_archive(bundle / SOURCE_ARCHIVE')
    assert bi.PAYLOAD_MANIFEST not in bi.FROZEN_CORE


def test_write_manifest_lists_every_bundle_file(tmp_path):
    bundle = tmp_path / 'LuxAcris'
    names = ['LuxAcris-Browser.exe', '_internal/PySide6/Qt6Core.dll', '.tools/mpv/luxacris-install.json', 'edge-extension/icons/16.png',
             'Licenses/PySide6/LICENSES/LicenseRef-Qt-Commercial.txt', 'Source/LuxAcris-source.zip', 'Licenses/Ünï.txt']
    for name in names:
        (bundle / name).parent.mkdir(parents=True, exist_ok=True)
        (bundle / name).write_text('x')
    (bundle / 'empty folder').mkdir()
    listed = bi.write_manifest(bundle)
    assert sorted(listed) == sorted(name.replace('/', '\\') for name in names)
    raw = (bundle / bi.PAYLOAD_MANIFEST).read_bytes()
    assert raw.startswith(b'\xef\xbb\xbf') and b'\r\n' in raw and b'\r\r' not in raw and b'\n\n' not in raw
    lines = raw.decode('utf-8-sig').split('\r\n')
    assert lines[0] == bi.MANIFEST_HEADER and lines[-1] == '' and lines[1:-1] == listed
    assert bi.write_manifest(bundle) == listed          # never lists itself


# Inno's messages (Default.isl) that put [name] on a wizard page: every one is replaced, so a
# page's brand is its Breakout image and the name stays in the window caption.
PAGE_MESSAGES = ('WelcomeLabel1', 'WelcomeLabel2', 'SelectDirDesc', 'SelectDirLabel3', 'SelectTasksLabel2',
                 'ReadyLabel1', 'PreparingDesc', 'InstallingLabel', 'FinishedHeadingLabel',
                 'FinishedLabelNoIcons', 'FinishedLabel', 'FinishedRestartLabel', 'FinishedRestartMessage',
                 'PreviousInstallNotCompleted', 'PrepareToInstallNeedsRestart')


def test_iss_pages_name_the_brand_at_most_once():
    messages = dict(line.split('=', 1) for line in section('Messages'))
    assert set(PAGE_MESSAGES) <= set(messages)
    default = ROOT / '.tools/inno/Default.isl'
    if default.is_file():           # the compiler's own list agrees: every message that names [name]
        named = {key for key, value in (line.split('=', 1) for line in default.read_text(encoding='utf-8').splitlines()
                                        if '=' in line and not line.startswith(';'))
                 if '[name' in value}
        assert named == set(PAGE_MESSAGES), named ^ set(PAGE_MESSAGES)
    for key, value in messages.items():
        assert '[name' not in value and 'Lux Acris' not in value and '{#' not in value, key
    # Task descriptions and the last page say which player, not the brand again.
    for line in section('Tasks'):
        assert 'Lux Acris' not in fields(line)['Description'] and '{#' not in fields(line)['Description'], line
    # set as the last page shows (Inno sets its own finished text then), never over the restart text
    finished = pascal('CurPageChanged')
    assert "WizardForm.FinishedLabel.Caption := 'Both players are installed.'" in finished
    assert 'CurPageID = wpFinished' in finished and 'not WizardForm.YesRadio.Visible' in finished
    assert '{#AppTitle}' not in finished
    # The Preparing page's and the uninstaller's "close it first" messages say "both players".
    assert "'Close both players and their browser connection, then retry installation.'" in pascal('PrepareToInstall')
    assert "'Close both players and their browser connection, then try uninstalling again.'" in \
        pascal('CurUninstallStepChanged')
    assert 'end luxacris-core.exe in Task Manager' in pascal('CurUninstallStepChanged')
    for routine in ('PrepareToInstall', 'CurUninstallStepChanged', 'NextButtonClick'):
        assert not re.search(r'\{#(AppTitle|LocalTitle|YouTubeTitle)\}', pascal(routine)), routine
    # The folder warning (first install into a folder in use) names no brand either.
    assert 'Lux Acris' not in pascal('NextButtonClick')
    # The Information page: one functional mention (where to reopen the guide).
    info = (ROOT / 'installer/extension-setup.txt').read_text(encoding='utf-8')
    assert info.count('Lux Acris') == 1 and 'Start > Lux Acris > Browser setup' in info
    # The Welcome page stays off; the caption carries "Lux Acris <version>".
    assert 'DisableWelcomePage=no' not in ISS


def test_iss_names_are_the_lux_acris_names_and_install_paths_stay_valid():
    assert (brand.BRAND, brand.PLAYER_NAME) == ('Lux Acris', 'Lux Acris for the browser')
    assert f'#define AppTitle "{brand.BRAND}"' in ISS and f'#define LocalTitle "{brand.LOCAL_PLAYER_NAME}"' in ISS
    assert f'#define YouTubeTitle "{brand.PLAYER_NAME}"' in ISS and f'#define GroupName "{brand.BRAND}"' in ISS
    for line in ('AppName={#AppTitle}', 'AppVerName={#AppTitle} {#AppVersion}', 'AppPublisher={#AppTitle}',
                 'VersionInfoProductName={#AppTitle}', 'OutputBaseFilename=LuxAcris-Setup-{#AppVersion}-x64',
                 r'DefaultDirName={localappdata}\Programs\{#AppTitle}', r'UninstallDisplayIcon={app}\{#BrowserExe}'):
        assert re.search(rf'^{re.escape(line)}\r?$', ISS, re.M), line
    # Fresh installs only: an upgrade keeps its folder, so connections and "Open with" stay valid.
    assert 'UsePreviousAppDir=no' not in ISS
    assert re.search(r'#ifdef SetupIcon\r?\n(?:;.*\r?\n)*SetupIconFile=\{#SetupIcon\}\r?\n#endif', ISS)
    assert re.search(r'#ifdef WizardImages\r?\n(?:;.*\r?\n)*WizardImageFile=\{#WizardImages\}\r?\n'
                     r'WizardSmallImageFile=\{#WizardSmallImages\}\r?\n#endif', ISS)
    script = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
    assert "f\"/DSetupIcon={icons['LuxAcris-Browser.exe']}\"" in script
    assert "setup = ROOT / f'dist/LuxAcris-Setup-{version}-x64.exe'" in script


def test_iss_registers_and_cleans_the_browser_connections():
    registry = section('Registry')
    for vendor, browser in ((r'Microsoft\Edge', 'edge'), (r'Google\Chrome', 'chrome'), ('Mozilla', 'firefox')):
        key = rf'Software\{vendor}\NativeMessagingHosts\com.luxacris.player'
        assert any(key in line and f'{browser}-native-host.json' in line and f'Tasks: {browser}' in line
                   and line.startswith('Root: HKCU') for line in registry), browser
        removal = f"RemoveOwnConnection('{vendor}', '{browser}');"
        assert f"if not WizardIsTaskSelected('{browser}') then\n      {removal}" in ISS
        assert removal in ISS.split('procedure CurUninstallStepChanged', 1)[1]
    # Registrations are removed only by the ownership-checking [Code], never by flag.
    assert 'uninsdelete' not in '\n'.join(registry)


def test_all_browser_manifests_are_in_the_bundle(tmp_path):
    from scripts import register_browser
    bi.write_hosts(tmp_path, 'chromium-id')
    host = json.loads((tmp_path / 'firefox-native-host.json').read_bytes())
    assert host == {**register_browser.host_manifest(browser='firefox'), 'path': bi.HOST_EXE}
    assert sorted(bi.write_manifest(tmp_path)) == sorted(f'{b}-native-host.json' for b in ('edge','chrome','firefox'))


def test_firefox_detection_sets_only_the_default_and_cleanup_checks_ownership():
    tasks = [line for line in section('Tasks') if 'Name: "firefox"' in line]
    assert len(tasks) == 2
    assert any('Check: FirefoxInstalled' in line and 'unchecked' not in line for line in tasks)
    assert any('Check: not FirefoxInstalled' in line and 'unchecked' in line for line in tasks)
    detection = ISS.split('function FirefoxInstalled: Boolean;',1)[1].split('end;',1)[0]
    assert re.search(r'Result := FirefoxIn\(HKCU64\) or FirefoxIn\(HKLM64\) or FirefoxIn\(HKCU32\) or FirefoxIn\(HKLM32\);', detection)
    lookup = ISS.split('function FirefoxIn(Root: Integer): Boolean;',1)[1].split('end;',1)[0]
    assert 'RegQueryStringValue(Root,' in lookup and 'FileExists(' in lookup
    removal = ISS.split('procedure RemoveOwnConnection',1)[1].split('end;',1)[0]
    assert re.search(r"if CompareText\(Value, ExpandConstant\('\{app\}\\'\) \+ Browser \+ '-native-host.json'\) = 0 then\s+begin\s+RegDeleteValue", removal)


def test_iss_uninstall_removes_update_cache_but_not_settings():
    entries = section('UninstallDelete')
    assert r'Type: filesandordirs; Name: "{localappdata}\LuxAcris\Updates"' in entries
    assert r'Type: dirifempty; Name: "{localappdata}\LuxAcris"' in entries
    assert not any('filesandordirs' in e and e.rstrip().endswith(r'\LuxAcris"') for e in entries)


ISCC = ROOT / '.tools/inno/ISCC.exe'


def test_the_icons_are_drawn_under_python_optimised_too():
    """scripts/app_icon.py writes its PNGs and checks its ICO entries without assert statements, so a build run
    with python -O draws the same icons (an assert holding the save would drop it)."""
    code = ('import sys; sys.path.insert(0, sys.argv[1]); import app_icon; from PySide6.QtGui import QImage; '
            'app_icon._application(); image = QImage(4, 4, QImage.Format.Format_ARGB32); image.fill(0); '
            'data = app_icon.png(image); '
            'sys.exit("not a PNG") if not data.startswith(bytes([0x89, 80, 78, 71])) else None; '
            'print(len(app_icon.ico([(4, data)])))')
    result = subprocess.run([sys.executable, '-O', '-c', code, str(ROOT / 'scripts')], capture_output=True,
                            text=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 0, result.stderr
    assert int(result.stdout) > 22
    with pytest.raises(ValueError, match='PNG of 1 to 256 px'):
        __import__('scripts.app_icon', fromlist=['ico']).ico([(512, b'\x89PNG')])


@pytest.mark.skipif(os.name != 'nt' or not ISCC.is_file(), reason='Inno Setup compiler not installed')
def test_iss_compiles_against_a_stub_bundle(tmp_path):
    bundle = tmp_path / 'stub bundle' / 'LuxAcris'
    for path in ('LuxAcris-Browser.exe', 'LuxAcris.exe', '_internal/a.dll', 'edge-extension/manifest.json', '.tools/mpv/mpv.exe'):
        (bundle / path).parent.mkdir(parents=True, exist_ok=True)
        (bundle / path).write_text('stub')
    from scripts import app_icon
    icon = app_icon.write_icons(tmp_path / 'icons')['LuxAcris-Browser.exe']
    wizard, small = app_icon.write_wizard_images(tmp_path / 'wizard')
    (bundle / 'START-HERE.txt').write_text('Firefox connection')
    bi.write_manifest(bundle)
    command = [str(ISCC), '/Q', f'/O{tmp_path / "out"}', f'/DBundleDir={bundle}', f'/DSetupIcon={icon}',
               f"/DWizardImages={','.join(map(str, wizard))}", f"/DWizardSmallImages={','.join(map(str, small))}",
               str(ROOT / 'installer/luxacris.iss')]
    expanded = tmp_path / 'expanded.iss'
    result = subprocess.run([*command[:-1], '/DAppVersion=1.2.3', f'/DPreprocessedFile={expanded}', command[-1]],
                            capture_output=True, text=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / 'out/LuxAcris-Setup-1.2.3-x64.exe').is_file()
    check_expanded_open_with(expanded.read_text(encoding='utf-8', errors='replace'))
    check_expanded_names(expanded.read_text(encoding='utf-8', errors='replace'))
    unversioned = subprocess.run(command, capture_output=True, text=True, timeout=120,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
    assert unversioned.returncode != 0
    # A bundle without its file list cannot become an installer (its upgrade could not clean up).
    (bundle / bi.PAYLOAD_MANIFEST).unlink()
    unlisted = subprocess.run([*command[:-1], '/DAppVersion=1.2.3', command[-1]], capture_output=True, text=True,
                              timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    assert unlisted.returncode != 0 and 'installed-files.txt' in unlisted.stdout + unlisted.stderr


# --- The upgrade clean-up, run for real: installer/payload.iss in a probe that installs nothing ---

PROBE = r"""
[Setup]
AppName=Payload probe
AppVersion=1
CreateAppDir=no
Uninstallable=no
PrivilegesRequired=lowest
OutputBaseFilename=payload-probe
SetupLogging=no

[Code]
#include "{payload}"

// Runs the upgrade clean-up on /target=, records it in /done=, then quits before any wizard:
// nothing is installed, registered or shown.
function InitializeSetup: Boolean;
var
  Target: String;
begin
  Target := ExpandConstant('{param:target}');
  SaveStringToFile(ExpandConstant('{param:done}'), 'entries-before=' + IntToStr(Ord(FolderHasEntries(Target))), False);
  RemovePreviousPayload(Target);
  SaveStringToFile(ExpandConstant('{param:done}'), ' ran', True);
  Result := False;
end;
"""


@pytest.fixture(scope='module')
def payload_probe(tmp_path_factory):
    if os.name != 'nt' or not ISCC.is_file():
        pytest.skip('Inno Setup compiler not installed')
    folder = tmp_path_factory.mktemp('probe')
    script = folder / 'probe.iss'
    script.write_text(PROBE.replace('{payload}', str(ROOT / 'installer/payload.iss')), encoding='utf-8')
    result = subprocess.run([str(ISCC), '/Q', f'/O{folder}', str(script)], capture_output=True, text=True,
                            timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.stdout + result.stderr
    exe = folder / 'payload-probe.exe'

    def run(target):
        done = target.parent / (target.name + '.done')
        subprocess.run([str(exe), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', f'/target={target}', f'/done={done}'],
                       capture_output=True, timeout=120)
        return done.read_text(encoding='utf-8')
    return run


def make_tree(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding='utf-8')


def tree(root):
    return sorted(p.relative_to(root).as_posix() + ('/' if p.is_dir() else '') for p in root.rglob('*'))


# A user's own files in the folder they installed into, under the payload folders' names.
USER_FILES = {'Source/notes.txt': 'mine', 'Licenses/mine.txt': 'mine', 'my video.mkv': 'mine',
              '_internal/keep.txt': 'mine', '.tools/mytool/tool.exe': 'mine', 'edge-extension/README.md': 'mine'}


def test_an_upgrade_removes_only_the_files_the_earlier_install_listed(tmp_path, payload_probe):
    earlier = {'LuxAcris-Browser.exe': 'x', 'luxacris-core.exe': 'x', '_internal/PySide6/plugins/old.dll': 'x', '_internal/a.dll': 'x',
               '.tools/mpv/mpv.exe': 'x', '.tools/mpv/luxacris-install.json': '{}', 'edge-extension/removed.js': 'x',
               'Licenses/LuxAcris-LICENSE.txt': 'x', 'Licenses/PySide6/LICENSE': 'x', 'Licenses/Ünï.txt': 'x',
               'Source/LuxAcris-source.zip': 'x', 'build-info.json': 'x'}
    install = tmp_path / 'D Tools'
    make_tree(install, earlier)
    bi.write_manifest(install)
    outside = tmp_path / 'outside.txt'
    outside.write_text('not in the install folder')
    # Lines that point outside the folder, or at a folder or wildcard, are skipped.
    with open(install / bi.PAYLOAD_MANIFEST, 'a', encoding='utf-8', newline='\r\n') as manifest:
        manifest.write('..\\outside.txt\n' f'{outside}\n' '\\outside.txt\n' 'Source\\*\n' 'Source\\.\\notes.txt\n'
                       # Windows trims a trailing space or dot to the user's own file name.
                       'Source\\notes.txt \n' 'Licenses\\mine.txt.\n' 'Source. \\notes.txt\n')
    make_tree(install, USER_FILES)
    assert payload_probe(install) == 'entries-before=1 ran'
    assert tree(install) == sorted(['.tools/', '.tools/mytool/', '.tools/mytool/tool.exe', 'Licenses/', 'Licenses/mine.txt',
                                    'Source/', 'Source/notes.txt', '_internal/', '_internal/keep.txt', 'edge-extension/',
                                    'edge-extension/README.md', 'my video.mkv', bi.PAYLOAD_MANIFEST])
    assert (install / 'Source/notes.txt').read_text() == 'mine' and outside.is_file()


def test_an_upgrade_from_an_install_without_a_list_removes_nothing(tmp_path, payload_probe):
    """No list: nothing in the folder is this app's for sure (an install from before the Lux Acris
    name is never upgraded: the AppId is new), so nothing is removed."""
    install = tmp_path / 'unlisted'
    make_tree(install, {'LuxAcris-Browser.exe': 'x', '_internal/luxacris/shaders/a.glsl': 'x',
                        '_internal/base_library.zip': 'x', '.tools/mpv/luxacris-install.json': '{}',
                        'edge-extension/manifest.json': '{}', 'edge-extension/background.js': 'x', **USER_FILES})
    before = tree(install)
    assert payload_probe(install) == 'entries-before=1 ran'
    assert tree(install) == before


def test_a_users_folders_with_the_payload_names_survive_an_upgrade(tmp_path, payload_probe):
    """No list and no markers: folders named _internal, edge-extension (someone's own extension),
    .tools, Source and Licenses are the user's, and stay whole. A file named like the list but
    without its header is not a list."""
    install = tmp_path / 'users'
    make_tree(install, {**USER_FILES, 'edge-extension/manifest.json': '{"name": "my extension"}',
                        'edge-extension/background.js': 'chrome.runtime.connectNative("com.example.host");',
                        '_internal/base_library.zip': 'mine', bi.PAYLOAD_MANIFEST: 'Source\\notes.txt\r\nmy video.mkv\r\n'})
    before = tree(install)
    assert payload_probe(install) == 'entries-before=1 ran'
    assert tree(install) == before


def test_the_folder_check_tells_empty_from_in_use(tmp_path, payload_probe):
    empty = tmp_path / 'empty'
    empty.mkdir()
    assert payload_probe(empty) == 'entries-before=0 ran'
    assert payload_probe(tmp_path / 'absent') == 'entries-before=0 ran'
    hidden = tmp_path / 'hidden'
    make_tree(hidden, {'.config': 'x'})
    assert payload_probe(hidden) == 'entries-before=1 ran'


def test_first_install_into_a_folder_in_use_asks_first():
    assert re.search(r'^DirExistsWarning=no\r?$', ISS, re.M)
    check = pascal('NextButtonClick')
    assert 'if CurPageID <> wpSelectDir then' in check and 'FolderHasEntries(Dir)' in check
    assert 'MB_YESNO or MB_DEFBUTTON2, IDYES) = IDYES' in check        # default No; silent installs go ahead
    assert 'WizardForm.PrevAppDir' in check                              # never on an upgrade in place


# --- The local player: shortcuts and the optional per-user "Open with" ---

PROGID = 'LuxAcris.LocalPlayer.Video'
COMMAND = 'ValueData: """{app}\\LuxAcris.exe"" ""%1"""'


def iss_extensions():
    match = re.search(r'^#define LocalExts "([^"]+)"\r?$', ISS, re.M)
    assert match, 'installer/luxacris.iss must define LocalExts once'
    return match[1].split()


def fields(line):
    return dict((m[1], m[2]) for m in re.finditer(r'(\w+): ("(?:[^"]|"")*"|[^;]*)', line))


def pascal(name):
    """Body of a [Code] procedure/function, up to the next routine."""
    match = re.search(rf'^(?:procedure|function) {name}\b.*?(?=^(?:procedure|function) |^#|\Z)', ISS, re.M | re.S)
    assert match, name
    return match[0]


def test_iss_local_extensions_are_the_player_association_list():
    from luxacris.local_media import ASSOCIATED_EXTENSIONS
    extensions = iss_extensions()
    assert len(extensions) == len(set(extensions))
    assert sorted(extensions) == sorted(ASSOCIATED_EXTENSIONS)
    assert all(re.fullmatch(r'\.[a-z0-9]+', ext) for ext in extensions)
    assert '.ts' not in extensions and '.y4m' not in extensions
    # [Code] removes exactly what [Registry] wrote: both expand the one list.
    assert len(re.findall(r'^#define LocalExts ', ISS, re.M)) == 1
    assert "LocalExts = '{#LocalExts}';" in ISS
    assert re.search(r'^#for \{LocalRest; .*\} LocalExtension\r?$', ISS, re.M)


def test_iss_adds_the_local_player_shortcuts_and_keeps_the_youtube_ones():
    icons = section('Icons')
    for line in (r'Name: "{group}\{#YouTubeTitle}"; Filename: "{app}\LuxAcris-Browser.exe"; WorkingDir: "{app}"; AppUserModelID: "LuxAcris.BrowserPlayer"',
                 r'Name: "{group}\Browser setup"; Filename: "{app}\LuxAcris-Browser.exe"; Parameters: "--extension-setup"; WorkingDir: "{app}"',
                 r'Name: "{autodesktop}\{#YouTubeTitle}"; Filename: "{app}\LuxAcris-Browser.exe"; Tasks: desktop; WorkingDir: "{app}"; AppUserModelID: "LuxAcris.BrowserPlayer"'):
        assert line in icons
    local = [fields(line) for line in icons if 'LuxAcris.exe' in line]
    assert {entry['Name'] for entry in local} == {r'"{group}\{#LocalTitle}"', r'"{autodesktop}\{#LocalTitle}"'}
    for entry in local:
        assert entry['AppUserModelID'] == '"LuxAcris.LocalPlayer"'
        assert entry['Filename'] == r'"{app}\LuxAcris.exe"'
        assert ('Tasks' in entry) == ('autodesktop' in entry['Name'])
        assert entry.get('Tasks', 'desktoplocal') == 'desktoplocal'
    # The YouTube player's shortcuts carry its own ID (luxacris.app_identity); Browser setup none,
    # so no two shortcuts share an ID.
    from luxacris import app_identity
    youtube = [fields(line) for line in icons if 'LuxAcris-Browser.exe' in line]
    assert {entry['Name']: entry.get('AppUserModelID') for entry in youtube} == {
        r'"{group}\{#YouTubeTitle}"': f'"{app_identity.PLAYER_APP_ID}"', r'"{group}\Browser setup"': None,
        r'"{autodesktop}\{#YouTubeTitle}"': f'"{app_identity.PLAYER_APP_ID}"'}
    assert (app_identity.LOCAL_APP_ID, app_identity.PLAYER_APP_ID) == ('LuxAcris.LocalPlayer', 'LuxAcris.BrowserPlayer')


def test_iss_open_with_task_is_optional_and_on_by_default():
    tasks = {fields(line)['Name']: fields(line) for line in section('Tasks')}
    assert list(tasks)[:2] == ['"edge"', '"chrome"']
    openwith = tasks['"openwith"']
    assert 'Flags' not in openwith  # checked by default
    assert '"Open with"' in openwith['Description'].replace('""', '"')
    assert 'default apps are not changed' in openwith['Description']
    assert tasks['"desktoplocal"']['Flags'] == 'unchecked'
    assert tasks['"desktop"']['Flags'] == 'unchecked'
    assert re.search(r'^ChangesAssociations=yes\r?$', ISS, re.M)


def test_iss_open_with_registry_is_per_user_and_never_changes_defaults():
    registry = [line for line in section('Registry') if not line.lstrip().startswith('#')]
    local = [fields(line) for line in registry if 'Tasks: openwith' in line]
    assert local
    for entry in local:
        assert entry['Root'] == 'HKCU'
        subkey = entry['Subkey'].strip('"')
        assert 'UserChoice' not in subkey
        # Never a .ext key's default value: that would change the default app.
        assert not (re.fullmatch(r'Software\\Classes\\(\.[a-z0-9]+|\{#Ext\})', subkey) and entry.get('ValueName') == '""')
    assert 'uninsdelete' not in '\n'.join(registry)
    by_key = {(e['Subkey'].strip('"'), e['ValueName'].strip('"')): e for e in local}
    progid = 'Software\\Classes\\' + IDS['LocalProgId']
    assert by_key[(progid, '')]['ValueData'] == '"Video (Lux Acris)"'
    assert by_key[(progid + r'\DefaultIcon', '')]['ValueData'] == r'"{app}\LuxAcris.exe,0"'
    for key in (progid + r'\shell\open\command', r'Software\Classes\Applications\LuxAcris.exe\shell\open\command'):
        assert f'ValueData: {by_key[(key, "")]["ValueData"]}' == COMMAND
    assert by_key[(r'Software\Classes\Applications\LuxAcris.exe', 'FriendlyAppName')]['ValueData'] == '"{#LocalTitle}"'
    capabilities = r'Software\LuxAcris\LocalPlayerCapabilities'
    assert {'ApplicationName', 'ApplicationDescription'} <= {name for key, name in by_key if key == capabilities}
    assert by_key[(r'Software\RegisteredApplications', 'Lux Acris')]['ValueData'] == f'"{capabilities}"'
    assert by_key[(capabilities, 'ApplicationName')]['ValueData'] == '"{#LocalTitle}"'
    # The settings key of the player is never an installer registration.
    assert not any(key.rstrip('\\').endswith(r'Software\LuxAcris\LocalPlayer') for key, _ in by_key)
    extension = by_key[(r'Software\Classes\{#Ext}\OpenWithProgids', IDS['LocalProgId'])]
    # ValueType: none would create only the key; an empty string is the marker value.
    assert extension['ValueType'] == 'string' and extension['ValueData'] == '""'
    assert by_key[(r'Software\Classes\Applications\LuxAcris.exe\SupportedTypes', '{#Ext}')]['ValueData'] == '""'
    assert by_key[(capabilities + r'\FileAssociations', '{#Ext}')]['ValueData'] == f'"{IDS["LocalProgId"]}"'
    assert f'#define LocalProgId "{PROGID}"' in ISS


def check_expanded_open_with(text):
    """The compiler's view: one entry per extension, exactly the player's list."""
    from luxacris.local_media import ASSOCIATED_EXTENSIONS
    registry = [line for line in text.splitlines() if line.startswith('Root:') and 'Tasks: openwith' in line]
    found = {}
    for line in registry:
        entry = fields(line)
        assert entry['Root'] == 'HKCU' and 'uninsdelete' not in line and 'UserChoice' not in line
        subkey, name = entry['Subkey'].strip('"'), entry['ValueName'].strip('"')
        assert not (re.fullmatch(r'Software\\Classes\\\.[a-z0-9]+', subkey) and name == ''), line
        if match := re.fullmatch(r'Software\\Classes\\(\.[a-z0-9]+)\\OpenWithProgids', subkey):
            assert name == PROGID and entry['ValueType'] == 'string' and entry['ValueData'] == '""', line
            found.setdefault('openwith', []).append(match[1])
        elif subkey.endswith(r'\SupportedTypes'):
            found.setdefault('supported', []).append(name)
        elif subkey.endswith(r'\FileAssociations'):
            assert entry['ValueData'] == f'"{PROGID}"', line
            found.setdefault('capabilities', []).append(name)
    assert set(found) == {'openwith', 'supported', 'capabilities'}
    for names in found.values():
        assert sorted(names) == sorted(ASSOCIATED_EXTENSIONS)
    constant = re.search(r"^\s*LocalExts = '([^']*)';", text, re.M)
    assert constant and sorted(constant[1].split()) == sorted(ASSOCIATED_EXTENSIONS)


def test_iss_removes_only_its_own_open_with_registration():
    starts = pascal('StartsOwnLocalPlayer')
    assert r"Key + '\shell\open\command'" in starts
    assert r"""Pos(Lowercase('"' + ExpandConstant('{app}\') + LocalLauncher + '"'), Lowercase(Command)) = 1""" in starts
    assert "LocalLauncher = '{#LocalExe}';" in ISS and IDS['LocalExe'] == 'LuxAcris.exe'
    owns = pascal('OwnsFileAssociations')
    # The ProgID decides; once it is gone, the Applications entry does.
    assert re.search(r"if RegKeyExists\(HKCU, 'Software\\Classes\\' \+ LocalProgId\) then\s+"
                     r"Result := StartsOwnLocalPlayer\('Software\\Classes\\' \+ LocalProgId\)\s+else\s+"
                     r"Result := StartsOwnLocalPlayer\(LocalApplicationKey\);", owns)
    remove = pascal('RemoveOwnFileAssociations')
    assert re.search(r'if not OwnsFileAssociations then\s+Exit;', remove)
    assert "Rest := LocalExts + ' ';" in remove and 'Retired' not in ISS
    # Explorer learns about the removal even after Setup's own final notification.
    assert re.search(r"procedure SHChangeNotify\(EventId: Integer; Flags: Cardinal; Item1, Item2: Integer\);\s+"
                     r"external 'SHChangeNotify@shell32\.dll stdcall';", ISS)
    assert 'SHCNE_ASSOCCHANGED = $08000000;' in ISS and 'SHCNF_IDLIST = 0;' in ISS
    assert remove.rstrip().endswith('SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, 0, 0);\nend;')
    for call in ("RegDeleteValue(HKCU, Key, LocalProgId)", "RegDeleteKeyIfEmpty(HKCU, Key)",
                 r"RegDeleteKeyIfEmpty(HKCU, 'Software\Classes\' + Ext)",
                 "RegDeleteKeyIncludingSubkeys(HKCU, LocalCapabilitiesKey)",
                 "RegDeleteKeyIncludingSubkeys(HKCU, LocalApplicationKey)",
                 r"RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\' + LocalProgId)"):
        assert call in remove, call
    # RegisteredApplications is shared: only our own value, and only if it points to us.
    assert re.search(r"CompareText\(Value, LocalCapabilitiesKey\) = 0 then\s+RegDeleteValue\(HKCU, "
                     r"'Software\\RegisteredApplications', LocalRegisteredName\)", remove)
    assert remove.rindex('LocalProgId)') > remove.index('LocalApplicationKey)')  # the ownership mark goes last
    assert "LocalCapabilitiesKey = '{#CapabilitiesKey}';" in ISS
    assert IDS['CapabilitiesKey'] == 'Software\\LuxAcris\\LocalPlayerCapabilities'
    assert re.search(r"if not WizardIsTaskSelected\('openwith'\) then\s+RemoveOwnFileAssociations;",
                     pascal('CurStepChanged'))
    uninstall = pascal('CurUninstallStepChanged')
    assert uninstall.index('RemoveOwnFileAssociations;') > uninstall.index('if not StopPlayer')


def test_iss_folder_entry_plays_a_folder_and_removes_only_its_own():
    """The folder entry: "Play with Lux Acris" on a folder's right-click menu, a per-user verb key of its
    own (an optional task, on by default), whose command opens the folder in the local player; removed
    by [Code] only where it starts this installation's player, when the task is left unselected on an
    upgrade and on uninstall; never a flag (tests here never register anything)."""
    tasks = {fields(line)['Name']: fields(line) for line in section('Tasks')}
    entry = tasks['"folderentry"']
    assert 'Flags' not in entry and entry['GroupDescription'] == '"Local files:"'
    assert '"Play with"' in entry['Description'].replace('""', '"') and 'Explorer' in entry['Description']
    verb = r'Software\Classes\Directory\shell\LuxAcris.LocalPlayer.Play'
    assert f'#define LocalFolderVerb "{verb}"' in ISS and IDS['LocalFolderVerb'] == verb
    registry = [fields(line) for line in section('Registry') if 'Tasks: folderentry' in line]
    by_key = {(e['Subkey'].strip('"'), e['ValueName'].strip('"')): e for e in registry}
    assert set(by_key) == {(verb, ''), (verb, 'Icon'), (verb, 'MultiSelectModel'), (verb + r'\command', '')}
    assert all(e['Root'] == 'HKCU' and 'Flags' not in e for e in registry)
    assert by_key[(verb, '')]['ValueData'] == '"Play with {#LocalTitle}"'
    # As the file type's DefaultIcon: unquoted (the shell reads the location up to the last comma).
    assert by_key[(verb, 'Icon')]['ValueData'] == r'"{app}\LuxAcris.exe,0"'
    assert by_key[(verb, 'MultiSelectModel')]['ValueData'] == '"Single"'     # one folder at a time
    assert 'ValueData: ' + by_key[(verb + r'\command', '')]['ValueData'] == COMMAND
    remove = pascal('RemoveOwnFolderEntry')
    assert r"RegQueryStringValue(HKCU, LocalFolderVerbKey + '\command', '', Command)" in remove
    assert r"""Pos(Lowercase('"' + ExpandConstant('{app}\') + LocalLauncher + '"'), Lowercase(Command)) = 1""" in remove
    assert 'RegDeleteKeyIncludingSubkeys(HKCU, LocalFolderVerbKey);' in remove
    assert "LocalFolderVerbKey = '{#LocalFolderVerb}';" in ISS
    assert re.search(r"if not WizardIsTaskSelected\('folderentry'\) then\s+RemoveOwnFolderEntry;",
                     pascal('CurStepChanged'))
    uninstall = pascal('CurUninstallStepChanged')
    assert uninstall.index('RemoveOwnFolderEntry;') > uninstall.index('if not StopPlayer')
    # The player opens a folder it is given as its playlist (local_app.open_path → local_queue).
    from luxacris import local_app
    assert 'a folder' in local_app.LocalPlayerWindow.open_path.__doc__


def test_iss_registers_one_default_apps_name():
    """The Default Apps entry is the one value RegisteredName under Software\\RegisteredApplications,
    removed only when it points at our capabilities key (the key is shared); no other name is looked at."""
    assert IDS['RegisteredName'] == 'Lux Acris' and "LocalRegisteredName = '{#RegisteredName}';" in ISS
    registered = [line for line in section('Registry') if r'Subkey: "Software\RegisteredApplications"' in line]
    assert registered == [r'Root: HKCU; Subkey: "Software\RegisteredApplications"; ValueType: string; '
                          r'ValueName: "Lux Acris"; ValueData: "Software\LuxAcris\LocalPlayerCapabilities"; Tasks: openwith']
    assert ISS.count("'Software\\RegisteredApplications'") == 2      # the query and the delete in RemoveOwnFileAssociations
    assert 'RemoveRegisteredName' not in ISS


def check_expanded_names(text):
    """The compiler's view of the names: Lux Acris everywhere a user sees one."""
    for line in ('AppName=Lux Acris', 'AppVerName=Lux Acris 1.2.3', 'DefaultGroupName=Lux Acris',
                 'AppPublisher=Lux Acris', r'DefaultDirName={localappdata}\Programs\Lux Acris',
                 'OutputBaseFilename=LuxAcris-Setup-1.2.3-x64', 'ValueData: "Play with Lux Acris"',
                 r'Name: "{group}\Lux Acris for the browser"', r'Name: "{group}\Lux Acris"',
                 r'ValueName: "Lux Acris"; ValueData: "Software\LuxAcris\LocalPlayerCapabilities"',
                 'WizardImageFile=', 'WizardSmallImageFile='):
        assert line in text, line


def test_installer_builds_and_signs_the_local_launcher():
    script = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
    assert ("build(bundle / 'LuxAcris.exe', ROOT / 'scripts/app_launcher.cs', defines=('LOCAL_PLAYER',),\n"
            "          icon=icons['LuxAcris.exe'], version=launcher_version('LuxAcris.exe', version))") in script
    assert ("build(bundle / 'LuxAcris-Browser.exe', ROOT / 'scripts/app_launcher.cs', icon=icons['LuxAcris-Browser.exe'],\n"
            "          version=launcher_version('LuxAcris-Browser.exe', version))") in script
    assert "icons = write_icons(ROOT / 'build/icons')" in script
    assert "build(bundle / HOST_EXE, version=host_version(version))" in script
    assert set(bi.SIGNED) == {'luxacris-core.exe', 'native-host.exe', 'LuxAcris-Browser.exe', 'LuxAcris.exe'}
    assert 'for name in SIGNED:' in script
    # Rebuilt from source by every build, like the other launchers.
    assert 'LuxAcris.exe' not in bi.FROZEN_CORE


def test_development_entry_points_for_the_local_player():
    import tomllib
    with open(ROOT / 'pyproject.toml', 'rb') as file:
        scripts = tomllib.load(file)['project']['gui-scripts']
    assert scripts == {'luxacris-browser': 'luxacris.app:main', 'luxacris': 'luxacris.local_app:main'}
    command = (ROOT / 'LuxAcris.cmd').read_text(encoding='utf-8')
    assert 'start "" ".venv\\Scripts\\pythonw.exe" -m luxacris --local %*' in command
    # The caller's folder is recorded before moving to the checkout (relative paths).
    assert command.index('set "LUXACRIS_LAUNCH_CWD=%CD%"') < command.index('cd /d "%~dp0"')
    assert command.index('setlocal') < command.index('set "LUXACRIS_LAUNCH_CWD')


def fake_checkout(root):
    for path, text in (('scripts/frozen_entry.py', 'entry'), ('luxacris/app.py', 'app'),
                       ('luxacris/shaders/a.glsl', 'shader'), ('luxacris/__pycache__/app.cpython-312.pyc', 'x')):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


def test_core_inputs_follow_every_frozen_source(tmp_path):
    fake_checkout(tmp_path)
    first = bi.core_inputs(tmp_path, packages=())
    (tmp_path / 'luxacris/__pycache__/app.cpython-312.pyc').write_text('rebuilt')
    assert bi.core_inputs(tmp_path, packages=()) == first  # caches do not count
    (tmp_path / 'luxacris/local_app.py').write_text('new mode')
    second = bi.core_inputs(tmp_path, packages=())
    assert second != first
    (tmp_path / 'scripts/frozen_entry.py').write_text("entry with '--local'")
    third = bi.core_inputs(tmp_path, packages=())
    assert third != second
    # The freeze's hooks (what Qt leaves out) count too.
    hook = tmp_path / 'installer/pyinstaller-hooks/hook-PySide6.QtGui.py'
    hook.parent.mkdir(parents=True)
    hook.write_text('binaries = []')
    assert bi.core_inputs(tmp_path, packages=()) != third
    assert bi.core_inputs(tmp_path, packages=('pytest',)) != bi.core_inputs(tmp_path, packages=())


def test_skip_freeze_requires_the_same_core_inputs():
    bi.reusable_core({'version': '1.0', 'core_inputs': 'abc'}, '1.0', 'abc')
    with pytest.raises(SystemExit, match='version 0.9'):
        bi.reusable_core({'version': '0.9', 'core_inputs': 'abc'}, '1.0', 'abc')
    # A core frozen before this check (no record) or from other sources is rebuilt.
    for frozen in ({'version': '1.0'}, {'version': '1.0', 'core_inputs': 'old'}):
        with pytest.raises(SystemExit, match='without --skip-freeze'):
            bi.reusable_core(frozen, '1.0', 'abc')
    script = (ROOT / 'scripts/build_installer.py').read_text(encoding='utf-8')
    assert "json.dumps({**source, 'core_inputs': inputs}" in script
    assert 'reusable_core(frozen, version, inputs)' in script


def installer_check():
    sys.path.insert(0, str(ROOT / 'scripts'))
    try:
        import check_installer
    finally:
        sys.path.remove(str(ROOT / 'scripts'))
    return check_installer


@pytest.mark.skipif(os.name != 'nt', reason='Windows error modes')
def test_check_installer_turns_the_system_error_boxes_off_first(monkeypatch):
    """Before anything else, for itself and every process it starts (the installer, launchers, core, mpv)."""
    import ctypes
    check_installer = installer_check()

    class First(Exception):
        pass

    def quiet():
        raise First
    with monkeypatch.context() as m:
        m.setattr(check_installer, 'quiet_system_errors', quiet)
        m.setattr(sys, 'argv', ['check_installer.py'])     # no installer named: argparse would exit
        with pytest.raises(First):
            check_installer.main()
    kernel32 = ctypes.WinDLL('kernel32')
    before = check_installer.quiet_system_errors()
    try:
        assert kernel32.GetErrorMode() & 0x8003 == 0x8003
    finally:
        kernel32.SetErrorMode(before)


def test_check_installer_runs_the_check_modes_with_their_stderr_in_the_failure():
    from luxacris.package_check import WATCHDOG_S
    check_installer = installer_check()
    done = check_installer.unattended([sys.executable, '-c', 'print("fine")'], timeout=60)
    assert done.stdout.strip() == 'fine'
    with pytest.raises(AssertionError, match='core said no'):
        check_installer.unattended([sys.executable, '-c', 'import sys; sys.stderr.write("core said no"); sys.exit(3)'],
                                   timeout=60)
    assert check_installer.PACKAGE_CHECK_TIMEOUT > WATCHDOG_S, 'the check ends itself first, with its report'


def test_check_installer_puts_a_failed_checks_report_in_the_failure(tmp_path):
    check_installer = installer_check()
    report = tmp_path / 'installed-report.json'
    report.write_text('{"ok": false, "error": "Missing calibration clips"}', encoding='utf-8')
    with pytest.raises(AssertionError, match='Missing calibration clips'):
        check_installer.unattended([sys.executable, '-c', 'import sys; sys.exit(1)'], report=report, timeout=60)
    with pytest.raises(AssertionError, match=r'None\)'):
        check_installer.unattended([sys.executable, '-c', 'import sys; sys.exit(1)'], report=tmp_path / 'none.json',
                                   timeout=60)


def test_check_installer_keeps_every_player_it_starts_on_its_own_markers_and_logs(tmp_path):
    """The display and HDR markers (the local launcher restores a mode or HDR from a stale one), the logs, Fit
    to this GPU's cache and TEMP are the QA folder's, for every process it starts: set in its environment
    before the first install. LOCALAPPDATA stays (the Updates folder is kept and put back by path)."""
    check_installer = installer_check()
    env = check_installer.qa_environment(tmp_path, {'PATH': 'p', 'LUXACRIS_LOG_DIR': 'theirs', 'TEMP': 'theirs',
                                                    'LOCALAPPDATA': 'theirs'})
    assert env == {'PATH': 'p', 'LUXACRIS_DISPLAY_MARKER': str(tmp_path / 'display-restore.json'),
                   'LUXACRIS_HDR_MARKER': str(tmp_path / 'hdr-restore.json'), 'LUXACRIS_LOG_DIR': str(tmp_path / 'logs'),
                   'LUXACRIS_OVERLAY_LOG': str(tmp_path / 'logs' / 'overlay.log'),
                   'LUXACRIS_GPU_FIT_CACHE': str(tmp_path / 'gpu-fit.json'), 'TEMP': str(tmp_path / 'temp'),
                   'TMP': str(tmp_path / 'temp'), 'LOCALAPPDATA': 'theirs',
                   'LUXACRIS_TEST_SETTINGS_DIR': str(tmp_path / 'settings')}
    assert (tmp_path / 'temp').is_dir()
    settings = Path(env['LUXACRIS_TEST_SETTINGS_DIR'])
    (settings / 'Picture.ini').write_text('[General]\nimported=true\n', encoding='utf-8')
    again = check_installer.qa_environment(tmp_path)
    assert list(Path(again['LUXACRIS_TEST_SETTINGS_DIR']).iterdir()) == []
    source = (ROOT / 'scripts/check_installer.py').read_text(encoding='utf-8')
    main = source[source.index('def main():'):]
    assert main.index('os.environ.update(qa_environment(QA))') < main.index("install('install.log')")
    assert main.index('os.environ.update(qa_environment(QA))') < main.index('clean = {**os.environ')


# --- check_installer's upgrade and uninstall steps, with fakes: nothing is installed ---

def test_installed_player_probe_uses_its_own_stores_even_on_first_launch(tmp_path):
    from luxacris import app_ids, settings_check
    account = tmp_path / 'account'
    account.mkdir()
    for scope in (app_ids.BROWSER_SCOPE, app_ids.LOCAL_SCOPE):
        store = settings_check.ini_store(account / (scope[1] + '.ini'))
        store.setValue('motion', 'smooth')
        store.sync()
    original = {p.name: p.read_bytes() for p in account.iterdir()}
    env = installer_check().qa_environment(tmp_path / 'qa')
    # Stand in for the account even if the child accidentally requests native settings.
    child = """
import sys
from pathlib import Path
from luxacris import app_ids, settings_check as sc
account, expected = map(Path, sys.argv[1:])
sc.QtCore.QSettings = lambda org, scope: sc.ini_store(account / (scope + '.ini'))
window = sc.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
assert not window.contains('motion') and window.picture.contains('imported')
for scope in (app_ids.LOCAL_SCOPE, app_ids.BROWSER_SCOPE, app_ids.PICTURE_SCOPE,
              app_ids.PRESETS_SCOPE, app_ids.YOUR_SHADERS_SCOPE, app_ids.MAINTENANCE_SCOPE):
    store = sc.open_store(scope)
    store.setValue('probe', True)
    store.sync()
    assert Path(store.fileName()).parent == expected
"""
    subprocess.run([sys.executable, '-c', child, str(account), str(tmp_path / 'qa/settings')],
                   env=env, check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    assert {p.name: p.read_bytes() for p in account.iterdir()} == original


def test_check_installer_reads_the_manifest_names_the_installer_uses():
    check_installer = installer_check()
    assert check_installer.MANIFEST == bi.PAYLOAD_MANIFEST
    assert check_installer.MANIFEST_HEADER == bi.MANIFEST_HEADER


def test_check_installer_lists_the_dropped_files_as_the_earlier_install_would_have(tmp_path):
    """The added lines keep the build's format: its header, UTF-8 with a BOM, Windows separators, CRLF."""
    check_installer = installer_check()
    make_tree(tmp_path, {'LuxAcris-Browser.exe': 'x', '_internal/a.dll': 'x'})
    listed = bi.write_manifest(tmp_path)
    check_installer.list_as_installed(tmp_path, check_installer.DROPPED)
    raw = (tmp_path / bi.PAYLOAD_MANIFEST).read_bytes()
    assert raw.startswith(b'\xef\xbb\xbf') and raw.endswith(b'\r\n') and b'\n' not in raw.replace(b'\r\n', b'')
    lines = raw[3:].decode('utf-8').split('\r\n')
    dropped = [name.replace('/', '\\') for name in check_installer.DROPPED]
    assert lines == [bi.MANIFEST_HEADER, *listed, *dropped, '']
    assert check_installer.installed_manifest(tmp_path) == [*listed, *dropped]


def test_check_installer_refuses_a_manifest_without_its_header(tmp_path):
    check_installer = installer_check()
    (tmp_path / bi.PAYLOAD_MANIFEST).write_text('_internal\\a.dll\r\n', encoding='utf-8-sig')
    with pytest.raises(AssertionError, match='header'):
        check_installer.list_as_installed(tmp_path, check_installer.DROPPED)


def test_the_checks_upgrade_removes_the_listed_dropped_files_and_keeps_the_users(tmp_path, payload_probe):
    """What check_installer plants before its upgrade, through the real clean-up (installer/payload.iss)."""
    check_installer = installer_check()
    install = tmp_path / 'Installed Lux Acris – test'
    make_tree(install, {'LuxAcris-Browser.exe': 'x', '_internal/a.dll': 'x', 'edge-extension/manifest.json': '{}'})
    bi.write_manifest(install)
    check_installer.plant(install, check_installer.DROPPED)
    check_installer.list_as_installed(install, check_installer.DROPPED)
    check_installer.plant(install, [check_installer.USERS_OWN], check_installer.USERS_TEXT)
    assert payload_probe(install) == 'entries-before=1 ran'
    # Every listed file and the dropped files' own folder are gone; the user's file, and so its folder, stay.
    assert tree(install) == ['_internal/', check_installer.USERS_OWN, bi.PAYLOAD_MANIFEST]
    assert (install / check_installer.USERS_OWN).read_text(encoding='utf-8') == check_installer.USERS_TEXT


def test_check_installer_compares_the_installed_files_with_their_list(tmp_path):
    check_installer = installer_check()
    make_tree(tmp_path, {'LuxAcris-Browser.exe': 'x', '_internal/A.dll': 'x', 'Licenses/Ünï.txt': 'x'})
    bi.write_manifest(tmp_path)
    make_tree(tmp_path, {'unins000.exe': 'x', 'unins000.dat': 'x'})        # Inno's own: never listed
    assert check_installer.manifest_mismatch(tmp_path) == ([], [])
    (tmp_path / '_internal/A.dll').rename(tmp_path / '_internal/a.dll')     # any case, as Windows
    assert check_installer.manifest_mismatch(tmp_path) == ([], [])
    make_tree(tmp_path, {'_internal/extra.dll': 'x'})
    (tmp_path / 'LuxAcris-Browser.exe').unlink()
    assert check_installer.manifest_mismatch(tmp_path) == (['_internal/extra.dll'], ['LuxAcris-Browser.exe'])


def test_check_installer_removes_only_what_it_planted_before_uninstalling(tmp_path):
    check_installer = installer_check()
    assert check_installer.remove_planted(tmp_path / 'absent') == []
    check_installer.plant(tmp_path, [*check_installer.DROPPED, check_installer.USERS_OWN])
    make_tree(tmp_path, {'_internal/a.dll': 'x', 'edge-extension/manifest.json': '{}'})
    assert check_installer.remove_planted(tmp_path) == [*check_installer.DROPPED, check_installer.USERS_OWN]
    assert check_installer.entries(tmp_path) == ['_internal', '_internal/a.dll', 'edge-extension',
                                                 'edge-extension/manifest.json']
    # The dropped files' folder stays when it holds anything else, which the end then names.
    check_installer.plant(tmp_path, [f'{check_installer.DROPPED_FOLDER}/other.txt'])
    assert check_installer.remove_planted(tmp_path) == []
    assert f'{check_installer.DROPPED_FOLDER}/other.txt' in check_installer.entries(tmp_path)
    assert check_installer.entries(tmp_path / 'absent') == []


def test_check_installer_waits_for_the_uninstallers_second_phase():
    """Inno's first phase returns while its copy in TEMP (_unins.tmp) still removes the folder."""
    check_installer = installer_check()
    now, slept = [0.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds
    phase = [Path(r'C:\qa\temp\is-1-uninstall.tmp\_unins.tmp')]
    states = iter([phase, phase, phase, []])
    assert check_installer.wait_for_uninstaller('qa', running=lambda _: next(states), clock=lambda: now[0],
                                                sleep=sleep) == []
    assert len(slept) == 3
    # Still running at the time limit: named, and the wait ends.
    now[0], slept[:] = 0.0, []
    assert check_installer.wait_for_uninstaller('qa', timeout=1, running=lambda _: phase, clock=lambda: now[0],
                                                sleep=sleep) == phase
    assert 1 <= now[0] < 1.5
    # Nothing running: no wait at all.
    assert check_installer.wait_for_uninstaller('qa', running=lambda _: [], clock=lambda: now[0],
                                                sleep=pytest.fail) == []


def test_check_installer_finds_the_processes_running_from_a_folder(tmp_path):
    check_installer = installer_check()
    temp = tmp_path / 'temp'
    inside = temp / 'is-1-uninstall.tmp' / '_unins.tmp'
    images = [inside, Path(str(inside).upper()), tmp_path / 'other' / '_unins.tmp', tmp_path / 'temp2' / 'x.exe']
    assert check_installer.processes_in(temp, images=lambda: images) == images[:2]


@pytest.mark.skipif(os.name != 'nt', reason='Windows processes')
def test_check_installer_lists_the_running_processes_executables():
    check_installer = installer_check()
    own = check_installer._image(check_installer._kernel32(), os.getpid())
    assert own is not None and own.is_file()
    assert own in check_installer.process_images()
    assert own in check_installer.processes_in(own.parent)


def test_check_installer_starts_only_into_an_empty_install_folder(tmp_path, monkeypatch):
    """A file an earlier check left would be named at the end of every later one: it stops first."""
    import types
    check_installer = installer_check()

    def no_key(*_):
        raise FileNotFoundError
    target = tmp_path / 'Installed Lux Acris – test'
    make_tree(target, {'unins000.exe': 'x', '_internal/stale-qa.dll': 'x'})
    monkeypatch.setattr(check_installer, 'QA', tmp_path)
    monkeypatch.setattr(check_installer, 'TARGET', target)
    monkeypatch.setattr(check_installer, 'quiet_system_errors', lambda: 0)
    monkeypatch.setattr(check_installer, 'winreg', types.SimpleNamespace(OpenKey=no_key, HKEY_CURRENT_USER=0))
    monkeypatch.setattr(sys, 'argv', ['check_installer.py', str(tmp_path / 'setup.exe')])
    with pytest.raises(RuntimeError, match=r'still holds 3 files and folders .*_internal, _internal/stale-qa.dll'):
        check_installer.main()
    assert sorted(path.name for path in tmp_path.iterdir()) == [target.name]
    # An empty one is removed before the first install: Inno removes at the uninstall only a folder Setup made.
    shutil.rmtree(target)
    target.mkdir()

    class Started(Exception):
        pass

    def started(qa):
        raise Started
    monkeypatch.setattr(check_installer, 'qa_environment', started)    # the step after: nothing changed yet
    with pytest.raises(Started):
        check_installer.main()
    assert not target.exists()
    check_installer.clear_install_folder(target)                       # none: nothing to do
    assert not target.exists()


def test_check_installer_ends_with_the_uninstall_then_every_restore_and_the_report():
    source = (ROOT / 'scripts/check_installer.py').read_text(encoding='utf-8')
    main = source[source.index('def main():'):]
    end = main[main.rindex('    finally:'):]
    assert 'finish(report, lambda report: uninstall_qa(TARGET, QA / ' in end
    assert "[('updates', restore_updates)]" in end
    assert "(QA / 'installer-report.json').write_text" in end
    # The developer's update cache, left over from a stopped check or after this one, is put back file by file.
    start = main[:main.index('    def install(')]
    for part in (start, end):
        assert part.count('put_back(updates_backup, updates)') == 1 and 'copytree(updates_backup' not in part


def _qa_install(root, check_installer):
    target = root / 'Installed Lux Acris – test'
    make_tree(target, {'unins000.exe': 'x', 'unins000.dat': 'x', '_internal/a.dll': 'x'})
    check_installer.plant(target, [check_installer.USERS_OWN])
    return target


def test_check_installer_uninstalls_after_removing_its_own_files_and_waits_for_the_end(tmp_path):
    check_installer = installer_check()
    target = _qa_install(tmp_path, check_installer)
    calls = []

    def run(command, timeout):
        assert not (target / check_installer.USERS_OWN).exists(), 'planted files go first'
        calls.append(command)
        shutil.rmtree(target)                   # the second phase's work, done by the time the wait ends
        return subprocess.CompletedProcess(command, 0)
    report = {}
    assert check_installer.uninstall_qa(target, tmp_path / 'temp', tmp_path / 'uninstall.log', report, run=run,
                                        wait=lambda temp: calls.append(temp) or [])
    assert calls == [[str(target / 'unins000.exe'), '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
                      f'/LOG={tmp_path / "uninstall.log"}'], tmp_path / 'temp']
    assert report == {'uninstall_errors': [], 'planted_removed_before_uninstall': [check_installer.USERS_OWN],
                      'uninstall_exit': 0, 'still_running_from_temp': [], 'left_after_uninstall': [],
                      'uninstalled': True}


def test_check_installer_records_an_uninstaller_that_runs_out_of_time(tmp_path):
    check_installer = installer_check()
    target = _qa_install(tmp_path, check_installer)
    waited = []

    def run(command, timeout):
        raise subprocess.TimeoutExpired(command, timeout)
    report = {}
    assert not check_installer.uninstall_qa(target, tmp_path / 'temp', tmp_path / 'uninstall.log', report, run=run,
                                            wait=lambda temp: waited.append(temp) or [])
    assert report['uninstall_exit'] == 'timeout' and report['uninstalled'] is False and waited
    assert report['left_after_uninstall'] == ['_internal', '_internal/a.dll', 'unins000.dat', 'unins000.exe']


def test_check_installer_records_a_failed_step_and_goes_on(tmp_path):
    check_installer = installer_check()
    target = _qa_install(tmp_path, check_installer)

    def wait(temp):
        raise OSError(5, 'Access is denied')
    report = {}
    assert not check_installer.uninstall_qa(target, tmp_path / 'temp', tmp_path / 'uninstall.log', report,
                                            run=lambda command, timeout: subprocess.CompletedProcess(command, 0),
                                            wait=wait)
    assert report['uninstall_errors'] == ["waiting for the processes from TEMP: OSError(5, 'Access is denied')"]
    assert report['still_running_from_temp'] is None and report['uninstall_exit'] == 0
    assert report['left_after_uninstall'] and report['uninstalled'] is False


def test_check_installer_waits_for_what_runs_from_temp_with_nothing_to_uninstall(tmp_path):
    """A Setup that a timed-out install left running: waited for, named, and not uninstalled."""
    check_installer = installer_check()
    orphan = tmp_path / 'temp' / 'is-1.tmp' / 'LuxAcris-Setup.tmp'
    report = {}
    assert not check_installer.uninstall_qa(tmp_path / 'absent', tmp_path / 'temp', tmp_path / 'uninstall.log',
                                            report, run=pytest.fail, wait=lambda temp: [orphan])
    assert report['still_running_from_temp'] == [str(orphan)] and 'uninstall_exit' not in report
    assert report['left_after_uninstall'] == [] and report['uninstalled'] is False


def test_check_installer_requires_the_install_folder_gone(tmp_path):
    check_installer = installer_check()
    target = tmp_path / 'Installed Lux Acris – test'
    target.mkdir()
    report = {}
    assert not check_installer.uninstall_qa(target, tmp_path / 'temp', tmp_path / 'uninstall.log', report,
                                            run=pytest.fail, wait=lambda temp: [])
    assert report['left_after_uninstall'] == [] and report['uninstalled'] is False


def test_check_installer_restores_and_reports_whatever_failed_before():
    check_installer = installer_check()
    done = []

    def failing(name):
        def action(*_):
            done.append(name)
            raise RuntimeError(name)
        return action
    report = {'ok': False}
    check_installer.finish(report, failing('uninstall'), failing('snapshots'),
                           [('settings', failing('settings')), ('updates', lambda: done.append('updates'))],
                           lambda report: done.append(('written', dict(report))))
    assert done[:4] == ['uninstall', 'snapshots', 'settings', 'updates']
    errors = ["uninstall: RuntimeError('uninstall')", "snapshots: RuntimeError('snapshots')",
              "settings: RuntimeError('settings')"]
    assert done[4] == ('written', {'ok': False, 'end_errors': errors})


def _held(path):
    """`path` opened as a running program holds it: others may read it, never write, rename or delete it."""
    import _winapi
    return _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 1, 0, _winapi.OPEN_EXISTING, 0, 0)  # FILE_SHARE_READ


def test_check_installer_puts_the_update_cache_back_around_files_in_use(tmp_path):
    """A Lux Acris running during the check holds its yt-dlp and Deno open, so neither the uninstaller nor the
    restore can delete them: the developer's update cache is put back file by file. What the check added goes,
    what it removed or changed comes back with its time, and a held file that matches the copy stays; the copy
    is then deleted."""
    import _winapi
    check_installer = installer_check()
    backup, live = tmp_path / 'updates-backup', tmp_path / 'Updates'
    cache = {'state.json': '{"active": 1}', 'update.lock': '1', '2026.10.26/yt-dlp.exe': 'yt-dlp',
             'deno/2.9.7/deno.exe': 'deno', 'release/state.json': '{}', 'release/update.lock': '1'}
    make_tree(backup, {**cache, 'swap1': 'a file', 'swap2/inner': 'in a folder'})
    os.utime(backup / 'state.json', (1e9, 1e9))
    # After the uninstall: only the held programs are left, and the check's own player added a download; a file
    # where the copy has a folder, and the other way round.
    make_tree(live, {'2026.10.26/yt-dlp.exe': 'yt-dlp', 'deno/2.9.7/deno.exe': 'deno', 'release/state.json': '[]',
                     '2026.11.01/yt-dlp.exe': 'new', 'mpv/b.123.partial/mpv.exe': 'part', 'swap1/x': 'x',
                     'swap2': 'a file'})
    then = (backup / 'release/state.json').stat()
    os.utime(live / 'release/state.json', ns=(then.st_atime_ns, then.st_mtime_ns))   # same size and time: by content
    expected = tree(backup)
    held = [_held(live / '2026.10.26/yt-dlp.exe'), _held(live / 'deno/2.9.7/deno.exe')]
    try:
        with pytest.raises(OSError):
            (live / '2026.10.26/yt-dlp.exe').unlink()                   # what stopped the copy back before
        check_installer.put_back(backup, live)
    finally:
        for handle in held:
            _winapi.CloseHandle(handle)
    assert tree(live) == expected
    assert {name: (live / name).read_text(encoding='utf-8') for name in cache} == cache
    assert (live / 'state.json').stat().st_mtime == 1e9
    assert not backup.exists() and sorted(p.name for p in tmp_path.iterdir()) == ['Updates']


def test_check_installer_puts_the_update_cache_back_where_the_uninstall_removed_its_folders(tmp_path):
    """Nothing held: the uninstaller removed Updates and the LuxAcris folder above it; both come back."""
    check_installer = installer_check()
    backup, live = tmp_path / 'updates-backup', tmp_path / 'LuxAcris' / 'Updates'
    make_tree(backup, {'state.json': 'state', '2026.10.26/yt-dlp.exe': 'yt-dlp'})
    expected = tree(backup)
    check_installer.put_back(backup, live)
    assert tree(live) == expected and not backup.exists()


def test_check_installer_removes_a_link_in_the_cache_and_nothing_it_points_to(tmp_path):
    """A junction in the cache is removed as itself: the folder it points to keeps every file, nothing of the copy
    is written into it, and where the copy has a folder of that name a real folder is put back. A cache that is
    itself a link is refused, nothing changed."""
    import _winapi
    check_installer = installer_check()
    backup, live = tmp_path / 'updates-backup', tmp_path / 'Updates'
    make_tree(backup, {'state.json': 'state', 'linked2/old.txt': 'old'})
    make_tree(tmp_path / 'outside', {'keep-me.txt': 'mine', 'sub/also.txt': 'mine'})
    make_tree(tmp_path / 'outside2', {'keep-me.txt': 'mine'})
    _winapi.CreateJunction(str(tmp_path / 'outside'), str(live))
    with pytest.raises(OSError, match='is a link'):
        check_installer.put_back(backup, live)
    assert tree(tmp_path / 'outside') == ['keep-me.txt', 'sub/', 'sub/also.txt'] and backup.is_dir()
    live.rmdir()
    live.mkdir()
    _winapi.CreateJunction(str(tmp_path / 'outside'), str(live / 'linked'))
    _winapi.CreateJunction(str(tmp_path / 'outside2'), str(live / 'linked2'))
    expected = tree(backup)
    removing = Path.rmdir

    def rmdir(path):
        if path == live / 'linked2':
            raise PermissionError(5, 'Access is denied', str(path))
        removing(path)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, 'rmdir', rmdir)
        with pytest.raises(OSError, match=r'\?\): linked2$'):         # a link that stays is never written through
            check_installer.put_back(backup, live)
    assert tree(tmp_path / 'outside2') == ['keep-me.txt'] and backup.is_dir()
    check_installer.put_back(backup, live)
    assert tree(live) == expected and not check_installer._link(live / 'linked2')
    assert tree(tmp_path / 'outside') == ['keep-me.txt', 'sub/', 'sub/also.txt']
    assert tree(tmp_path / 'outside2') == ['keep-me.txt']


def test_check_installer_removes_a_symbolic_link_in_the_cache_and_nothing_it_points_to(tmp_path):
    """A symbolic link in the cache, to a file or to a folder, is removed as itself: what it points to keeps its
    text, nothing of the copy is written through it, and the copy's file or folder of that name is put back."""
    check_installer = installer_check()
    backup, live = tmp_path / 'updates-backup', tmp_path / 'Updates'
    make_tree(backup, {'state.json': 'state', 'release/state.json': '{}'})
    make_tree(tmp_path / 'outside', {'f.txt': 'mine'})
    make_tree(tmp_path / 'outside3', {'state.json': 'mine'})
    live.mkdir()
    try:                                # symbolic links: developer mode or the privilege
        os.symlink(tmp_path / 'outside' / 'f.txt', live / 'state.json')
        os.symlink(tmp_path / 'outside3', live / 'release', target_is_directory=True)
    except OSError as error:
        pytest.skip(f'no symbolic links here: {error}')
    expected = tree(backup)
    unlinking = Path.unlink

    def unlink(path, *args, **kwargs):
        if path == live / 'state.json':
            raise PermissionError(5, 'Access is denied', str(path))
        unlinking(path, *args, **kwargs)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, 'unlink', unlink)
        with pytest.raises(OSError, match=r'\?\): state\.json$'):    # a link that stays is never written through
            check_installer.put_back(backup, live)
    assert (tmp_path / 'outside' / 'f.txt').read_text(encoding='utf-8') == 'mine' and backup.is_dir()
    check_installer.put_back(backup, live)
    assert tree(live) == expected and not any(check_installer._link(live / name) for name in ('state.json', 'release'))
    assert (live / 'state.json').read_text(encoding='utf-8') == 'state'
    assert tree(tmp_path / 'outside') == ['f.txt'] and tree(tmp_path / 'outside3') == ['state.json']
    assert (tmp_path / 'outside' / 'f.txt').read_text(encoding='utf-8') == 'mine'
    assert (tmp_path / 'outside3' / 'state.json').read_text(encoding='utf-8') == 'mine'


def test_check_installer_names_what_it_cannot_put_back_and_keeps_the_copy(tmp_path, monkeypatch):
    """A held file that differs from the copy, or one the check added that cannot go, is named; so is a held file
    where the copy has a folder (nothing is put under it), a held file in a folder where the copy has a file
    (nothing is copied into that folder), and a folder of the copy that cannot be read. Every other file is put
    back, and the copy stays for the next check, which puts it back first."""
    import _winapi
    check_installer = installer_check()
    backup, live = tmp_path / 'updates-backup', tmp_path / 'Updates'
    make_tree(backup, {'state.json': 'state', '2026.10.26/yt-dlp.exe': 'yt-dlp', 'x/y/z': 'z', 'w': 'w',
                       'unreadable/f': 'f', 'sealed/f': 'f', 'denied/f': 'f'})
    make_tree(live, {'2026.10.26/yt-dlp.exe': 'changed', '2026.11.01/yt-dlp.exe': 'new', 'x': 'held', 'w/held': 'h',
                     'sealed/f': 'f', 'sealed/added': 'a'})
    held = [_held(live / name) for name in ('2026.10.26/yt-dlp.exe', '2026.11.01/yt-dlp.exe', 'x', 'w/held')]
    listing, making = os.scandir, Path.mkdir

    def scandir(path='.'):              # a folder of the copy, and one of the cache, that cannot be read
        if Path(path) in (backup / 'unreadable', live / 'sealed'):
            raise PermissionError(13, 'Access is denied', str(path))
        return listing(path)

    def mkdir(path, *args, **kwargs):   # a folder that cannot be made
        if path == live / 'denied':
            raise PermissionError(5, 'Access is denied', str(path))
        return making(path, *args, **kwargs)
    monkeypatch.setattr(os, 'scandir', scandir)
    monkeypatch.setattr(Path, 'mkdir', mkdir)
    try:
        with pytest.raises(OSError, match='a file in use') as failed:
            check_installer.put_back(backup, live)
    finally:
        for handle in held:
            _winapi.CloseHandle(handle)
        monkeypatch.undo()
    named = str(failed.value).split('?): ', 1)[1].split(', ')
    assert sorted(named) == ['2026.10.26/yt-dlp.exe', '2026.11.01', '2026.11.01/yt-dlp.exe', 'denied', 'sealed',
                             'unreadable', 'w', 'w/held', 'x'], failed.value
    assert (live / 'state.json').read_text(encoding='utf-8') == 'state' and not (live / 'w' / 'w').exists()
    assert backup.is_dir()
    check_installer.put_back(backup, live)                               # released: the next check restores it
    assert tree(live) == ['2026.10.26/', '2026.10.26/yt-dlp.exe', 'denied/', 'denied/f', 'sealed/', 'sealed/f',
                          'state.json', 'unreadable/', 'unreadable/f', 'w', 'x/', 'x/y/', 'x/y/z'] and not backup.exists()
    assert (live / '2026.10.26/yt-dlp.exe').read_text(encoding='utf-8') == 'yt-dlp'


def test_check_installer_never_fails_in_place_of_its_own_failure_when_the_report_cannot_be_written(capsys):
    check_installer = installer_check()
    report = {'ok': False}

    def write(report):
        raise OSError(28, 'No space left on device')
    check_installer.finish(report, lambda report: report.update(uninstalled=True), dict, [], write)
    assert report['end_errors'] == ["report: OSError(28, 'No space left on device')"]
    assert json.loads(capsys.readouterr().err) == report
