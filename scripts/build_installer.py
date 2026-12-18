# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Build a self-contained Windows x64 installer from verified local runtimes.

Prerequisites (INSTALLER.md, "Build"), all checked before the long freeze step:
- setup.ps1 and pip install -e .[build] (the pinned PyInstaller);
- Inno Setup 6.7.3 (.tools/inno/ISCC.exe, or --iscc);
- the player's own mpv build in .tools/mpv-patched (installer/mpv-patches/build-mpv.sh; INSTALLER.md,
  "The player's mpv build"), matching installer/mpv-patches/SHA256SUMS;
- the runtime archive holding that build's mpv source archive (scripts/archive_runtime.py mpv-patched;
  LUXACRIS_RUNTIME_ARCHIVE, MPV_SOURCE below), shipped in Source/.
Run: .venv/Scripts/python.exe scripts/build_installer.py
Never copy a development venv into the distribution.
"""
import argparse
import base64
import hashlib
from importlib import metadata
import json
import os
import platform
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import string
import subprocess
import sys
import time
import tomllib
import zipfile

from app_icon import SIZES as ICON_SIZES, write_icons, write_wizard_images
from archive_runtime import archive_root
from build_native_host import build
import exe_resources
import extension_package
import extension_licences
from luxacris import firefox_release
from luxacris.app_ids import FIREFOX_ADDON_ID
from luxacris.brand import BRAND, HOST_DESCRIPTION, LOCAL_PLAYER_NAME, PLAYER_NAME
from luxacris.icons import MDI6

ROOT = Path(__file__).resolve().parent.parent
# Runtimes the installer ships: mpv only, built here (below). The notice and license texts below name
# these exact builds, so a different local runtime must fail the build rather than ship under the
# wrong provenance. Update the pins, notice and license URLs together.
# The player ships no yt-dlp and no JavaScript runtime for it (Deno, yt-dlp-ejs): the user's own
# copy, or one the player downloads when the user asks. setup.ps1 still
# installs them in a development checkout, for its tests.
# mpv is the player's own build: mpv at MPV_COMMIT, the revision of shinchiro's
# mpv-winbuild-cmake 20260928, with the patches of installer/mpv-patches (mpv's, libplacebo's and
# FFmpeg's), on that build's libplacebo and FFmpeg revisions, libbluray 1.5.1, libdvdread 7.1.1 and MSYS2's other libraries, built by
# installer/mpv-patches/build-mpv.sh into .tools/mpv-patched (INSTALLER.md, "The player's mpv build"). It
# ships as .tools/mpv. Its files are pinned by installer/mpv-patches/SHA256SUMS (every file of the folder),
# whose own SHA-256 is the digest its luxacris-install.json records.
MPV_RELEASE, MPV_COMMIT = '20261227', 'e470f8986e'
MPV_PATCHES = ROOT / 'installer/mpv-patches'
# The Python, Qt and QtAwesome the licence texts below are pinned for: a build with others stops
# (check_licensed_versions). Update these, LICENSES and QTAWESOME_FONTS together.
PYTHON_VERSION, QT_VERSION, QTAWESOME_VERSION = '3.12.10', '6.11.2', '1.4.2'


def pinned_files(sums):
    """{file: SHA-256} of a SHA256SUMS file (sha256sum's text format)."""
    files = {}
    for line in sums.read_text(encoding='utf-8').splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            files[name.lstrip('*')] = digest
    return files


RUNTIMES = {
    'mpv': dict(release=MPV_RELEASE, folder='mpv-patched',
                digest='sha256:' + hashlib.sha256((MPV_PATCHES / 'SHA256SUMS').read_bytes()).hexdigest(),
                files=pinned_files(MPV_PATCHES / 'SHA256SUMS')),
}
# What a build must never ship (shipped_ytdlp): yt-dlp (its exe, its folder, its Python package and
# EJS scripts) and Deno, by a path part's lower-case name.
NOT_SHIPPED = ('yt-dlp', 'yt-dlp.exe', 'yt_dlp', 'yt_dlp_ejs', 'deno', 'deno.exe')
NOT_SHIPPED_PREFIXES = ('yt_dlp-', 'yt_dlp_ejs-', 'yt-dlp-ejs')
# Python's compiled caches (a __pycache__ folder, .pyc and .pyo files) hold the paths of the machine that
# compiled them. The frozen core keeps its modules inside its own archives; a loose cache anywhere in the
# bundle stops the build (compiled_caches). A distribution's licence files are those of its .dist-info folder
# (licence_files), never code or a compiled cache (CODE_SUFFIXES): packaging's licenses/ package is a module.
COMPILED_CACHE = '__pycache__'
COMPILED_SUFFIXES = ('.pyc', '.pyo')
CODE_SUFFIXES = ('.py', '.pyi', '.pyd', '.so', '.dll', '.exe', *COMPILED_SUFFIXES)
# A .dist-info file named for a licence, a copying text, a notice, the authors or a copyright (licence_files).
LICENCE_NAME = re.compile(r'(?i)licen[cs]e|copying|notice|authors|copyright')
# Qt Virtual Keyboard (GPL-3.0-only, not under the LGPL; the player never uses it) stays out of the
# freeze: installer/pyinstaller-hooks (HOOKS_DIR, --additional-hooks-dir) replaces PyInstaller's
# QtGui hook with one that leaves its plugin out, and with it Qt6VirtualKeyboard.dll and the Qt
# Quick, Qml and OpenGL DLLs only it pulls in. The same hook leaves out Qt PDF's image format plugin
# (qpdf.dll, and with it Qt6Pdf.dll), and the PySide6 hook there Mesa's software OpenGL
# (opengl32sw.dll): the player reads no PDF and makes no OpenGL context. The hooks there replace
# PyInstaller 6.22.3's own: a build with another PyInstaller than pyproject.toml's pin stops
# (check_licensed_versions). A build holding any of their files stops (left_out): a path part whose
# lower-case name holds VIRTUAL_KEYBOARD (Qt6VirtualKeyboard*.dll, qtvirtualkeyboardplugin.dll,
# qml/QtQuick/VirtualKeyboard), or a file named in UNUSED_QT_FILES or starting with UNUSED_QT_PREFIX
# (Qt6Pdf.dll, Qt6PdfWidgets.dll, Qt6PdfQuick.dll).
HOOKS_DIR = ROOT / 'installer/pyinstaller-hooks'
VIRTUAL_KEYBOARD = 'virtualkeyboard'
UNUSED_QT_FILES = ('qpdf.dll', 'opengl32sw.dll')
UNUSED_QT_PREFIX = 'qt6pdf'
# Third-party licence texts, kept in the repository byte for byte as downloaded (never edited):
# installer/licenses/SOURCES.json names each file's source URL and SHA-256, and a file kept
# elsewhere in the repository by its path (Material Design Icons' licence, beside the extension's
# icons). The build copies them, with no network, and stops on a changed byte. They cover mpv,
# PyInstaller, Python's incorporated libraries, Qt's LGPL, the Apache License and QtAwesome's fonts
# (docs/dev/third-party.md), each at the version shipped. Inno Setup's text comes from its own
# folder: its uninstaller stays in the install folder. A text made by a script from pinned sources
# ("made": Qt's third-party attributions, scripts/qt_third_party.py; the licence terms of the Microsoft
# Visual C++ 2015 - 2022 Runtime, scripts/microsoft_runtime_terms.py) is pinned by its SHA-256 the same way.
LICENCE_DIR = ROOT / 'installer/licenses'
LICENCE_SOURCES = LICENCE_DIR / 'SOURCES.json'


def vendored_licences():
    """{name in Licenses/: (repository path, source URL, SHA-256)} from SOURCES.json."""
    files = json.loads(LICENCE_SOURCES.read_text(encoding='utf-8'))['files']
    return {name: (ROOT / entry.get('path', f'installer/licenses/{name}'), entry['url'], entry['sha256'])
            for name, entry in files.items()}


def made_licences():
    """{name in Licenses/: (repository path, the script that makes it, SHA-256)} from SOURCES.json's "made"."""
    made = json.loads(LICENCE_SOURCES.read_text(encoding='utf-8')).get('made', {})
    return {name: (LICENCE_DIR / name, entry['script'], entry['sha256']) for name, entry in made.items()}


LICENSES = vendored_licences()
MADE_LICENSES = made_licences()
INNO_LICENSE = ('license.txt', 'InnoSetup-license.txt')
# The icon fonts the build ships: only the one the player draws (luxacris/icons.py, MDI6), with its
# charmap: the build's qtawesome hook (HOOKS_DIR) takes those two in place of PyInstaller's, which
# takes all of QtAwesome's data. Its other eleven fonts stay out, and a build holding one stops
# (left_out). The notice credits each with the licence file that
# covers it; a QtAwesome without the font stops the build (check_licensed_versions).
QTAWESOME_FONTS = {MDI6[1]: 'Material Design Icons 6.9.96'}
QTAWESOME_CHARMAPS = {MDI6[1]: MDI6[2]}
# The app's own licences, shipped in Licenses/ beside the third-party texts (bundle name: source):
# the GPL, the NOTICE of the Apache-2.0 parts, and the other texts of LICENSES/ (the GPL's copies there,
# GPL-3.0-or-later and GPL-3.0-only, are LICENSE byte for byte; LicenseRef-Third-Party-Texts, and
# LGPL-2.1-or-later and GPL-2.0-or-later, the mpv patch's, name files of the source tree only, and mpv's own
# texts ship).
# Users read these names in the install folder (an upgrade removes the earlier install's own
# files by the list it wrote: installer/payload.iss).
OWN_LICENSES = {'LuxAcris-LICENSE.txt': 'LICENSE', 'LuxAcris-NOTICE.txt': 'NOTICE',
                'LuxAcris-Apache-2.0.txt': 'LICENSES/Apache-2.0.txt',
                'LuxAcris-CC-BY-4.0.txt': 'LICENSES/CC-BY-4.0.txt',
                'LuxAcris-Logo.txt': 'LICENSES/LicenseRef-LuxAcris-Logo.txt'}
# The application's source: every file of the commit the build is made from, as committed (git ls-tree and
# git cat-file), and nothing else: no untracked, ignored or linked file of the checkout (.venv, .tools,
# node_modules), no cache. The build stops on a tree that differs from that commit (source_commit): the core
# and the launchers are built from the working tree, and the zip is their source.
SOURCE_ARCHIVE = 'Source/LuxAcris-source.zip'
# The folders the bundle carries as files, written from the commit as SOURCE_ARCHIVE is (write_commit_folder):
# no untracked or git-ignored file of the working tree (a log, a cache, a key) gets in. The data the frozen core
# reads (PyInstaller's --add-data, staged in build/data), and the extension, beside the core.
DATA_FOLDERS = ('luxacris/shaders', 'luxacris/assets',
                'luxacris/calibration',             # the preparation screen's clips (prepare_screen.CALIBRATIONS)
                'luxacris/mpv_scripts',             # the scripts the player loads (gpu_api.GUARD_SCRIPT)
                'luxacris/rca/weights', 'luxacris/doubler/weights')
# The user guide the player shows (luxacris.about), at its repository paths beside the core's modules: the guide,
# its pages and images, the plugin pages and the root pages it links. INSTALLER.md and CONTRIBUTING.md stay out.
GUIDE_FILES = ('docs/user-guide.md', 'docs/user-guide', 'docs/plugins', 'PRIVACY.md', 'README.md', 'COMPATIBILITY.md',
               'docs/deck/slides')            # the README's pictures
EXTENSION_FOLDER = 'edge-extension'
# Never in the bundle's extension or the release's zip: what packs or signs an extension (a .crx's key) and any
# private key (key_files).
KEY_FILE = re.compile(r'\.(pem|key|crx|pfx|p12)$', re.IGNORECASE)
PRIVATE_KEY = b'PRIVATE' + b' KEY-----'           # a PEM key block's end (split: the secrets guard)
# The GPL written offer for the source of the GPL and LGPL parts (GPLv3 section 6, GPLv2 section 3),
# Licenses/LuxAcris-SOURCE-OFFER.txt: installer/source-offer.txt with the build's versions put in
# (source_offer). Its "[FILL IN: ...]" fields are the distributor's to fill in, in that file: a
# build with one left prints a warning and lists them in build-info.json (source_offer_unfilled).
SOURCE_OFFER = ('LuxAcris-SOURCE-OFFER.txt', ROOT / 'installer/source-offer.txt')
OFFER_FIELDS = ('version', 'qt_version', 'pyinstaller_version', 'mpv_commit', 'mpv_release', 'mpv_changed',
                'mpv_included')


class OfferTemplate(string.Template):
    """$name for the offer's own fields only (OFFER_FIELDS); any other "$" is text, kept as written."""
    idpattern = '(?:' + '|'.join(sorted(OFFER_FIELDS, key=len, reverse=True)) + r')(?![A-Za-z0-9_])'
    flags = 0
UNFILLED = re.compile(r'\[FILL IN: [^\]]*\]')
# The changed mpv's source, shipped in Source/ beside the application's source:
# {name in Source/: (path, relative to the repository or absolute; SHA-256)}: GitHub's archives of mpv at
# MPV_COMMIT and of libplacebo and FFmpeg at the build's revisions, as the runtime archive keeps them (scripts/archive_runtime.py
# mpv-patched; the build's corresponding-source.txt records them), and the patches to each. Each is pinned like the runtimes, and the offer says
# mpv.exe is changed and where its source is. The libraries' sources are the written offer's
# (docs/dev/third-party.md, "The corresponding source of mpv"). Empty: an unmodified mpv.
MPV_SOURCE_ARCHIVE = archive_root() / 'mpv-patched' / MPV_RELEASE / 'source'     # LUXACRIS_RUNTIME_ARCHIVE
MPV_SOURCE = {
    'mpv-e470f8986e7d544c7ccf526e987b9f869f0b5904.tar.gz': (
        str(MPV_SOURCE_ARCHIVE / 'mpv-e470f8986e7d544c7ccf526e987b9f869f0b5904.tar.gz'),
        'bf003177eb3f1b4976986715e860c9dbb7a7ef2c5bedaf9e2eb0cb37fadc5321'),
    '0001-vo_gpu_next-add-sub-ass-color-space.patch': (
        'installer/mpv-patches/0001-vo_gpu_next-add-sub-ass-color-space.patch',
        '868453da0d70756150ce68125d00add79c30137939490416afe3ac1de52456f8'),
    '0002-vo-list-up-to-128-passes-per-frame.patch': (
        'installer/mpv-patches/0002-vo-list-up-to-128-passes-per-frame.patch',
        '51e8b81ba3ea06929247839d53fd161cc08fa8a12ed5c02cace939a7fd9a286c'),
    '0003-vo_gpu_next-add-glsl-shaders-disabled.patch': (
        'installer/mpv-patches/0003-vo_gpu_next-add-glsl-shaders-disabled.patch',
        '6026423d650cc827bbdd25f55fd4663ff44ac0a4bcf8d622170dc693b836b59b'),
    '0004-vo_gpu_next-frame-parameters-for-hooks.patch': (
        'installer/mpv-patches/0004-vo_gpu_next-frame-parameters-for-hooks.patch',
        '356d89c49148c57d774ddaef79102d35421404850af9ee968fb86d73ac17da83'),
    '0005-vo_gpu_next-next-frame-for-hooks.patch': (
        'installer/mpv-patches/0005-vo_gpu_next-next-frame-for-hooks.patch',
        'e8d0a0594784a23a0003508127b7b116abaa23d1c9929bd4d5b6946c7ef936b6'),
    '0006-vo_gpu_next-screenshot-target-can-be-copied.patch': (
        'installer/mpv-patches/0006-vo_gpu_next-screenshot-target-can-be-copied.patch',
        '957dcca4780aacb79a98bdd990e823bac76581283794cc35145f2fa3d54effbe'),
    '0007-demux-dovi_split-el-packets-at-the-bl-positions.patch': (
        'installer/mpv-patches/0007-demux-dovi_split-el-packets-at-the-bl-positions.patch',
        '75c0ec75e2ce3e0deef7dcf2265e614ce41774f0618ded8a602bcaf1b8b4a5da'),
    '0008-vo_gpu_next-frames-ahead-for-hooks.patch': (
        'installer/mpv-patches/0008-vo_gpu_next-frames-ahead-for-hooks.patch',
        '804fad61431a9bd983f2e17fe8e55faa4e4f43a55e951876f41003db60032f68'),
    '0009-sd_lavc-pgs-palettes-with-the-video-s-matrix.patch': (
        'installer/mpv-patches/0009-sd_lavc-pgs-palettes-with-the-video-s-matrix.patch',
        '5ec4444f52ee131f29dd68f696e68d3afcef037c7daa26e35e4ebc4bce5f479a'),
    '0010-vo_gpu_next-image-subs-scale.patch': (
        'installer/mpv-patches/0010-vo_gpu_next-image-subs-scale.patch',
        '0775ba07f7cb2134ead181cc41e2fe537bd6ec9751b47b574f3c5b897637c511'),
    '0011-vo_gpu_next-frames-ahead-of-the-frames-ahead.patch': (
        'installer/mpv-patches/0011-vo_gpu_next-frames-ahead-of-the-frames-ahead.patch',
        'a2bd8275de5c5b74c8fbfe7e0edb7474a0373a17f389a9b0a05e7e93d060bdba'),
    '0012-vo_gpu_next-overlays-uploaded-only-when-they-change.patch': (
        'installer/mpv-patches/0012-vo_gpu_next-overlays-uploaded-only-when-they-change.patch',
        '591890442ab3358eb27092eeadf7f28e2a66aeec2dcd8bb76b3d0556cf8305ae'),
    '0013-vo-passes-read-without-waiting-for-the-vo.patch': (
        'installer/mpv-patches/0013-vo-passes-read-without-waiting-for-the-vo.patch',
        'dc751792a73dd53a8e65f315705ca0c2c8b4a0d0dc38ec229ca8e9572d13d4b2'),
    '0014-placebo-log-level-follows-mpv-s.patch': (
        'installer/mpv-patches/0014-placebo-log-level-follows-mpv-s.patch',
        '8f23ed96931a51979b027a40e6fc813efb9ab19504041c34a1b4958f6d03e3ab'),
    '0015-vo_gpu_next-next-frame-rendered-ahead.patch': (
        'installer/mpv-patches/0015-vo_gpu_next-next-frame-rendered-ahead.patch',
        'f073c9c570cfc42a3aae6929cccca0a322c84cb42e6d86458611d1959ac36f3b'),
    '0016-vo_gpu_next-hdr-offsets-and-trims.patch': (
        'installer/mpv-patches/0016-vo_gpu_next-hdr-offsets-and-trims.patch',
        '5f03309e494ebfe1a172f90760c5e532a198def64f313f117c963656591dde6d'),
    '0017-vo_gpu_next-hdr-remaining-levels.patch': (
        'installer/mpv-patches/0017-vo_gpu_next-hdr-remaining-levels.patch',
        '6276303a82fe899933eb76501402adde9f355e9a8ee77231d27165ca0db4963c'),
    '0018-player-hdr-scene-ahead.patch': (
        'installer/mpv-patches/0018-player-hdr-scene-ahead.patch',
        '4fd5faa346c836700197f6cc6f676f20f35ccfae7f959ecde080165aae4187a2'),
    '0019-vo_gpu_next-encoding-output.patch': (
        'installer/mpv-patches/0019-vo_gpu_next-encoding-output.patch',
        '7f47d5ba703c185b9af59ebd03a0c1de864ceccdb6b4e4b837db3dbdbe530c90'),
    '0020-player-set-options-in-one-renderer-update.patch': (
        'installer/mpv-patches/0020-player-set-options-in-one-renderer-update.patch',
        '978522bc67eaf9501017ec3619e9f8aeb27ad9a1031046cf34fb3d807d19f1f5'),
    '0023-player-screenshot-options-of-its-own.patch': (
        'installer/mpv-patches/0023-player-screenshot-options-of-its-own.patch',
        '874fd13ecc33db05675ae37727adf4745090817c061396d3b34e64d3d56c5415'),
    'libplacebo-c42968d8616a1d1c8ad5f4f1a8d6f5a9cb396e56.tar.gz': (
        str(MPV_SOURCE_ARCHIVE / 'libplacebo-c42968d8616a1d1c8ad5f4f1a8d6f5a9cb396e56.tar.gz'),
        '0b4bb07babd488eff24ec07c7e3714134fbc125c6212a38e4400e4a6aa9ed671'),
    'libplacebo-0001-shaders-colorspace-weight-frame-average-by-pixels.patch': (
        'installer/mpv-patches/libplacebo-0001-shaders-colorspace-weight-frame-average-by-pixels.patch',
        '45ce27d7a73f4b7ccf60c1ad6b78d4299979c24a90439c38361b77c9d0cf1b3e'),
    'libplacebo-0002-shaders-colorspace-keep-source-black-on-pq-target.patch': (
        'installer/mpv-patches/libplacebo-0002-shaders-colorspace-keep-source-black-on-pq-target.patch',
        '93063558917405eb61674ba94dc4a3d854ba3bfef6fd005b555346b20a187a75'),
    'libplacebo-0003-shaders-custom_mpv-transfer-helpers-only-when-used.patch': (
        'installer/mpv-patches/libplacebo-0003-shaders-custom_mpv-transfer-helpers-only-when-used.patch',
        '40a4f0eb131a96220b0438cbdb97a8cbcfacbe849ab50e307711d4a93f453fec'),
    'libplacebo-0004-d3d11-skip-timer-results-that-end-before-they-start.patch': (
        'installer/mpv-patches/libplacebo-0004-d3d11-skip-timer-results-that-end-before-they-start.patch',
        '74ece4eff0457d9f5f9b1eeaf68cda335e323ff490b3503c53f0ebdedc9e8175'),
    'libplacebo-0005-dovi-enhancement-layer-codes-as-full-range.patch': (
        'installer/mpv-patches/libplacebo-0005-dovi-enhancement-layer-codes-as-full-range.patch',
        'd2e76476dc293dca835be1a97fee2f9754144beb46ae3fefe2ede35e2551a9cd'),
    'libplacebo-0006-shaders-colorspace-static-peak-from-maxcll.patch': (
        'installer/mpv-patches/libplacebo-0006-shaders-colorspace-static-peak-from-maxcll.patch',
        '24f042baea5ba724a49c09376bb8dab8e1666469e3a42c20f3b5e8dd448f37e3'),
    'libplacebo-0007-renderer-hook-outputs-with-declared-components.patch': (
        'installer/mpv-patches/libplacebo-0007-renderer-hook-outputs-with-declared-components.patch',
        '7ea24763baa41ba67687c542b452430b67d21a5583ee3e24cc9d3200554780ed'),
    'libplacebo-0008-renderer-output-stages-in-32-bit-float.patch': (
        'installer/mpv-patches/libplacebo-0008-renderer-output-stages-in-32-bit-float.patch',
        'dbdfb3360d0027047ac0aa0f3d6f022bec24b830f5744bed7ee5f6f9da22ae42'),
    'libplacebo-0009-shaders-custom_mpv-frame-signature.patch': (
        'installer/mpv-patches/libplacebo-0009-shaders-custom_mpv-frame-signature.patch',
        '9d40b167b7a488a9af4fe23b4dd66efc20a5c75c20aec2fcec6909bfe5d8cc01'),
    'libplacebo-0010-shaders-colorspace-peak-smoothing-on-the-gpu.patch': (
        'installer/mpv-patches/libplacebo-0010-shaders-colorspace-peak-smoothing-on-the-gpu.patch',
        '34f4bf27a4b8ef52ec08b39ef927bbca88c71d9fa9623b9733ac91d1788f0354'),
    'libplacebo-0011-d3d11-buffer-poll.patch': (
        'installer/mpv-patches/libplacebo-0011-d3d11-buffer-poll.patch',
        '1028884e98480ca27f4eb58d7f22ea7d2ee46760418314d2eceda9f9a9beecb3'),
    'libplacebo-0012-shaders-custom_mpv-persist.patch': (
        'installer/mpv-patches/libplacebo-0012-shaders-custom_mpv-persist.patch',
        '6656de85ba547341e529b3a2b15fafcf4090840efa4174ce9270c4aebd044f3f'),
    'libplacebo-0013-shaders-custom_mpv-next-frame.patch': (
        'installer/mpv-patches/libplacebo-0013-shaders-custom_mpv-next-frame.patch',
        '0dc8d52ba50eaec23e422339cc64f14705edc062c285d79f0cf5a91ff6af012a'),
    'libplacebo-0014-renderer-overlays-blended-as-on-sdr.patch': (
        'installer/mpv-patches/libplacebo-0014-renderer-overlays-blended-as-on-sdr.patch',
        'ec83cc14cd8d0d90b3ad39a70ecdc7f46180a2afeabba33f5ee0218a8b270db7'),
    'libplacebo-0015-shaders-custom_mpv-frames-ahead.patch': (
        'installer/mpv-patches/libplacebo-0015-shaders-custom_mpv-frames-ahead.patch',
        'af0e6f55f008e81615704cae7593b259196acda93a89f2a66c4c5e26e646d07d'),
    'libplacebo-0016-renderer-frames-ahead-at-the-output-stage.patch': (
        'installer/mpv-patches/libplacebo-0016-renderer-frames-ahead-at-the-output-stage.patch',
        '64fcb9ccfd4e94713f9ffe674bd0a10a386223f8885db36dd15690aee4dbda55'),
    'libplacebo-0017-renderer-converted-hook-stage.patch': (
        'installer/mpv-patches/libplacebo-0017-renderer-converted-hook-stage.patch',
        'cd070ca924b89599d576829bc78f63af5749a02ceaaecafeb976532ca94f2933'),
    'libplacebo-0018-renderer-hook-stages-before-film-grain.patch': (
        'installer/mpv-patches/libplacebo-0018-renderer-hook-stages-before-film-grain.patch',
        'f7338651f7b698250c3cb549976f3dc6acf6278b658694bf910f9094685e1536'),
    'libplacebo-0019-renderer-dovi-composed-hook-stage.patch': (
        'installer/mpv-patches/libplacebo-0019-renderer-dovi-composed-hook-stage.patch',
        '29540cb28fe4d34d5e8f72e13caedb8aad0d5299e454c38f2cec668ad43222f0'),
    'libplacebo-0020-vulkan-swapchain-images-can-be-copied.patch': (
        'installer/mpv-patches/libplacebo-0020-vulkan-swapchain-images-can-be-copied.patch',
        'dee4cb5936e8cdb299a9af01e13c4ae915a12a688e6b5e03d94b2d99994f0adb'),
    'libplacebo-0021-renderer-frames-ahead-through-hooks.patch': (
        'installer/mpv-patches/libplacebo-0021-renderer-frames-ahead-through-hooks.patch',
        '014bd688240804df0c9aefb6601ff590da44ee54422184ea3646f8326e78deb9'),
    'libplacebo-0022-custom-persist-keeps-frames-ahead.patch': (
        'installer/mpv-patches/libplacebo-0022-custom-persist-keeps-frames-ahead.patch',
        '5711e0196137c44b805f992600193f9725c7aac916f76957090a4bb7e22d9439'),
    'libplacebo-0023-gpu-a-recording-gpu.patch': (
        'installer/mpv-patches/libplacebo-0023-gpu-a-recording-gpu.patch',
        '30ef2885c7bf5bc736e5b08bfec3aca5b5c81027a08b66b69efbeeb54bd2672b'),
    'libplacebo-0024-renderer-next-frame-rendered-ahead.patch': (
        'installer/mpv-patches/libplacebo-0024-renderer-next-frame-rendered-ahead.patch',
        '3785ac32f301062d3e10c7bf7464cd9618da60128ed5507e40ec8aab7b28582b'),
    'libplacebo-0025-dovi-offsets-and-trims.patch': (
        'installer/mpv-patches/libplacebo-0025-dovi-offsets-and-trims.patch',
        '47a7dad4c321646415cc7dc76ae9c190475322159e299a40168ad730a5f7573a'),
    'libplacebo-0026-dovi-remaining-levels.patch': (
        'installer/mpv-patches/libplacebo-0026-dovi-remaining-levels.patch',
        '11cc31d009068bd4ec8a54e1c13ce64ee9d74d46ca2085c77f3f6093a2c5ae63'),
    'libplacebo-0027-shaders-colorspace-trim-names-its-trims.patch': (
        'installer/mpv-patches/libplacebo-0027-shaders-colorspace-trim-names-its-trims.patch',
        '5366cfe5b79e6bf37fbb4e15bcec313d4c6d6ad4d29d515bd2c25e07692c27a5'),
    'libplacebo-0028-shaders-colorspace-surround-correction.patch': (
        'installer/mpv-patches/libplacebo-0028-shaders-colorspace-surround-correction.patch',
        'a8e2d19a55a9137946dade2ec3dcd4b980bc4fc62d1cdb5b35d820a4b78504c4'),
    'libplacebo-0029-shaders-colorspace-levels.patch': (
        'installer/mpv-patches/libplacebo-0029-shaders-colorspace-levels.patch',
        'af53c883f055ac06703ffd04db3d184d1734c17bd02b00ac9ed3d94dee36ee76'),
    'libplacebo-0030-renderer-keep-detected-peak.patch': (
        'installer/mpv-patches/libplacebo-0030-renderer-keep-detected-peak.patch',
        '9b974b1ea5f6422dcf47589ce0a746040890ba8cde85b3e05b542487a2f4ee0d'),
    'libplacebo-0031-dispatch-fragment-coordinate-for-dithering.patch': (
        'installer/mpv-patches/libplacebo-0031-dispatch-fragment-coordinate-for-dithering.patch',
        '3a514eaeeea12caa049c22009015d81a01046ca51723f64330b0910cbe4a0f03'),
    'ffmpeg-939c2c733b770fe68bfa955d05edf2834b0551f4.tar.gz': (
        str(MPV_SOURCE_ARCHIVE / 'ffmpeg-939c2c733b770fe68bfa955d05edf2834b0551f4.tar.gz'),
        '10350d85a8e1719cbc3db5ad50c3fef2aaae7f85af70a23f3326ab333f2b5716'),
    'ffmpeg-0001-h264-hwaccel-a-new-hardware-decoder-on-a-flush.patch': (
        'installer/mpv-patches/ffmpeg-0001-h264-hwaccel-a-new-hardware-decoder-on-a-flush.patch',
        'acf7e2d1b18d05c69e84a1f4fdb337d4e5955a4d999a78bb0ddf49998123db47'),
    'ffmpeg-0002-pgssubdec-palettes-with-the-video-s-matrix.patch': (
        'installer/mpv-patches/ffmpeg-0002-pgssubdec-palettes-with-the-video-s-matrix.patch',
        'b913cf8e6c43a950915efafc44f4c6f2b987d3f3564b3a047be450a0c7f2b134'),
    'ffmpeg-0003-d3d11va-submit-each-frame-s-decode-at-its-end.patch': (
        'installer/mpv-patches/ffmpeg-0003-d3d11va-submit-each-frame-s-decode-at-its-end.patch',
        '2fc15b9023f9223e7434664e416fc650decdfaba30acdbf7ed82727f71886ce5'),
    'ffmpeg-0004-amfenc-the-sizes-the-encoder-takes.patch': (
        'installer/mpv-patches/ffmpeg-0004-amfenc-the-sizes-the-encoder-takes.patch',
        '5379f16aa97943748945aec21bfb2f3cb74e474f8e775757f4678417cfd9d070'),
}
# Every file the installer copies, listed in the bundle, so the next upgrade removes exactly these
# and never a user's own files in the same folder. installer/payload.iss reads it: the same name
# and header (tests/test_installer_build.py).
PAYLOAD_MANIFEST = 'installed-files.txt'
MANIFEST_HEADER = '; Files Setup installed in this folder: the next upgrade removes these, and only these. Format 1'
# The frozen Python core; every other bundle entry is regenerated by each build,
# so files from earlier builds (old launchers, removed extension files) never ship.
FROZEN_CORE = ('luxacris-core.exe', '_internal')
# Every executable the build puts in the bundle root; all are signed with --sign-command.
SIGNED = ('luxacris-core.exe', 'native-host.exe', 'LuxAcris-Browser.exe', 'LuxAcris.exe')
# Only qtpy's optional compatibility shims import these (it loads
# QtDataVisualization at import time); the player renders through mpv, not Qt OpenGL.
UNUSED_MODULES = ('pytest', 'PySide6.QtDataVisualization', 'PySide6.QtOpenGL',
                  'PySide6.QtOpenGLWidgets', 'qtpy.QtDataVisualization',
                  # Never frozen into the core, even if a module imported them (NOT_SHIPPED).
                  'yt_dlp', 'yt_dlp_ejs')
# The executables that carry the Breakout icon (every ICON_SIZES image).
ICON_EXES = ('luxacris-core.exe', 'LuxAcris-Browser.exe', 'LuxAcris.exe')


def firefox_record(root, version, digest=None):
    from luxacris.browser_bridge import PROTOCOL
    published = json.loads((root / 'installer/firefox-releases.json').read_bytes())
    return firefox_release.select(published, version, PROTOCOL, digest)


def write_hosts(bundle, chromium_id):
    common = dict(name='com.luxacris.player', description=HOST_DESCRIPTION, path=HOST_EXE, type='stdio')
    for browser in ('edge', 'chrome', 'firefox'):
        allowed = ({'allowed_extensions': [FIREFOX_ADDON_ID]} if browser == 'firefox'
                   else {'allowed_origins': [f'chrome-extension://{chromium_id}/']})
        (bundle / f'{browser}-native-host.json').write_text(json.dumps({**common, **allowed}, indent=2), encoding='utf-8')


def core_version_strings(version):
    """luxacris-core.exe's version strings: the brand (docs/dev/names.md: publisher and product
    Lux Acris; the exe name stays internal) and the project version."""
    return {'CompanyName': BRAND, 'FileDescription': BRAND, 'FileVersion': version,
            'InternalName': 'luxacris-core', 'OriginalFilename': 'luxacris-core.exe',
            'ProductName': BRAND, 'ProductVersion': version}


# Each launcher's FileDescription is its player's name (docs/dev/names.md), shown by Task
# Manager for the launcher that stays the core's parent for the whole session.
LAUNCHER_NAMES = {'LuxAcris-Browser.exe': PLAYER_NAME, 'LuxAcris.exe': LOCAL_PLAYER_NAME}


def launcher_version(name, version):
    """scripts/build_native_host.py's version fields for a launcher."""
    return dict(title=LAUNCHER_NAMES[name], product=BRAND, company=BRAND, version=version)


def launcher_version_strings(name, version):
    """The version strings csc writes from launcher_version."""
    return {'CompanyName': BRAND, 'FileDescription': LAUNCHER_NAMES[name], 'FileVersion': version,
            'InternalName': name, 'OriginalFilename': name, 'ProductName': BRAND, 'ProductVersion': version}


# The browser connection's executable: its FileDescription is its manifests' description
# (docs/dev/names.md), which Task Manager shows while a browser runs it.
HOST_EXE = 'native-host.exe'


def host_version(version):
    """scripts/build_native_host.py's version fields for native-host.exe."""
    return dict(title=HOST_DESCRIPTION, product=BRAND, company=BRAND, version=version)


def host_version_strings(version):
    """The version strings csc writes from host_version."""
    return {'CompanyName': BRAND, 'FileDescription': HOST_DESCRIPTION, 'FileVersion': version,
            'InternalName': HOST_EXE, 'OriginalFilename': HOST_EXE, 'ProductName': BRAND, 'ProductVersion': version}


def version_tuple(version):
    return tuple(int(part) for part in version.split('.')) + (0,) * (4 - len(version.split('.')))


def core_version_file(version, path):
    """PyInstaller's --version-file (its VSVersionInfo text) for luxacris-core.exe."""
    numbers = version_tuple(version)
    strings = ',\n'.join(f'        StringStruct({key!r}, {value!r})'
                         for key, value in core_version_strings(version).items())
    text = f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
{strings}])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
'''
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def check_identity(bundle, version):
    """Stop the build unless luxacris-core.exe, both launchers and native-host.exe carry their
    version strings and every executable in ICON_EXES the Breakout icon at every size
    (scripts/exe_resources.py)."""
    problems = []
    numbers = version_tuple(version)
    expected = {'luxacris-core.exe': core_version_strings(version),
                **{name: launcher_version_strings(name, version) for name in LAUNCHER_NAMES},
                HOST_EXE: host_version_strings(version)}
    for name, fields in expected.items():
        strings = exe_resources.version_strings(bundle / name)
        if strings != fields:
            problems.append(f'{name} version strings {strings}, expected {fields}')
        fixed = exe_resources.fixed_version(bundle / name)
        if not fixed or fixed[0] != numbers:
            problems.append(f'{name} fixed file version is not {numbers}')
    for name in ICON_EXES:
        sizes = exe_resources.icon_sizes(bundle / name)
        if sizes != sorted(ICON_SIZES):
            problems.append(f'{name} icon sizes {sizes}, expected {sorted(ICON_SIZES)}')
    if problems:
        raise SystemExit('Executable identity check failed:\n  ' + '\n  '.join(problems))


def sha256(path):
    with open(path, 'rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def release_version(pyproject, manifest):
    """The single app version, valid for Windows version resources and Chromium."""
    version = pyproject['project']['version']
    parts = version.split('.')
    if not (1 <= len(parts) <= 4 and all(re.fullmatch(r'0|[1-9]\d{0,4}', p) and int(p) <= 65535 for p in parts)):
        raise SystemExit(f'Version {version!r} must be 1-4 dot-separated integers (0-65535).')
    if manifest.get('version') != version:
        raise SystemExit(f"Extension version {manifest.get('version')!r} must match the app version {version}.")
    return version


def extension_id(key):
    """Chromium's ID for an unpacked extension with this public key."""
    digest = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
    return ''.join(chr(ord('a') + int(char, 16)) for char in digest)


def verify_runtimes(tools):
    """Return the recorded provenance after checking every shipped runtime file."""
    info = {}
    for name, pin in RUNTIMES.items():
        folder = tools / pin.get('folder', name)
        try:
            provenance = json.loads((folder / 'luxacris-install.json').read_text(encoding='utf-8'))
        except FileNotFoundError:
            raise SystemExit(f'{folder} is missing; run setup.ps1 first (mpv: installer/mpv-patches/build-mpv.sh).') from None
        if provenance.get('release') != pin['release'] or provenance.get('digest') != pin['digest']:
            raise SystemExit(f"{folder} is {name} {provenance.get('release')}, not the pinned {pin['release']}. "
                             'Update RUNTIMES, the notice and license URLs together.')
        for file, digest in pin['files'].items():
            if not (folder / file).is_file() or sha256(folder / file) != digest:
                raise SystemExit(f"{folder / file} does not match the pinned {name} {pin['release']} build.")
        info[name] = provenance
    return info


def clean_bundle(bundle):
    """Remove everything a build regenerates; keep only the frozen core."""
    if not bundle.is_dir():
        return
    for entry in bundle.iterdir():
        if entry.name in FROZEN_CORE:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


# Distributions frozen into luxacris-core.exe besides the application package.
FROZEN_PACKAGES = ('PySide6', 'PySide6_Essentials', 'PySide6_Addons', 'shiboken6', 'QtAwesome', 'QtPy',
                   'packaging', 'pycryptodomex', 'pyinstaller')
# The frozen distributions whose own licence files ship in Licenses/<name>/ (PyInstaller's comes
# from LICENSES; packaging is QtPy's dependency, frozen with it).
LICENSED_PACKAGES = tuple(name for name in FROZEN_PACKAGES if name != 'pyinstaller')


def core_inputs(root=ROOT, packages=FROZEN_PACKAGES):
    """Digest of what the frozen core is built from: the entry point, the freeze's hooks, every
    application file (e.g. a new --local mode) and the Python/package versions."""
    digest = hashlib.sha256(sys.version.encode())
    for name in packages:
        try:
            version = metadata.version(name)
        except metadata.PackageNotFoundError:
            version = 'missing'
        digest.update(f'\0{name}={version}'.encode())
    files = [root / 'scripts/frozen_entry.py',
             # the freeze's own hooks (HOOKS_DIR): what they leave out changes the core
             *sorted((root / HOOKS_DIR.relative_to(ROOT)).glob('*.py')),
             *sorted(path for path in (root / 'luxacris').rglob('*')
                     if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc'),
             # the guide the core ships (GUIDE_FILES)
             *sorted(path for entry in GUIDE_FILES
                     for path in ([root / entry] if entry.endswith('.md') else (root / entry).rglob('*'))
                     if path.is_file())]
    for path in files:
        digest.update(b'\0' + path.relative_to(root).as_posix().encode() + b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def reusable_core(frozen, version, inputs):
    """Refuse --skip-freeze unless the frozen core matches the current sources."""
    if frozen['version'] != version:
        raise SystemExit(f"The frozen core is version {frozen['version']}, not {version}; build without --skip-freeze.")
    if frozen.get('core_inputs') != inputs:
        raise SystemExit('The frozen core was built from other application sources or packages '
                         '(for example without the local player); build without --skip-freeze.')


def _git(root, *command, **options):
    return subprocess.run(['git', '-C', str(root), *command], capture_output=True, check=True, **options).stdout


def source_commit(root=ROOT):
    """The commit a build is made from: HEAD, when the working tree is that commit. A change, staged or
    not, or a new file git does not ignore stops the build: the zip would not be the built files' source."""
    commit = _git(root, 'rev-parse', '--verify', 'HEAD^{commit}', text=True).strip()
    records = _git(root, 'status', '--porcelain=v1', '-z', '--untracked-files=normal', '--ignore-submodules=none'
                   ).decode('utf-8').split('\0')
    changes = []
    while records:
        record = records.pop(0)
        if record:
            changes.append(record)
            if 'R' in record[:2] or 'C' in record[:2]:     # a rename or copy: its old path follows
                changes[-1] += f' (from {records.pop(0)})'
    if changes:
        raise SystemExit(f'The working tree differs from commit {commit[:10]} ({len(changes)} changes, e.g. '
                         f'{changes[:5]}): commit or remove them first. {SOURCE_ARCHIVE} holds the commit\'s '
                         'files, the source of what the build compiles.')
    return commit


def tracked_files(root=ROOT, commit='HEAD'):
    """[(path, mode, blob)] of every file of `commit`, sorted by path. A link or a submodule stops the
    build: what it points to is not in the commit."""
    files = []
    for record in _git(root, 'ls-tree', '-r', '-z', '--full-tree', commit).split(b'\0'):
        if not record:
            continue
        meta, path = record.split(b'\t', 1)
        mode, kind, blob = meta.decode('ascii').split()
        path = path.decode('utf-8')
        if kind != 'blob' or mode not in ('100644', '100755'):
            raise SystemExit(f'{path} is a link or a submodule (mode {mode}) in {commit}; '
                             f'{SOURCE_ARCHIVE} holds files only.')
        files.append((path, mode, blob))
    return sorted(files)


def commit_files(root, commit, paths=None, prefix=None):
    """{path: (mode, bytes)} of the commit's files, sorted by path: those under `prefix` (every file when it
    is ''), or the `paths` named (one missing stops)."""
    paths = set(paths or ())
    files = [(path, mode, blob) for path, mode, blob in tracked_files(root, commit)
             if path in paths or (prefix is not None and path.startswith(prefix))]
    missing = paths - {path for path, _, _ in files}
    if missing:
        raise SystemExit(f'Commit {commit[:10]} lacks {sorted(missing)}.')
    data = _git(root, 'cat-file', '--batch', input=''.join(f'{blob}\n' for _, _, blob in files).encode('ascii'))
    out, offset = {}, 0
    for path, mode, blob in files:
        end = data.index(b'\n', offset)
        name, kind, size = data[offset:end].decode('ascii').split()
        if name != blob or kind != 'blob':
            raise SystemExit(f'git cat-file returned {name} {kind} for {path} ({blob}).')
        out[path] = (mode, data[end + 1:end + 1 + int(size)])
        offset = end + 2 + int(size)                 # the content and its newline
    return out


def extension_files(root, commit, browser):
    prefix = 'edge-extension/'
    entries = commit_files(root, commit, prefix=prefix)
    keys = key_files(entries)
    if keys:
        raise SystemExit(f'The extension folder holds a key or a packed extension: {keys}. The release never carries the private key. Remove it from the commit.')
    return extension_package.files_for(browser, {p.removeprefix(prefix): v for p, v in entries.items()})


def write_commit_folder(target, folder, root=ROOT, commit='HEAD'):
    """Write the files `commit` holds under `folder` (a repository path) to `target`, byte for byte as
    committed, and nothing of the working tree. Returns their paths relative to `folder`; an empty folder stops."""
    files = ({f'{folder}/{k}': v for k, v in extension_files(root, commit, 'chromium').items()}
             if folder == EXTENSION_FOLDER else commit_files(root, commit, prefix=f'{folder}/'))
    if not files:
        raise SystemExit(f'Commit {commit[:10]} has no files in {folder}/.')
    keys = key_files(files)
    if keys:
        raise SystemExit(f'{folder}/ holds a key or a packed extension: {keys}. Nothing ships one; remove it '
                         'from the commit.')
    names = []
    for path, (_, data) in files.items():
        names.append(path.removeprefix(f'{folder}/'))
        (Path(target) / names[-1]).parent.mkdir(parents=True, exist_ok=True)
        (Path(target) / names[-1]).write_bytes(data)
    return names


def write_extension_licences(target, root=ROOT, commit='HEAD', names=None):
    """The licence texts the extension carries in its folder (extension_licences.TEXTS) from `commit`, byte for
    byte as committed, into `target` (the extension's folder). names: the paths its own files take there (default:
    what `target` holds); a text that would replace one stops. Returns the texts' paths in the folder."""
    names = ([p.relative_to(target).as_posix() for p in Path(target).rglob('*') if p.is_file()] if names is None
             else names)
    clash = extension_licences.clashes(names)
    if clash:
        raise SystemExit(f'The extension has files of its own at {clash}, where its licence texts go '
                         '(scripts/extension_licences.py): rename them.')
    files = commit_files(root, commit, paths=set(extension_licences.TEXTS.values()))
    for name, path in extension_licences.TEXTS.items():
        (Path(target) / name).parent.mkdir(parents=True, exist_ok=True)
        (Path(target) / name).write_bytes(files[path][1])
    return list(extension_licences.TEXTS)


def write_guide(target, root=ROOT, commit='HEAD'):
    """Write GUIDE_FILES from `commit` under `target` at their repository paths, byte for byte as committed.
    Returns the paths; a file or folder the commit lacks stops."""
    files = {}
    for entry in GUIDE_FILES:
        found = (commit_files(root, commit, paths=[entry]) if entry.endswith('.md')
                 else commit_files(root, commit, prefix=f'{entry}/'))
        if not found:
            raise SystemExit(f'Commit {commit[:10]} has no files in {entry}/.')
        files.update(found)
    for path, (_, data) in files.items():
        (Path(target) / path).parent.mkdir(parents=True, exist_ok=True)
        (Path(target) / path).write_bytes(data)
    return sorted(files)


def guide_data(staged):
    """PyInstaller's --add-data arguments for the guide staged under `staged` (write_guide)."""
    return [arg for entry in GUIDE_FILES
            for arg in ('--add-data', f'{staged / entry};{Path(entry).parent.as_posix() if entry.endswith(".md") else entry}')]


def key_files(files):
    """The paths of {path: (mode, bytes)} that are a key or a packed extension, or hold a private key."""
    return [path for path, (_, data) in files.items() if KEY_FILE.search(path) or PRIVATE_KEY in data]


def write_source_archive(target, root=ROOT, commit='HEAD'):
    """Write SOURCE_ARCHIVE to `target`: every file of `commit` byte for byte as committed (so each keeps
    its SPDX lines), dated by the commit and named by it in the zip's comment; one commit gives one zip.
    Returns the paths."""
    commit = _git(root, 'rev-parse', '--verify', f'{commit}^{{commit}}', text=True).strip()
    files = commit_files(root, commit, prefix='')
    stamp = time.gmtime(int(_git(root, 'show', '-s', '--format=%ct', commit, text=True)))[:6]
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.comment = f'{BRAND} source, commit {commit}'.encode('ascii')
        for path, (mode, data) in files.items():
            entry = zipfile.ZipInfo(path, stamp)
            entry.create_system = 3                      # Unix, so the committed mode below is read
            entry.external_attr = int(mode, 8) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, data)
    return list(files)


def write_manifest(bundle):
    """List every bundle file (relative, Windows separators) for the next upgrade's clean-up.
    UTF-8 with a BOM, which Inno's LoadStringsFromFile reads for any file name."""
    files = sorted((str(PureWindowsPath(path.relative_to(bundle))) for path in bundle.rglob('*')
                    if path.is_file() and path.relative_to(bundle).as_posix() != PAYLOAD_MANIFEST),
                   key=str.lower)
    (bundle / PAYLOAD_MANIFEST).write_text('\n'.join([MANIFEST_HEADER, *files]) + '\n',
                                           encoding='utf-8-sig', newline='\r\n')
    return files


def shipped_ytdlp(files):
    """The files of a build's list (relative paths, either separator) that are yt-dlp, its EJS
    scripts or Deno (NOT_SHIPPED): a build with any fails."""
    found = []
    for file in files:
        parts = [part.lower() for part in str(file).replace('\\', '/').split('/') if part]
        if any(part in NOT_SHIPPED or part.startswith(NOT_SHIPPED_PREFIXES) for part in parts):
            found.append(str(file))
    return found


def left_out(files):
    """The files of a build's list (relative paths, either separator) the freeze leaves out: Qt
    Virtual Keyboard's (VIRTUAL_KEYBOARD), Qt PDF's and Mesa's software OpenGL (UNUSED_QT_FILES,
    UNUSED_QT_PREFIX), and QtAwesome's fonts and charmaps other than the ones shipped
    (QTAWESOME_FONTS). A build with any fails."""
    shipped = {name.lower() for name in (*QTAWESOME_FONTS, *QTAWESOME_CHARMAPS.values())}
    found = []
    for file in files:
        parts = [part.lower() for part in str(file).replace('\\', '/').split('/') if part]
        font = len(parts) > 2 and parts[-3:-1] == ['qtawesome', 'fonts'] and parts[-1] not in shipped
        unused_qt = bool(parts) and (parts[-1] in UNUSED_QT_FILES or parts[-1].startswith(UNUSED_QT_PREFIX))
        if font or unused_qt or any(VIRTUAL_KEYBOARD in part for part in parts):
            found.append(str(file))
    return found


def source_offer(version, pyinstaller_version, mpv_source=None):
    """The written offer's text: installer/source-offer.txt with this build's versions, and the
    changed mpv's source files in Source/ when MPV_SOURCE names them."""
    mpv_source = MPV_SOURCE if mpv_source is None else mpv_source
    names = ', '.join(f'Source\\{name}' for name in mpv_source)
    trees = ["mpv's"] + [owner for prefix, owner in (('libplacebo-', "libplacebo's"), ('ffmpeg-', "FFmpeg's"))
                         if any(name.startswith(prefix) for name in mpv_source)]
    changed = ' and '.join(trees) if len(trees) < 3 else ', '.join(trees[:-1]) + ' and ' + trees[-1]
    template = OfferTemplate(SOURCE_OFFER[1].read_text(encoding='utf-8'))
    return template.safe_substitute(
        version=version, qt_version=QT_VERSION, pyinstaller_version=pyinstaller_version,
        mpv_commit=MPV_COMMIT, mpv_release=MPV_RELEASE,
        mpv_changed=' with changes made for this player' if mpv_source else '',
        mpv_included=(f"\nThe changed {changed} source code and the changes made to it: {names}\n"
                      'in the install folder.\n') if mpv_source else '')


def unfilled(text):
    """The offer's "[FILL IN: ...]" fields still to be filled in."""
    return UNFILLED.findall(text)


def mpv_source_files(mpv_source=None):
    """{name in Source/: path} of the changed mpv's source files (MPV_SOURCE), each checked against its pin;
    stops the build, naming every missing or changed file and where it comes from, before anything is built."""
    mpv_source = MPV_SOURCE if mpv_source is None else mpv_source
    files, problems = {}, []
    for name, (path, digest) in mpv_source.items():
        path = Path(path) if Path(path).is_absolute() else ROOT / path
        if not path.is_file() or sha256(path) != digest:
            problems.append(f'{path} is missing or not the pinned file for Source/{name}.')
        files[name] = path
    if problems:
        raise SystemExit('\n'.join([*problems, 'The mpv source archive comes from the runtime archive '
                                   '(scripts/archive_runtime.py mpv-patched, after build-mpv.sh; '
                                   'LUXACRIS_RUNTIME_ARCHIVE names it): INSTALLER.md, "Build".']))
    return files


def bundle_mpv_source(bundle, mpv_source=None):
    """Copy the changed mpv's source files (MPV_SOURCE) into Source/, each checked against its pin."""
    for name, path in mpv_source_files(mpv_source).items():
        target = bundle / 'Source' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def sign_commands(command):
    """Expand an Inno-style sign command ($f file, $q quote) directly and for ISCC /S."""
    if '$f' not in command:
        raise SystemExit('--sign-command must contain $f for the file to sign.')
    direct = command.replace('$q', '"')
    return (lambda path: direct.replace('$f', f'"{path}"')), direct.replace('"', '$q')


def check_licensed_versions(python=None, version=metadata.version, fonts=None):
    """Stop the build unless Python, Qt and QtAwesome (with the fonts shipped) are the versions
    LICENSES and the notice name."""
    problems = []
    python = python or platform.python_version()
    if python != PYTHON_VERSION:
        problems.append(f'Python {python}, not {PYTHON_VERSION}')
    pins = {'PySide6': QT_VERSION, 'PySide6_Essentials': QT_VERSION, 'PySide6_Addons': QT_VERSION,
            'shiboken6': QT_VERSION, 'QtAwesome': QTAWESOME_VERSION}
    for name, pinned in pins.items():
        try:
            found = version(name)
        except metadata.PackageNotFoundError:
            found = 'missing'
        if found != pinned:
            problems.append(f'{name} {found}, not {pinned}')
    try:
        freezer = version('pyinstaller')
    except metadata.PackageNotFoundError:
        freezer = 'missing'
    if freezer != pyinstaller_pin():
        problems.append(f'PyInstaller {freezer}, not {pyinstaller_pin()} (pyproject.toml), whose own hooks '
                        f'{HOOKS_DIR.relative_to(ROOT).as_posix()} replaces')
    if fonts is None:
        import qtawesome
        fonts = {path.name for path in (Path(qtawesome.__file__).parent / 'fonts').glob('*.ttf')}
    if not set(QTAWESOME_FONTS) <= set(fonts):
        problems.append(f'QtAwesome has no {sorted(set(QTAWESOME_FONTS) - set(fonts))} (QTAWESOME_FONTS)')
    if problems:
        raise SystemExit('The licence texts are pinned for other versions: ' + '; '.join(problems)
                         + '. Update the versions, LICENSES, QTAWESOME_FONTS and the notice together.')


def pyinstaller_pin():
    """The PyInstaller version pyproject.toml's build extra pins."""
    with open(ROOT / 'pyproject.toml', 'rb') as file:
        build = tomllib.load(file)['project']['optional-dependencies']['build']
    return next(pin.split('==')[1] for pin in build if pin.startswith('pyinstaller=='))


def pinned_pyinstaller():
    """The PyInstaller that freezes the core: the installed one, else the build extra's pin."""
    try:
        return metadata.version('pyinstaller')
    except metadata.PackageNotFoundError:
        return pyinstaller_pin()


def _parts(file):
    """A relative path of either separator as a PurePosixPath."""
    return PurePosixPath(str(file).replace(chr(92), '/'))


def licence_files(dist):
    """The licence files of a distribution (its RECORD paths, as dist.files gives them): every License-File its
    metadata declares (in its .dist-info folder or that folder's licenses/), every file in licenses/, and each
    file of the .dist-info folder itself whose name LICENCE_NAME matches; never code or a compiled cache
    (COMPILED_CACHE, CODE_SUFFIXES). A declared file that is not there stops the build."""
    info = {}                                          # path inside the .dist-info folder: the RECORD path
    for file in dist.files or []:
        path = _parts(file)
        if len(path.parts) > 1 and path.parts[0].endswith('.dist-info'):
            info[PurePosixPath(*path.parts[1:]).as_posix()] = file
    chosen = {inside for inside in info
              if inside.startswith('licenses/') or ('/' not in inside and LICENCE_NAME.search(inside))}
    missing = []
    for declared in dist.metadata.get_all('License-File') or []:
        found = [inside for inside in (declared, f'licenses/{declared}') if inside in info]
        if not found:
            missing.append(declared)
        chosen.update(found)
    if missing:
        raise SystemExit(f"{dist.metadata['Name']} {dist.version} declares licence files its .dist-info folder "
                         f"does not hold: {missing}")
    return [info[inside] for inside in sorted(chosen) if COMPILED_CACHE not in _parts(inside).parts
            and _parts(inside).suffix.lower() not in CODE_SUFFIXES]


def compiled_caches(files):
    """The files of a build's list (relative paths, either separator) that are a Python compiled cache: in a
    __pycache__ folder, or a .pyc or .pyo file. A build with any fails."""
    return [str(file) for file in files
            if COMPILED_CACHE in _parts(file).parts or _parts(file).suffix.lower() in COMPILED_SUFFIXES]


def bundle_licenses(bundle, inno, version='0.0.0'):
    """Licenses/: the packages' own licence files, Python's, the repository's third-party texts
    (LICENSES), Inno Setup's from its folder `inno`, our own, the source offer for `version`, and
    the notice."""
    licenses = bundle / 'Licenses'
    licenses.mkdir(exist_ok=True)
    versions = {}
    for name in LICENSED_PACKAGES:
        dist = metadata.distribution(name)
        versions[name] = dist.version
        for file in licence_files(dist):
            original = Path(dist.locate_file(file))
            if not original.is_file():
                raise SystemExit(f'{original} is missing: {name} {dist.version} lists it as a licence file.')
            target = licenses / name / str(file)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, target)
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if not python_license.is_file():
        raise SystemExit(f'{python_license} is missing; the notice refers to it.')
    shutil.copy2(python_license, licenses / 'Python-LICENSE.txt')
    # Retain exact build provenance and links to corresponding upstream sources.
    notice = f'''Lux Acris is licensed under the GNU General Public License, version 3 or
