# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Install portable Windows runtimes locally; never changes system PATH.

The player's own mpv build (install_mpv): MPV_RELEASE, the build the installer ships
(scripts/build_installer.py), into .tools/mpv-patched, the mpv a checkout runs unless LUXACRIS_MPV names another (config.checkout_mpv). It
comes from this version's release (mpv_archive, uploaded beside the installer by scripts/build_release.py) and
is taken only when it is the player's own build with every patch mark (mpv_build.own_build) and its files are
the ones installer/mpv-patches/SHA256SUMS lists. No other mpv is fetched. A version not released yet, or a
checkout whose build is newer than its version's release, stops with how to get it: build it
(installer/mpv-patches/build-mpv.sh), or put the archive in .tools/downloads.

The other runtimes are pinned releases, checked against their pinned SHA-256 (PINS): the Deno the players
download for yt-dlp (luxacris/deno_runtime.py, its one source). A newer release is a change to PINS, never taken
by itself.

A runtime already in .tools is kept only if it is the pinned one (mpv: the build above; Deno: its
luxacris-install.json records the pinned file); another one (older, unpinned, unrecorded or broken) is reported
and kept, and the run ends with an error until it is moved aside. A pinned file GitHub no longer has stops the
run with where to get it: the same file put in .tools/downloads is installed from there."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / ".tools"
sys.path.insert(0, str(ROOT))
from luxacris import atomic_file, mpv_build, mpv_updates  # noqa: E402
from luxacris.config import CHECKOUT_MPV  # noqa: E402
from luxacris.deno_runtime import DENO_ASSET, DENO_VERSION, DENO_ZIP_SHA256  # noqa: E402
from luxacris.release_check import REPOSITORY  # noqa: E402

# {folder: (repository, release tag, asset, SHA-256 of the asset, the binary it holds)}
PINS = {
    "deno": ("denoland/deno", f"v{DENO_VERSION}", DENO_ASSET, DENO_ZIP_SHA256, "deno.exe"),
}
# The player's own mpv build: build_installer.MPV_RELEASE, read from the script (importing it needs its build
# tools), and the files it is made of
MPV_RELEASE = re.search(r"^MPV_RELEASE, MPV_COMMIT = '(\d{8})'",
                        (ROOT / "scripts" / "build_installer.py").read_text(encoding="utf-8"), re.M).group(1)
SUMS = ROOT / "installer" / "mpv-patches" / mpv_build.SUMS
OFFER = "SOURCE-OFFER.txt"       # the archive's own source offer (build_release.mpv_build_zip), not installed
STAGING = ".staging-mpv-"        # the folder a build is unpacked and checked in, in .tools, before it is moved in
MOVE_TRIES = 10                  # a virus scanner may hold a new file open a moment: the move is tried again
MOVE_WAIT_S = 0.5


def request(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "LuxAcris-setup"}), timeout=90)


def mpv_archive(release=MPV_RELEASE):
    """The release file that holds the player's own mpv build `release` (scripts/mpv_update.py pack's archive)."""
    return f"LuxAcris-mpv-{release}.zip"


