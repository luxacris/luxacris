# Testing

How to run the tests, what each tier needs, and the environment pitfalls. Tests never take
over the desktop: developers keep working while they run, so no test, fixture or probe steals
focus, comes to the foreground or covers the screen. This page says how to follow that rule.

## Tiers

| Tier | Command | Needs |
|---|---|---|
| Routine | `.venv\Scripts\python.exe -m pytest -q` | nothing; off-screen, muted, no focus; spreads over 4 workers ([Speed](#speed)) |
| Extension | `node --test tests/extension.test.cjs` | Node.js 22+ and `jsdom` (`npm ci` once). `npm test` runs the same file, but stops with `EPERM` before it starts where npm may not read the user profile folder (a restricted or sandboxed account); use `node --test` there |
| Real mpv and GPU | `python scripts/test_tiers.py --integration --no-routine` ([below](#real-gpu-and-hidden-desktop-tiers)) | the player's build, `.tools\mpv-patched\mpv.exe`, or `LUXACRIS_MPV` (`tests/conftest.py` pins it to that build where the caller sets none: INSTALLER.md, "The player's mpv build"), with the Vulkan loader the player would give it (`tests/conftest.py` and `tests/golden_frames.py` call `vulkan_loader.prepare`); renders off-screen with `--force-render=yes --mute=yes` |
| Installed Chromium extension | [Browser acceptance check](#browser-acceptance-check) | headless Chrome and Edge on Windows, FFmpeg and WebGPU for the local picture checks. The YouTube hand-off also needs network access, yt-dlp and a hidden desktop |
| Hidden desktop | `python scripts/test_tiers.py --hidden-desktop --no-routine` (`test_gear_toggle.py`, `test_player_input.py`, `test_hdr_hidden_desktop.py`, `test_doubler_desktop.py`, `test_prepare_desktop.py`, `test_hook_interface_desktop.py`, `test_player_messages_desktop.py`, `test_window_controls_desktop.py`, `test_offscreen_hidden_desktop.py`, `test_launcher_unattended_desktop.py`, `test_tour_desktop.py`, `test_front_changes_desktop.py`, `test_firefox_extension.py`, `test_extension_youtube.py`) | real popups, activation and mouse capture, real mpv renders, on a never-shown Win32 desktop (`tests/hidden_desktop.py`); the inner tests run only where their process is on a desktop other than the input desktop (`hidden_desktop.off_the_input_desktop`): `LUXACRIS_ON_HIDDEN_DESKTOP=1` set on the user's desktop skips them |
| Release | `python scripts/test_tiers.py --integration --release` (`LUXACRIS_RELEASE_TESTS=1`) | the real-GPU tests marked `release`, beyond the tier's representative subset ([below](#real-gpu-and-hidden-desktop-tiers)); before a release |
| Online | `LUXACRIS_ONLINE=1` with `LUXACRIS_INTEGRATION=1`, `-s` | public YouTube playback, resolution reload; subtitle tracks with `LUXACRIS_MULTILANG_VIDEO` (a YouTube ID of a video in Russian with English and German subtitles; without it that part is skipped); depends on YouTube |
| GPU matrix | `LUXACRIS_GPU_MATRIX=1` (`tests/test_gpu_matrix.py`) | real mpv on Direct3D 11, Vulkan and OpenGL |
| Desktop focus | `LUXACRIS_FOREGROUND_TESTS=1` | takes the foreground: only when nobody is using the PC |
| Display mode | `LUXACRIS_REFRESH_TESTS=1` (`tests/test_refresh_rate_real.py`, `tests/test_hdr_switch_real.py`) | changes the real display mode, or turns Windows HDR on (with HDR off on the display first), for a few seconds; only with the agreement of whoever uses the PC |
| Windows shell | `LUXACRIS_SHELL_TESTS=1` | real SMTC and jump-list calls under a throw-away AppID |
| Blu-ray sample | `LUXACRIS_BD_SAMPLE=<folder or .iso>` | `tests/test_local_disc_integration.py`'s last test |

The integration tier generates its own clips and subtitles, checks IPC, seeking,
speed, subtitle timing, every post-processing switch, shader bypass and shutdown. Its
screenshots go to `tmp_path`, never into `.cache`.
Off-screen checks exercise the GPU paths but do not certify what a visible window
shows; that is what the hidden-desktop tier and the browser acceptance check are for.

### Real-GPU and hidden-desktop tiers

A test that needs the real GPU, mpv or the Win32 desktop carries `@pytest.mark.integration` (or
`pytestmark`). Without `LUXACRIS_INTEGRATION=1` it skips; with it, only those tests are collected, so
the routine tests are not run a second time. The other opt-in tiers (`LUXACRIS_GPU_MATRIX`,
`LUXACRIS_REFRESH_TESTS`, ...) and `LUXACRIS_BD_SAMPLE` keep collecting everything.

Every mpv a test starts (a player, a warm-up, a preparation) compiles into the tests' own GPU
shader cache, never the user's `%TEMP%\LuxAcris\GpuShaders`: the autouse fixture
`tests_gpu_shader_cache` (`tests/conftest.py`) points `luxacris.backend.GPU_SHADER_CACHE`, and with it
the warm-up's and preparation's records (`luxacris-rca-warm.json`, `luxacris-prepared.json`), at
`TEST_GPU_CACHE` (`%TEMP%\LuxAcris-tests\GpuShaders`, kept between runs so Direct3D 11 does not
compile everything again; `LUXACRIS_TEST_GPU_CACHE` moves it). On a cold one (its first run, or after
it is cleared) FXC takes about 1.9 s a shader: `test_local_integration.py::test_display_output_mode_switches_at_runtime`
can time out there and pass warm, and a test that waits for a plugin the warm-up prepares
must wait for it explicitly (it would otherwise depend on a warm cache). A test that needs a cold cache points it
at its own `tmp_path`; one that must use the user's cache is marked `user_gpu_cache`. The player's generated
shader files and the warm-up's clips go to the tests' own folder too, never the user's `%TEMP%\LuxAcris\Shaders`:
`tests_shader_folder` points `config.SHADER_CACHE` and every module's copy of it (`SHADER_CACHE_USERS`) at
`TEST_SHADERS` (`%TEMP%\LuxAcris-tests\Shaders`, kept between runs; `LUXACRIS_TEST_SHADERS` moves it); a test
that reads the user's folder on purpose is marked `user_shader_folder`. The clips the tests make from their
own code (`tests/kept_clips.py`: Motion's pans, greys and stepped pictures, the quality tiers' ramps, the
encodes) are made once per machine into `%TEMP%\LuxAcris-tests\Clips`, the tests' own folder
(`LUXACRIS_TEST_CLIPS` moves it), and read there by every later run, worker and checkout; a test's own files
(shaders, screenshots) stay in its `tmp_path`. A clip's name (`<name>-<16 hex>.kept.<y4m|mkv>`) carries a
digest of the arguments and the text of the recipe's test file and `tests/kept_clips.py`, line endings aside (an
encode: the FFmpeg executable's size and modification time): an edit of a test file makes its clips again, once.
Each use marks a clip used; making a clip removes the files of its name no run used for 30 days (an earlier
version's clip, a killed run's part). A clip is made as a part and moved into place whole. The folder may be
cleared whenever no tests run. Shader names kept across launches (`luxacris.shader_names`) are off
in every test but `tests/test_shader_names.py`'s own (`no_kept_shader_names`).

`scripts/test_tiers.py` runs the tiers with one command and takes its locks itself, per pass. The
routine pass waits for the test-suite lock ([below](#the-locks)), so one routine suite runs on the machine at
a time: several suites in parallel take 10-20 min each instead of 1-2. Each GPU and
hidden-desktop pass runs under `scripts/locked_run.py` as class gate, so the routine
pass never holds the GPU lock. Run it in the [foreground watcher](#watching-the-foreground), not under
`locked_run` (under a GPU-lock holder the GPU passes take no second lock, and the routine pass holds the
GPU lock too). Run routine checks while you work through it as well, rather than a bare pytest of the
whole suite.

Nothing a hidden-desktop run starts outlives it: `tests/hidden_desktop.py`'s `run` starts its wrapper
suspended inside a kill-on-close Job object, so the command and every process it starts (an mpv, a
browser) are in the job, which ends them all when `run` returns: after a normal exit, after the
command's timeout (the wrapper ends the command), and after the wrapper's own limit (`GRACE_S` past
the timeout). `tests/test_safety_fixtures.py` checks the three cases with a command that leaves a
process of its own behind (routine; no window is made).

After a change to `installer/mpv-patches`, `luxacris/mpv_build.py` or `tests/test_mpv_patches_mpv.py`, run that test
file on the shipped build and on the new one (`LUXACRIS_MPV` naming it): each test passes or skips with a reason on
each. `test_tiers.py --integration` keeps the caller's `LUXACRIS_MPV`.

### The locks

Two locks are shared by every checkout of the machine: the GPU lock (`gpu-bench.lock`, taken by
`scripts/locked_run.py` and `scripts/jobs/gpulock.py`; the rules of its queue are in `locked_run.py`'s docstring)
and the test-suite lock (`test-suite.lock`, `scripts/test_tiers.py`'s routine pass). Each is a directory, made
atomically, with its waiters' tickets in `<lock>.queue` beside it. Where they are, in this order
(`locked_run.lock_path`, their one owner):

1. the lock's own switch, `LUXACRIS_GPU_LOCK` or `LUXACRIS_TESTS_LOCK` (a test's own lock, for example);
2. `LUXACRIS_LOCK_DIR`, the folder of both;
3. the per-user folder `%LOCALAPPDATA%\LuxAcris\locks`, made when it is first used.

Every tool and checkout that should queue together must see the same folder: set `LUXACRIS_LOCK_DIR` for all of
them, or for none. A Python from the Microsoft Store sees `%LOCALAPPDATA%` redirected into its package
(`%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.<version>_<id>\LocalCache\Local`), so its
per-user folder is not the other Pythons': `locked_run.py` says so once when it finds the folder redirected
(its real path differs). Set `LUXACRIS_LOCK_DIR` where Pythons of both kinds run. The folder must be on
this machine, never a network share: an owner counts as alive by its local pid and start time. A switch that
names something other than a lock (a link or a junction, or a folder that holds files other than the lock's own)
is never cleared, whoever owned it: `locked_run.py` and `jobs/gpulock.py` stop on it and say so, and nothing in it
is removed.

The GPU queue has two classes, `gate` (test runs) and `probe` (other short jobs): a waiting gate goes first, first
come, first served within a class, and a probe that has waited 20 minutes ranks with the gates. A wrapper of
`locked_run.py` for the same lock may add classes and act on its job while it runs (the extension point: the queue
section of `locked_run.py`); a ticket of a class a copy does not know ranks after its own classes, so its waiters
never wait for one. No such wrapper ships with this repository. `locked_run.py` and
`io_guard.py` start their command in a kill-on-close Job object (`scripts/jobs/winjob.py`):
when the wrapper ends, a process the command started, also one started outside the job, is ended too, and
the wrapper names it. The player pause counts a browser by its exe name (a page title does not count) and
an app in front that plays through its own media session. A window of the job's own processes never counts,
in front or on screen, so a test that plays in an on-screen window of its own (the `LUXACRIS_REFRESH_TESTS`
tests) runs under `locked_run.py` like any other GPU test.

| You want | Command |
|---|---|
| routine, then real GPU | `python scripts/test_tiers.py --integration` |
| real GPU only | `python scripts/test_tiers.py --integration --no-routine` |
| everything before a release | `python scripts/test_tiers.py --integration --hidden-desktop --release` |
| every GPU and hidden-desktop file a change picks, after the routine suite | `python scripts/test_tiers.py --integration --hidden-desktop --impact main..HEAD` |
| arguments for every pytest | after `--`, e.g. `-- --durations=50` |

A change's own check is lighter than any of these: the routine tests of the files it changes,
`node --test tests/extension.test.cjs` when it touches the extension, and a few of the
real-GPU or hidden-desktop files `scripts/test_impact.py main..HEAD --explain` lists for it (below), each under
`scripts/locked_run.py` as class gate, all in the [foreground watcher](#watching-the-foreground)
with 0 foreground changes. The whole tiers run before every release.

The real-GPU tier runs in two passes. The parallel pass runs `integration and not serial` on
`LUXACRIS_INTEGRATION_WORKERS` pytest-xdist workers (default 3; `0` runs the whole tier in one
process). The serial pass then runs `integration and serial` in one process. Mark a real-GPU test
`@pytest.mark.serial` when it
- times playback, frame pacing, seeks or a warm-up against the wall clock (a threshold in seconds);
- needs the GPU to itself (a benchmark, a real-time verdict for a 4K stream);
- takes a real lock, or changes the display or its refresh rate.
A real-GPU test can also be marked `@pytest.mark.release`: it is beyond the tier's representative
subset (the tier has a time budget of about 5 minutes) and runs only with `LUXACRIS_RELEASE_TESTS=1`
(`scripts/test_tiers.py --release`), before every release. The golden-frame cases outside the tier's
subset, the full test pack and the output-size matrix (`tests/test_output_sizes_mpv.py`: 30 cases, 2
per API in the tier) are marked so.
**Skips in a release run.** `--release` gives every pass `-rs`, so the log lists each skip with its reason,
and each real-GPU and hidden-desktop pass a skip record of its own (`LUXACRIS_SKIP_RECORD`:
`tests/conftest.py` writes a line when the test session starts, then one JSON line per skip, from the
controlling process, with whether the test is marked `release`). The routine pass has none: every
integration test skips there by design. After the passes it prints each recorded pass's skips by reason,
with counts, removes the records, and fails the run when a pass left no session line (`skip records`: the
check would pass with nothing checked), or when a test marked `release`, or a module skipped while it was
collected (its marks are not known), skipped for a reason that names none of the known opt-ins
(`release tests that skipped`; `test_tiers.OPT_INS`, [release.md](release.md#known-opt-ins)). An opt-in
the passes have is not one: a `LUXACRIS_BD_SAMPLE` the caller set reaches them, and then a skip that names
it fails the run. A skip that is fine for a release names its switch, so the check can tell it from one
that hides a test.
A serial test that lands on a worker skips with a reason. The hidden-desktop tier and the other
desktop tiers run in one process; `-n` with them is refused (`tests/conftest.py`).

Parallel real-GPU tests share the machine-wide shader caches (`%TEMP%\LuxAcris\Shaders` and
`GpuShaders`), as two players do; the generators write each shader through a unique temporary
name (`luxacris/shader_write.py`). Pipe names, temporary folders and launcher builds are unique per
process or test.

**Impact selection.** `python scripts/test_impact.py main..HEAD --explain` lists the real-GPU and
hidden-desktop test files a change needs, or `full`. Shared code (the fixtures, `hidden_desktop.py`,
the backend, the player windows, config, the shaders and mpv scripts) picks the whole tier, and so
does a product module that no tier file imports and its reviewed `MAP` does not cover. A product
module picks the tier files that import it directly plus its `MAP` entry; a test file or helper
picks itself and its importers; a script, or another file (a launcher, a data file), picks the files that
name it; a file under `tests/` that only routine tests name picks nothing, and one no test names picks the
whole tier; docs pick nothing. The hidden-desktop tier is every test file that calls
`tests/hidden_desktop.py`'s `run` (one that imports only its helpers is a routine file, and so is one
that calls `run` only to check the runner, with commands that make no window: `ROUTINE_RUNNERS` in
`scripts/test_impact.py`). Given a
base commit instead of a range (`main`), it compares the working tree, new files not yet added
among them. When a
feature gets a new real-GPU test file, add it to that feature's `MAP` entry.

**Closed windows.** An autouse fixture (`delete_closed_players` in `tests/conftest.py`) deletes the
player windows a test created and left hidden or closed, so later tests do not re-polish or process
events for them. The calls those windows left posted (a start of mpv queued when the window was made, a
settings write) run then, while the stand-ins the test's monkeypatch made still hold, and before the checks
of what a test reached (a real dialog, a thread left running). A fixture that keeps a window across tests
keeps it visible or holds it in a module-scoped fixture created before the test starts.

### Golden frames

`tests/test_golden_frames.py` (real-GPU tier) renders each plugin's shader (Denoise, Restore, Deband,
Chroma, Double, Upscale, Downscale, Motion, Sharpen, Dither) in its presets and forms, and three chains of them,
on Vulkan and on Direct3D 11, and compares two 96×96 crops of the window's picture with its reference,
`<set>/<api>/<case>.png` in this machine's reference set (`tests/golden_frames.py`; below). Each case is one paused frame of an input,
generated or stored (Restore's are low-bitrate H.264, `tests/data/golden/inputs/restore.mkv`, and 10-bit HEVC,
`restore10.mkv`; Denoise's carries deterministic noise of 4 codes, since on the clean scene it changes almost
nothing), through that shader alone or a chain's shaders in `config.PIPELINE` order, decoded in software, with
bilinear scalers and mpv's dither off around them, in a window that is never shown (`luxacris/mpv_probe.py`). A
case whose plugin keeps state from frame to frame steps that many frames forward first (`Case.steps`). The test
also checks that every shader's passes ran. Restore and Double run in their plain variants on both APIs and, on
Vulkan, also in the matrix-core variants the player uses on an allow-listed GPU (`-mma`; the chains use them on
Vulkan). A case whose plugin is not shipped in this build (Double's models ship separately) skips with that
reason; nothing else is compared in its place. The HDR cases tag the source PQ or HLG BT.2020 and show it on a
PQ BT.2020 output with nothing to tone-map.

| Plugin | Cases | Covers |
|---|---|---|
| Denoise | `denoise`, `denoise-strong` | each level: keeps grain and removes grain |
| | `denoise-medium-temporal`, `denoise-strong-temporal` | Temporal, three frames after the first of a clip whose noise is new on every frame |
| | `denoise-after`, `denoise-strong-after` | the form after the Dolby Vision enhancement layer, either level, on 10-bit PQ |
| Restore | `restore`, `restore-luma`, `restore-pq`, each also `-mma` | Compressed on H.264; luma only (Fit to this GPU's step); 10-bit HEVC tagged PQ on a PQ output (the HDR strength) |
| Deband | `deband`, `deband-compressed`, `deband-10bit` | Quality and Compressed on 8-bit bands, Quality on 10-bit bands |
| Chroma | `chroma` | Chroma · detail at the picture's size, on chroma with detail of its own; its form where Double runs is in `chain-pq` and `chain-odd` |
| Double | `double`, `double-stream`, each also `-mma`; `double-max-mma` | Double Movie; Double Stream at its default strength; Double Max on matrix cores, the only place the player runs it |
| | `double-stream-compressed`, `double-stream-pq` | Double Stream at the strengths the player gives it beside Restore: Compressed's on SDR; detail's on 10-bit PQ, shown on a PQ output |
| Upscale | `upscale` | 480×270 in a 640×360 window |
| Downscale | `downscale`, `downscale-pq`, `downscale-hlg` | SDR; 10-bit PQ and HLG sources on a PQ output |
| Motion | `motion` | Smooth, halfway between two frames of a pan, two frames after the first; the phase is forced (`motion_t`), so the picture never depends on the display's timing (that is `tests/test_motion_mpv.py`'s). Remove judder and Partial have no case of their own |
| Sharpen | `sharpen`, `sharpen-pq`, `sharpen-sdr-pq` | SDR; the HDR amount (PQ in and out); SDR video on a PQ output |
| Dither | `dither`, `dither-10bit` | error diffusion to 8 bits; to 10 bits, taken as a 16-bit picture (`Case.depth`) so that its codes survive; its pattern at one orientation in every case (below) |
| Chains | `chain-pq` | HDR10 480×270 enlarged 2×: Restore detail, Deband, Chroma · detail where Double runs, Double |
| | `chain-pq-dither` | the same with Dither to 10 bits last, as the player runs it on a 10-bit PQ output, taken as a 16-bit picture |
| | `chain-hlg` | HLG 1280×720 at half size: Restore detail, Deband, Chroma · detail, Downscale |
| | `chain-odd` | an odd width and height, 479×269 at 2.67×: Denoise, Restore detail, Deband, Chroma · detail where Double runs, Double, Upscale, Sharpen, Dither |

**Dither's phase.** Dither's pattern takes its next orientation with every render of the frame (libplacebo's
`frame`; [plugins/dither.md](../plugins/dither.md)), and a screenshot is a render too. How often mpv renders a
paused frame before its screenshot varies from start to start (a redraw more or less), so every case with Dither
(`dither`, `dither-10bit`, `chain-odd`, `chain-pq-dither`) makes it at one orientation, `DITHER_PHASE` in `tests/golden_frames.py`:
the one the references were taken at. Without it, the routine golden file fails now and then on
`vulkan/dither` or `vulkan/chain-odd` (the next render's picture). `test_dither_gives_one_picture_from_start_to_start_at_a_fixed_phase`
asks for one picture over three starts of two renders each; `test_dither_as_shipped_turns_its_pattern_with_every_render`
for a new one with every render as shipped (`mpv_probe.run(shots=...)`: screenshots one after another).

**Tolerance from data.** A set's json records, per case, the largest difference
of any of N repeat runs from the reference (the tolerance, max channel and mean in 8-bit codes; a
16-bit picture's values are divided by 257), the
difference the shader itself makes (its effect; a routine test requires effect > tolerance, so a shader
that stops running fails), and, per API, the GPU and driver mpv rendered on (from its log: libplacebo's
device properties) and the mpv build. On the RX 9070 XT (two driver versions, every mpv build measured) every case was bit-identical in each of 10 runs in separate mpv processes on each API, so all 68 references have a
tolerance of 0 and the test asks for the exact picture. The shaders' effects are 0.06 to 35 codes on average
(`dither-10bit` the smallest, at most 0.5 of an 8-bit code; `deband-10bit` 0.09, at most 1). Vulkan and
Direct3D 11 differ, so each API has its own references. Between the APIs (recorded as `vulkan_difference`; a
routine test requires it to be the stored pictures' difference, with its mean below the shader's effect on either
API, so a reference without the shader's work on one API fails; one made with another preset may not): most cases
differ by 1 to 2 codes; `restore-pq` by up to 10, `double-stream-pq` 11, `sharpen-sdr-pq` 17, the Denoise forms
after the enhancement layer 11 (`denoise-strong-after`) and 51 (`denoise-after`; 1,855 pixels, mean 0.054) and
the PQ and HLG Downscale cases 7, in few pixels (means 0.05 to 0.13); the HDR chains by up to 48 codes in 2,261 to
7,075 pixels (means 0.11 to 0.16), `chain-odd` by 2. Each shader is made through `luxacris/plugin_shaders.py` and the render waits for the
pass names read from the shader file itself; the routine `tests/test_plugin_shaders.py` makes every
case's shader on the CPU, so a renamed generator or pass breaks the routine tier, not only this one.

**Another GPU, driver or mpv build skips.** With a tolerance of 0, a driver or mpv update could round
differently and fail every case, so each render is compared only with the set made with its mpv build and
on its GPU and driver; where there is none, it skips with the reason and "regenerate references
(scripts/golden_frames.py)". The sets are the machine's, not the repository's: they are kept in
`.cache\golden` in the checkout, or in the folder `LUXACRIS_GOLDEN` names (one folder for several
checkouts); the repository holds only the stored inputs (`tests/data/golden/inputs`). Each mpv build and
driver has a set of its own (`references_for`), picked by the build (its version line and the digest of its
files) and the GPU and driver the render's log names: `references-<build>.json`, and
`references-<build>-<driver>.json` for another driver of a build that has a set (`<driver>`: the Direct3D 11
driver version, Windows' driver package), with the first 8 digits of the files digest after it for another
build with the same version line (a rebuild). A regeneration with a new build or on a new driver makes its set
beside the others and never writes over them; one with the build and driver of a stored set rewrites that
set, after a deliberate change. A build with no set skips: a machine's first `scripts/golden_frames.py` run
makes it. The tests render on the player's build (`tests/conftest.py`).
A case added later carries the day it was added (`Case.since`): a set made before that day is whole without
it (`keys_of`), and its build skips the case ("made before the case was added") until a `--case` run adds it.
A run that leaves the set holding every case of the day dates it anew; one that adds only some keeps the set's
day, and the set then also holds those (`set_day`). A set may be shared by several checkouts
(`LUXACRIS_GOLDEN`), so it may hold cases of newer code, which older code leaves alone.
A run takes about 4 s per case (mpv start and the GPU device included); on Direct3D 11 a chain takes 20 to
50 s and the HDR Restore cases about 13 s, the shaders compiling without a cache. The real-GPU tier renders
a representative subset (`TIER` in `tests/test_golden_frames.py`: every shader once, both APIs, the
matrix-core variants the player uses on the test GPU, Chroma and `downscale-hlg` on Direct3D 11, Motion and
`chain-odd` on Vulkan);
the other cases are marked `release`.

**Regenerate deliberately**, after a meant change to a shader's output, the bundled mpv or the driver,
and say why in the commit:

```
python scripts/locked_run.py golden -- python scripts/golden_frames.py          # 10 runs per case
python scripts/locked_run.py golden -- python scripts/golden_frames.py --check  # compare only
```

With `LUXACRIS_MPV` set, both commands use that build and its own set (a first run makes it); each run
records the build's versions and file digest in the set (`--record-build` only rewrites them). After an mpv
update, regenerate its set and check the new pictures against the old ones before committing them. New or
changed pictures (golden frames, the user guide's screenshots, the brand sheet's) are then listed with
`python tests/test_shipped_images.py --update` ([third-party.md](third-party.md#images-and-clips)).

A set matches a build by its version line and its file digest: a rebuild with the same version line but other
files (other libraries) is another build. Until it has a set of its own the tests skip it before rendering, the
reason naming both digests and the regeneration command, and a `--release` run fails on that skip (it names no
opt-in). `--check` and `--record-build` stop, naming the stored sets of the version line: there is no set of
this build (and `--record-build` never writes its digest into another build's set). Regenerate, and its set is
made beside the other build's.

`--inputs [NAME ...]` remakes the stored inputs (`restore.mkv`, `restore10.mkv`; all without a name);
Each run first renders one frame on each API to learn the GPU and driver, which pick its set. `--case` and
`--api` redo some references of that set, with its mpv build and run count; with a new build or on a new
driver the first part starts its set. Split
a full regeneration by case or API so that each lock hold stays under 10 minutes (10 runs of a Direct3D 11
chain take about 8). Regeneration renders without a shader cache (`--no-config`), as the tests do; keep it so: with a shader cache, Dither's later runs can show another render's pattern and its spread was no
longer 0.

## Speed

A routine run of whole folders (`pytest -q`, or `pytest -q tests`) spreads over pytest-xdist
workers, about three times faster than one process. The workers run at below-normal priority.

| You want | Do |
|---|---|
| more or fewer workers | `LUXACRIS_TEST_WORKERS=8` (default 4, leaving CPU for other work); `0` or `-n 0` for one process |
| one file or one test | name it: chosen files and tests run in one process, which starts faster than the workers |
| the slowest tests | `--durations=25` |

The GPU and desktop tiers (`LUXACRIS_INTEGRATION`, `LUXACRIS_HIDDEN_DESKTOP_TESTS`, `LUXACRIS_GPU_MATRIX`,
`LUXACRIS_FOREGROUND_TESTS`, `LUXACRIS_REFRESH_TESTS`, `LUXACRIS_SHELL_TESTS`, `LUXACRIS_ONLINE`) run in one process
unless asked: `LUXACRIS_INTEGRATION` takes `-n` (as `scripts/test_tiers.py` does, with its serial
marks: [Real-GPU and hidden-desktop tiers](#real-gpu-and-hidden-desktop-tiers)); the others refuse
it (`tests/conftest.py`). `--pdb` and `--collect-only` also run in one process.

A test that runs in parallel uses `tmp_path` (one folder per worker) and unique names for pipes and
locks, and never assumes its own command line contains `pytest` (a worker's is `python -c ...`).

### Writing fast tests

- Wait for a condition, not a fixed time: poll what the test checks (`QTest.qWaitFor`, a deadline
  loop) and set the product's timer constants small in the test (`POLL`, `RESUME_AFTER`,
  `PASSES_SETTLE_S`, `AUDIO_QUERY_MS`) rather than sleeping them out.
- A client of the player's own pipe (`browser_bridge.request`, a `QLocalSocket`) runs in a process of
  its own (`run_child` in `tests/test_local_pipes.py`), never on a thread beside the server: Qt's
  waits hold the interpreter's lock, so the test's thread stops until the client's wait gives up.
- A test of a race repeats under load before it is called fixed: 20 runs, one process each, while the
  routine suite runs beside it (a race that fails 1 run in 5 alone can pass 5 in a row).
- A real child process costs 0.1 to 0.5 s. Let it end as soon as its part is over, and share
  stateless ones (a live pid to point at) per module.
- Work repeated hundreds of times per test adds up: one `psutil.Process().parents()` call is
  about 20 ms on Windows; a test that needs it reads it once.
- Generated media for the GPU tiers: as short and small as the check needs.
- Never set the application's style or style sheet per test: Qt re-polishes every live widget, and
  the windows earlier tests closed are still alive, so it grew to 10 to 37 s per test late in a full
  `LUXACRIS_INTEGRATION=1` run. Use `styled_app()` from `tests/conftest.py`, which sets them only when
  they differ.
- After `loadfile`, wait for the new file's `playback-restart` (`mpv.load()` in
  `tests/test_picture_status_mpv.py`) instead of a fixed time.
- An autouse fixture that needs its own folder takes it from `private_folder` (`tests/conftest.py`),
  not from `tmp_path_factory.mktemp`: each `mktemp` lists the whole base folder to find the next free
  number, so three of them per test cost three scans that grow with the run.

### Per-test setup time

Measure it with `--durations=0` and add up the `setup` lines (pytest prints `call`, `setup` and
`teardown` separately). On the routine suite (`-n 8`) setup sums to about
13 ms per test over the workers; most of it is the tests' own fixtures: the player windows of
`test_previews`, `test_chroma` and `test_quality_tiers` (50–350 ms each). The local `LUXACRIS_INTEGRATION=1`
files spend 0.01–0.61 s in setup per test (only the first test of a module-scoped media fixture pays).

### What a test is for

A test guards behaviour that could break. Tests that guard nothing are removed:
- it asserts that a constant equals its own literal, unless the value is a contract with
  something outside the module (a saved-settings key, a file or IPC format, an ABI, a name ruled
  by [names.md](names.md));
- it can never fail (a tautology, or a loop whose every case is skipped);
- another test already makes the same assertions on the same path.

A test whose docstring names an incident (a date, a crash, a user report) stays unless another
test covers that incident. `tests/test_no_silent_fallbacks.py` and the desktop-safety fixtures
stay. Small tests with descriptive names are fine; parametrize only when bodies are identical.

## Selection switches

| Variable | Effect |
|---|---|
| `LUXACRIS_GPU_API` | the renderer API ([design 11.9](../local-player-design.md#119-vulkan-by-default)) |
| `LUXACRIS_HWDEC` | the decoder list, e.g. `auto-safe` to avoid Vulkan Video ([design 11.10](../local-player-design.md#1110-vulkan-video-by-default)) |
| `LUXACRIS_SUBTITLES_AS_ON_SDR` | `0`: subtitles on a PQ output blended in its signal, as upstream; otherwise as on an SDR output, where the player's mpv build carries it (on Vulkan with libplacebo 0020) ([design 8](../local-player-design.md#8-hdr--dolby-vision-display-output)) |
| `LUXACRIS_MPV`, `LUXACRIS_YT_DLP`, `LUXACRIS_DENO` | executables to use instead of `.tools` and PATH. Off means off: one that names no file (`LUXACRIS_DENO`: no full path to a file) is an error that names the switch (`config.missing_override`), never another copy. `LUXACRIS_MPV`: the player, a helper or a check does not start (`config.MissingOverride`; Deinterlacing Auto's check gives it as its reason). `LUXACRIS_YT_DLP`: Automatic has no copy, mpv's hook gets `ytdlp.NO_COPY`, pages fail with the reason, and neither player offers Download yt-dlp (a copy the user chooses on the yt-dlp page is theirs). `LUXACRIS_DENO`: no Deno, and both players tell yt-dlp `--no-js-runtimes` (`ytdlp.runtime_options`), so it finds none on PATH itself; a page that needs one fails with the reason; no Download Deno |
| `LUXACRIS_EXTENSION_ZIP`, `LUXACRIS_PLAYER_BUNDLE` | Release extension zip and matching frozen player folder for the [browser acceptance checks](#browser-acceptance-check). Set both for a release. Leave both unset to use the checkout. |
| `LUXACRIS_FFMPEG` | the FFmpeg the tests and scripts use to make clips, instead of `.tools\ffmpeg\bin\ffmpeg.exe` (a worktree without its own `.tools` sets it) |
| `LUXACRIS_TOOL_CHECK` | a Python file whose `check(args)` every FFmpeg call of `scripts/dv_remux.py` passes (it returns the command or raises to refuse it) and whose `refused(path)` decides `scripts/capture_user_guide.py --clip` (`scripts/tool_check.py`): for a site with files these scripts must never read. Without it nothing is checked; one that names no such file stops the script, and so does `LUXACRIS_PROTECTED_FOLDER` (a folder such a check refuses) set without it. Other programs and scripts are not checked |
| `LUXACRIS_GPU_LOCK`, `LUXACRIS_TESTS_LOCK`, `LUXACRIS_LOCK_DIR` | where the GPU and test-suite locks are ([The locks](#the-locks)) |
| `LUXACRIS_SKIP_RECORD` | a file `tests/conftest.py` appends each skip to (JSON lines: test, reason, marked `release`); `scripts/test_tiers.py --release` sets it per pass ([Real-GPU and hidden-desktop tiers](#real-gpu-and-hidden-desktop-tiers)) |
| `LUXACRIS_GOLDEN` | the folder of this machine's golden-frame reference sets (default `.cache\golden` in the checkout; `tests/golden_frames.py`) |
| `LUXACRIS_TEST_MEDIA` | the local test-media index the GPU tests read (`tests/media.py`; default `.cache/test-media.json` in the main checkout; without it those tests skip) |
| `LUXACRIS_RESHADE` | ReShade64.dll for the Deband-for-games tests (default: `.tools\reshade\ReShade64.dll`, which `bootstrap.py` does not fetch: ReShade 6.8.0 with add-on support, from reshade.me; without it they skip) |
| `LUXACRIS_STRICT_TIMING` | `1`: the tight timing limits measured where the tests were written (the shader warm-up's GUI-thread limits; Fit to this GPU's parts that need a GPU like the calibrated one of `tests/data/fit_to_gpu/`, strict on that GPU anyway); without it, limits with room for a slower or busier machine and a skip that names what was not checked |
| `LUXACRIS_D3D_WARP` | `1`: the ReShade test program (`scripts/reshade_harness`) uses Windows' software rasteriser instead of the GPU |
| `LUXACRIS_UPDATE_FIXTURES` | `1`: `tests/test_chroma_gpu.py` rewrites `tests/fixtures/chroma_edges.json` on Vulkan, from the shader texts `test_chroma` pins as verified; `tests/test_youtube_parity.py` rewrites `tests/fixtures/menu_pages.json` from what the player sends today |
| `LUXACRIS_INFO_SHOTS`, `LUXACRIS_SUBTITLE_SHOTS` | a folder where `tests/test_player_messages_mpv.py` and `tests/test_subtitles_console_mpv.py` save the frames they read |
| `LUXACRIS_HEAVY_STATEMENTS` | the length of `tests/test_user_shaders_mpv.py`'s slow-to-compile test shader (default 3000 statements) |

### The publication guards

The guards keep the tree fit to publish; each has an allow-list, every entry with its reason.
`python scripts/publication_guards.py` runs them all (`--history`: the secrets guard over every commit of every
branch too, printing commit, path and what, never the text; the secrets alone, as the published history starts
from one fresh first commit of a tree every guard passed). The guards:

- **Secrets** (`tests/test_secrets.py`): no private key (a PEM or PGP block, or the base64 of one: a PEM body is
  found by its first line), no copy of the extension's key outside its manifest (found by the key's modulus, so its
  private half too), no access token of a well-known form, credential in a URL or random-looking value assigned to
  a key, token, secret or password name (quoted or not: code, JSON, YAML, an environment file, a shell's
  `KEY=value`), and no key or certificate file (`.pem`, `.pfx`, `.p12`, `.key` ...). `--history` reads every
  commit's added lines, merges against their first parent, and the name of every file a commit added, copied or
  renamed (binary and empty ones too).
- **Invisible characters** (`tests/test_invisible_chars.py`): no zero-width character, BOM, bidirectional control,
  space other than the plain one, soft hyphen, control character (C0 but tab and line ends, DEL, C1) or other
  invisible character in a text file, and every text file UTF-8 (a file with a text suffix or a UTF-16 mark is
  read even with NULs in it). Source code writes such a character as an escape. A BOM is banned too, so a `.ps1` file with non-ASCII
  text (which Windows PowerShell 5.1 reads as UTF-8 only with one) needs an allow entry with its reason.
- **Clean text** (`tests/test_clean_text.py`): no user's profile folder under a real name, no developer identity
  (the copyright is held by "The Lux Acris authors"), no note cited by its date
  or item number rather than said in place (a citation wrapped across lines too), every relative link
  resolving (Markdown links with their anchors, HTML `href` and `src`); the shipped
  weights carry a version name. Films are named by neutral labels (`tests/media.py`).
- **Names** (`tests/test_old_names.py`, `tests/test_brand.py`): no ID from before Lux Acris, and the brand's rules ([names.md](names.md)).
- **Pictures** (`tests/test_shipped_images.py`): every tracked image, video or PDF lies in a folder whose generator
  draws it or renders it from synthetic input, or is one of the deck's three files (one open film, credited:
  [third-party.md](third-party.md#images-and-clips)), and is listed with its digest (`tests/data/pictures.json`); no
  page, style sheet or script embeds a film frame.
- **Licences** (`tests/test_licence.py`): every tracked file states its licence, and `reuse lint` passes.

Every switch is spelled `LUXACRIS_*`; a switch set under an earlier spelling is read by nothing, like any other
unknown variable.

## Running from a clean clone

The routine tier needs only the checkout and `pip install -e .[dev]` (what `setup.ps1` installs):
no `.tools`, no other checkout, no local media. A clean clone with a fresh venv runs it
as is. Its installer-build tests skip there, each naming what it lacks: PyInstaller (`.[build]`),
Inno Setup (`.tools\inno\ISCC.exe`) or the player's mpv build (`.tools\mpv-patched`;
[INSTALLER.md](../../INSTALLER.md#build)).

A checkout may have `.venv`, `.tools` and `node_modules` as directory symlinks (never junctions) to shared
copies elsewhere, for example in a git worktree. A checkout without its own `.venv` and `.tools` uses another
one's (`<main>` below):

```
<main>\.venv\Scripts\python.exe -m pytest -q
set LUXACRIS_MPV=<main>\.tools\mpv-patched\mpv.exe
set LUXACRIS_FFMPEG=<main>\.tools\ffmpeg\bin\ffmpeg.exe
```

Known environmental failures, not regressions:
- `tests/test_native_launcher.py` (it runs only under `LUXACRIS_INTEGRATION=1`): the
  launcher looks for `.venv` next to itself.

Known intermittent failures, cause not found:
- `tests/test_youtube_parity.py::test_a_cut_off_value_shows_in_full_above_the_tooltip` and
  `tests/test_shared_hooks.py::test_settings_rows_elide_and_keep_their_height`: now and then, under load on
  eight or more workers, a label that should be cut is not; never alone or in one process. The failed
  assertion prints how the row was laid out.
- `tests/test_local_view_integration.py::test_screenshots_as_shown_and_the_original_processed_pair`: under load
  the original and the plain shot can differ in about a hundred pixels of the middle row; the failed
  assertion prints the player's Dither, shaders and sizes.
- `tests/test_shader_warmup.py::test_deband_warmup_serves_the_player`: when six to eight Vulkan players start at
  once, the warm-up's mpv can lose its device creating the swapchain (`VK_ERROR_DEVICE_LOST`), and the job is not
  warmed. The test runs alone (`serial`); the failed assertion prints the warm-up's mpv log.

**Local test media.** The GPU tests that need media not in the repository (Dolby Vision, a picture marked interlaced) ask `tests/media.py` for them by name: `media.span('dolby-vision-8.1')` gives the
file and the start in it, from the index `.cache/test-media.json` in the main checkout (a
worktree reads its main checkout's) or the file `LUXACRIS_TEST_MEDIA` names. The media are not in the
repository; without the index, the name or the file the test skips and says why.

## Probes outside pytest

Inside pytest, `tests/conftest.py`'s autouse fixtures send every test's files to its own temp folders. An ad-hoc
script that makes a player window (directly or through a test helper) has none of them: it would write the
user's Playback log (`%LOCALAPPDATA%\LuxAcris\Logs`), Fit to this GPU's cache, the overlay log and the shared
presets and Your shaders settings. So every such script isolates itself first with `scripts/probe_env.py`:

- `probe_env.isolate(scratch)` (in the script, before it makes a window) sets `LUXACRIS_GPU_FIT_CACHE`,
  `LUXACRIS_LOG_DIR`, `LUXACRIS_OVERLAY_LOG`, `LUXACRIS_TEST_GPU_CACHE`, `LUXACRIS_DISPLAY_MARKER` and `LUXACRIS_HDR_MARKER` to
  paths under `scratch` (those not set already) and points the paths without a variable there: the shared
  presets and Your shaders files, Your shaders' folder and mpv's compiled-shader cache. The generated shaders go
  to the probes' folder, `%TEMP%\LuxAcris-probes\Shaders`, kept between probes (a warm start stays warm);
  `scripts/capture_user_guide.py` points the same paths away from the user's.
- `probe_env.py <scratch> -- <command…>` runs a command with the variables set, and nothing else; a test helper
  it calls points the paths without a variable at `scratch` itself (and turns the display switches off,
  [below](#the-display-switches)).
- The tests' window helpers (`make_youtube`, `make_local`, `make_window`, `make`, `film_window` through
  `make_window`, the Player harness of `tests/test_local_integration.py`) refuse to run outside pytest until
  the first four variables are set, naming the missing ones (`tests/isolation.py`, `tests/test_probe_env.py`).
- No guard sits in the player's own code: a tool that runs it gives it its own folders.

### The display switches

Both players ship with Match the display to the video on in their own windows, and with Turn on Windows HDR for HDR video
on, the YouTube player in its own window and in the page alike
(`local_refresh.MATCH_DEFAULT`, `local_hdr.DEFAULT`): with nothing saved, a video in full screen changes the
display's mode and an HDR video turns Windows HDR on. Both players ship with Motion on Auto (`config.DEFAULT_MOTION`). In the YouTube page Auto follows the current display rate. Both players' own windows check which modes fit the video.
The off-screen YouTube window and bridge tests use recorded display modes. The separate opt-in
`test_youtube_window_switches_and_restores_once` uses a muted 24 fps gradient and reads back the real mode before and after fullscreen.
Tests and probes start with Motion and the two display switches off:

- `tests/conftest.py` (`keep_local_features_contained`) sets the three defaults so for every test, besides
  refusing the real display APIs. A test of the shipped defaults asks for the `shipped_display_defaults`
  fixture and brings its fakes (`tests/test_refresh_rate.py`, `tests/test_hdr_switch.py`).
- `probe_env.isolate` and `probe_env.patch_modules` set the three so for a probe's player, in the process that
  calls them with `luxacris` importable; the tests' window helpers do it outside pytest too
  (`tests/isolation.py`). They do not reach another process: a command run through the wrapper
  (`probe_env.py <scratch> -- <command…>`) that makes its player itself, or a script that puts `luxacris` on
  its path only after `isolate`, calls `isolate` or `patch_modules` then, or saves both switches off in its
  player's settings. A probe that measures a switch saves it on in the settings it gives the player
  (`display/refresh_match` `same`, `display/hdr_switch` `on`).
- The two switches are not applied to the preparation's calibration clips (one is HDR10): the features ask
  `LocalPlayerWindow.calibrating` (`tests/test_hdr_switch.py`, `tests/test_refresh_rate.py`, at the shipped
  defaults). A Motion mode's own display rate still is, and Motion's Auto gives them what it gives films of their rate on
  this display (the preparation counts it: design 11.17, Default).
- A tool that makes a player without either (`luxacris/package_check.py`, `local_settings`) saves both off in
  its settings. Motion's Auto stays there: it reads the display's modes and changes nothing.

## Keeping the foreground

Every routine test leaves the foreground window unchanged.

- Windows are created off-screen (`-10000, -10000`), shown without activation
  (`WA_ShowWithoutActivating`) and, except popups, with `WindowDoesNotAcceptFocus`. Use
  `background_window()` from `tests/conftest.py`; the autouse fixture already applies it to
  `PlayerWindow` and its child windows.
- Qt popups (`Qt.Popup`) activate themselves on Windows even off-screen; `background_window()` turns
  them into non-activating tool windows. Test keyboard handling through the widget's own focus child
  (`widget.focusWidget()`, `QTest.keyClick(widget, ...)`), not through OS activation or
  `QApplication.focusWidget()`.
- Never call `activateWindow()`, `raise_()`, `SetForegroundWindow`, or rely on real OS focus in a
  routine test. Tests that genuinely need desktop focus are opt-in behind
  `LUXACRIS_FOREGROUND_TESTS=1` (`FOREGROUND` in `conftest.py`) and skipped by default.
- Tests that need a real popup, mouse capture or activation run in the [hidden-desktop tier](#tiers)
  (opt-in: `LUXACRIS_HIDDEN_DESKTOP_TESTS=1`), on a Win32 desktop of its own (`tests/hidden_desktop.py`:
  `CreateDesktop`, then `CreateProcess` with `lpDesktop`). Windows there activate for real, and the
  user's foreground never changes. Input is posted to the window Windows would route it to
  (`PostMessage`); `SendInput` cannot reach that desktop.
- Off-screen mpv still renders and is muted (the [real-GPU tier's](#tiers) flags), so GPU paths are
  exercised without sound in the user's session.
- A test's Firefox, and the one the release's signature check starts, is a copy of the installed Firefox
  (`scripts/firefox_copy.py`; the tests' `own_firefox()`) in `.tools/firefox/<version>/` (about 365 MB), its updates
  off by its own policy (`distribution/policies.json`, `DisableAppUpdate`), made when first started and again when the
  installed version changes; an older copy goes once no Firefox runs from it. Never start the installed Firefox from a
  test, a probe or a script, headless or windowed: at its start it applies an update Firefox has staged and starts
  again through its updater, outside the process that started it, on the user's desktop.
- Probes outside pytest ([above](#probes-outside-pytest)) follow the same rules. To inspect pixels of
  a real window, use `PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT)` on an off-screen or occluded
  window instead of moving it on-screen or grabbing the screen.

## Watching the foreground

Run every GPU and hidden-desktop suite, and any change to fixtures (the routine suite and
`LUXACRIS_INTEGRATION=1`), under the foreground watcher. It records each foreground change as Windows reports it (a window that
takes the foreground and gives it back within milliseconds too; where that hook cannot be set, it
samples `GetForegroundWindow()` every 50 ms and says so) and reports it with its process. The
expected result is no changes.

```
<main>\.venv\Scripts\python.exe <main>\scripts\fgwatch.py -- <main>\.venv\Scripts\python.exe -m pytest -q
```

Give absolute paths. The watcher exits with the command's status, or with 97 when
the command's own process tree took the foreground (other changes are listed but do not
count). How it tells the tree's windows:

- It knows the tree by pid and creation time, so a window the user opens under a pid an
  exited test process once had is the user's. A new foreground window's process is read at
  once (its creation time and the parent of every process) and judged against the tree as it
  was, so a test window whose process exits within milliseconds still counts as the tests'.
- It remembers every process of the tree it saw and holds each one open until it has exited,
  which keeps Windows from giving its pid to another process. A parent pid leads to the tree
  only for a child started while that pid was held as a tree process's: a pid alone may name a
  process that exited long ago.
- It records the parent of every process started during the run about every 100 ms, so a
  window whose ancestors lead to the tree through processes that have exited since (a
  launcher that returned) is the tests' when each of them was still running at a look after it
  started the next. An intermediate that exits within about 100 ms of starting the next process
  (a `cmd /c start` usually does) is not followed.
- A link through a process whose creation time cannot be read (access denied, or exited before
  any look) ends the chain, and a recorded pid whose process cannot be read when its window is
  seen is another process's (the tests' own processes can be read; one that has exited still
  counts). The suite starts no process the watcher cannot read, so a window of one would be
  missed.
- Each window counted as the tests' (`TEST`) is listed with the chain behind the verdict
  (`via`: pid, exe and creation time of each link, up to the process of the tree, marked
  `tree`). A window that was gone, with the thread that brought it in front, before it could
  be read counts too (`TEST?`).

Listed apart, not counted; look at each (the report says how many there were):

- `UNATTRIBUTED?`: a window of a process started during the run whose chain does not reach
  the tree, with its chain as far as it goes. It ended at a process running before the run, a
  service that starts programs for others, or at an intermediate that exited too soon. Such a
  window may be the tests' own: a command that runs WSL (a `bash` that resolves to
  `System32\bash.exe`) makes a Windows service start WSLg's `msrdc.exe` ("Remote Desktop"),
  which takes the foreground; WMI and the shell start programs the same way. It may as well be
  another program's (another checkout's tests, an updater).
- `TERMINAL?`: a Windows Terminal window. It shows a console program's window with no parent
  link to it, and nothing tells a console the tests started from the user's own (a Win+R `cmd`),
  nor a new terminal from a tab opened in a running one (the suite starts hidden console hosts
  all the time).

The user's: windows of processes running before the run, including one such a process opens
for the tests (a URL handed to a running browser, a file opened through the shell in a running
app).

## Threads, sleeps and clocks

- Never stand in for `time.sleep` or `time.monotonic`: they are every thread's, so a
  thread left by another test runs your fake. Give the code under test its own hook and
  patch that: `wait` in `scripts/locked_run.py`, for example.
- Steer a fake player or a fake clock by the job's progress (a file it writes or waits for,
  the number of polls), not by windows of wall-clock time: at full CPU load the job starts
  late and the loop polls late.
- A test stops the threads it starts. The autouse `no_leaked_threads` fixture
  (`tests/conftest.py`) looks at the threads a test started every 20 ms for up to 2 s after
  it ends, and fails the test if one is still alive that was, in any look, a non-daemon
  thread or a daemon thread found polling: at a sleep call (`time.sleep(`, `kernel32.Sleep(`,
  case-insensitive), or in a timed wait (`Event.wait(timeout)`, `Condition.wait(timeout)`,
  `queue.get(timeout=...)`). An idle daemon worker in an untimed wait may stay. It does not
  see a thread polling in C code (a blocking native call with its own timeout loop) or one
  whose sleep call is spelled another way.
- A stall test (a heartbeat's longest gap against a limit) times only what it is about. Do the
  rest before the heartbeat starts or after it ends: a pool's first submit (the GUI thread waits
  until Windows runs the new thread: 136 ms at 32 busy processes; the player's own worker starts
  as the player is made, `tests/test_gui_thread_costs.py`), a shader's first generation,
  a fixture's in-place file writes. Where a property can be checked without the clock (which
  thread did the work), check that too: under load the process can go without the CPU for 70 ms
  or more. To see what fills a gap, run the test with the stack sampler
  `scripts/stallprobe.py` (`PYTHONPATH=scripts`, `-p stallprobe`).
- Compare a process snapshot (`_ppid_map`) with psutil's live walk only over a look in which the
  tree did not change (psutil's answers before and after it agree): a `locked_run` starts
  `wevtutil` and PowerShell children, each with a conhost, while it waits.
- Steer a test of two processes by their state (a ticket in the queue, a file), not by how many
  chunks or seconds the other has left.
- A test of a shader's first picture loads that shader file for the first time in that mpv: a
  file loaded before, even one since taken out of `glsl-shaders`, can show another first picture
  (`tests/test_denoise_player.py`).

## Display pitfalls on an HDR desktop

- On an HDR desktop (PQ, BT.2020, 10 bits) a window gets a 10-bit
  swapchain even for SDR video. A window off every display gets an 8-bit one, and under
  Vulkan only sRGB surface formats. So off-screen tests that need HDR output use
  Direct3D 11 (`hdr_swapchain` fixture, `tests/conftest.py`). The Vulkan HDR path is
  tested on the hidden desktop (`tests/test_hdr_hidden_desktop.py`). It needs Windows HDR on
  the primary display: with HDR off it skips, naming the display and what the display probe read;
  with HDR on every test it runs must pass, none skipped.
- Windows clamps a top-level window to about the desktop's size (a 5120×1440 request
  became 3844×2108 on a 4K desktop), off-screen too. A test that needs a larger or an exact output
  size renders into a native child window sized in device pixels with `SetWindowPos`
  (`tests/test_output_sizes_mpv.py`).
- Shader-cache entries depend on the output target, which depends on the window's state
  (never shown, shown off-screen, on screen). A probe comparing two processes must render
  both into windows in the same state. The reasoning is in the `luxacris/shader_warmup.py`
  docstring.
- GPU timings vary from run to run (the GPU's clocks change): compare variants only within one session,
  interleaved, never against a timing from another run.

## Continuous integration

`.github/workflows/ci.yml` runs on GitHub Actions for every push and pull request to `main`, and by hand
(`workflow_dispatch`): one job on a hosted Windows runner (no GPU), Python 3.12.10 and Node.js 22.
`pip install -e .[dev]` and `npm ci` install each on its own; each check runs once what
it needs is installed (the extension tests: npm; the rest: pip), and reports even when one before it failed. A newer
push to a pull request cancels its older run; every push to `main` keeps its own:

| Step | Command |
|---|---|
| Browser scripts are current | `python -m luxacris.browser_shaders --check` |
| Publication guards | `python scripts/publication_guards.py --history` ([above](#the-publication-guards); the checkout has every commit) |
| REUSE lint | `python -m reuse lint` |
| Layers | `python -m pytest -q -p no:cacheprovider tests/test_layers.py` |
| Extension tests | `node --test tests/extension.test.cjs` |
| Routine tier | `python -m pytest -q -p no:cacheprovider -rs` (4 workers; `-rs` lists every skip with its reason) |

CI installs what the release is built and checked with: the installer's Python, and every Python package
at the version `.github/constraints.txt` names, the ones its isolated builds fetch included (setuptools,
poetry-core); `npm ci` installs `package-lock.json`'s Node packages. The job sets `PIP_CONSTRAINT` (what pip
installs) and `PIP_BUILD_CONSTRAINT` (its isolated builds) to the file. The file pins pip too: the first
install step puts that pip in place of the runner image's, so the commit chooses the installer. No pip cache
is restored: pip would install a wheel it built under earlier build pins. A new upstream release changes
nothing there until that file does: a newer version comes in a commit that changes the file and passes the
tiers on it. Python, PySide6, shiboken6 and QtAwesome are `scripts/build_installer.py`'s pins
(`tests/test_installer_build.py` checks that they agree).

What stays on a developer's PC: every opt-in tier of [Tiers](#tiers) (real mpv and GPU, hidden desktop, release,
online, GPU matrix, desktop focus, display mode, Windows shell, Blu-ray sample). Without their switch their tests
skip, so CI selects none of them. The runner has no `.tools`: `scripts/bootstrap.py` is not run (it downloads the player's mpv
build and Deno, and no routine test needs either). The tests that
need numpy, scipy or torch, the installer build (PyInstaller, Inno Setup, the player's mpv build) or the local
test-media index skip and say why. No test reaches the network: only the
install steps (and the actions' own setup) download.

A routine test does not rest on the PC it runs on. The account can be an elevated administrator, whose programs
make what the Administrators group owns where they name no owner: a test's pipe server holds its name as the
player's does (`local_pipes.reserve`), so this user owns it. Windows holds a window to about the desktop's size,
and the runner's desktop is small: a test that sizes a window past it lifts that limit (`any_size` in
`tests/test_player_layout.py`). `time.monotonic()` starts at no set point, so it can read less than any interval a
test sets: a time that means "never yet" starts at `float('-inf')`, not 0.0.

The workflow has read-only permissions and does not keep the checkout's token. Each action is pinned by its
commit, with the release in a comment: to update one, take the new release's commit from the action's
repository and change both.

To check a change to the workflow before it runs there, reproduce it in a clean clone of the branch (no `.venv`,
`.tools` or `node_modules` links): a fresh venv of Python 3.12.10 first on `PATH`, Node.js 22, no `LUXACRIS_*`
variable, `PIP_CONSTRAINT` and `PIP_BUILD_CONSTRAINT` set to
`.github/constraints.txt`, then each step's command in order, under the
[foreground watcher](#watching-the-foreground). [actionlint](https://github.com/rhysd/actionlint) checks the file.

## Other test runs

- Installer: `python scripts/check_installer.py` and the build's own checks; see
  [INSTALLER.md](../../INSTALLER.md), "Validate a build".
- Browser acceptance: the automated commands and installed-build checklist below.
- Another PC: the test pack (`python -m luxacris.test_pack`, or `luxacris-core.exe --test-pack` in an installed
  build), [COMPATIBILITY.md](../../COMPATIBILITY.md#test-pack-another-pc).

- The user guide's screenshots (`docs/user-guide/*.png`): `python scripts/locked_run.py guide-shots --
  python scripts/capture_user_guide.py` (about a minute; `--clip` for a prepared clip, `--out` elsewhere),
  under `scripts/fgwatch.py`: a synthetic clip it makes with ffmpeg, the local player
  off-screen and muted with every file in a temporary folder, the picture read with PrintWindow and
  the console and the menu with Qt's `grab()`; never the screen, never a film. Its rows:
  `tests/test_user_guide_rows.py` checks that every menu path the guide names in bold
  (`**Video ▸ Refresh rate ▸ Sync video to the display**`), the menus table and the Picture settings
  table exist in the live menu, and warns with the rows the guide never mentions.

## Browser acceptance check

Run each command from the checkout in PowerShell. For a release, set `$env:LUXACRIS_EXTENSION_ZIP`
to the release zip and `$env:LUXACRIS_PLAYER_BUNDLE` to the matching `dist/bundle/LuxAcris`
from that build. Setting only one stops either check and names the missing variable. Leave both
unset for the checkout extension and player. Each command reports its inputs in a `Browser check inputs`
line. A release result gives the zip name and the frozen player's source commit. Both checks use
fresh, muted headless Chrome and Edge profiles. Each result names the browser (`-v`) or the reason
it skipped (`-rs`; `-rA`, in the online check's command, also prints what each of its follow cases saw). The
foreground watcher should report zero changes.

```powershell
$python = (Resolve-Path .venv\Scripts\python.exe).Path

# Local pages and the real toolbar popup
$env:LUXACRIS_INTEGRATION = '1'
& $python scripts/fgwatch.py -- $python scripts/locked_run.py --class gate --limit 600 browser-pages -- $python -m pytest -v -rs tests/test_extension_pages.py

# Signed-out YouTube playback on a hidden desktop
$env:LUXACRIS_ONLINE = '1'
$env:LUXACRIS_HIDDEN_DESKTOP_TESTS = '1'
& $python scripts/fgwatch.py -- $python scripts/locked_run.py --class gate --limit 14400 browser-player -- $python -m pytest -v -rA tests/test_extension_youtube.py
```

The local checks read the installed version, measure Saturation on a synthetic video, check
Deband's state and select just the embedded video's site. They exercise refusal, a grant after
the popup reopens, and the optional cookies permission. The test records the origin the popup
requests and supplies the permission answer in its temporary profile.

The online check changes the native host name in its unpacked worker and registers the copied
host under that unique name for the selected browser. The browser profile, player settings, logs,
yt-dlp and Deno caches, and temporary files belong to the run. Closing the check removes them and its registration.
The next run cleans up interrupted sessions. The installed browser and player keep their own
connection and settings throughout. The check opens the detached player at the muted page's playback position,
seeks with a page shortcut, verifies that the page stays paused while the player advances, and
switches back at the player's position. Its `follow` cases (`autoplay`, `list` and `autoplay-off`, each In the
page and in a detached window, each a result of its own) hand off a short public video and let the player reach the
end: the video YouTube's Autoplay picks plays in the player after YouTube's countdown, once the ads YouTube plays
first have played in the page; a two-video list's next entry plays in the player; with YouTube's Autoplay off,
YouTube's end screen and the player stay at the end. Each case checks that order, that the page shows no line but
the hand-off's and, once an ad showed, the ad's, and that nothing clicks YouTube's player. Signed out in a headless
browser, YouTube's own player stopped a long video (2026-12-09) with its error ("Something went wrong") 38 to 48 s
after it started and about 20 s after a seek, with or without the extension, so the first video is short and ends
first; a case skips, saying so, where YouTube's player shows its error on that video before its end, or where
YouTube's ads play for more than seven minutes. In the page the check sees the playback, not the picture over the
page (a headless browser has no window). It cannot show a signed-in page or a viewer's own YouTube settings. Each
child of the check holds its own time limit (`TIMEOUT`); the command's is their sum. The checkout copy uses its virtual environment and mpv build.
The bundle copy uses its packaged native host, launcher, frozen core and mpv. The check compares the
bundle's source commit and frozen-core fingerprint with the checkout before starting a bundle. Older cores cannot redirect settings.
Run the online check with yt-dlp available to the checkout, and Deno where the video needs it.

The check sets `LUXACRIS_TEST_SETTINGS_DIR` only in the environment of the processes it starts.
The player reads it once at startup. It names an existing, absolute, writable folder for the run's INI files.
An unusable destination stops the checked player with the path and reason. Without the switch, the
stores live under `HKCU\Software\LuxAcris` on Windows.
Setting this switch requires control of the player's launch environment. It grants no additional Windows permissions.

| Store | Contents and readers |
|---|---|
| `LocalPlayer` | Local window, playback, display switching, subtitles, audio and file-player features. |
| `BrowserPlayer` | YouTube window, stream resolution, playback and display switching. |
| `Picture` | Both players' HDR output, Post-processing, preset selection, Defaults and changes to presets. Also the file player's automatic crop preference, and the other choices both players share (`settings_check.PlayerSettings`: the sound's, Screenshots', Browser sign-in's and Use my yt-dlp config and plugins), each taken once from the store that held it before. Post-processing controls save their working fields for the preset in effect. HDR output, the remembered Motion mode, the Motion rate cap and automatic crop are shared across presets. Double from, Shrink, Enlarge, Chroma and the Double model each have a separate key under `pipeline/`. Fine threshold and grain each have a key under `fine/<strength>/`. Named presets keep these and their Post-processing fields under `working/<preset id>/`. Defaults uses the same keys without that prefix. On first launch the player copies missing picture choices from both stores, assigning each player's working fields to the preset it was using. A 1.0.1 band table is copied as one choice. A written Rescale choice takes precedence over an omitted one. If both stores omit it, a selected preset uses the shipped value and an inactive preset keeps its own value. The local value wins where both players saved the same choice. It marks the copy complete after both stores have been read successfully. An interrupted copy resumes at the missing keys. Both older stores retain their picture keys. |
| `Presets` | User presets, selection rules and the step-down ladder. Read by both players. |
| `YourShaders` | Shared shader list, check results and previously run texts. Read by both players. |
| `Maintenance` | Extractor updates, mpv updates and new-version checks. Shared by both players. Browser setup also reads and writes all three switches. |

**By hand for a release.** Follow [release step 5](release.md#the-checklist) for Load unpacked,
the visible permission prompt, signed-in playback, picture placement and sound.

**When checking the browser controls by hand.** Use one controlling browser.

1. Pause a YouTube video at a recognisable time and set 1.5× speed. Turn the
   switch on: the native player stays paused at that time and speed.
2. Open a recommended video, then visit Home or search and choose another. The
   video follows in the page; detached mode keeps its own screen and full screen.
3. Use YouTube's play/pause, seek, volume, captions, speed and quality controls.
   Open Post-processing, choose High under Sharpening and turn Rescale
   off, and press B twice. Every switch and choice comes back as selected.
4. Enter YouTube full screen with its button or F; leave with Esc. Repeat in
   detached mode. Use the gear and the switch from the keyboard, and type
   normally in comments.
5. Switch back during normal playback and, where available, while YouTube's player shows
   something other than the video. Check position, speed and pause once the video shows again;
   YouTube keeps its volume and mute settings. At the end of a recording only the last
   moment of the page's video plays silently. An ad that follows plays on the page.
6. Scroll and resize the browser, change zoom, open settings, switch tabs and
   apps, minimise and restore. The video stays aligned or hides; it never covers
   another app. Detach and reattach while paused and while playing: no seek or
   reload.
7. Choose Detached window, then close the native window. Browser playback
   recovers; turning the switch on launches a fresh player.

In Firefox (the temporary add-on, COMPATIBILITY.md "Firefox on Windows") run the same steps.
`tests/test_firefox_extension.py` covers part of them without a visible browser. Its integration
tests install the folder and the `.xpi` in headless Firefox, then reach the native host through a
temporary current-user registration that the test removes again, from Firefox and from a fork's stand-in (the tests'
Firefox under another program name). Its hidden-desktop tests keep processing off, place a real player's picture over
a test page's player in a windowed Firefox, checked against Firefox's own picture of the page while the window is
dragged and resized, and check that a page says whether Firefox's fingerprinting protection hides its place.