later (GPL-3.0-or-later; LuxAcris-LICENSE.txt). Its shaders Deband, Downscale, Motion, Upscale,
Denoise and Chroma are licensed under the GNU GPL version 3 only (GPL-3.0-only; the same text,
LuxAcris-LICENSE.txt). Its shaders Restore, Double, Sharpen and
Dither (their generators, trained weights and generated shaders, but Restore's form after a Dolby
Vision enhancement layer, GPL-3.0-only) are licensed under the
Apache License, Version 2.0 (LuxAcris-Apache-2.0.txt); LuxAcris-NOTICE.txt lists what it covers.
Its documentation is licensed under the Creative Commons Attribution 4.0 International licence
(LuxAcris-CC-BY-4.0.txt). The drawn Lux Acris logo, wordmark and lockup are trademarks under their
own terms (LuxAcris-Logo.txt): copied unmodified with Lux Acris or a modified version of it, which
must say it is not the official Lux Acris.

Lux Acris bundles these third-party components. Their licenses remain their own.

Python {PYTHON_VERSION}: https://www.python.org/ (PSF-2.0; Python-LICENSE.txt). The licenses and
  acknowledgements of the libraries in its Windows build (OpenSSL, expat, libffi, zlib, libmpdec,
  bzip2 and others): Python-Doc-license.rst and Python-LICENSE.txt
