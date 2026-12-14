# Deband

Deband removes gradient banding. A still picture stays still. It works on the
decoded picture at the source size. It is the `deband` stage of
`config.PIPELINE` (`luxacris/config.py`): after Restore, before custom shaders.
In the players it replaces mpv's built-in deband; the two never run together
(the files for other players leave mpv's deband as it is set: Code, below).
On the player's own mpv build it runs before the film grain a stream asks for (AV1, H.274), so the grain stays whole: the player writes the file with its plane hooks moved to `LUMA_PREGRAIN` and `CHROMA_PREGRAIN` (`shader_forms.before_grain_file`; [design 11.12](../local-player-design.md#1112-pipeline-order-measured)).
On other sites the browser extension runs a WGSL port of it in the page
([dev/browser-processing.md](../dev/browser-processing.md)).

## What ships

**Switch and choices.** Post-processing has a "Debanding" switch, on by default
(`luxacris/app.py`). The method choices are `config.DEBANDERS`
(`luxacris/config.py`):

| Label | Value | Effect |
|---|---|---|
| Auto (default) | `auto` | `pmp_deband.choose` picks off, quality or compressed per video |
| Deband · compressed video | `compressed` | stronger debanding, for compressed video |
| Deband · detail-preserving | `quality` | maximum detail preservation, for clean / high-bitrate sources |
| mpv built-in | `builtin` | mpv's deband, strength Mild / Balanced / Strong (`config.DEBAND_STRENGTHS`) |

* The presets are `shader.PRESETS` and `kernels.DEFAULTS` (`luxacris/pmp_deband/`), keyed by neutral
  tokens (`p0`-`p5`).
* The strength, threshold and grain controls are enabled only while mpv's deband
  is active.

**Auto** (`luxacris/pmp_deband/auto.py`: `source`, `quality`, `choose`) picks by how much bitrate the
video has for its codec, frame size and frame rate, and by its bit depth:

| Auto picks | When |
|---|---|
| off | Dolby Vision profile 7; 10- and 12-bit video with a high bitrate for its codec, size and frame rate (`reference-grade 10-bit …`) |
| compressed | a low bitrate for its codec, size and frame rate (`streaming-grade …`); a stream, or a Dolby Vision profile 5 source, whose bitrate is not known |
| quality | everything else: 8-bit video above the low bitrate (an 8-bit Blu-ray remux), 10- and 12-bit video between the two, a local file whose bitrate is not known |

* **The numbers.** For HEVC at 3840×2160 and 23.976 fps, Auto is off for 10-bit and 12-bit video
  from about 40 Mb/s of video (3840×1600: about 32 Mb/s) and picks compressed below about
  20 Mb/s. Other codecs, frame sizes and frame rates have thresholds of their own.
* **The bitrate** is the video track's own tag (unless it is above the file's average rate), else
  the stream's reported rate, else the file size over the duration minus the rates of the file's
  other tracks (every audio and subtitle track in the file that states one, selected or not).
  Above 250 Mb/s it counts as unknown.
* The status names what decided: the rate and codec, `reference-grade …`, `streaming-grade …`, or
  the input it lacks (`bitrate unknown`, `frame rate unknown`, `size unknown`, after `streamed
  video, ` or `Dolby Vision profile 5, ` where that source decides).

Auto re-evaluates as `video-params`, `track-list`, `file-size`, `duration`,
`container-fps` and the yt-dlp bitrate arrive. The shader changes only when the
preset does. An explicit Deband choice holds whatever the source.

**Formats** (`pmp_deband.video_format`, `luxacris/pmp_deband/__init__.py`).
Supported formats are 8/10/12-bit planar or semi-planar 4:2:0 and 4:2:2. 4:4:4,
RGB, packed formats and deeper video are bypassed. Hardware frames are read
through `hw-pixelformat`. Dolby Vision follows the enhancement layer as Restore
does:

* after the layer where mpv adds the full enhancement layer (FEL) and the player's mpv has the stage
  after it (`DOVI_COMPOSED`) and renders with Vulkan: a chosen preset runs on the picture with the layer
  added (`shader_forms.after_layer`), its status ends `· after the Dolby Vision enhancement layer` and
  the Playback log says so once per file; it applies at once, without the background warm-up;
* off where mpv adds the full enhancement layer (FEL) and Deband cannot run after it: an mpv without that
  stage (`Debanding off · Dolby Vision enhancement layer (FEL)`) or Direct3D 11 (`Debanding off · Dolby
  Vision enhancement layer (FEL) on Direct3D 11`), where a profile 7 layer could not be
  identified (`Debanding off · Dolby Vision profile 7 (enhancement layer not identified)`), and on an
  HEVC PQ picture of a disc whose header could not be read (`Debanding off · Dolby Vision not
  identified (the disc's header could not be read)`);
* a chosen preset runs with a minimal layer (MEL), with "Enhancement layer" or the Dolby Vision
  metadata off, and on profiles 5 and 8. Auto chooses off for every profile 7 video (the rule above).

