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
| Fit to this GPU's step `mpv built-in in place of Deband` (on as shipped, the last step, [design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)) | `mpv deband · Deband too slow on this GPU`; the row reads `mpv built-in · too slow on this GPU` |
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
  What it costs: a little GPU time on every frame (Cost, note d), more GPU memory for a smaller video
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

The test PC (RX 9070 XT), median Deband GPU time from `vo-passes` (pass timers). The 4K rows are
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
time on every frame. One series of the form of (a) on the current driver (2026-11-22), that shader and this one
in turn, two runs of each per API: 8-bit SDR 0.296-0.299 ms before and 0.310-0.314 ms now on Vulkan, 0.343-0.346
and 0.360-0.370 ms on Direct3D 11; 10-bit PQ 0.352-0.354 and 0.388-0.389 ms on Vulkan, 0.405-0.408 and
0.415-0.416 ms on Direct3D 11: 0.01-0.04 ms more, 2-10 %. The other rows were not measured again.

* Cost does not depend on the preset.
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
banding are better, higher texture kept is better. Every comparison here ran on the version before the current one ("Limits"). A later re-check found every metric equal or better, except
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
  10-bit PQ on Direct3D 11 by pass timers); the current one takes 0.03-0.06 ms more there.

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
