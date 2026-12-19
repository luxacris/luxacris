# Architecture

How the code is laid out, and the machinery that several features share. Each
plugin's own behaviour is on its page in [../plugins/](../plugins/). The local
player's design and its numbered decisions are in
[../local-player-design.md](../local-player-design.md).

## Processes

Lux Acris is a Python + PySide6 application that drives a separate **mpv** process
(vo `gpu-next`, libplacebo) over a named pipe. No libmpv DLL and no Python decoding
or rendering. No shell command is ever built from a video URL.

| Process | Started by | Role |
|---|---|---|
| Browser player (`python -m luxacris`, `LuxAcris-Browser.exe`) | user, browser host | the YouTube player of Lux Acris for the browser: web video through yt-dlp |
| Local player (`python -m luxacris --local`, `LuxAcris.exe`) | user, Explorer "Open with" | Lux Acris: local files, folders, discs |
| mpv | the player | decoding, rendering, GPU shaders, audio output |
| Native host (`luxacris/native_host.py`) | Edge / Chrome native messaging | framed stdio → the player's local IPC |
| Matrix-core probe (`python -m luxacris.matrix_cores`, `luxacris-core.exe --probe-matrix-cores`) | the player, once per session | Vulkan device and cooperative-matrix query in a child process |
| Shader warm-up (a hidden mpv) | the player | compiles Denoise, Restore, Deband, Chroma and Double for this GPU in the background |
| AI tools (`python -m luxacris.local_mcp`) | an MCP client (an assistant), on stdio | the local player's control channel as tools, over its local pipe ([control.md](control.md)) |

## Layers

The product's Python is in seven layers. A module imports only from its own layer and the layers
listed for it; nothing imports the browser, tools, games or installer layers except the installer.
`tests/test_layers.py` reads every import with ast (top-level, in functions and under
`TYPE_CHECKING`, without running a module; loading code by path or from a string counts as an import by a computed name) and owns the full module lists: a new module is placed
in a layer there. Each layer also has a list of the outside packages it may import (the standard
library; Qt and Cryptodome where they are used; PyInstaller in the installer; the MCP SDK and anyio in
the tools); any other fails.

| Layer | Modules | May import | Never |
|---|---|---|---|
| shaders | the generators (`rca/`, `pmp_deband/`, `doubler/`, `denoise`, `upscale`, `downscale`, `motion`, `sharpen`, `dither`, `chroma`, `room`) and what they share: `hook_gate`, `shader_write`, `shader_forms`, `atomic_file`, `pixel_formats`, `shader_names`, `gpu_context` (mpv's GPU contexts), `plugin_shaders` (the registry and the pass names) | nothing else | Qt, mpv or any process or native code (`subprocess`, `multiprocessing`, `ctypes` and the other routes the test lists), torch |
| core | Qt-free, below the player: the display (`display_output`, `display_probe`, `display_mode`, `display_hdr`, `display_menu`), the GPU (`gpu_api`, `matrix_cores`, `mpv_probe`, `mpv_build`), `picture_status`, `quality_tiers`, `presets`, `user_shaders`, media facts (`media_colour`, `manifests`, `chapters`, `storyboards`, `udf`), and the local player's Qt-free parts (`local_library`, `local_sdr`, `local_tone`). Not pure: it starts processes (`matrix_cores`, `mpv_probe`) and binds them to the player's lifetime (`child_jobs`), calls Win32 through ctypes (13 modules; `display_probe` also the registry) and reaches the network (`manifests`, `storyboards`) | shaders | Qt |
| player | both players: `app` and its parts (`player_controls` … `player_failures`), `local_app` and most `local_*`, `player_ui`, `backend`, `config`, the updates, diagnostics, the test pack, and the browser player's side (`browser_bridge`, `browser_protocol`, `attached_overlay`) | core, shaders | |
| browser | the extension's Python side: `native_host`, `browser_shaders`, `web_*` (and `edge-extension/`) | player, core, shaders | |
| tools | `local_mcp`: the AI tools over the local player's control channel (the optional extra `mcp`) | player, core, shaders | a network listener |
| games | `game_deband`, `scripts/build_reshade_addon.py` (and `games/reshade/`) | shaders | |
| installer | `installer/`, and the build and launcher scripts (`build_installer.py`, `frozen_entry.py`, `bootstrap.py`, ...) | all of the above | |

`config` is in the player layer: `config.executable()` finds yt-dlp and mpv through `ytdlp` and
`mpv_updates`, whose settings are Qt's (`QSettings`, also in `component_updates`). No product module imports development code (the
scripts no layer lists, `tests/`) or torch. Imports by a computed name are listed in the test
(`plugin_shaders.module`, `browser_shaders.script`), with the modules they can name.