How the player tells the layers apart:
[design 11.18, "Dolby Vision enhancement layer"](../local-player-design.md#dolby-vision-enhancement-layer-chroma-and-denoise).

**Status line** (`PlayerWindow._debander_setting`, `luxacris/player_shaders.py`):

| Case | Text |
|---|---|
| running, Auto | `Deband detail-preserving · auto · 12.3 Mb/s HEVC, 0.21 bpp` |
| running, forced | `Deband compressed video · 1920×1080 8-bit 4:2:0` |
| mpv built-in | `mpv deband` |
| Fit to this GPU's step `mpv built-in in place of Deband` (on as shipped, last by default, eligible at Mild or Balanced on Vulkan up to 1920×1080 source pixels, [design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)) | `mpv deband · Deband too slow on this GPU`; the row reads `mpv built-in · too slow on this GPU` |
| switch off | `Debanding off` |
| Auto chose off | `Debanding off · auto · UHD Blu-ray, Dolby Vision profile 7`, or `… · auto · reference-grade 10-bit …` |
| warm-up pending (Auto) | `Debanding off · auto · Deband compressed video once it is prepared for this GPU (one time) · <reason>`; the menu row reads `Auto · preparing…` |
| warm-up pending, forced (Direct3D 11 only) | `Debanding off · Deband compressed video once it is prepared for this GPU (one time)`; the menu row reads `Preparing for this GPU…` |
| waits only for Auto Restore before it | `Debanding off · auto · Deband compressed video once Restore is prepared for this GPU (one time) · <reason>`; the menu row reads `Auto · preparing…` |
| Auto changed its preset, the new one is being prepared | `Deband detail-preserving · auto · Deband compressed video once it is prepared for this GPU (one time) · <reason>` (the running preset stays meanwhile) |
| format bypass | `Debanding off · pixel format … is not supported by Deband` |
| Dolby Vision full enhancement layer added, or not identified | `Debanding off · Dolby Vision enhancement layer (FEL)`, `Debanding off · Dolby Vision enhancement layer (FEL) on Direct3D 11`, `Debanding off · Dolby Vision profile 7 (enhancement layer not identified)`, `Debanding off · Dolby Vision not identified (the disc's header could not be read)` |
| before the first frame (video-params holds only the size) | `Debanding off · waiting for the first frame` |
| shader failed | `Debanding off · Deband shader failed on this GPU` |
| passes did not run | `Debanding off · Deband did not run on the decoded frames (decoder …)` |
| not writable | `Debanding off · Deband shader could not be written: …`; the menu row reads `Off · shader could not be written` (not Auto's choice) |

**Off means off.** In all of these cases neither debander runs, and mpv's deband
never stands in (`config.with_debander`, `luxacris/config.py`):

* the switch is off, or Compare (B) is held;
* Auto chose off, or the format is bypassed;
* the GPU failed to compile the shader (for the rest of the file);
* the file could not be written;
* the passes did not run. The player reads `vo-passes` every 2.5 s once a second
  of video has played since the shader was applied. Only a newly rendered frame
  counts, and the second miss switches it off (`_check_hooks`, `luxacris/player_passes.py`).

Shaders are cached in `%TEMP%\LuxAcris\Shaders` (`config.SHADER_CACHE`), because
Store Python virtualises LocalAppData writes.

**First compile and the warm-up.** The shader warm-up (`luxacris/shader_warmup.py`, as for
Restore) compiles Deband's GPU programs in a hidden mpv beneath the picture, and Auto Deband
waits for them instead of stopping the picture. For each new format Auto Deband stays off while
the warm-up job runs, and the status says so. On the test PC (RX 9070 XT), 1920×1080 8-bit H.264,
an empty shader cache, two series of two runs each per API on the same build: one
on a quiet CPU, and the warm-up series, whose CPU load was not controlled:

| Time from applying Deband to all its passes running | Series | Direct3D 11 | Vulkan |
|---|---|---|---|
| without the warm-up (the picture stops for the compile) | quiet CPU | 6.6-6.8 s | 0.61-0.66 s |
| without the warm-up | warm-up series | 17.1-17.6 s | 0.59-1.59 s |
| after the warm-up | warm-up series | 0.13-0.34 s | 0.11 s |
| a later player, programs already cached | warm-up series | 0.20-0.23 s | 0.17-0.20 s |
| the warm-up job itself, with the Restore shader before it (in the background) | warm-up series | 34-40 s | 2.0-3.4 s |

On Direct3D 11 the warm-up series' compile without the warm-up is several times the quiet CPU's; a
busy CPU is the likely cause, not confirmed.

* **One compile serves every size.** Deband's passes read the picture's size at run time (a video's
  file carries it as two parameters, `pmp_w` and `pmp_h`, each holding that one value), so its programs follow
  the bit depth, the chroma layout and the preset only (`pmp_deband.compile_class`): every video up to
  4096×2304, and wider or taller shapes that need no more GPU memory (8192×1024 for one), run the same
  programs, 14.2 MiB of GPU memory at every size (a shader made for 1920×1080 alone takes 4.0 MiB). A 720p
  video, a film encoded without its black bars and a 4K one with the same three run the same programs, and
  only the first of them compiles. A larger video (4097×2304; 3200×2800 as 4:2:2) is a class of its own.
  Measured in mpv with a shader cache that
  held libplacebo's own passes only (RX 9070 XT, 8-bit, 2026-11-22, `tests/test_deband_sizes_mpv.py`):
  a 320×180 video's first play translated 14 programs in 0.66 s on Vulkan and made 42 translations in
  5.6 s on Direct3D 11; a 479×269 video after it translated none on either; another preset then
  translated 10 and 30. The picture is the one a shader made for the exact size gives: every golden
  frame with Deband (alone in three forms and in four chains, both APIs) is the same bit for bit
  (2026-11-22, against references rendered from the earlier shader on the same driver).
  In the 2026-11-22 test this cost extra GPU time per frame (Cost, note d) and more GPU memory at smaller sizes
  (12.8 MiB more at 1280×720, 10.3 MiB at 1920×1080, 3.9 MiB at 3840×1600), and
  the one compile itself changes: for 1920×1080, against the shader with the sizes written into its passes
  (five cold compiles each, in turn, 2026-11-22), 0.56-0.60 s after 0.45-0.46 s on Vulkan (14 programs)
  and 5.0 s after 5.9 s on Direct3D 11 (42 translations).
* A job is one compile class, bit depth, chroma layout and preset, plus the Restore shader that
  runs before Deband (Restore's output is what Deband reads, so the pair has other programs).
  Its clip has the class's size (1920×1080 for every size up to 4096×2304). That Restore shader is
  made for the job's own size (Restore's hooks run only at the size they were made for), and the
  job waits for Restore's passes as well as Deband's. Restore has two compile classes of its own
  (1920×1080 and 3840×2160); Deband's programs are the same after either, so the pair is one job too.
  Measured (RX 9070 XT, 2026-11-22, both APIs; at 10 bit by `tests/test_deband_sizes_mpv.py`, at 8 bit in a
  run of the same form): with
  Restore's programs for both sizes and the pair's for a 320×180 video in the cache, the pair translated
  none for a 1936×1096 video (Restore's other class), and 10 on Vulkan and 30 on Direct3D 11 for another preset.
* With Auto Restore before it, Auto Deband also waits until Restore runs; the status then
  reads `Deband … once Restore is prepared for this GPU (one time)`.
* An explicit preset applies at once on Vulkan (the player compiles it if need be). On
  Direct3D 11 it waits for the warm-up as Auto does (`PlayerWindow._slow_compile`), since there the
  compile would stop the picture. A running Deband keeps running; when Auto changes its preset, the
  running one stays until the new one is prepared. When Restore before a running Deband changes
  (switched on or off), the player's own mpv compiles the new pair at once; the background job for
  it only serves later plays.
* After launch the warm-up prepares SDR 8 and 10 bit, for the presets in
  use (both under Auto), after Restore's and Double's own launch jobs. With Restore switched
  on these are the Restore + Deband pairs (the default); with Restore off, Deband alone. Any
  other case (an HDR source, a video outside the class, Restore switched on or off later) is
  warmed when a video needs it.
* The local player's first-launch preparation
  ([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen))
  prepares both presets for every kind, one item each: it serves 1080p, 4K and the cropped film
  sizes alike.
* While Deband waits, the I overlay lists it under `Preparing for this GPU (one time)`, and the
  picture says `Preparing Deband for this GPU (one time) · it turns on when ready`, then
  `Deband is ready and on` (`PlayerWindow.preparing`, `_say_preparing`).

## Cost

### Video on a 4K 10-bit output

Both presets were selected explicitly so that Auto could not turn Deband off.
On the AMD Radeon RX 9070 XT the two presets took less GPU time at every source size
and bit depth in the 2026-12-14 comparisons. Each arrow shows the previous and current median
Deband time per frame, measured in turn in the same mpv session. The percentage is
the reduction in that time. GPU clocks can vary with load, so compare values within a cell.

| Source | API | Detail-preserving (ms) | Less | Compressed video (ms) | Less |
| --- | --- | --- | --- | --- | --- |
| 4K 10-bit HDR10 (disc) | Vulkan | 0.5824 → 0.4281 | 26.5% | 0.5810 → 0.4397 | 24.3% |
| 4K 10-bit PQ (web) | Vulkan | 0.5986 → 0.4503 | 24.8% | 0.6031 → 0.4483 | 25.7% |
| 4K 10-bit PQ (web, Restore on) | Vulkan | 0.5153 → 0.3877 | 24.7% | 0.5285 → 0.3839 | 27.4% |
| 4K 10-bit SDR (120 fps) | Vulkan | 0.3371 → 0.2290 | 32.1% | 0.3369 → 0.2263 | 32.8% |
| 4K 10-bit SDR (120 fps) (second clip) | Vulkan | 0.3450 → 0.2373 | 31.2% | 0.3417 → 0.2299 | 32.7% |
| 4K 8-bit SDR (120 fps) | Vulkan | 0.2787 → 0.2149 | 22.9% | 0.2793 → 0.2147 | 23.1% |
| 1080p 10-bit SDR (120 fps) | Vulkan | 0.1915 → 0.1385 | 27.7% | 0.1885 → 0.1358 | 28.0% |
| 1080p 8-bit SDR (120 fps) | Vulkan | 0.1671 → 0.1316 | 21.3% | 0.1674 → 0.1322 | 21.0% |
| 4K 10-bit SDR (120 fps) | Direct3D 11 | 0.3357 → 0.2405 | 28.4% | 0.3296 → 0.2265 | 31.3% |
| 4K 8-bit SDR (120 fps) | Direct3D 11 | 0.2834 → 0.2196 | 22.5% | 0.2841 → 0.2199 | 22.6% |
| 1080p 10-bit SDR (120 fps) | Direct3D 11 | 0.1436 → 0.1015 | 29.3% | 0.1410 → 0.0968 | 31.3% |
| 1080p 8-bit SDR (120 fps) | Direct3D 11 | 0.1244 → 0.0975 | 21.6% | 0.1258 → 0.0976 | 22.5% |
| 1080p 8-bit SDR (23.976 fps, 8 rounds) | Vulkan | 0.2162 → 0.1924 | 11.0% | 0.2481 → 0.1989 | 19.8% |
| 1080p 10-bit SDR (23.976 fps, 8 rounds) | Vulkan | 0.2905 → 0.2303 | 20.7% | 0.3063 → 0.2159 | 29.5% |
| 4K 8-bit SDR (23.976 fps, 8 rounds) | Vulkan | 0.4828 → 0.3976 | 17.6% | 0.4797 → 0.4066 | 15.2% |
| 4K 10-bit SDR (23.976 fps, 8 rounds) | Vulkan | 0.5738 → 0.4285 | 25.3% | 0.5762 → 0.4125 | 28.4% |
| 1080p 8-bit SDR (23.976 fps, 24 rounds) | Vulkan | 0.2756 → 0.2336 | 15.3% | 0.2755 → 0.2317 | 15.9% |
| 1080p 10-bit SDR (23.976 fps, 24 rounds) | Vulkan | 0.3154 → 0.2410 | 23.6% | 0.3058 → 0.2331 | 23.8% |

The 4K HDR tests used Vulkan hardware decoding at film speed and 10-bit error diffusion.
In each of 24 rounds, every setting played the same passage in two opposite orders.
Across rounds every setting took a turn going first on each passage. With Deband alone
both presets took less time in every round on both sources. For the last web test,
Restore for compressed video ran before Deband on both versions.

At film speed, these totals cover all GPU passes mpv lists for a fresh frame after warm-up.
A positive saving means the current version took less time. The last column shows the
typical difference between two readings of the previous version within a round. Small
changes in total time can fall within that variation.

| Source | Preset | Fresh passes (ms) | Less (%) | Faster rounds | Old spread (%) |
| --- | --- | --- | --- | --- | --- |
| 4K 10-bit HDR10 (disc) | Detail-preserving | 2.3235 → 2.0981 | 9.7 | 22/24 | 5.6 |
| 4K 10-bit HDR10 (disc) | Compressed video | 2.3192 → 2.1892 | 5.6 | 19/24 | 5.3 |
| 4K 10-bit PQ (web) | Detail-preserving | 2.1267 → 1.9829 | 6.8 | 22/24 | 6.5 |
| 4K 10-bit PQ (web) | Compressed video | 2.1362 → 1.9810 | 7.3 | 23/24 | 4.4 |
| 4K 10-bit PQ (web, Restore on) | Detail-preserving | 3.9514 → 3.8581 | 2.4 | 14/24 | 9.4 |
| 4K 10-bit PQ (web, Restore on) | Compressed video | 3.9934 → 3.9137 | 2.0 | 16/24 | 11.4 |
| 1080p 8-bit SDR (23.976 fps, 8 rounds) | Detail-preserving | 1.5662 → 1.7163 | -9.6 | 2/8 | 15.2 |
| 1080p 8-bit SDR (23.976 fps, 8 rounds) | Compressed video | 1.8226 → 1.7491 | 4.0 | 4/8 | 18.4 |
| 1080p 10-bit SDR (23.976 fps, 8 rounds) | Detail-preserving | 1.9303 → 1.9203 | 0.5 | 6/8 | 15.5 |
| 1080p 10-bit SDR (23.976 fps, 8 rounds) | Compressed video | 2.1456 → 1.8409 | 14.2 | 7/8 | 5.3 |
| 4K 8-bit SDR (23.976 fps, 8 rounds) | Detail-preserving | 1.7519 → 1.6488 | 5.9 | 8/8 | 6.0 |
| 4K 8-bit SDR (23.976 fps, 8 rounds) | Compressed video | 1.7409 → 1.6877 | 3.1 | 3/8 | 6.9 |
| 4K 10-bit SDR (23.976 fps, 8 rounds) | Detail-preserving | 1.8533 → 1.7052 | 8.0 | 8/8 | 1.4 |
| 4K 10-bit SDR (23.976 fps, 8 rounds) | Compressed video | 1.8772 → 1.6908 | 9.9 | 8/8 | 3.0 |
| 1080p 8-bit SDR (23.976 fps, 24 rounds) | Detail-preserving | 2.0180 → 2.0670 | -2.4 | 13/24 | 5.6 |
| 1080p 8-bit SDR (23.976 fps, 24 rounds) | Compressed video | 2.0994 → 2.0143 | 4.1 | 13/24 | 6.2 |
| 1080p 10-bit SDR (23.976 fps, 24 rounds) | Detail-preserving | 2.1516 → 2.0757 | 3.5 | 15/24 | 7.6 |
| 1080p 10-bit SDR (23.976 fps, 24 rounds) | Compressed video | 2.1351 → 2.0503 | 4.0 | 18/24 | 6.2 |

For the 1080p 8-bit source, the first 8 rounds saved 11.0% of Deband time
with the detail-preserving preset, within the 13.1% variation between repeats of
the earlier version. In the 24-round tests both presets used less Deband time in
every round at both input depths. Total GPU time for fresh frames moved less than
its own typical variation. For example, on that 8-bit source the median total
with this preset rose 9.6% in the first test and 2.4% in the repeat.

The SDR tests used short moving clips decoded in software to NV12 or P010. The 120 fps
tests used temporal dither. The 23.976 fps Vulkan tests used the same four clips at
film speed with 10-bit error diffusion for eight rounds. We repeated the two 1080p
comparisons for 24 rounds each. Both versions ran with the
same renderer and output settings within each comparison. These measurements
cover the card and drivers tested on 14 December 2026.

For both presets the stored video samples matched exactly in the comparison set.
The final 4K pictures with 10-bit error diffusion also matched pixel for pixel,
including the hardware-decoded HDR pictures and the web test with Restore on.
An extra OpenGL check compared stored samples only, using the same SDR
source sizes and bit depths. These checks cover this PC and the tested settings.
Other drivers, 12-bit sources and cold compile times were outside this comparison.

We also checked the complete player chain with a 4K HDR10 target on Vulkan.
On 9 frames from 3 films, the output matched for both presets at every
orientation of the rotating eight-pattern dither. These tests used the other
filters listed under [Fit to this GPU](#fit-to-this-gpu).

### Fit to this GPU

We compared both versions again in the player with its other filters on.
With 4K sources on Vulkan, mpv’s built-in debander could take more GPU time than
either preset. Replacing Deband to help a frame fit could make it slower. At
1080p on Vulkan, Mild and Balanced took 0.423–0.958 times as long as Deband.
Strong took 0.872–1.262 times as long.

Each arrow shows the previous and current Deband time. These are averages of two
runs in opposite orders, each the median of six readings. Each reading sums the
16-frame averages of the stage’s GPU passes. The shares average the two ratios
of mpv’s time at the listed strength to the current preset’s time.

| Source | Renderer | Output | mpv strength | Detail-preserving (ms) | Compressed video (ms) | mpv (ms) | mpv share, detail / compressed |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 4K 10-bit PQ A | Vulkan | PQ | Balanced | 0.3278 → 0.2210 | 0.3274 → 0.2182 | 0.2614 | 1.183 / 1.198 |
| 4K 10-bit PQ B | Vulkan | PQ | Balanced | 0.3289 → 0.2243 | 0.3268 → 0.2188 | 0.2613 | 1.165 / 1.194 |
| 4K 10-bit PQ C | Vulkan | PQ | Balanced | 0.3312 → 0.2273 | 0.3247 → 0.2188 | 0.2606 | 1.147 / 1.191 |
| 4K 8-bit SDR loop | Vulkan | SDR | Balanced | 0.3271 → 0.2154 | 0.3272 → 0.2156 | 0.2378 | 1.104 / 1.103 |
| 4K 10-bit PQ A | Vulkan | SDR | Balanced | 0.3259 → 0.2203 | 0.3270 → 0.2185 | 0.2612 | 1.186 / 1.195 |
| 4K 10-bit PQ A | Vulkan plain | SDR | Balanced | 0.3257 → 0.2200 | 0.3263 → 0.2174 | 0.2614 | 1.188 / 1.203 |
| 4K 10-bit PQ A | Direct3D 11 | SDR | Balanced | 0.2284 → 0.1474 | 0.2357 → 0.1498 | 0.3752 | 2.545 / 2.506 |
| 1080p 8-bit SDR A | Vulkan | SDR | Balanced | 0.1939 → 0.1456 | 0.1936 → 0.1452 | 0.0786 | 0.540 / 0.541 |
| 1080p 8-bit SDR B | Vulkan | SDR | Balanced | 0.1890 → 0.1425 | 0.1890 → 0.1421 | 0.0780 | 0.547 / 0.549 |
| 1080p 10-bit SDR | Vulkan | SDR | Balanced | 0.1916 → 0.1444 | 0.1908 → 0.1427 | 0.0832 | 0.576 / 0.583 |
| 1080p 8-bit SDR A | Vulkan plain | SDR | Balanced | 0.1900 → 0.1420 | 0.1900 → 0.1417 | 0.1122 | 0.790 / 0.792 |
| 1080p 8-bit SDR B | Vulkan plain | SDR | Balanced | 0.1873 → 0.1405 | 0.1877 → 0.1398 | 0.1148 | 0.817 / 0.821 |
| 1080p 10-bit SDR | Vulkan plain | SDR | Balanced | 0.1874 → 0.1406 | 0.1871 → 0.1394 | 0.1222 | 0.869 / 0.876 |
| 1080p 8-bit SDR A | Direct3D 11 | SDR | Balanced | 0.1105 → 0.0753 | 0.1097 → 0.0762 | 0.0830 | 1.102 / 1.089 |
| 4K 10-bit PQ B | Vulkan light | PQ | Balanced | 0.3544 → 0.2482 | 0.3562 → 0.2453 | — | — |
| 1080p 8-bit SDR A | Vulkan light | SDR | Balanced | 0.1859 → 0.1518 | 0.1845 → 0.1518 | 0.0642 | 0.423 / 0.423 |
| 1080p 8-bit SDR A | Vulkan plain | SDR | Mild | 0.1906 → 0.1427 | 0.1912 → 0.1425 | 0.1099 | 0.770 / 0.771 |
| 1080p 10-bit SDR | Vulkan plain | SDR | Mild | 0.1886 → 0.1410 | 0.1876 → 0.1390 | 0.1332 | 0.945 / 0.958 |
| 1080p 8-bit SDR A | Vulkan | SDR | Strong | 0.1950 → 0.1460 | 0.1949 → 0.1457 | 0.1272 | 0.872 / 0.873 |
| 1080p 10-bit SDR | Vulkan | SDR | Strong | 0.1904 → 0.1438 | 0.1891 → 0.1425 | 0.1550 | 1.078 / 1.088 |
| 1080p 8-bit SDR A | Vulkan plain | SDR | Strong | 0.1902 → 0.1417 | 0.1902 → 0.1420 | 0.1610 | 1.136 / 1.134 |
| 1080p 10-bit SDR | Vulkan plain | SDR | Strong | 0.1878 → 0.1407 | 0.1872 → 0.1398 | 0.1763 | 1.254 / 1.262 |

To check how much the sampling window mattered, we repeated the calculation on
the preceding 16 samples and on all 32 together. In both checks every session
still favoured the new version of each preset. Individual readings varied. The
budget is an estimate on this PC. A small saving may fall within that variation.

The 4K 10-bit target used error diffusion in every row. The full chain included
Denoise with Temporal, Restore, Chroma and Sharpen, plus Double for 1080p.
Vulkan plain ran without matrix cores. The light checks left just Deband and
Dither on. In the 4K light check a built-in pass also performed colour conversion,
so it has no separate time here. A, B and C distinguish different titles at each
format. The 4K 8-bit source repeated a short sequence from a film.

For Vulkan with at most 1920×1080 decoded pixels, Fit budgets 0.96 of the
measured Deband time for mpv at Mild and Balanced. For Strong it counts no saving.
For each iteration count, take the largest two-run mean share and round up to
hundredths. At or above 1 there is no saving to count. On larger sources, an
unknown size, or another renderer, Fit also counts no saving. This is a
conservative estimate between measured sizes. The limit applies before scaling.
The viewer can still choose mpv directly at any size.

### Earlier measurements

The test PC (RX 9070 XT), median Deband GPU time from `vo-passes` (pass timers). The earlier 4K rows are
3840×2160 at 120 fps in semi-planar formats (NV12, P010, P012): on planar formats Direct3D 11's
timers under-read it. The 1080p row is real films in the local player's own chain, every preset
alike.

| Source | Runs | Vulkan | Direct3D 11 |
|---|---|---|---|
| 3840×2160 8-bit SDR | two 20 s readings a preset in each of two runs per API (a) | 0.286-0.287 ms | 0.339-0.342 ms |
| 3840×2160 10-bit PQ | the same (a) | 0.349-0.351 ms | 0.399-0.402 ms |
| 3840×2160 12-bit PQ | the same (a, b) | 0.346-0.352 ms | 0.343-0.350 ms |
| 3840×2160 10-bit SDR | the same, beside 8-bit SDR in the same runs (c) | 0.352-0.353 ms | 0.399-0.425 ms |
| 3840×2160 10-bit HLG | the same (c) | 0.352-0.358 ms | 0.398-0.426 ms |
| 1920×1080 8-bit SDR (720p: 0.14 ms) | eight film frames | 0.14-0.18 ms | 0.10-0.22 ms |

(a) One series in the local player: each run visits Off and the two presets in turn. With the PQ rows the
player's HDR processing runs too; it is not in Deband's time. The 10-bit and 12-bit clips also differ in codec
(HEVC, AV1). Earlier versions, timed in mpv alone in other runs: 0.289-0.290 ms (Vulkan) and 0.358-0.374 ms
(Direct3D 11) on 8-bit SDR; one version before that, 0.263 and 0.305 ms on 8-bit SDR, 0.288 and 0.346 ms on
10-bit PQ, 0.291 and 0.349 ms on 12-bit PQ. Compare figures within one series.

(b) On Vulkan the player decoded the 12-bit video with Direct3D 11's decoder and copied it (`d3d11va-copy`, P012).

(c) A second series of the same form, with 10-bit HEVC clips tagged BT.709 and BT.2020 HLG. Its 8-bit SDR runs read
0.287-0.291 ms (Vulkan) and 0.341-0.352 ms (Direct3D 11). 10-bit SDR and HLG read alike (their ranges overlap), each
more than 8-bit SDR by about as much as 10-bit PQ in (a): by 0.061-0.066 ms (10-bit SDR) and 0.061-0.072 ms (HLG) on
Vulkan, 0.047-0.084 and 0.046-0.085 ms on Direct3D 11. With HLG the player's HDR processing runs too; it is not in
Deband's time.

(d) The table is the shader as it was until 2026-11-22, with the sizes written into its passes, on the driver of
its series. Since then the passes read the sizes at run time (First compile and the warm-up), which costs GPU
time on every frame in the 2026-11-22 comparison. One series of the form of (a) on that day's driver, both versions
in turn, two runs of each per API: 8-bit SDR 0.296-0.299 ms before and 0.310-0.314 ms after on Vulkan, 0.343-0.346
and 0.360-0.370 ms on Direct3D 11; 10-bit PQ 0.352-0.354 and 0.388-0.389 ms on Vulkan, 0.405-0.408 and
0.415-0.416 ms on Direct3D 11: 0.01-0.04 ms more, 2-10 %. The other rows were not measured again.

* In these earlier measurements the two presets took about the same GPU time.
* mpv's counts at the end of the 4K readings (each preset's first one in (a), every one in (c); they cover
  the 10 s clip's last pass) showed no dropped or delayed frame; the film runs dropped none.
* The first compile is a one-time cost per bit depth, chroma layout, preset, GPU and display, not
  per size: "First compile and the warm-up" above.

## On real films and after SDR → HDR expansion

On the eight most banded first frames of a set of 8-bit SDR films (the test PC, both APIs, each
frame shown 1:1), Auto removes 41-92 % of the visible steps in flat areas on the two
streaming-grade sources (it picks the compressed preset there) and 0-50 % on the six high-bitrate ones (detail-preserving; the compressed
preset 1-65 %), and leaves 99-100 % of the fine detail outside the flat areas unchanged. The step
count is reference-free, and on two frames it also counts grain-sized structure as steps (31-42 and
16.5-16.6 steps per mille, before and after). No other debander was run on these frames.

On an HDR10 output (peak 1000) generated 8-bit ramps were measured against their 16-bit originals:
a dark one (Direct3D 11) and a bright light-blue sky (luma codes 180-235, which Expand to HDR stretches
to about 360-990 nits; both APIs). Deband before the conversion removes about 85-91 % of the banding
error, as SDR and after Expand to HDR alike: dark 0.96-1.09 → 0.09-0.10 PQ codes RMS; sky as SDR
0.39 → 0.05-0.06, expanded 0.61 → 0.08-0.09, its largest step 2.4 → 0.3-0.4 of a 10-bit PQ
code. The shader at its place, before the expansion, was not compared with a pass after it. Film
frames on a PQ output were not measured (the output's 10-bit dither defeats the step count), and
neither was the live SDR white with Windows HDR on.

## Measured against

One GPU (RX 9070 XT), synthetic test pictures with a known float truth: 1920×1080 4:2:0 gradients
with edges and smooth fields carrying random texture from 0 to several codes, in 8-bit BT.709 SDR,
10-bit P3 PQ and 12-bit BT.2020 PQ, plainly quantised and encoded with x264/x265 at CRF 18, 24 and
30. "Clean" averages the quantised and CRF 18 cases, "compressed" CRF 24 and 30. In 8-bit codes:
error against the truth (rmse), banding (contour energy of the error on texture-free areas), and
the share of the true texture of about a quarter code that is kept (1 = all of it). Lower rmse and
banding are better, higher texture kept is better. These comparisons predated the later changes ("Limits"). A later re-check found every metric equal or better, except
the detail-preserving preset's tone on the banded clips (−0.002 → −0.010 code) and its texture kept
there (0.473 → 0.472).

**madVR's debanding** (madVR 0.92.17 at medium and high, captured through madVR's own renderer);
each source class with its matching preset, rmse / banding / texture kept:

| Format, source, plane | Deband | madVR medium | madVR high |
|---|---|---|---|
| 8-bit, clean, luma (detail-preserving) | 0.371 / 0.71 / 0.276 | 0.385 / 1.37 / 0.489 | 0.392 / 1.19 / 0.209 |
| 8-bit, clean, chroma (detail-preserving) | 0.279 / 1.09 / 0.271 | 0.300 / 2.57 / 0.294 | 0.334 / 2.60 / 0.204 |
| 8-bit, compressed, luma (compressed) | 0.917 / 0.58 / 0.081 | 0.916 / 1.49 / 0.188 | 0.920 / 1.33 / 0.145 |
| 10-bit PQ, clean, luma (detail-preserving) | 0.271 / 0.39 / 0.580 | 0.298 / 0.37 / 0.234 | 0.342 / 0.39 / 0.154 |
| 10-bit PQ, compressed, luma (compressed) | 0.879 / 0.51 / 0.099 | 0.880 / 0.67 / 0.136 | 0.887 / 0.66 / 0.133 |
| 10-bit PQ, compressed, chroma (compressed) | 0.442 / 1.79 / 0.126 | 0.452 / 2.38 / 0.174 | — |

* On 8-bit sources the banding left is 1.7-1.9× lower than madVR's (clean luma, detail-preserving;
  chroma 2.4×) and 2.3-2.6× lower (compressed, compressed preset).
* Flicker on a panned 8-bit CRF 24 scene (mean frame-to-frame change in codes, after the pan is
  undone): flat luma 0.034 against madVR 0.082 and mpv's built-in deband (`cleanup`, with grain) 0.127;
  textured luma
  0.071 against 0.085-0.10 and 0.136.
* Cost by displaced work at 4K (Deband in mpv on Direct3D 11, madVR in its own renderer, a steady
  GPU load beside each): 8-bit 0.176 ms (IQR 0.171-0.196) against madVR medium 0.499 ms
  (0.361-0.681) and high 0.487 ms; 10-bit 0.208 ms (0.179-0.237) against 0.323 ms (0.225-0.402) and
  0.268 ms, where the ranges overlap: within noise. This is an earlier version (Cost, note a: 0.305 ms at 8 bits and 0.346 ms at
  10-bit PQ on Direct3D 11 by pass timers); the subsequent version took 0.03-0.06 ms more there.

**Where madVR is ahead:**

* Fine texture: on clean 8-bit the detail-preserving preset keeps less texture of a quarter code
  (luma 0.276 against madVR medium 0.489, and mpv's built-in deband, `cleanup` with grain, 0.525;
  chroma 0.271 against 0.294) and less luma texture of half a code (0.638 against 0.721). At half a
  code and 1 code it keeps more in chroma (0.566 and 0.752 against 0.432 and 0.636); in luma at
  1 code they are about equal (0.891 against 0.897).
* The compressed preset keeps less fine texture, at every amplitude measured on 8-bit (a quarter
  code: 0.081 against 0.188); 10-bit luma 0.099 against 0.136, chroma 0.126 against 0.174.
* 10-bit clean banding: 0.39 against madVR medium 0.37. 8-bit compressed rmse: 0.917 against 0.916.
* Chroma flicker on flat areas: 0.05-0.09 against madVR 0.023 (madVR's figure is biased low by its
  chroma scaling, which softens chroma before its debanding).

**12-bit** is compared only with mpv's built-in deband: compressed luma rmse 0.881 / banding 0.61 /
texture kept 0.124 against mpv's Balanced 0.888 / 0.99 / 0.129 (texture kept slightly lower). There
is no madVR 12-bit capture.

**mpv's built-in deband and FFmpeg's filters** (synthetic banded clips and grainy film frames,
luma):

* mpv's built-in Mild, Balanced and Strong leave banding at 5.49, 5.50 and 2.72 (the source 6.10),
  against Deband detail-preserving's 0.96 (detail gain +1.66 dB against +0.22, +0.20 and +0.79). On
  grainy film frames they cost −2.3, −4.2 and −7.7 dB against the truth; Deband detail-preserving
  changes them by about 0.00 dB.
* FFmpeg's `deband` and `gradfun` at their defaults (CPU) leave banding at 4.06 and 2.91 against
  0.96, and flicker on the flat areas of the clean 8-bit clips 0.30 and 0.20 against 0.025. On the
  encoded clips the flicker is the codec's noise for every method (0.20-0.22).

Not measured against: f3kdb or neo_f3kdb, ReShade's deband, any neural debander, madVR on real films
or at 12 bits.

## Limits and known gaps

* It is measured only on AMD. It needs a compute-capable gpu-next backend
  (Direct3D 11, Vulkan, OpenGL 4.3+). On NVIDIA and Intel, check the Playback log.
* On PC games it runs as a separate ReShade add-on for Direct3D 11 and 12 single-player games:
  [deband-games.md](deband-games.md).
* On 12-bit compressed sources the detail-preserving preset does almost nothing (measured); the
  compressed preset is the one for them.
* On clean 12-bit chroma it is marginally worse than the input.
* Dolby Vision FEL: never on the base layer. On clean UHD frames Deband changes the base layer by
  0.03-0.06 codes RMS in luma and 0.14-0.21 in chroma, below what the check against the reconstructed
  picture can resolve. After the layer it changes the picture about as much as an ordinary 10-bit
  picture (0.07-0.11 codes RMS in luma, 0.08-0.24 in chroma, on the same frames); the check cannot
  resolve that either.
* On clean 8-bit synthetic pictures the detail-preserving preset keeps less texture of a quarter
  code than madVR's debanding at medium, the compressed preset less fine texture at 8 and 10 bits,
  and its chroma flickers more on flat areas ("Measured against").
* Frame border, with Deband run several times in a row: on a clean dark vignette one run changes the
  outer 32 px by −0.03 code (detail-preserving) and +0.03 (compressed), and five runs by −0.06 and
  +0.03 (the same on real mpv over three runs). On encoded vignettes (x264 CRF 18-35, x265 CRF 24)
  one compressed run lifts that band by +0.04 to +0.08 code (+0.08 at x264 CRF 35; detail-preserving
  −0.02 to +0.02). The clean vignette's right edge changes by −0.12 code after one detail-preserving
  run and −0.27 after five.

## Code

* Every generated file starts with the hook-interface header (plugin, interface version, hooks,
  options): [hook-interface.md](hook-interface.md).
* `luxacris/pmp_deband/__init__.py`: `video_format`; `shader_file`, which writes
  `pmp-<w>x<h>-<bits>bit-<sub>-<preset>-<sha12>.glsl`; `shader_path`, which names
  that file without writing it; `compile_class`, the format that stands for every size with
  the same programs.
* `luxacris/shader_warmup.py`: `DebandClass`, `deband_class` and `deband_prewarm`, the
  warm-up's Deband jobs.
* `auto.py`: `source`, `quality` and `choose`, Auto's choice.
* `shader.py` and `kernels.py`: the generator, presets and bundles.
* `luxacris/hook_gate.py`: the shader also runs on Vulkan Video's coded size (up to 63 extra rows and
  columns).
* Pass names start with `PMP` (`PASS_PREFIX`); every other name in the generated
  shader is a neutral token (`tests/test_pmp_deband.py::test_shader_names_are_neutral_tokens`). The
  shader's header is its title, the SPDX line `GPL-3.0-only`, the copyright and source lines
  and a version line; `readable=True` keeps the generator's text for tests.

**Other mpv/libplacebo players** (`luxacris/pmp_deband/__main__.py`):

    python -m luxacris.pmp_deband 3840 2160 --bits 10 --preset compressed -o luxacris-deband.glsl
    python -m luxacris.pmp_deband --bundle --bits 10 -o luxacris-deband-10bit.glsl
    python -m luxacris.pmp_deband --release DIR

* A single-size file is for one video of that size (16 to 16384 pixels each way). It
  acts on frames of that size and of up to 63 pixels more each way (the padded frames
  some hardware decoders hand over), where it processes the top-left of that size and
  leaves the rest as it is. Load it only while that video plays. Its two parameters
  (`pmp_w`, `pmp_h`) hold that size and take no other value: they are not a setting. The player's
  libplacebo must read `//!PARAM` blocks of `TYPE DYNAMIC` (the file's `Requires` line names `param`); a
  bundle has no parameter.
* A bundle acts on exactly the 20 sizes of its `Made-For` line (`BUNDLE_SIZES`), at the
  size the decoder hands the frames over, and on no other: a 1440×1080 video, or a
  1920×1080 H.264 video that Vulkan Video decodes as 1920×1088, gets no Deband from it.
* `--release` writes `luxacris-deband-{8,10,12}bit-{quality,compressed}.glsl`
  and `mpv-luxacris-deband.conf`. Its auto-profiles `[luxacris-deband-<bits>bit]`
  pick the quality bundle by 4:2:0 pixel format. They leave mpv's own `deband` as
  the user set it (mpv's default is off), since a profile cannot tell whether the
  bundle acts on the frames; with it on, both run where the bundle acts. For
  streaming video, swap in the `-compressed` files.

## Tests

| File | Covers | Needs |
|---|---|---|
| `tests/test_pmp_deband.py` | the generator (one text for every size of a compile class, each pass the pass made for the size once the size is filled in); Auto on measured sources; bitrate sources | routine |
| `tests/test_deband_sizes_mpv.py` | real mpv, Vulkan and Direct3D 11: a video of another size makes no program anew, another preset does; the same after Restore, for a video of Restore's other class | `LUXACRIS_INTEGRATION=1` |
| `tests/test_config.py` | the replacement rule and off means off | routine |
| `tests/test_auto_choices.py` | which signals reach Auto; when the picture is re-sent; an unknown saved label | routine |
| `tests/test_shader_fallbacks.py` | a failure turns only the failing effect off | routine |
| `tests/test_no_silent_fallbacks.py` | an unwritable shader: debanding off (mpv's deband not in its place), the status and row say why, Auto and a chosen preset alike | routine |
| `tests/test_pmp_player.py` | real mpv: Auto picks, all its passes run, explicit choices, Compare, unsupported format, mpv built-in, switch off | `LUXACRIS_INTEGRATION=1` |
| `tests/test_d3d11_first_frame.py` | Direct3D 11: a hand-picked preset waits, rows, overlay and picture messages; real Direct3D 11 with an empty cache (no gap in the picture while Restore and Deband are prepared) | routine; real: `LUXACRIS_INTEGRATION=1` |
| `tests/test_shader_warmup.py` (Deband section) | Deband jobs, their compile and shader writing off the GUI thread, Auto waiting and coming back, launch prewarm; real warm-up (`test_deband_warmup_serves_the_player`) | routine; real warm-up: `LUXACRIS_INTEGRATION=1` |
| `tests/test_golden_frames.py` (`deband`, `deband-compressed`, `deband-10bit`; the chains) | golden frames against stored references, Vulkan and Direct3D 11 (the list and how they are measured: [dev/testing.md](../dev/testing.md#golden-frames)): Quality and Compressed on 8-bit bands, Quality on 10-bit bands | `LUXACRIS_INTEGRATION=1` (Vulkan `deband` in the tier; the rest release) |
