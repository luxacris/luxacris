# mpv security updates

The players can run an mpv build newer than the installer's without a full release: a build
Lux Acris tested and signed. This page says what ships (`luxacris/mpv_updates.py`). How to
sign and publish a build is in [INSTALLER.md](../../INSTALLER.md#sign-and-publish-an-mpv-update).

**Built, and off.** The manifest's host and the signing key are not set in this version, so
`MANIFEST_URL` is the placeholder (`https://manifest-host.invalid/…`, a name that never
resolves) and `PUBLIC_KEYS` is empty. Until both are set, nothing is contacted and Browser setup says
"mpv security updates are off: this version of the player has no update address yet."

**The player's own builds only.** An update is a whole build made by `build-mpv.sh`
(INSTALLER.md, [The player's mpv build](../../INSTALLER.md#the-players-mpv-build)), packed by
`scripts/mpv_update.py pack`, and it replaces the whole runtime: the staged folder holds `mpv.exe`, its
libplacebo and every other DLL, the licences, `SHA256SUMS` and `luxacris-install.json`, and the player runs
that `mpv.exe`, which loads its DLLs from its own folder, never the installer's. So a patched libplacebo never
runs with another build's `mpv.exe`. A stock build (shinchiro's: one `mpv.exe`) is refused, because it lacks
the patches. The marks the patches leave in `mpv.exe`, the libplacebo DLL and FFmpeg's libavcodec DLL are one list,
`luxacris/mpv_build.py` `MARKS`; `build-mpv.sh` checks it, the updater checks it before an update is staged,
and the players check the libplacebo marks of the mpv they start. A new patch adds its mark there
(`tests/test_mpv_build.py` fails, and `build-mpv.sh` stops, until it has one).

## What happens

| Step | What | Where |
|---|---|---|
| Check | Weekly, 60 s after a player starts (both players, installed builds only); a failed or interrupted check retries after a day. Its own setting, `HKCU\Software\LuxAcris\Maintenance\updateMpv`, on by default like yt-dlp's (`updateExtractor`). The claim and the lock are yt-dlp's (`component_updates.due`, `locked`), in their own folder | `check_for_update`, `start_optional_update` |
| Manifest | One file at `MANIFEST_URL`, at most 256 KiB: `{"format": 1, "manifest": "<JSON text>", "signature": "<hex>"}`. The signature is Ed25519 (RFC 8032) over the manifest text's UTF-8 bytes, by a key in `PUBLIC_KEYS` (several allow a rotation) | `verified_manifest`, `signed` |
| Fields | `component` "mpv"; `build` (the build's release tag, YYYYMMDD, as its `luxacris-install.json` names it); `mpv_version` (the second word of `mpv --version`'s first line); `urls` (1 to 4, tried in order); `size` (at most 256 MiB) and `sha256` of the archive; `files` (archive path → SHA-256, at most 1024: every file of the build, see Own build); `sequence` (an integer that grows with every manifest; the signing script uses the Unix time); `issued` and `expires` (UTC, `2026-10-21T12:00:00Z`; the signing time and, by default, 30 days later; `expires` must be after `issued` and at most 90 days after it, `VALIDITY_LIMIT`); optional `min_app`, `max_app` (the player versions that may run it) and `notice` (one line) | `manifest_fields` |
| Replay and freshness | Every check refuses, with the reason in the status, a manifest that has expired ("Update deferred: the update manifest expired on 20 Nov 2026 12:00 UTC"), one whose `issued` lies more than an hour ahead of this PC's clock (`CLOCK_SKEW`: "… is dated 21 Oct 2026 12:00 UTC, later than this PC's clock"), one issued before the newest manifest this PC accepted ("… was issued before one already seen (<that date>)") and one whose `sequence` is lower than the highest this PC accepted ("… is older than one already seen"); the same manifest fetched again is taken. Nothing is downloaded and the check is tried again after a day. So an old, validly signed manifest cannot bring back an old build, and a mirror or network that keeps serving one stops being believed once it expires: the status then says so instead of "mpv is up to date". A manifest that passes is accepted: its `issued` and `sequence` are kept in `state.json` (`issued`, `sequence`; the player's own update folder) even when its download then fails. The dates guard the check only: a build staged while its manifest was valid keeps running after the manifest expires, and its signed manifest is checked again at selection without the dates. 90 days and an hour are chosen, not measured | `fresh`, `check_for_update` |
| Hosts | HTTPS only, port 443, no user info: the manifest's own host, `github.com` and `*.githubusercontent.com`. Every redirect is checked with the same rule (`component_updates.TrustedRedirects`). Downloads are bounded by size and by yt-dlp's 10-minute deadline | `trusted_archive`, `download` |
| Own build | A manifest whose `files` lack `mpv.exe`, `luxacris-install.json`, `SHA256SUMS` or exactly one `libplacebo-<API>.dll` is refused before anything is downloaded. After extraction, before anything of the update runs: `SHA256SUMS` lists exactly the other files with the same digests, `luxacris-install.json` names `build` and the SHA-256 of that `SHA256SUMS`, `mpv.exe` names its libplacebo DLL (its import), and `mpv.exe`, the DLL and the libavcodec DLL carry every mark of `MARKS`. A refused build is never staged, the mpv the player has keeps running, the check waits a week, and the status says why: "mpv build 20261105 was refused: it is not the player's own build: it has no luxacris-install.json and no SHA256SUMS; the installed mpv runs" (or "… its libplacebo lacks the player's change for the HDR frame average weighted by picture area …", "… its files are not the set its SHA256SUMS lists …", "… its luxacris-install.json is for another build …", "… its mpv.exe does not load its libplacebo-372.dll …"). The selection never runs a staged or active build without these files either; Playback info then says "… · the security update 20261105 was refused: it is not the player's own build: …" | `mpv_build.own_build`, `names_problem` |
| Which builds | Only one newer than everything this PC runs for this player version (the installer's, the active and the staged build); never one set aside (the status says so: "mpv build 20261105 was set aside (it did not start); the installed mpv runs"); never one whose `min_app`/`max_app` excludes this player (the status says it comes with the installer) | `installed_build`, `fits_app` |
| Staging | The archive must match `size` and `sha256`. Only the listed files are extracted (a .zip by Python, a .7z by Windows' own `%SystemRoot%\System32\tar.exe`, never one on PATH), each checked against its digest, into `%LOCALAPPDATA%\LuxAcris\Updates\mpv\<build>.<pid>.partial\`, and moved to `…\mpv\<build>\` only after the smoke test, with the signed manifest beside the files (`signed-manifest.json`). The record in `state.json` keeps the manifest's fields, the player version that staged it and each file's size and time | `extract`, `unpack`, `record_of` |
| Smoke test | In a window that is never shown (`mpv_probe`), at below-normal priority, no audio: `mpv --version` names `mpv_version`; then 1 s of `av://lavfi:testsrc2` at 640×360 through `--vo=gpu-next` on the player's GPU API, with software decoding and the shipped Deband, Sharpen and Dither shaders (the player's default presets). It passes when mpv exits with 0 after playing, its log file has no `[e]` line, and every one of the three shaders' passes ran | `smoke_test`, `smoke_arguments` |
| Activation | At the next start of a player, never mid-session: the launch's selection, before the window is built, promotes a staged build to active, verifies its signed manifest again (the same build, files and version), checks every file's digest and holds the files open for the session (`selected_mpv`, kept per process). The active build becomes `previous`. Only a build staged by this player version, which its `min_app`/`max_app` allow, runs: after an app upgrade the next check downloads and smoke-tests it again with the new version's shaders. A selection that finds the update folder busy (another player committing a check) at the launch's early call is not kept; at the first mpv start it is, and Playback info says why the installed mpv runs | `selected_mpv`, `usable`, `config.executable` |
| Failed start | A start is good once the update shows its first frame (mpv's `playback-restart`). When it gives no IPC answer within the backend's 10 s, cannot be started, exits before answering, or answers and then exits or loses its GPU device before the first frame, the session runs the installer's mpv from then on: the backend restarts with it (`MpvBackend._fall_back`), or the player's own recovery does (a crash after answering resumes the file; a device loss already scheduled the player's restart, so no second restart spends its budget). The failure strikes the build only when the installer's mpv then gets as far in the same session (answers, or shows a frame when the update failed after answering), so a driver reset or a slow PC alone does not count. The update's first frame clears its strikes; 2 strikes in a row set it aside for good (`rejected`, with the reason) | `failed`, `started` |
| Pruning | After each check: every build folder except the active, previous and staged builds newer than the installer's, and abandoned partial downloads. A build another running player holds stays until it exits | `prune` |
| Installer | A bundled build the same or newer than a cached one wins: the cached one is never selected and is pruned at the next check | `validated_path` |
| Warm-up | The shader warm-up's record is keyed by the mpv executable it runs (`shader_warmup._identity`: size and mtime, and `shader_warmup.PROGRAMS`, the player's version of the warm jobs' options), so after activation the programs are compiled again in the background, as after an install | `shader_warmup.py` |
| Uninstall | `%LOCALAPPDATA%\LuxAcris\Updates` (yt-dlp's and mpv's caches) is removed | `installer/luxacris.iss` |
| The mpv a player starts | At each mpv start (`app.py`, any mpv: installed, update or `LUXACRIS_MPV`): the libplacebo DLL beside `mpv.exe` is read once per file for the marks; an mpv without one beside it (a static build) lacks them. When one is missing, the HDR output and Tone curve pages carry a Warning, "This mpv is not the player's own build, so HDR video can look different: …" with what differs (the `effect` of each missing mark that changes how HDR video looks: the frame average, the black, the Dolby Vision enhancement layer, MaxCLL), and the Playback log says so once per mpv | `mpv_build.hdr_notice`, `display_integration.read_build_marks` |

## What the user sees

- **Browser setup ▸ More options**: the switch *Automatically install mpv security updates*, a
  note, the build the players run ("The players run mpv build 20261029 (installed).", "… build
  20261105 (security update).", "… (security update) from the next launch.") and the last check
  ("Last checked 06 Nov 2026: mpv build 20261105 (security update) is ready for the next start of
  the player", "Update deferred: …", or why the check is off). A check that ends on an error of its own (its result not saved) says so in the player's log: "mpv security update: the check did not finish (<why>)", the reason without a path, or "another update was running" where its result waited for the update lock in vain; another player holding the lock at the start is the one checking, and nothing is said. While the check cannot run (no
  address or key in this build) the switch shows off and greyed, and the line says why; the saved
  setting is kept. A build set aside is named with its reason. The guide is not a player: it reads
  the state without promoting, holding or hashing anything (`planned_text` compares the files'
  sizes and times recorded at staging).
- **Playback info (I) in both players**: a line after Renderer, "mpv: build 20261029 (installed)"
  or "mpv: build 20261105 (security update)". After a failed start: "mpv: build 20261029
  (installed) · the security update 20261105 did not start (no answer within 10 seconds); tried
  again at the next start" (or "; set aside" after the second strike); in later sessions "· the
  security update 20261105 was set aside: …" with the reason. An mpv without a recorded build
  (`LUXACRIS_MPV` elsewhere) has no line. A source checkout has no updates: its line names the mpv it runs,
  its own build or `LUXACRIS_MPV`'s, as said at mpv's start (`mpv_updates.checkout_text`; INSTALLER.md, "The
  player's mpv build").
- The Playback log records the fallback: "the mpv security update did not start (…); starting the
  installed mpv".

## Cost

- Selecting an active build verifies its manifest and hashes its files once per process, at the launch,
  before the window: 135–139 ms in all to read and hash the 240 files (164 MB) of build 20261024 with the files in the OS cache
  (3 runs); a cold read is slower and was not measured. Without an update (or with the check off) nothing is read. A good start with no strikes to
  clear never takes the update lock.
- The own-build check of a staged update: 3.2–3.5 ms after its files are hashed (build 20261024, 3 runs). The
  players' check at each mpv start reads the libplacebo DLL (1.4 MB) once per file: 1.0 ms (3 runs).
- The smoke test runs once per staged build, in the background check: 2.14 and 2.42 s for build
  20260928 on Vulkan (RX 9070 XT, two runs, without a shader cache), every Deband,
  Sharpen and Dither pass ran, no error line, 0 foreground changes. Direct3D 11 compiles through
  FXC and takes longer (not measured; the timeout is 120 s).

## Tests

- Routine: `tests/test_mpv_updates.py` (throwaway keys made at test time, a fake server, no
  network): signature and fields, hosts and redirects, staging and activation, failed checks,
  mirrors, which builds are taken, the installer winning, pruning, the setting, 7z through Windows'
  tar, failed starts and strikes, the backend's fallbacks (cannot start, no answer, exit before
  answering, crash before the first frame, device loss with the player's restart pending), a busy
  update folder, odd `state.json` values, an app upgrade past `max_app`, a replayed manifest, the
  dates (missing, malformed, expired, dated ahead of the clock beyond and within the skew, issued
  before the newest accepted, valid for too long, tampered after signing, the newest issue date kept
  even when the download fails, a staged build running after its manifest expired), the manifest
  checked again at selection, the guide never hashing, the smoke test's priority, the guide's and
  the overlay's lines, the warm-up identity, the key, signing (dated, `--days`, `--previous`), renewing (the
  published fields kept, unknown ones too, new dates and sequence, no archive or smoke test, the same refusals,
  a new key the app lists, a `--sequence` outside 1 to 2^53 and an `--out` that is the `--previous` file) and
  verifying (an expired manifest refused, `--previous`) scripts, and the archive script; own builds only: a stock build refused before its download, a build
  without each mark, a mismatched set (another build's `mpv.exe`, a record of another release or another
  `SHA256SUMS`, part of the build, a file outside it, another or a second libplacebo DLL), a staged stock
  build never selected, and `pack` and `sign` refusing the same.
  `tests/test_mpv_build.py`: every patch has its mark, `build-mpv.sh` checks the marks through `MARKS` only and
  with the standard library alone, the checkout's own build passes, the layout's reasons, the start check
  reading only the libplacebo DLL once. `tests/test_no_silent_fallbacks.py`: the HDR pages' Warning and the
  Playback log line for a stock mpv. `tests/test_extension_setup.py`: the switch, greyed with the off reason.
- Real mpv and GPU: `tests/test_mpv_updates_mpv.py`: the installed build passes the smoke test, a
  shader that does not compile fails it, and a wrong version fails before playing.

## Open questions

1. The manifest's host (and a mirror for the archives): one constant, `MANIFEST_URL`.
2. Who keeps the signing key, and where (offline, outside the repository; `scripts/mpv_update.py
   keygen` encrypts it with a passphrase). Whoever keeps it renews the manifest
   (`scripts/mpv_update.py renew`) before it expires (every 30 days by default), or the players stop taking updates.
3. Whether the check stays on by default once it is configured (now: on, like yt-dlp's).