PySide6 / Qt / shiboken6 {QT_VERSION}: https://code.qt.io/ (LGPL-3.0-only OR GPL-2.0-only OR
  GPL-3.0-only; the GNU LGPL version 3: Qt-LGPL-3.0-only.txt, the GNU GPL version 3:
  LuxAcris-LICENSE.txt; the wheels' own files: PySide6/, PySide6_Essentials/, PySide6_Addons/, shiboken6/).
  The third-party code inside the Qt and shiboken6 DLLs and plugins (FreeType, HarfBuzz, libjpeg, libpng,
  libtiff, libwebp, PCRE2, zlib and others), each part's copyright and licence: Qt-third-party.txt
QtAwesome {versions["QtAwesome"]}: https://github.com/spyder-ide/qtawesome (MIT; QtAwesome/), with one of its icon fonts:
  Material Design Icons 6.9.96 (Pictogrammers, https://pictogrammers.com/): Apache-2.0;
    MaterialDesignIcons-LICENSE.txt and Apache-2.0.txt. The players' icons are drawn from it.
QtPy {versions["QtPy"]}: https://github.com/spyder-ide/qtpy (MIT; QtPy/)
packaging {versions["packaging"]}: https://github.com/pypa/packaging (Apache-2.0 OR BSD-2-Clause; packaging/)
PyCryptodome (pycryptodomex) {versions["pycryptodomex"]}: https://www.pycryptodome.org/ (BSD-2-Clause, and public
  domain for the parts from PyCrypto; pycryptodomex/)