The licences cut across the layers once: Restore, Double, Sharpen and Dither, with the helpers they
share (`hook_gate`, `pixel_formats`, `shader_write`, `atomic_file`, `gpu_context`, and the package's `__init__`) and the browser's `web_restore`,
`web_double`, `web_sharpen` and `web_glsl`, are Apache-2.0 and import only Apache-2.0 modules, in functions too
(`tests/test_licence.py`); every other module, `matrix_cores` among them, is GPL-3.0-or-later, but
those of Deband, Downscale, Motion, Upscale, Denoise and Chroma (with Deband's browser and games
versions) and `shader_forms`, GPL-3.0-only
([README](../../README.md#licence), "Licence").

The test also allows no import cycle between the units of the shader and core layers (a unit: a
top-level module or package), except one, with its reason in the test: Restore's matrix-core passes
(`rca.mma`, in functions) are written by Double's matrix-core emitter (`doubler.glsl`), while Double
builds on Restore's GLSL. The player layer still has cycles through in-function imports, which the
test does not check: `config` with `mpv_updates` and `ytdlp`, `component_updates` with
`deno_runtime`, `local_addresses` with `local_ytdlp`, and `player_ui` with the dialogs it opens
(`extension_setup`, `pipeline_editor`, `user_shader_editor`).

## Modules

**Shared by both players**
- `app.py`: `PlayerWindow`: its state (`__init__`), the window and its layout hooks, the
  key filter, settings restore, full screen and close, and `main()`. The local player is its
  subclass: it differs through the hooks the base calls and by overriding methods of the base,
  which it calls with `super()`; see [design §2](../local-player-design.md). The rest of the
  class is in mixins, one module each, which `PlayerWindow` inherits; `app` still exports the
  names other modules and tests import from it:
  - `player_controls`: the playback commands (keys, wheel, volume, chapters, frames, seeking);
  - `player_next`: what plays next: Shuffle, Repeat and Play the next file automatically (one state each, kept in
    the window's settings), Up next, and Next and Previous through a page's playlist (`page_playlist`, a feature
    both windows have; the local player adds its files);
  - `player_source`: opening a source, yt-dlp's options, the quality list;
  - `player_subtitles`: subtitles and the track list;
  - `player_picture`: the Post-processing settings, presets and `apply_picture`;
  - `player_shaders`: each plugin's shader for this video, Auto's choices and the waits for
    background compiles (the one module that reads `SHADER_CACHE`);
  - `player_stages`: what runs, as the menus' values and the status lines say it;
  - `player_passes`: the pass check on vo-passes (design §10 R1–R5) and the Processing lines;
  - `player_info`: the I overlay and the stats line;
  - `player_motion`, `player_rate`: Motion, video sync and the delays; the picture rate and the
    field check;
  - `player_fit`: Fit to this GPU's cost readings and steps;
  - `player_prepare`: the HDR output warmed ahead and the preparation for this GPU;
  - `player_display`: the display and the HDR output;
  - `player_events`: mpv's events, the renderer and decoder, restarts after a loss;
  - `player_failures`: mpv's errors and shader failures.

  A new file, or none: `player_events._forget_video` runs `_init_video` again (the video's own facts: its
  parameters, Dolby Vision profile, transfer, size, bitrate), forgets the layer read (`display.el_composed`) and
  calls each part's reset of its per-video state: `_forget_video_rate` (`player_rate`),
  `_forget_video_formats` (`player_shaders`), `_forget_video_failures` (`player_failures`), `_forget_video_hooks`
  (`player_passes`), `_forget_video_motion` (`player_motion`), `_forget_video_info` (`player_info`), then
  `_tier_reset` (`player_fit`), `_forget_passes` (`player_info`) and `_forget_target` (`player_display`).

  A part may set up its own state on a new window too: `__init__` calls `_init_restart` (`player_events`),
  `_init_motion` (`player_motion`), `_init_fit` and `_init_cost` (`player_fit`), `_init_rca`, `_init_doubler`,
  `_init_shader_store`, `_init_dither`, `_init_sharpen`, `_init_denoise`, `_init_downscale_upscale`,
  `_init_chroma`, `_init_deband`, `_init_room` (`player_shaders`), `_init_prepare` (`player_prepare`), `_init_rate`
  (`player_rate`), `_init_failures` (`player_failures`), `_init_passes`, `_init_hooks` (`player_passes`),
  `_init_info` (`player_info`), `_init_picture` (`player_picture`), `_init_subtitles` (`player_subtitles`),
  `_init_playback`, `_init_source` (`player_source`), `_init_video`, `_init_renderer` (`player_events`),
  `_init_scaling` (`player_stages`), `_init_display` (`player_display`), `_init_power` (`player_fit`),
  `_init_controls` (`player_controls`) and `_init_next` (`player_next`)
  where their start values stood;
  `tests/test_player_state.py` keeps them out of `__init__`.

  A test patches a module-level name where it is used now (`player_shaders.SHADER_CACHE`).
- `player_ui.py`: the chrome over the mpv surface (controls, gear menu).
- Both players show seek-bar thumbnails with `preview_popup.py`. The YouTube window gets its tiles from
  the video's storyboard through `window_previews.py`.
- `backend.py`: the mpv process and nonblocking JSON IPC.
- `config.py`: source and quality selection, the post-processing properties,
  `PIPELINE` and `with_stage`.
- `picture_status.py`: which picture stages really run, read back from mpv
  (`vo-passes`, `video-params`, `video-target-params`). It feeds the I overlay,
  the menus and the stats line. Its rules: design §10 R1–R5.
- `quality_tiers.py`: Fit to this GPU (no Qt): pass times to costs, the frame
  budget, the ranked steps, its texts, the GPU identity and the cost cache
  ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)).
- `gpu_api.py`: the renderer and the decoder (`hwdec`); the rules are design
  [11.9](../local-player-design.md#119-vulkan-by-default) and
  [11.10](../local-player-design.md#1110-vulkan-video-by-default).
- `display_output.py`, `display_probe.py`: HDR output, the display's peak,
  primaries and SDR white.
- `display_integration.py`, `display_menu.py`: a player's HDR output (probe, target, status,
  I overlay lines) and its pages as data, for both players' gear menus and the browser's
  in-page menu; `local_tone.py` and `local_sdr.py` hold those rows' texts.
- `brand.py`, `design_tokens.py`: names, logo, palette and type
  ([names.md](names.md), [../brand/design-code.md](../brand/design-code.md)).

**Shaders.** Each plugin's generator writes mpv user-shader text for the video's
size, format and options.
- `rca/`: Restore.
- `pmp_deband/`: Deband.
- `doubler/`: Double.
- `denoise.py`: Denoise.
- `upscale.py`: Upscale.
- `downscale.py`: Downscale.
- `chroma.py`: Chroma.
- `motion.py`: Motion.
- `sharpen.py`: Sharpen.
- `dither.py`: Dither.
- `game_deband.py`: Deband for ReShade (the add-on's Direct3D shaders, from Deband's generator).
- `hook_gate.py`: the shared `//!WHEN` gate.
- `gpu_context.py`: mpv's GPU contexts and the API each is (Double's per-API layout; `gpu_api` and
  `matrix_cores` re-export it).
- `shader_write.py`: shader files written through a temporary file of the writer's own, and the
  hook-interface header every generated shader carries ([../plugins/hook-interface.md](../plugins/hook-interface.md)).
- `shader_forms.py`: the forms of a plugin's shader file for another hook stage, before the film grain and
  after a Dolby Vision full enhancement layer (GPL-3.0-only).
- `atomic_file.py`: a file written whole (a temporary file beside it, then one replace), the one
  routine for it in the tree, for the generators, the players and the scripts alike; what writers
  differ in (encoding, line ends, fsync, retries while another process holds the file) is a parameter.
  `tests/test_atomic_file.py` refuses a hand-rolled copy and lists the moves that are not writes.
- `matrix_cores.py`: the shared matrix-core decision (in the core layer: it probes the GPU).
- `shader_warmup.py`: the background compile (in the player layer: it runs mpv).

**Local player only:** `local_app.py` and the `local_*.py` modules (addresses, audio, audio extras, control, discs, features, film, HDR, instance, keys, library, media, open, pipes, previews, queue, refresh, release, SDR, shell, speed, tone, tour, UI, view, volume, yt-dlp), plus `display_mode.py`, `previews.py`,
`view_math.py`, `win_com.py`, `win_smtc.py` and
`win_jumplist.py`. Their design sections are named in each module's docstring.
`gpu_prepare.py` (no Qt: what to prepare for this GPU, its record and progress) and
`prepare_screen.py` (the preparation's lanes, the warm-up mpvs it runs side by side, and its screen) are the first-launch preparation
([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)).

**Browser integration**
- `browser_protocol.py`: the allow-listed command surface.
- `browser_bridge.py`: the current-user local IPC server.
- `local_pipes.py`: the players' pipes (this one and the local player's hand-off): names per user,
  session and install folder; the server holds the pipe's first instance (owner and access this user
  only, no read or write from a lower integrity); a client sends nothing to a pipe that is not this user's
  own in this session or that a low-integrity (sandboxed) process serves. A same-user program at
  medium integrity or above that takes the name first is not told apart. The hand-off pipe also carries
  the local player's control channel, which answers only a client of this user in this session at medium
  integrity or above (`client_problem`; [control.md](control.md)).
- `native_host.py`.
- `attached_overlay.py`: video aligned with a browser tab: in Edge and Chrome with the tab's renderer window,
  in Firefox, which draws all its tabs in one window, with the place on the screen the page gives
  (`overlay.js`, `mozInnerScreenX/Y`), checked against that window and kept relative to it. The page's last
  report of each recent size of its area is kept (`KEPT_SIZES`; Firefox: the place, for each client size): the
  window back at one of those sizes (out of full screen) places the picture by that report until the page's next,
  only where the page's last report shows the page as it was: the same video's title, the same zoom and, where both
  give one, the same scroll (`same_page`; the page gives none in full screen, where YouTube scrolls as it will).
  In Edge and Chrome a report from before the window's last move or resize that fits no renderer, at a size with no
  report kept, waits for the page's next (`WAITING`): the playing picture stays as it is while it lies within the
  page's area (the page's renderer as it is now). Firefox has no window of the page's area to wait by: at a size
  with no place kept (into full screen) it hides until the page's report.