def app_version(root=ROOT):
    """This checkout's version (pyproject.toml): its release holds the mpv build."""
    return tomllib.loads((Path(root) / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def mpv_problem(folder, release=MPV_RELEASE, sums=SUMS):
    """Why `folder` is not the player's own mpv build `release` made of the files `sums` lists, or ''."""
    try:
        files = mpv_build.build_files(folder)
        mpv_build.own_build(folder, files, release)
    except mpv_build.NotOwnBuild as error:
        return str(error)
    pinned = mpv_build.sums(Path(sums).read_text(encoding="utf-8"))
    if {name: digest for name, digest in files.items() if name not in (mpv_build.SUMS, mpv_build.RECORD)} != pinned:
        return f"its files are not the ones installer/mpv-patches/{mpv_build.SUMS} lists"
    return ""


def install_mpv(tools=TOOLS, release=MPV_RELEASE, version=None, sums=SUMS):
    """Install the player's own mpv build `release` into `tools`/mpv-patched: True when it is there (installed
    now or before), False when another or a broken build is there (reported and kept)."""
    tools = Path(tools)
    target = tools / CHECKOUT_MPV
    for left in tools.glob(f"{STAGING}*"):      # a run killed while it unpacked
        shutil.rmtree(left, ignore_errors=True)
    if target.exists():
        problem = mpv_problem(target, release, sums)
        if not problem:
            print(f"Already installed: the player's mpv build {release} in {target}", flush=True)
            return True
        print(f"{target} is not the player's mpv build {release} ({problem}): kept; move that folder aside and "
              f"run again to install it", file=sys.stderr, flush=True)
        return False
    version = app_version() if version is None else version
    name = mpv_archive(release)
    url = f"https://github.com/{REPOSITORY}/releases/download/v{version}/{name}"
    cache = tools / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / name
    fetched = not archive.is_file()             # downloaded before, or put there by hand: no download
    if fetched:
        print(f"Downloading the player's mpv build {release} from the release v{version}", flush=True)
        try:
            with request(url) as response:
                data = response.read(mpv_updates.LIMIT + 1)
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            raise SystemExit(f"The release v{version} has no {name} ({url}: 404): a version not released yet, or "
                             f"an mpv build newer than its release's. Build it with installer/mpv-patches/"
                             f"build-mpv.sh (INSTALLER.md, \"The player's mpv build\"), or put {name} at "
                             f"{archive} and run again") from None
        if len(data) > mpv_updates.LIMIT:
            raise RuntimeError(f"{url} is larger than an mpv build may be ({mpv_updates.LIMIT} bytes)")
        atomic_file.write_bytes(archive, data)          # a cut download is never kept as the archive
    with tempfile.TemporaryDirectory(prefix=STAGING, dir=tools, ignore_cleanup_errors=True) as work:
        staged = Path(work) / CHECKOUT_MPV
        problem = unpacked(archive, staged, release, sums)
        if problem:
            if fetched:                         # a download refused is not kept; one put there by hand is
                archive.unlink()
            raise RuntimeError(f"{archive} is not the player's mpv build {release} ({problem}); nothing was "
                               f"installed{'' if fetched else '; remove it to download it from the release'}")
        move(staged, target)
    print(f"Installed the player's mpv build {release} in {target}", flush=True)
    return True


def unpacked(archive, staged, release, sums):
    """Unpack `archive` into `staged` and check it (mpv_problem): why it is not the pinned build, or ''. Only the
    files the pinned build has are written (nothing outside `staged`; the archive's OFFER stays in it)."""
    allowed = set(mpv_build.sums(Path(sums).read_text(encoding="utf-8"))) | {mpv_build.SUMS, mpv_build.RECORD}
    try:
        with zipfile.ZipFile(archive) as source:
            names = [entry for entry in source.namelist() if not entry.endswith("/") and entry != OFFER]
        extra = sorted(set(names) - allowed)
        if extra:
            return f"it holds files the pinned build does not have: {', '.join(extra[:3])}"
        mpv_updates.unpack(archive, names, staged)
    except (zipfile.BadZipFile, ValueError) as error:
        return f"it cannot be unpacked: {error}"
    return mpv_problem(staged, release, sums)


def move(staged, target, tries=MOVE_TRIES, wait_s=MOVE_WAIT_S):
    """Move the checked build in; a file held open a moment (a virus scanner reading the new files) is waited for."""
    for attempt in range(tries):
        try:
            staged.rename(target)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait_s)


def install(folder, tools=TOOLS):
    """Install the pinned `folder` into `tools`: True when the pinned file is there (installed now or before),
    False when another build is there (reported and kept)."""
    repo, tag, asset, sha256, binary = PINS[folder]
    target = tools / folder
    if (target / binary).exists():
        recorded = installed_digest(target)
        if recorded == "sha256:" + sha256:
            print(f"Already installed: {target / binary}", flush=True)
            return True
        print(f"{target} holds another {folder} than the pinned {repo} {tag} ({recorded or 'no install record'}): "
              f"kept; move that folder aside and run again to install the pinned one", file=sys.stderr, flush=True)
        return False
    url = f"https://github.com/{repo}/releases/download/{tag}/{asset}"
    cache = tools / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / asset
    if archive.is_file() and hashlib.sha256(archive.read_bytes()).hexdigest() == sha256:
        data = archive.read_bytes()             # downloaded before, or put there by hand: no download
    else:
        print(f"Downloading {repo} {tag} / {asset}", flush=True)
        try:
            with request(url) as response:
                data = response.read()
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            raise SystemExit(f"The pinned {folder} build is gone from GitHub ({url}: 404). Get the same file, "
                             f"{asset} with SHA-256 {sha256}, from another copy, put it at {archive} and run "
                             f"again; a newer build is a change to PINS") from None
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise RuntimeError(f"Checksum mismatch for {asset}: {digest}, not the pinned {sha256}")
    archive.write_bytes(data)
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as source:
        source.extractall(target)
    if not (target / binary).is_file():
        raise RuntimeError(f"Archive did not contain {binary}")
    (target / "luxacris-install.json").write_text(json.dumps({"repository": repo, "release": tag, "url": url,
                                                              "digest": "sha256:" + digest}, indent=2))
    print(f"Installed {binary}", flush=True)
    return True


def installed_digest(target):
    """The digest luxacris-install.json records for the runtime in `target` (None without a readable record)."""
    try:
        return json.loads((target / "luxacris-install.json").read_text(encoding="utf-8")).get("digest")
    except (OSError, ValueError, AttributeError):
        return None


def main():
    """Every runtime, each on its own: one that stops says why and the others are still installed; 1 when one is
    not there."""
    results = []
    for step in (install_mpv, *(lambda name=name: install(name) for name in PINS)):
        try:
            results.append(step())
        except (SystemExit, RuntimeError, OSError) as error:     # OSError: a network or file error
            print(error, file=sys.stderr, flush=True)
            results.append(False)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