mpv (.tools/mpv): the Lux Acris build {MPV_RELEASE} of mpv {MPV_COMMIT} (https://github.com/mpv-player/mpv),
  changed by the patches in the source's installer/mpv-patches (an option for the colour space of styled
  subtitles; up to 128 passes a frame in vo-passes; a property listing the shaders libplacebo disabled;
  libplacebo's HDR frame average weighted by picture area; on a PQ output, the video's black kept where the
  display's is at or below it; a user shader's transfer helpers only where it uses them; Direct3D 11 timings
  that end before they start skipped; Dolby Vision enhancement-layer codes on their NLQ offset's scale; MaxCLL
  below the mastering peak as the static peak; an option for hook outputs at their declared components), built
  with installer/mpv-patches/build-mpv.sh in MSYS2 (https://www.msys2.org/)
  As built, mpv.exe, FFmpeg's program ffmpeg.exe beside it and the FFmpeg DLLs are under the GNU GPL version 3 or later (GPL-3.0-or-later:
  FFmpeg is configured with --enable-gpl --enable-version3); the GNU GPL version 3: LuxAcris-LICENSE.txt
  mpv's own texts: mpv-Copyright.txt, mpv-GPLv2.txt, mpv-LGPLv2.1.txt
  libplacebo (https://github.com/haasn/libplacebo), FFmpeg (https://ffmpeg.org/) and libbluray, with
  libudfread compiled in (https://code.videolan.org/videolan/libbluray), at the revisions
  .tools/mpv/luxacris-install.json names, and libdvdread (https://code.videolan.org/videolan/libdvdread)
  at the version it names, built without libdvdcss; the other DLLs beside mpv.exe are MSYS2's packages, each under its
  own license, listed with their versions, and with the packages linked in without a DLL ("static"), in
  .tools/mpv/msys2-packages.txt (sources:
  https://repo.msys2.org/mingw/sources/)
  The licence texts of FFmpeg, libplacebo, libbluray, libdvdread, mpv and each of those packages:
  .tools/mpv/licenses/<name>/;
  every source file of this build, with its SHA-256 and where it came from: .tools/mpv/corresponding-source.txt
PyInstaller: https://github.com/pyinstaller/pyinstaller (the bootloader and loader: GPL-2.0-or-later
  with the bootloader exception; the run-time hooks and _pyi_rth_utils: Apache-2.0; PyInstaller-COPYING.txt)
Inno Setup, which builds Setup and the uninstaller left in this folder: https://jrsoftware.org/isinfo.php
  (Jordan Russell and Martijn Laan; InnoSetup-license.txt)
Microsoft Visual C++ runtime: the VCRUNTIME140*.dll and MSVCP140*.dll files under _internal are Microsoft's
  and came with PySide6 and shiboken6, as Microsoft's Distributable Code under the license terms of Visual
  Studio 2022 (the files Microsoft lists as distributable:
  https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution).
  The license terms of the Microsoft Visual C++ 2015 - 2022 Runtime, as plain text:
  Microsoft-VC-Runtime-2015-2022-License.txt (from
  https://visualstudio.microsoft.com/license-terms/vs2022-cruntime/)

Works with, not included:
yt-dlp: https://github.com/yt-dlp/yt-dlp, a separate open-source project by its own authors.
Lux Acris does not include yt-dlp. It runs your own copy, or a copy it downloads from yt-dlp's
official GitHub releases when you ask; that copy comes with yt-dlp's own license and notices:
https://github.com/yt-dlp/yt-dlp#license
Deno: https://github.com/denoland/deno, a separate open-source JavaScript runtime by its own
authors, which yt-dlp needs for some sites. Lux Acris does not include Deno. It uses your own
copy, or the Deno release it downloads from Deno's official GitHub releases when you ask; that
copy comes with Deno's own license (MIT) and notices: https://github.com/denoland/deno#license
libdvdcss: https://www.videolan.org/developers/libdvdcss.html, a separate open-source library
by its own authors that encrypted (CSS) DVDs need. Lux Acris does not include libdvdcss. Its mpv
uses your own copy of libdvdcss-2.dll when one is in a folder on PATH; unencrypted DVDs play
without it.

Qt libraries are provided as separate DLLs under _internal and are not statically linked.
For a modified compatible Qt build, replace the DLLs in a copy of the installation.
{SOURCE_ARCHIVE} contains the application source and build scripts.
How to get the source code of the parts under the GNU GPL and LGPL: {SOURCE_OFFER[0]}
The mpv build's revisions and digest are recorded in build-info.json and .tools/mpv/luxacris-install.json,
and where each of its sources came from in .tools/mpv/corresponding-source.txt.
'''
    (licenses / 'THIRD-PARTY-NOTICES.txt').write_text(notice, encoding='utf-8')
    for name, source in OWN_LICENSES.items():
        shutil.copy2(ROOT / source, licenses / name)
    pinned = {**LICENSES, **MADE_LICENSES}
    changed = [name for name, (path, source, digest) in pinned.items()
               if not path.is_file() or sha256(path) != digest]
    if changed:
        raise SystemExit(f'Licence texts differ from installer/licenses/SOURCES.json: {changed}; '
                         'they ship byte for byte as downloaded or made.')
    for name, (path, source, digest) in pinned.items():
        shutil.copyfile(path, licenses / name)
    inno_license = Path(inno) / INNO_LICENSE[0]
    if not inno_license.is_file():
        raise SystemExit(f'{inno_license} is missing; the notice refers to it.')
    shutil.copy2(inno_license, licenses / INNO_LICENSE[1])
    (licenses / SOURCE_OFFER[0]).write_text(source_offer(version, pinned_pyinstaller()), encoding='utf-8')
    return versions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--firefox-record', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--iscc', type=Path, default=ROOT / '.tools/inno/ISCC.exe')
    parser.add_argument('--skip-freeze', action='store_true', help='Reuse the existing frozen core when only installer files changed')
    parser.add_argument('--sign-command', help='Inno-style sign command, e.g. "signtool sign /a /fd sha256 $f" '
                        '($f: file, $q: quote); signs the executables and the installer')
    args = parser.parse_args()
    if sys.platform != 'win32' or sys.maxsize < 2**32:
        parser.error('Build on Windows with 64-bit Python.')
    if not args.iscc.is_file():
        parser.error('Install Inno Setup 6.7.3 and pass --iscc <path to ISCC.exe>.')
    sign, iscc_sign = sign_commands(args.sign_command) if args.sign_command else (None, None)
    with open(ROOT / 'pyproject.toml', 'rb') as file:
        pyproject = tomllib.load(file)
    extension = json.loads((ROOT / 'edge-extension/manifest.json').read_text(encoding='utf-8'))
    version = release_version(pyproject, extension)
    runtimes = verify_runtimes(ROOT / '.tools')
    check_licensed_versions()
    mpv_source_files()          # the mpv source archive for Source/, checked before the long freeze
    # Before the freeze: the build compiles the working tree and ships the commit's files as their source.
    source = dict(version=version, source_commit=source_commit())
    bundle = ROOT / 'dist/bundle/LuxAcris'
    # Records which source the frozen core was built from, for --skip-freeze.
    marker = bundle.with_name('LuxAcris.freeze.json')
    inputs = core_inputs()
    # One Breakout icon for the core, both launchers and the installer (scripts/app_icon.py).
    icons = write_icons(ROOT / 'build/icons')
    if not args.skip_freeze:
        marker.unlink(missing_ok=True)
        # Developer tools can put incompatible ICU/UCRT DLLs on PATH. Freeze
        # against Windows and this Python only, never those unrelated runtimes.
        system = Path(os.environ.get('SystemRoot', r'C:\Windows'))
        freeze_env = {**os.environ, 'PATH': os.pathsep.join(map(str, (
            Path(sys.executable).parent, Path(sys.base_prefix), system / 'System32', system)))}
        excludes = [arg for module in UNUSED_MODULES for arg in ('--exclude-module', module)]
        # The data the core reads, from the commit (DATA_FOLDERS), each where the package looks for it
        data = ROOT / 'build/data'
        if data.exists():
            shutil.rmtree(data)
        for folder in DATA_FOLDERS:
            write_commit_folder(data / folder, folder, ROOT, source['source_commit'])
        add_data = [arg for folder in DATA_FOLDERS for arg in ('--add-data', f'{data / folder};{folder}')]
        write_guide(data / 'guide', ROOT, source['source_commit'])     # the User guide window's pages
        add_data += guide_data(data / 'guide')
        # PyInstaller only removes its own explicitly named output, never the source tree.
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir', '--noupx',
                        '--name', 'LuxAcris', '--console', '--distpath', str(ROOT / 'dist/bundle'),
                        '--workpath', str(ROOT / 'build/pyinstaller'), '--specpath', str(ROOT / 'build'),
                        '--paths', str(ROOT), *add_data,
                        # The QtGui hook without Qt Virtual Keyboard and the qtawesome hook with
                        # only the icon font the player draws, in place of PyInstaller's (HOOKS_DIR).
                        '--additional-hooks-dir', str(HOOKS_DIR), *excludes,
                        # Its icon and version resource: Task Manager, the firewall and a taskbar
                        # button without a shortcut name the core "Lux Acris", not its file name.
                        '--icon', str(icons['LuxAcris-Browser.exe']),
                        '--version-file', str(core_version_file(version, ROOT / 'build/luxacris-core-version.txt')),
                        str(ROOT / 'scripts/frozen_entry.py')], cwd=ROOT, check=True, env=freeze_env)
        (bundle / 'LuxAcris.exe').rename(bundle / 'luxacris-core.exe')     # PyInstaller's --name, before the launcher
        # The bootloader loads Python's CRT before Qt. Use the newer compatible
        # CRT shipped by Qt consistently, including the first-loaded copy.
        import PySide6
        for name in ('vcruntime140.dll', 'vcruntime140_1.dll'):
            shutil.copy2(Path(PySide6.__file__).parent / name, bundle / '_internal' / name)
        marker.write_text(json.dumps({**source, 'core_inputs': inputs}, indent=2), encoding='utf-8')
    if not (bundle / 'luxacris-core.exe').is_file() or not marker.is_file():
        raise SystemExit('No complete frozen core to reuse; build without --skip-freeze.')
    frozen = json.loads(marker.read_text(encoding='utf-8'))
    reusable_core(frozen, version, inputs)
    clean_bundle(bundle)
    build(bundle / HOST_EXE, version=host_version(version))
    build(bundle / 'LuxAcris-Browser.exe', ROOT / 'scripts/app_launcher.cs', icon=icons['LuxAcris-Browser.exe'],
          version=launcher_version('LuxAcris-Browser.exe', version))
    # The local-files player: the same launcher source, starting the core with --local.
    build(bundle / 'LuxAcris.exe', ROOT / 'scripts/app_launcher.cs', defines=('LOCAL_PLAYER',),
          icon=icons['LuxAcris.exe'], version=launcher_version('LuxAcris.exe', version))
    check_identity(bundle, version)
    if sign:
        for name in SIGNED:
            subprocess.run(sign(bundle / name), check=True)
    for name, pin in RUNTIMES.items():
        target = bundle / '.tools' / name
        target.mkdir(parents=True)
        for file in (*pin['files'], 'luxacris-install.json'):
            (target / file).parent.mkdir(parents=True, exist_ok=True)     # licenses/<package>/...
            shutil.copy2(ROOT / '.tools' / pin.get('folder', name) / file, target / file)
    written = write_commit_folder(bundle / EXTENSION_FOLDER, EXTENSION_FOLDER, ROOT, source['source_commit'])
    write_extension_licences(bundle / EXTENSION_FOLDER, ROOT, source['source_commit'], written)
    write_hosts(bundle, extension_id(extension['key']))
    firefox = json.loads(args.firefox_record.read_bytes()) if args.firefox_record else firefox_record(ROOT, version)
    versions = bundle_licenses(bundle, args.iscc.parent, version)
    offer_unfilled = unfilled((bundle / 'Licenses' / SOURCE_OFFER[0]).read_text(encoding='utf-8'))
    if offer_unfilled:
        print(f'Warning: {SOURCE_OFFER[1].relative_to(ROOT)} still has {len(offer_unfilled)} fields to fill in '
              f'before a release: {offer_unfilled}')
    info = dict(version=version, firefox=firefox, python=sys.version, packages=versions, pyinstaller=metadata.version('pyinstaller'),
                source_commit=source['source_commit'],
                source_offer_unfilled=offer_unfilled,
                frozen_core=frozen, **runtimes)
    (bundle / 'build-info.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    setup_page = (ROOT / 'installer/extension-setup.txt').read_text(encoding='utf-8')
    (bundle / 'START-HERE.txt').write_text(setup_page.replace('$firefox', firefox_release.notice(firefox)), encoding='utf-8-sig')
    (bundle / 'Source').mkdir()
    bundle_mpv_source(bundle)      # the changed mpv's source, when MPV_SOURCE names it
    # Again at the end: the tree may have changed during the build.
    if source_commit() != source['source_commit']:
        raise SystemExit(f"HEAD moved during the build (from {source['source_commit'][:10]}); build again.")
    write_source_archive(bundle / SOURCE_ARCHIVE, ROOT, source['source_commit'])
    files = write_manifest(bundle)      # last: it lists everything above
    shipped = shipped_ytdlp(files)
    if shipped:
        raise SystemExit(f'The build holds yt-dlp or Deno, which the player never ships: {shipped[:5]}')
    extra = left_out(files)
    if extra:
        raise SystemExit(f'The build holds Qt Virtual Keyboard, Qt PDF, software OpenGL or unused QtAwesome '
                         f'fonts, which the freeze leaves out: {extra[:5]}')
    cached = compiled_caches(files)
    if cached:
        raise SystemExit(f"The build holds Python compiled caches, which carry the build machine's paths: {cached[:5]}")
    setup = ROOT / f'dist/LuxAcris-Setup-{version}-x64.exe'
    checksum = setup.with_suffix('.exe.sha256')
    # A failed compile must not leave an older installer beside a fresh checksum.
    setup.unlink(missing_ok=True)
    checksum.unlink(missing_ok=True)
    options = [f'/Sluxacris={iscc_sign}', '/DSignTool=luxacris'] if iscc_sign else []
    # The wizard's Breakout images, one per scale Inno Setup picks from (scripts/app_icon.py).
    wizard, wizard_small = write_wizard_images(ROOT / 'build/wizard')
    subprocess.run([str(args.iscc), f'/DAppVersion={version}', f'/DBundleDir={bundle}',
                    f"/DSetupIcon={icons['LuxAcris-Browser.exe']}", f"/DWizardImages={','.join(map(str, wizard))}",
                    f"/DWizardSmallImages={','.join(map(str, wizard_small))}", *options,
                    str(ROOT / 'installer/luxacris.iss')], cwd=ROOT, check=True)
    sha = sha256(setup)
    checksum.write_text(f'{sha}  {setup.name}\n', encoding='ascii')
    print(f'Installer: {setup}\nSize: {setup.stat().st_size / 1024**2:.1f} MiB\nSHA-256: {sha}')


if __name__ == '__main__':
    main()