- `signin.py`: the opt-in YouTube sign-in.
- `storyboards.py`, `chapters.py`, `subtitles.py`.
- The extension itself is in `edge-extension/`; its picture processing on other sites is in
  `edge-extension/processing/`, with the WGSL generated from the player's plugins by
  `web_deband.py`, `web_restore.py`, `web_double.py` and `browser_shaders.py`; Restore's and
  Double's are the player's GLSL passes translated by `web_glsl.py`
  ([browser-processing.md](browser-processing.md)).
- From a checkout, `install-browser.ps1` registers the native host and builds its
  console-free launcher with Windows' bundled .NET Framework compiler
  (`scripts/build_native_host.py`). Rerun it on a checkout that still uses the older
  command-shell launcher.
- Firefox gets the same `edge-extension/` files with its own manifest and the licence texts they
  name (`scripts/extension_licences.py`), built by
  `scripts/build_firefox_extension.py` into `build/firefox-extension` and its `.xpi`
  (`install-browser.ps1 -Browser firefox`). The launcher passes on the add-on ID Firefox starts it
  with, and `native_host.caller` tells Firefox from Chromium by it (the browser process the player
  watches; the host's status says whether the player follows that browser's window, `inPage`, which the
  extension reads with what the page says to decide In the page: `shared.js` `inPageOff`). Firefox runs
  its host in a job object it ends with the connection, so `start_player` starts the player out of it
  (`CREATE_BREAKAWAY_FROM_JOB`); where the job may not be left, the player starts inside it and the host
  says so on stderr (Firefox's Browser Console).
- The background takes the desktop player's control messages only from the top frame of a YouTube
  tab, and checks their video against the tab's address (`pageUrl` in `background.js`): in both
  Chromium and Firefox a content
  script's `sender.url` stays at the address its page had when the script started (Chromium) or first
  sent a message (Firefox), and YouTube moves between videos in that one document.
- YouTube may change its control markup. While native playback is active the
  extension shows its own small menu in YouTube's settings place; with the switch
  off, YouTube's menu is untouched (`intercept` in `edge-extension/player-controls.js`).
  Its controls act only on the user's own events (`LuxAcris.trusted` in `shared.js`:
  `event.isTrusted`), never on a click or key a page script makes; the icons they show are
  the manifest's only web-accessible resources, under a per-session address (`use_dynamic_url`).
  Browser-only settings (autoplay, ambient mode) are not mapped to mpv. The audio track YouTube's player
  plays goes with a handoff of the page's own video and is set back at a return (`edge-extension/page-audio.js`,
  in YouTube's world; `luxacris/youtube_audio.py`).

