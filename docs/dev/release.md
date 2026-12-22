# Making a release

The checklist for releasing version `<v>`, in order, and the files `scripts/build_release.py` makes for
it. How to build, check and sign the installer itself: [INSTALLER.md](../../INSTALLER.md). Nothing in the
repository publishes anything: the tag and the GitHub Release are made by hand, at
`https://github.com/luxacris/luxacris/releases`, which both players ask for new versions
([local-player design 11.33](../local-player-design.md#1133-new-versions)).

**Signing.** The release is unsigned until a code-signing certificate is chosen. The build works without
one, and the release notes then say that the installer is not signed and that Windows may warn about an
unknown publisher. To sign, pass `--sign-command` to `build_release.py` (it hands it to
`build_installer.py`; [INSTALLER.md: Build](../../INSTALLER.md#build) has its form and what it signs). The
record says which it was (`release.json`, `signed`).

## The checklist

1. **Bump.** Set the version in `pyproject.toml` and `edge-extension/manifest.json` (the build stops when
   they differ), and search the tree for the previous version. Check that the CHANGELOG's entry for `<v>`
   is true to what ships, and that PRIVACY.md describes `<v>`. When the release is made, the CHANGELOG
   heading `## <v> (unreleased)` becomes `## <v> (YYYY-MM-DD)`, the date of the release. The build takes
   only that form, with a real date; it refuses any other (`(unreleased)`, a bare heading, another
   wording), except for a trial build (`--draft`, whose notes begin by saying it is not for publishing,
   and that the entry is not dated yet when it is not). The dated entry also moves the downloads to `<v>`'s
   files, in README.md and in `site/`: every page's links, the front page's `softwareVersion` and `fileSize`, the
   version and size it and the install page show (a trial build's, to the nearest 10 MB), `llms.txt`, the
   sitemap's dates (`tests/test_site.py` fails until they agree). Where a newly signed Firefox add-on ships with
   `<v>`, the site's links to the add-on name it too (the website's run compares them with the update file). Commit.
2. **Clean checkout.** Build from a checkout at that commit with nothing changed and nothing untracked:
   the build stops otherwise. It also needs what [INSTALLER.md: Build](../../INSTALLER.md#build) lists:
   Inno Setup 6.7.3 (by default `.tools\inno\ISCC.exe`, else `--iscc`), PyInstaller 6.22.3, the player's
   mpv build in `.tools\mpv-patched`, and mpv's source in the runtime archive (`MPV_SOURCE`).
   **The mpv build's patches:** a new one needs its mark ([mpv-updates.md](mpv-updates.md)).
   **The mpv build's sources:** every file its `corresponding-source.txt` names (kept as
   `installer/mpv-patches/corresponding-source.txt`, as `installer/mpv-patches/SHA256SUMS` pins it: mpv's,
   libplacebo's, FFmpeg's, libbluray's with libudfread's, libdvdread's and the MSYS2 source packages), in the
   runtime archive's `mpv-patched\<MPV_RELEASE>\source\`
   (`scripts/archive_runtime.py mpv-patched`; `LUXACRIS_RUNTIME_ARCHIVE`), each checked against its SHA-256
   there (`mpv_sources`); they go into `LuxAcris-mpv-<build>-Source.zip` with `corresponding-source.txt` as
   committed ([below](#the-release-files)), and `release.json` names them (`mpv_sources`).
   **The written offer's sources:** every archive `installer/offer-sources.json` names, the corresponding source
   of Qt, PySide6 with shiboken6, and the PyInstaller bootloader for the versions the build pins, kept in the
   offer's store for each shipped version (`--offer-sources`, else `LUXACRIS_SOURCE_OFFER`, else
   `%LOCALAPPDATA%\LuxAcris\source-offer`) and never deleted; they go into
   `LuxAcris-Qt-PyInstaller-Source-<v>.zip`, and each release's `release.json` names them
   ([third-party.md](third-party.md#the-corresponding-source-of-qt-pyside6-and-the-pyinstaller-bootloader)).
   The build checks each against its size and SHA-256, the file's versions against the build's, and the bundle's
   files under `_internal/PySide6` and `_internal/shiboken6` against the archives' `shipped` patterns, and stops
   when one is missing, differs or is not covered. Each kept source of both kinds is hashed again as it is copied
   into its zip: one that changed since its check stops the build. After a Qt, PySide6 or PyInstaller bump, download the new
   version's archives from the origins the file names, check them against the SHA-256 published there, and
   update the file (`tests/test_build_release.py` fails until then); a lost file is fetched the same way.
3. **Build.**

   ```powershell
   .\.venv\Scripts\python.exe scripts/build_release.py
   ```

   For a Firefox package, complete [Firefox signing](#firefox-signing) at this commit first.
   It verifies the Firefox file when supplied, builds the installer with the selected Firefox version, and writes the release into
   `dist/release/<v>/` ([below](#the-release-files)). `--installer reuse` takes the installer `dist/`
   already holds, when the last build made it from this commit; `--installer none` makes everything else
   (the release is then not complete). A draft or a build without the installer says it is not a release:
   it is for checking the files and the notes, not for uploading or tagging. An earlier `dist/release/<v>/`
   loses only the files the script writes; one that holds anything else, `validation/` above all, stops the
   build, and `--replace` moves it aside whole to `<v>.replaced-<time>` (nothing is deleted).
4. **Validate**, on the development PC, each under the foreground watcher with 0 foreground changes
   ([testing.md](testing.md#watching-the-foreground)):
   - the routine, real-GPU and hidden-desktop suites in full, on the mpv the installer ships, with no
     `--impact`: `python scripts/fgwatch.py -- python scripts/test_tiers.py --integration --hidden-desktop --release`.
     The routine suite includes `tests/test_app_identity.py` on the bundle just built. The log lists every
     skip with its reason (`-rs`), and the run ends with each pass's skips by reason, with counts; it fails
     when a test marked `release` skipped for a reason other than a [known opt-in](#known-opt-ins), or when a
     real-GPU or hidden-desktop pass left no skip record. The golden frames are compared on the player's build,
     with its reference set ([Golden frames per build](#golden-frames-per-build)).
   - the extension: `node --test tests/extension.test.cjs`.
   - the shader pack's every file in the tests' mpv (the player's build), on Vulkan and Direct3D 11: with
     `LUXACRIS_INTEGRATION=1` and
     `LUXACRIS_RELEASE_TESTS=1`, `python scripts/fgwatch.py -- python scripts/locked_run.py --class gate shader-pack -- python -m pytest -q tests/test_shader_pack_mpv.py`.
   - the publication guards, `python scripts/publication_guards.py --history`, and `python -m reuse lint`.
5. **The installed copy and browser checks.** The installer checks use a QA folder and restore
   the per-user registry afterwards. The package check and check_installer keep their windows off the desktop, and
   Windows' error boxes and the launchers' error box off it, so they may run on a PC someone is working on,
   each under `scripts/fgwatch.py` (0 foreground changes) and `scripts/locked_run.py --class gate`, as
   [INSTALLER.md: Validate a build](../../INSTALLER.md#validate-a-build) shows:
   - install `LuxAcris-Setup-<v>-x64.exe`, then run `--package-check` on the installed copy;
   - run `python scripts/check_installer.py dist/LuxAcris-Setup-<v>-x64.exe --with-openwith` for the installer checks.
   - from the checkout, set `$env:LUXACRIS_EXTENSION_ZIP = 'dist/release/<v>/LuxAcris-Extension-<v>.zip'`
     and `$env:LUXACRIS_PLAYER_BUNDLE = 'dist/bundle/LuxAcris'` from the build being released. Run
     `tests/test_extension_pages.py` and `tests/test_extension_youtube.py` with the commands and switches in
     [Browser acceptance check](testing.md#browser-acceptance-check). Chrome and Edge use private profiles
     to check the release extension and a signed-out hand-off to the copied frozen player and back.
     The person's browser profile, native connection and player settings stay in place. Check both browsers'
     results and the zero foreground count. In both `pages.txt` and `player.txt`, check that the
     `Browser check inputs` line names the release zip and the commit being released. A checkout
     result covers development only. Record a skipped browser or unavailable video as unverified.
     Create `dist/release/<v>/validation/browser/` first. In Windows PowerShell, set
     `$env:PYTHONIOENCODING = 'utf-8'` and `[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)`.
     Append `2>&1 | ForEach-Object { $_.ToString() } | Set-Content -Encoding UTF8 dist/release/<v>/validation/browser/pages.txt`
     to the local command and use `player.txt` for the online command. Check `$LASTEXITCODE` and read each log.
   - by hand on the release PC, follow the zip's README.txt in Developer mode (Load unpacked), read the
     embedded site's permission prompt and try Allow and Deny. Check the picture's placement in the page, the visible picture
     and sound on the real display.
     Signed in to YouTube, turn on **Browser sign-in** in the extension's popup, then at once **Use my browser
     sign-in** in the playing video's Quality menu (it turns on); then turn **Browser sign-in** off again in
     the popup while that video plays, and see the Quality switch go off.
6. **Checksums.** The build writes `SHA256SUMS` and a `.sha256` beside each file. Check them again where
   the files are uploaded from: in that folder, `sha256sum -c SHA256SUMS` (Git Bash), or `Get-FileHash`
   in PowerShell. The installer's digest differs with every build ([below](#reproducible)): upload the
   files of one build only, the one that was validated.
7. **Tag** `v<v>` at the commit `release.json` names: `git tag v<v> <commit>` (a lightweight tag).
8. **The GitHub Release.** For the tag `v<v>`, titled `Lux Acris <v>`, the description
   `RELEASE-NOTES.md`, neither a draft nor a pre-release (the players pass over both). The files: the
   installer, the extension zip, the shader pack, the source zip, the mpv build (`LuxAcris-mpv-<build>.zip`),
   its corresponding source (`LuxAcris-mpv-<build>-Source.zip`), the corresponding source of Qt, PySide6 and the
   PyInstaller bootloader (`LuxAcris-Qt-PyInstaller-Source-<v>.zip`), the Firefox XPI and update manifest
   when present, each file’s `.sha256` and
   `SHA256SUMS`. The shader pack's source offer points to this release's source zip, the installer's to the
   source zip and the two source archives, and the mpv build's to the source zip and its own source archive:
   publish them together.

## Firefox signing

1. Prepare the first upload with the **next player release**. At the clean commit that dates its
   CHANGELOG entry, run `python scripts/build_firefox_extension.py --submission`. The app and extension
   versions must match. A release tag, if present, must point to this commit. Mozilla accepts each add-on
   version only once, even if you delete the upload. The command checks the manifest, referenced files
   and package size, and runs an installed `web-ext lint --self-hosted` when available.
   [Version numbers](https://blog.mozilla.org/addons/2016/03/09/amo-updates-on-version-number-re-use/) ·
   [Package format](https://extensionworkshop.com/documentation/publish/package-your-extension/)
2. Sign in to the Add-ons Developer Hub with a Mozilla account that has two-step authentication.
   Choose **Submit Your First Add-on** or **Submit a New Add-on**, then **On your own**.
   For subsequent versions, open the existing add-on and submit a new version there.
   Upload `build/firefox-submission/firefox-extension.xpi`. Choose desktop Firefox as the compatible
   platform. Fix validation errors and read the warnings.
   [Developer Hub](https://addons.mozilla.org/developers/) ·
   [Two-step authentication](https://blog.mozilla.org/addons/2021/03/11/two-factor-authentication-required-for-extension-developers/) ·
   [Self-distribution form](https://extensionworkshop.com/documentation/publish/submitting-an-add-on/#self-distribution)
3. Answer **Yes** to the source-code question. The build generates the Firefox manifest from the shared
   extension. Attach `build/firefox-submission/firefox-extension-source.zip`. Its README gives the
   rebuild command. In-page picture processing is off in Firefox and its scripts are omitted.
   [Source requirements](https://extensionworkshop.com/documentation/publish/source-code-submission/)
4. Provide testing instructions for the Windows desktop player. Give Mozilla access to the matching
   installer, explain how to select the Firefox connection and set up yt-dlp, and give a public YouTube
   video to open with the switch beside the gear while signed out. Describe the optional sign-in in an
   ordinary window, the Firefox consent prompt and how to turn sign-in off. Mozilla asks for test
   credentials for features that require an account. Supply a dedicated test account through Mozilla’s
   submission channel. Keep personal credentials out of the archives.
   [Mozilla’s testing requirements](https://extensionworkshop.com/documentation/publish/add-on-policies/#3-submission-guidelines)
5. After the signing email, open **My Add-ons**, choose **View All** and open the submitted version.
   Use **Save Link As** on the signed file and save it as `dist/firefox-signed/LuxAcris-Firefox-<version>.xpi`.
   The release command uses desktop Firefox (a copy of the installed one that cannot update itself,
   `scripts/firefox_copy.py`) and Python’s `websockets` package to check its signature, ID and version
   and compares its contents with the release commit: Mozilla adds its signature and writes `manifest.json`
   again in its own layout, so the manifest is compared with its layout and key order set aside and every
   other file byte for byte.
   If the contents differ, recover the matching signed file or prepare a higher version at a new release
   commit and submit again.
   [Getting the signed file](https://extensionworkshop.com/documentation/publish/submitting-an-add-on/#self-distribution)
6. Stage the signed XPI, `firefox-updates.json` and their checksums in the same draft GitHub Release
   before publishing it. Keep the versioned XPI available. After publishing, copy `firefox.releases`
   from the completed `release.json` into `installer/firefox-releases.json` and commit it before preparing
   the next release. Each entry records the signed version, its SHA-256 and its player protocol.
   Later releases publish the feed even without a new XPI. It keeps pointing at the last published
   signed file. Browser setup and the notes name the newest add-on that speaks this player’s protocol.
   Firefox checks `https://github.com/luxacris/luxacris/releases/latest/download/firefox-updates.json`
   for updates to `browser@luxacris.com`.
   [Self-distributed updates](https://extensionworkshop.com/documentation/manage/updating-your-extension/)

## Known opt-ins

What a full `--release` run (step 4) skips by design. Each skip names its switch, so `scripts/test_tiers.py`
(`OPT_INS`) tells it from a skip that hides a test; anything else that skips a test marked `release` fails
the run.

| Switch | Skipped without it | Why it is not part of step 4 |
|---|---|---|
| `LUXACRIS_REFRESH_TESTS=1` | `tests/test_refresh_rate_real.py` (1), `tests/test_hdr_switch_real.py` (1) | they change the real display mode or turn Windows HDR on; run on their own ([testing.md](testing.md#tiers)) |
| `LUXACRIS_BD_SAMPLE=<folder or .iso>` | `tests/test_local_disc_integration.py`'s last test (1) | it needs a real Blu-ray, which the repository does not hold. Set, it is no opt-in: a skip that names it then fails the run |
| `LUXACRIS_ONLINE=1` | the network playback tests in `tests/test_player.py` and the hidden-desktop hand-off in `tests/test_extension_youtube.py` | they depend on YouTube |
| `LUXACRIS_SHELL_TESTS=1`, `LUXACRIS_FOREGROUND_TESTS=1`, `LUXACRIS_GPU_MATRIX=1` | their tiers' tests | real Windows shell calls, the real foreground, and the driver matrix: tiers of their own ([testing.md](testing.md#tiers)) |

Other skips of that run that are no `release` tests, and why they are expected:

- **The inner tests of `tests/test_hdr_switch_real.py`** (4, `started by test_the_output_follows_the_real_switch`):
  its outer test starts them, with `LUXACRIS_REFRESH_TESTS=1`.
- **The inner halves of the hidden-desktop tests** (9: `Runs only on the hidden desktop (...)`): each outer
  test runs them on the hidden desktop and passes or fails with them.
- **Windows HDR off** (1, `tests/test_hdr_hidden_desktop.py`): HDR output needs Windows HDR on the display;
  it skips naming the display and what the probe read. Turn HDR on for a run that covers it.
- **Direct3D 11 only** (1, `tests/test_hdr_ahead.py`): the tier renders on Vulkan; it runs with
  `LUXACRIS_GPU_API=d3d11`.

### Golden frames per build

The golden-frame reference sets are made on the machine that runs the release tier, one per mpv build and
GPU driver ([testing.md](testing.md#golden-frames)); the repository holds none. Before a release, make the
shipped build's set on that machine if it has none
(`python scripts/locked_run.py golden -- python scripts/golden_frames.py`), so the release tier compares the
build's 68 references instead of skipping them. A case renders with `compact_hook_fbos` where the build carries
`libplacebo-0007-*.patch`, as the player sets it, on both APIs (`golden_frames.render`;
[design 11.9](../local-player-design.md#119-vulkan-by-default)). Each set records the build it was made with
(`versions`: the mpv version, FFmpeg, libplacebo, and a digest of `mpv.exe` and its DLLs) and the sets made
with the same mpv, FFmpeg and libplacebo versions (`same_versions_as`).

## Where the results go

In `dist/release/<v>/validation/`, beside the files: the output of each run in step 4 (the pass and fail
counts and the foreground watcher's count), the package check's `report.json` with its previews, and
`check_installer.py`'s reports from `.cache/installer-qa`. Keep the whole `dist/release/<v>/` folder, with
`release.json` and the files exactly as uploaded, on a drive that is backed up: `dist/` is not in the
repository. `build_release.py` never writes or removes `validation/`, and does not build over a folder
that holds it ([step 3](#the-checklist)).

## The release files

`dist/release/<v>/`, from `scripts/build_release.py`:

| File | What it is | Uploaded |
|---|---|---|
| `LuxAcris-Setup-<v>-x64.exe` | the installer, from `scripts/build_installer.py` | yes |
| `LuxAcris-Extension-<v>.zip` | the extension of the commit for **Load unpacked**: `extension/`, with the licence texts its files name inside it (`LICENSES/`, `NOTICE`), and `README.txt` (`installer/extension-readme.txt`) | yes |
| `LuxAcris-Firefox-<version>.xpi` | exact signed add-on returned by Mozilla | when supplied |
| `firefox-updates.json` | Firefox update manifest naming the signed XPI and its SHA-256 | from the first signed add-on onward |
| `LuxAcris-Shader-Pack-<v>.zip` | the shader pack ([INSTALLER.md: Shader pack](../../INSTALLER.md#shader-pack)) | yes |
| `LuxAcris-Source-<v>.zip` | the commit's files, byte for byte the bundle's `Source/LuxAcris-source.zip`, which the installer is compiled from in the same build (the build stops when they differ; the copy inside the installer is not unpacked to compare) | yes |
| `LuxAcris-mpv-<build>.zip` | the player's mpv build the installer ships (`.tools\mpv-patched`, build `MPV_RELEASE`), packed as `scripts/mpv_update.py pack` packs it (no file times: the same build and version, the same bytes); `scripts/bootstrap.py` installs it in a checkout of `<v>`; refused unless it is that build with the files `installer/mpv-patches/SHA256SUMS` lists; with its own written offer, `SOURCE-OFFER.txt` ([third-party.md](third-party.md#source-offer)) | yes |
| `LuxAcris-mpv-<build>-Source.zip` | the mpv build's corresponding source, its changes and build scripts aside (the source zip holds them, `installer/mpv-patches`): `corresponding-source.txt` as the commit holds it and every file it names, from the runtime archive ([step 2](#the-checklist)); under the folder `LuxAcris-mpv-<build>-Source`; the mpv build's written offer and the installer's name it; left out of a draft whose mpv sources are not all kept | yes |
| `LuxAcris-Qt-PyInstaller-Source-<v>.zip` | the corresponding source of Qt, PySide6 with shiboken6, and the PyInstaller bootloader the installer ships: every archive `installer/offer-sources.json` names, as its project publishes it, from the offer's store ([step 2](#the-checklist)), and no other file of the store; under the folder `LuxAcris-Qt-PyInstaller-Source-<v>`; the installer's written offer names it; left out of a draft whose offer sources are not all kept or whose bundle holds a Qt or PySide6 file none of them covers | yes |
| `<file>.sha256`, `SHA256SUMS` | the SHA-256 of each file above, as the [install guide](../user-guide/install.md) tells users to check it | yes |
| `RELEASE-NOTES.md` | the release's description: the CHANGELOG's entry for `<v>`, the list of files, how to check them, and whether the installer is signed | as the description |
| `release.json` | the record: version, tag, commit, the uploaded files' SHA-256 (`files`, the two source zips among them), whether the installer was built, reused or left out, and signed, and the written offer's kept sources with their SHA-256, the files of the two source zips but the mpv zip's `corresponding-source.txt`, whose digest `installer/mpv-patches/SHA256SUMS` pins (`offer_sources`, and the mpv build's: `mpv_sources`; a draft: what is missing or differs, by file name, and the uncovered files) | no |

The extension's private key is never read and never packed: **Load unpacked** takes the extension's ID
from the manifest's public key, and a key file or a packed extension in `edge-extension/` stops the build.

The build stops when the tree is not clean or changes during the build, when the two versions differ,
when the CHANGELOG has no entry for `<v>` (or, without `--draft`, one not dated `## <v> (YYYY-MM-DD)`),
when the installer was built from another commit or did not finish, when its source offer has a field to
fill in, when a source the written offer names is not kept as `installer/offer-sources.json` pins it or the
bundle holds a Qt or PySide6 file none of them covers, when a source of the mpv build is not in the runtime archive as
`corresponding-source.txt` records it (a draft lists them in `release.json`, `offer_sources_missing`,
`offer_sources_uncovered` and `mpv_sources_missing`, and is not a release), when that record is not the one
`installer/mpv-patches/SHA256SUMS` pins for the mpv build (a draft too), when its bundle's source zip is not
the commit's, when a kept source changes between its check and its copy into its zip (the zip is removed), when
an uploaded file is 2 GiB or more (GitHub's limit for a release's file; a draft too: `GITHUB_LIMIT`), and when an
earlier folder holds more than the script writes (without `--replace`). A draft whose sources are not all kept,
or whose bundle holds a Qt or PySide6 file none of them covers, leaves that source zip out. The shader pack is made by the released tree's own
`scripts/build_shader_pack.py`.

### Reproducible

The same commit gives the same files, byte for byte, except the installer: PyInstaller and Inno Setup
write their build times into it, so its digest, its `.sha256`, its line in `SHA256SUMS` and its digest in
`release.json` differ from build to build. Every other file is dated by the commit or by a fixed time: the
two source zips' entries are stored (the sources are compressed archives already), in name order, each dated
1980-01-01 00:00 (`mpv_update.PACKED_AT`, as the mpv build's zip) with the same mode, so the same kept sources
give the same bytes.
`tests/test_build_release.py` builds a release twice and compares the files.

## Not released

**Deband for ReShade** is in no release, and `build_release.py` leaves it out (`LEFT_OUT`,
which `tests/test_build_release.py` holds the CHANGELOG entry to while it is listed):
`scripts/build_reshade_addon.py` builds it, but it has not been tried in a real game. Its source is
this repository; its package holds only compiled shaders ([plugins/deband-games.md](../plugins/deband-games.md#licence)).
The CHANGELOG says so.