**Install and diagnostics**
- `component_updates.py`: the yt-dlp the player downloads when the user asks, and its updates (the player ships none; `ytdlp.py` finds the copy that runs).
- `release_check.py`: new versions of the players: GitHub's latest release, once a day, said by a notice (`player_ui.NoticeBanner`); the local player's page is `local_release.py` ([local-player-design.md 11.33](../local-player-design.md#1133-new-versions)).
- `mpv_updates.py`: signed mpv security updates ([mpv-updates.md](mpv-updates.md)); `config.executable('mpv')`
  asks it which mpv this process runs.
- `extension_setup.py`: the browser setup guide.
- `settings_check.py`: whether the players' settings are saved: each store read at the start and after its writes, a refusal logged with Windows' answer, and the window's Warning on its settings banner or the page's note ([local-player-design.md 11.25](../local-player-design.md#1125-player-messages-errors-and-live-numbers)).
- `package_check.py` (`luxacris-core.exe --package-check`, [INSTALLER.md](../../INSTALLER.md#validate-a-build)).
- `offscreen.py`: windows kept off the user's desktop (off-screen, never activated) and the mpv options that
  render and mute there; the package check's windows and the tests' (`tests/conftest.py`).
- `diagnostics.py` (`python -m luxacris.diagnostics`; the local player's Save diagnostics…).
- `test_pack.py` (`python -m luxacris.test_pack`, `luxacris-core.exe --test-pack`): the checks for another PC.
- `mpv_probe.py`: one mpv run in a window that is never shown (the two above and the golden-frame tests).
- `mpv_build.py`: the player's own mpv build: its layout and its patches' marks ([mpv-updates.md](mpv-updates.md)).
- `plugin_shaders.py`: each plugin's shader generator and pass-name pattern (`SHADER_NAMES`) in one place, for
  the player, the test pack and the golden-frame tests.
- The installer is in `installer/`, built by `scripts/build_installer.py`
  ([INSTALLER.md](../../INSTALLER.md)).

## The picture chain

The shader order is one list, `config.PIPELINE`: denoise, restore, deband, custom,
chroma, double, custom_double, upscale, downscale, custom_scaled, motion, sharpen, custom_output,
room, dither (the `custom` stages: the viewer's own shaders). `with_stage` places every
shader by it. libplacebo runs hooks by stage (LUMA/CHROMA → MAIN → OUTPUT), and
in list order within a stage. The order and its measurements:
[design 11.12](../local-player-design.md#1112-pipeline-order-measured).

**Padded planes.** Vulkan Video hands planes over at the coded size (H.264 1080p
arrives as 1920×1088). Plane hooks accept a plane up to `hook_gate.PAD` - 1 (63)
pixels larger than the picture (`hook_gate.plane_gate`) and process
only the picture. A pass-list check turns Restore or Deband off, visibly, if they
did not run.

**Output sizes.** Nothing in the chain is generated for one window size. Whether Double and Downscale run, the
player's rows predict from the rectangle mpv reports
(`picture_status.Scaling.doubles`, `downscale_range`), and the pass-list check holds them to it: where the
rows say Double, Upscale or Downscale runs, a scaler whose passes do not render is turned off, visibly
(`PlayerWindow._scaler_expected`).
`tests/test_output_sizes_mpv.py` runs the whole chain at 2560×1080, 3440×1440,
5120×1440, 1365×767 and 1919×1081 on Vulkan and Direct3D 11: libplacebo runs the
stages the rows predict, and no edge or position differs from mpv's own scalers.
The integration tier
runs two of those sizes; the full matrix runs before a release
([testing.md](testing.md#tiers)).

**Off means off.** An effect that cannot run is off, and its row says why.
Another method is never substituted silently (`tests/test_no_silent_fallbacks.py`).

## Shader cache and warm-up

mpv's shader cache (`config.GPU_SHADER_CACHE`, `GpuShaders`) keeps compiled
programs that any mpv process can reuse. A cached program is reused only if its
text is byte-identical and, on Direct3D 11, the shader compiler is the same: libplacebo
keys each program by the version of Windows' own `d3dcompiler_47.dll` too, so a Windows
update that replaces it leaves every cached program unused (`gpu_api.shader_compiler`;
the preparation's fingerprint and the warm-up's record name it). libplacebo compiles the hooked plane's sample scale and
the part of the output target that the video's own conversion needs into each hook, so the warm-up
renders into a window on the same monitor as the player. The full reasoning is in
the `luxacris/shader_warmup.py` docstring. Shader files are named by a digest of
their inputs, so a change of generator, weights or options gets a new file. That
is also why generated shader text must not change casually: a comment in the
header is part of the digest. libplacebo skips the comments before the first `//!` line, so a header
change renames the files without new programs (measured, [../plugins/hook-interface.md](../plugins/hook-interface.md)),
but the warm-up and preparation records and Fit to this GPU's chains name files, so they run or measure once more.

**Who waits for the warm-up.** On Direct3D 11 with an empty cache libplacebo compiles a
plugin's passes on mpv's render thread, nearly all of it in FXC (HLSL to DXBC): Restore 13 s,
Double 24 s and Deband 6.6-6.8 s with a quiet CPU ([deband.md](../plugins/deband.md#what-ships), "First compile"),
and about three times that with a busy one (Restore 34-42 s, Double 74-97 s); Denoise 10-25 s per video size;
Dither, Sharpen, Downscale and mpv's own passes under 1 s quiet and about 2 s busy.
So a plugin
whose compile would stop the picture is off until the warm-up has cached its programs:
Auto Restore, Auto Deband and Double on every API; a hand-picked Restore and Deband, and Denoise, on
Direct3D 11 (`PlayerWindow._slow_compile`; Vulkan compiles them in about 1.5 s, Denoise in 1-4 s, about
what a warm-up takes).
Meanwhile its row reads `Auto · preparing…` or `Preparing for this GPU…`, the I overlay names it,
and the picture says when it starts waiting and when it turns on (`preparing`, `_say_preparing`),
or that the player compiled it when the background job could not (`WARM_FAILURES`). An output
switch's short hold (`rca_job_changing`) is not named as a preparation.
A job the open video waits for goes ahead of a running common job (`RcaWarmup.request`).

**The first-launch preparation** (local player, [design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen))
runs the same warm-up jobs for everything the warm-up leaves out (every option, source kind and
size class), several warm-up mpvs at once behind a screen at the first launch and after a new GPU,
driver, mpv build or renderer, then one at a time while no video is open. Its lanes share the
warm-up's record (`RcaWarmup.warm`), so a job one of them compiled is never warmed again; its own
record (`luxacris-prepared.json`) sits beside the warm-up's in the cache folder, with a lock file
(`luxacris-prepared.lock`) so that one player window prepares at a time. Its plan is named (each
item's shader digest) on the shader worker, and lanes that stop are retired without the GUI
thread waiting for their mpvs.

**Threads.** The GUI thread runs the Qt shell, the IPC client and the warm-up's queue. The
player's shader worker (`PlayerWindow.SHADER_WORKER`, one `luxacris-shaders` thread, `_shader_pool`)
generates and writes the doubler's shaders, and for the warm-up: a doubler or Deband shader that
is not on disk yet, and the file names of the common jobs (`RcaWarmup._name_later`). A name
carries a digest of the shader's text, so finding it means generating the text (15-45 ms of
Python per class). The launch's common jobs are queued unnamed and named on the worker in their
turn, one at a time; a job found warm is then dropped, so the jobs run in the same order as
before. A job a player waits for, and a doubler job (named without its text), are named on the
GUI thread as before, and a waited-for job starts even while the worker names a common one.
Restore, Deband and Downscale keep each text's digest for the rest of the process (`_DIGESTS` in
`luxacris/rca/__init__.py` and `luxacris/pmp_deband/__init__.py`, `_d0` in `luxacris/downscale.py`,
whose module keeps to short names), so a later look for the same file generates nothing;
Restore's key includes its weights files' path, time and size. They and Upscale also keep it
across launches (`luxacris/shader_names.py`): `names-<plugin>.json` beside the shader
files maps a key of the generator's code (its modules' source, or their code objects in a built
player), Restore's weights files' contents and the inputs to the digest, so a later launch finds a
file without its text (Restore 20-23 ms to 0.2-1.4 ms, Deband 20-23 to 0.1-0.6, Downscale 18-20 to
0.2-0.7, Upscale 41-44 to 0.1-0.5); only a 12-digit digest is served, a kept name whose file is gone
is generated again, and a damaged names file costs a generation only. Only the players' entry
points install the kept names (`app.main`, `local_app.main`: 1.4 ms, the code digests found then),
so a probe that imports the player, or patches a generator, never writes them; tests run without
them (`tests/conftest.py`).
The shader worker's thread starts as the player is made, before the window shows (a pool's
first submit waits until Windows runs the new thread: up to 136 ms at load); once the event loop
runs, as mpv starts, its first job (`shader_names.prime`) finds Restore's weights digest and loads
its weights and compile classes (15 ms). A warm-up job's start finds only its clip's name on the
GUI thread; its shader is read and its clip written on the clip's own thread (`RcaWarmup._ready`),
which returns any failure as `NO_FILE` and the Playback log says what failed.
At close the window first saves its place, then leaves every display (moved to -32000, -32000,
not hidden, never activated) before anything waits (the shader worker, a matrix-core probe, mpv's
quit: `PlayerWindow._vanish`).

The worker runs Python, so the GIL shares one CPU between it and the GUI thread, and the GUI
thread still waits while the worker names. It gets a turn every switch interval (5 ms) while the
worker runs Python bytecode, later while the worker is inside a C call that keeps the GIL
(decoding Restore's 465 KB of weights), and
it waits for a whole generation (a matrix-core Restore: 15-22 ms alone, longer while the two
threads share the GIL) if it needs `doubler.glsl.LOCK` while the worker holds it. Measured: a seek
pressed in the second the worker names the launch's jobs took 33-53 ms from key to picture,
against 19-44 ms for the same first seek before (later seeks 14-22 ms). Tests pass `executor=None` (`write_shaders_inline`) and everything runs
inline.

**Other threads.** Short-lived daemon threads do the work that can block (files on a share, a
network, a child process) off the GUI thread. None touches a widget: each hands its result back
through a Qt signal (queued to the GUI thread), a `Future` the GUI thread polls, or a file under a
lock. The local player's folder scan and folder list (`luxacris-folder-scan`, `luxacris-folder-list`;
`ScanRelay`) read the `Library` too (`run_scan`: `recent()` checks each entry's file), so the
library's methods those threads call must stay safe to call from them; next episode
(`luxacris-next-episode`, `NextEpisodeRelay`); yt-dlp's runs (`luxacris-ytdlp`, a signal); the
stream manifests (`luxacris-manifest`) and a file's colour probe (`media-colour`), each a `Future`;
disc titles (`luxacris-disc-titles`, a cache under its lock); the previews' clear and prune (files
only, under their lock); Your shaders' read (a signal); the shader folder's upkeep (`shader_write.py`): `luxacris-shader-mark` sets a loaded shader's time in the order asked (`mark_used`; marks still waiting are set at exit), and `luxacris-shader-prune` bounds the folder once per start (`prune_once`). The browser player's watch of the browser
(`luxacris-browser-watch`, a signal). In either player: the matrix-core probe
(`matrix-cores-probe`, a signal), the new-version check (`luxacris-release-check`, a signal) and
the updates of yt-dlp and mpv
(`luxacris-extractor-update`, `luxacris-mpv-update`), which save their result in the update
folder's state file under its lock (`component_updates.locked`). Save diagnostics runs each of its checks
on a thread of its own (`diagnostics-<check>`, joined with a time limit) and reads the system's facts on
another, which a timer on the GUI thread polls; mpv_probe reads a helper mpv's output on a thread
until the process ends.

**Python's collector.** Python's cyclic collector frees what it finds in the thread it runs in, and on
its own it runs in whichever thread allocates: run in one of the threads above, it destroyed a closed
window's Qt object there, which held a Qt lock while it waited for the GIL, while the GUI thread held the
GIL and waited for that lock, and the player hung. So its collections run on the GUI thread only: the
first player window of a process (`app.collect_on_gui_thread`, both players) turns the automatic
collector off before it starts its threads, and a timer on the GUI thread makes, every 100 ms, the
collection the automatic collector would make, but for its rule that delays the oldest generation until
a quarter of it is new. The Qt objects whose methods a thread runs (the matrix check's and the tour's
runners) have the window as parent, which owns them. Not covered: an object a thread drops the last
reference to is freed in that thread; the screenshot's relay is one, parentless by design. Measured while
a 1080p video played in a player off screen (December 2026): a tick with nothing due takes microseconds;
the middle generation's first collection holds the window's start-up objects (3.8-7.4 ms), the later
ones, about every 1.4-1.7 minutes, take about what they took with the automatic collector (1.4 ms
against 0.5-1.3 ms); a whole
collection takes 12-26 ms.

## GPU fit cache

Fit to this GPU (design 11.20) keeps what each picture chain cost, so a later file of the same
chain steps down before its first frame instead of after two slow readings
(`quality_tiers.Cache`, one per path, `quality_tiers.cache()`).
- **Where:** `%LOCALAPPDATA%\LuxAcris\gpu-fit.json`, or the path in `LUXACRIS_GPU_FIT_CACHE` (tests give
  each test its own, `tests/conftest.py`). JSON, written atomically (a temporary file, then a
  replace); at most `MAX_ENTRIES` (256) chains, whole and stepped entries together, the most
  recently measured kept; stepped entries older than `STEPPED_S` are dropped first, at each write.
- **Valid for:** the GPU identity stored with it, every hardware adapter DXGI lists with its
  vendor, device and user-mode driver version (`quality_tiers.gpu_identity`; software adapters
  skipped), in any order. A different identity on load, or another `VERSION`, empties the cache
  (`Cache.invalidated`, cleared by the next write): a new GPU or driver measures afresh, and the
  Playback log says so once. Where DXGI cannot say (no identity) the cache is neither read nor
  written: nothing would tell when it is stale.
- **Key** (`PlayerWindow._tier_cache_parts`, `quality_tiers.key`, a SHA-256 of the parts): the
  adapter mpv renders on with its driver (`quality_tiers.rendering_adapter`: on Vulkan the device
  libplacebo picks, `matrix_cores.device()`, and no key while the probe has found none; on Direct3D
  11 DXGI's first adapter in the player's process, which mpv is told to use where there are several
  (`--d3d11-adapter`, `gpu_api.adapter_arguments`), and no key where that name is ambiguous; design
  11.20 "Known gaps"), measured at 1× playback speed only,
  the mpv build (its file's name, size and time: libplacebo is built in), the API and decoder,
  the source size, pixel format and gamma, the shown size, the output's gamma and primaries,
  every option the player sends mpv but the shader list (scalers, mpv's deband, dither,
  deinterlacing as mpv has it, sent or not), the
  display output's options (tone mapping, the ICC profile, the target), the power source where it
  is not plain mains power (`quality_tiers.power_source`: `battery`, `energy saver` with Windows' energy
  saver on, or both; on mains power with the saver off the key has no such part, so a desktop's keys are
  as they were), and every shader the chain runs without Fit to this GPU's steps, by file name. A change
  of the power source (WM_POWERBROADCAST's status change, resume and the saver's own notification,
  `quality_tiers.notify_saver`; `PowerChangeFilter`, `PlayerWindow.power_message`) re-keys the playing
  chain as a resize does (`_tier_rescaled`); steps already taken stay for the file. The names carry a digest of the
  generator, weights and options, so a changed shader is another chain. The refresh rate and
  frame rate are not in the key: the costs are per frame, and each look-up compares them with
  this file's budget.
- **What is written:** readings of the whole chain (no step taken): each reading that fits,
  and the better of the two readings that did not. The same readings of a chain
  as it runs with steps in effect, under their own key (`quality_tiers.stepped_key`: the whole
  chain's parts, the steps in effect and the shaders its stepped stages run, by file name) and
  with the steps in the entry (`stepped`); such an entry decides only within `STEPPED_S` (a week)
  of its time measured (`epoch`, else the local-time stamp), then the step is measured again; within
  20 % over the budget only once `CONFIRM_PLAYS` (2) separate plays stored it over with no fitting
  play between them (`over`, `over_play`, `over_since`, `fit_play`; design 11.20, "Stepped
  chains"). Files
  from before hold no `stepped` entries and load as they are. Entries hold the whole frame, Double's,
  Restore's and Restore's chroma part in ms, a short description and the time measured. A write
  reads the file again and keeps entries another player wrote meanwhile (the newer of a chain's
  two wins); a temporary file left by a failed write is removed.
- **What is read:** a cached frame within 20 % over the budget (`quality_tiers.NOISE`, a single
  timing's noise) does not decide: the chain runs and is measured again.
- A file that cannot be read or written leaves Fit to this GPU measuring as without a cache,
  said nowhere else: the cache only saves time.

## Matrix cores and shader failures

`matrix_cores.decide(gpu_context, plugin='')` returns `(use, why_not)`. It is one decision
for every shader that has a matrix-core variant (Restore and Double), with one exception: the check
below may find one plugin's matrix passes slower than its plain ones, and `decide` then answers no for
that plugin alone (`plugin`: `'restore'` or `'double'`; without it the GPU's own answer, which Double Max
goes by).
- **Only under Vulkan.** Direct3D 11 and OpenGL have no cooperative matrices, and
  nothing is said there.
- **Only on allowed GPUs** (`allowed(device)`): AMD RDNA 3 and 4, and NVIDIA RTX,
  TITAN V and TITAN RTX, and Tesla and A/H/L data-centre parts (`_NVIDIA_OK`). Every other GPU gets the plain variant, with the reason in
  the status: "AMD before RDNA 3: no matrix cores", "Intel: untested", "… : no tensor
  cores", "… : untested".
- **Only when the device offers the shape the generator emits:** 16×16×16, fp16
  inputs, fp32 accumulator, subgroup scope.
- **The device is probed once per session, in a child process.** A crashing
  Vulkan layer cannot take the player down. The child has 15 s, runs inside a Job
  object that kills it with the player, and is never waited for: until it
  answers, the DXGI adapter names decide (`prefetch`, `device`, `shutdown`).
- **Checked once per GPU, driver and build** (`luxacris/matrix_check.py`, design 11.22). Before its plan, the local
  player's preparation compares the matrix passes' picture and GPU time with the plain passes' in a window that is never
  shown. `matrix_cores.checked` takes the verdict, and `decide` then answers "not used on this GPU: in Restore their
  picture differs from the plain passes'" or "… in Restore they did not get through the check" (the plugin whose
  passes it was; the gate is one for the GPU), and for a plugin found slower, asked about that plugin, "… in Double
  they are slower than the plain passes here". The probe names the
  Vulkan driver version the verdict is kept for (`Device.driver`); while only DXGI's names are known, the GPU's kept
  verdict decides. Both players read the kept verdicts as they start (`matrix_check.recall`).

Failures:
- Matrix-variant passes end in ` mma` (`MMA_TAG` in `rca/shader.py` and
  `doubler/shader.py`). A failure or `vo-passes` reply that names a matrix pass
  while the plain variant is applied is an echo of the old variant, and is ignored
  (`player_failures._other_variant`).
- A pass that fails to compile is attributed through libplacebo's compile log. A
  `shader source:` line opens a log, and the lines that follow name the shader's
  textures for up to `COMPILE_LOG_S` (2 s, `player_failures.py`). The next unnamed failure
  is blamed on that shader and variant (`player_failures._compile_log_line`). `Backend._lines`
  passes on only whole lines, so a log split across reads still counts.
- An unnamed failure without a log is blamed on the largest running shader. It is
  not blamed within 5 s of the last fallback, or while one of Your shaders runs.
- Your shaders (`luxacris/user_shader_player.py`, design 11.32) are named by their own
  source lines, as libplacebo prints a failing pass's source (16 characters or more,
  not mpv's macros), and by their //!DESC, //!SAVE, //!TEXTURE and //!BUFFER names. A
  failure named so turns that shader off (kind `yours:<path>`), nothing of the player's.
  Before the picture size is known, blame that could reach a scaler (Double, Upscale,
  Downscale) waits for it (`player_failures._held_failure`).
- A shader libplacebo cannot read ("Failed to parse user shader", also for a buffer it
  cannot create) is blamed on the shader its source lines, printed after it, name; else on
  the first loaded, whatever the picture size (`player_failures.PARSE_FAILURE`, `player_failures._parse_failed`).
- A failed matrix variant falls back to the plain one, with the reason shown
  ("without matrix cores (its shader failed)"). Only if the plain variant fails
  too is the effect switched off.
- Restore (GUI thread, and the shader worker for the warm-up's names) and Double (worker
  thread) share the doubler's emitter. The matrix generator holds `doubler.glsl.LOCK` for
  the whole generation.

