# Restore

Restore removes blocking, ringing and mosquito noise from compressed video. Two
small CNNs run as `//!HOOK LUMA` and `//!HOOK CHROMA` compute shaders, luma
first and chroma guided by the restored luma: 11 passes in all. It is the
`restore` stage of `config.PIPELINE` (`luxacris/config.py`), after Denoise, so
Deband and everything after it see the restored planes. Only Denoise and mpv's
built-in deband run earlier: libplacebo applies it to the decoded planes
(`config.with_restorer`).
On the player's own mpv build it runs before the film grain a stream asks for (AV1, H.274), so the grain stays whole: the player writes the file with its plane hooks moved to `LUMA_PREGRAIN` and `CHROMA_PREGRAIN` (`shader_forms.before_grain_file`; [design 11.12](../local-player-design.md#1112-pipeline-order-measured)). Where Double Stream restores the luma
itself, it does so at `LUMA`, after the grain.
On other sites the browser extension runs the plain path in the page (on Auto below 2560×1440, as the
players answer the usual web stream of the video's size, which the page assumes; chosen by hand at any
size the browser's GPU holds and keeps up with): the
player's own passes translated to WGSL, so a change to them is a change in the browser too; the
glue around them (plane loads and stores, sizes, strength, the chroma guide) is the browser's own,
and a change to the player's glue fails a routine test until it is reviewed
([dev/browser-processing.md](../dev/browser-processing.md)).

## What ships

**Switch and choices.** Post-processing has an "Artifact removal" switch, on by
default (`luxacris/app.py`). The method choices are `config.RESTORERS`.

| Label | Value | Strength `rca_sigma` (SDR / PQ, HLG) |
|---|---|---|
| Auto (default) | `auto` | `rca.auto.choose` picks off, detail or compressed per video |
| Restore · compressed video | `compressed` | 3.0 / 1.5 |
| Restore · detail-preserving | `detail` | 1.0 / 0.4 |

The presets differ only in this dynamic uniform, so both compile to the same GPU
programs (`compile_class`, `luxacris/rca/__init__.py`).

**Auto rule** (`luxacris/rca/auto.py`), in order:

1. A lossless or intra mezzanine codec (FFV1, ProRes, DNxHD, raw video and
   others, `LOSSLESS`) is off.
2. For local files the release name comes next (`source_hint`), read from the
   file's name alone (not its folders or extension).
   `REMUX`/`BDRemux`/`UHDRemux` in the name, a Blu-ray's folder layout
   (`BDMV\STREAM\*.m2ts`, `BDMV\STREAM\SSIF\*.ssif`, `BDMV\index.bdmv`) or a
   `bd://` source is off. Whole name tokens such as `HDCAM`, `CAMRip`, `HDTS`,
   `TELESYNC`, `HDTC` and `DVDScr` get compressed; the short `CAM`, `TS`, `TC`
   and `SCR` only in a release name. Every word after the tag is a release
   word (a resolution, a source or codec such as `H.264`, an audio codec such
   as `DD5.1`, `AC3.5.1` or `DTS-HD MA 5.1`, a language such as `ENG`,
   `Hindi`, `MULTi` or `Dual-Audio` (after the tag only), a year, a size such
   as `1.4GB`, or one
   such as `HQ`, `NEW`, `SOURCE`, `LINE`, `AUDIO`, `PROPER`, `REPACK`, `V2`,
   `HC`, `SUBS`, `DUBBED`, `10bit`, `ATMOS`, `READNFO`, `INTERNAL`, `LIMITED`;
   never a bare number), and the nearest other
   word before it is the release's year (`Movie 2024 TS`, `Movie (2024)
   [CAM]`, `Movie.2024.HQ.CAM.AAC`; a date such as `2024-05-01` is not a
   year); or, in a name without spaces ending in `-GROUP`, a source or codec
   follows the tag (`Movie.CAM.x264-GROUP`). A `-GROUP` ending is no word of
   the name, unless the last word is a release word whole (`WEB-DL`,
   `DTS-HD`); in a name with spaces only after a source or codec, a
   resolution or an audio codec (`Movie 2024 CAM x264-GROUP`, not `Garden
   2024 cam-front`). So
   `Film.2024.720p.TS.x264-GROUP.mkv` gets compressed, and `garden cam
   2024.mp4`, `Christmas 2023 cam 2.mp4`, `Zoom 2024 TS meeting.mp4`,
   `Backyard cam 1080p.mp4`, `Office_cam_x264.mkv` or a file in a folder named
   `Remux queue` is decided by its rate. A home video named like `Garden 2024
   cam.mp4`, `Trip 2023 HD cam.mp4` or `Lecture 2024 TS 1080p.mp4` reads as a
   release: nothing else tells the two apart.
3. Otherwise a quality figure decides: H.264-equivalent bits per pixel at 1080p
   and 24 fps (`quality`):

       quality = bitrate / (24·(fps/24)^0.585) / (w·h) · (w·h / 1920·1080)^(1 − 0.617) · efficiency[codec]

   * The efficiencies are BD-rates against x264 (`EFFICIENCY`, `HDR_EFFICIENCY`). SDR: H.264 1,
     HEVC 1.52, VP9 1.64, AV1 2.25, MPEG-2 0.40, MPEG-4 Part 2 0.55. PQ/HLG: HEVC 1.52,
     VP9 1.39, AV1 2.21; other codecs use their SDR value. A codec in neither list counts as 1.0.
   * **Off** at ≥ 0.10 (`OFF_FROM`).
   * **Compressed** below `min(0.020, crossing[codec])` (`compressed_below`). In effect
     that is 0.020, except SDR HEVC 0.0109, SDR AV1 0.0066 and HDR HEVC 0.0137.
     HDR AV1 never gets compressed.
   * **Detail** in between.

The bitrate is the whole stream's: the track's tag or manifest rate,
yt-dlp's rate, else (local files) file size over duration minus the rates the file's
other tracks state (every audio and subtitle track, selected or not). A stream with
none of these by the third measurement is decided on the median of mpv's first three
`video-bitrate` measurements (one per key-frame interval). Those intervals are wherever playback
starts, and their rate follows the scene, so they never move a whole-stream rate: a
remux with a quiet intro stays off, and a web video opened in a busy scene keeps its
pick (`BitrateEstimate`). The pick is final once those three measurements are in and
holds for the file; a new video track starts over.

**Formats** (`rca.video_format`, `luxacris/rca/__init__.py`):

* **After the Dolby Vision enhancement layer:** where mpv adds a full enhancement layer (FEL) and the
  player's mpv has the stage after it (`DOVI_COMPOSED`, `config.DOVI_COMPOSED_PATCH`) and renders with
  Vulkan, Restore runs there, on the picture with the layer added (`shader_forms.after_layer`): its status
  ends `· after the Dolby Vision enhancement layer`, and the Playback log says once per file
  `Player: Restore runs after the Dolby Vision enhancement layer (FEL), on the picture with the layer added`.
  It applies at once, without the background warm-up, which cannot prepare it.
* **Bypassed:** Dolby Vision profile 7 where mpv adds the full enhancement layer (FEL) after the planes
  and Restore cannot run after it: an mpv without that stage (`Dolby Vision enhancement layer (FEL)`) or
  Direct3D 11, where its first compile would stop the picture (`Dolby Vision enhancement layer (FEL) on
  Direct3D 11`); or whose layer could not be
  identified (`Dolby Vision profile 7 (enhancement layer not identified)`; an HEVC PQ picture of a
  disc whose header could not be read: `Dolby Vision not identified (the disc's header could not be read)`),
  and any format outside 8/10/12-bit planar or semi-planar 4:2:0 and 4:2:2, which includes 4:4:4, RGB
  and packed formats. Hardware frames are read through `hw-pixelformat`.
* **Dolby Vision that runs:** profile 7 with a minimal layer (MEL), profile 7 with "Enhancement layer"
  or the Dolby Vision metadata off, and profiles 5 and 8. On FEL, Restore on the base layer agrees less
  with Restore on the reconstructed picture than the same check without a layer, in every plane of four
  Dolby Vision profile 7 FEL frames, so it never runs there; after the layer it agrees with Restore on an HDR10 picture
  of the reconstruction as closely as, or more closely than, that check without a layer (11 of 12 planes
  of the same frames). How the player tells the layers apart:
  [design 11.18, "Dolby Vision enhancement layer"](../local-player-design.md#dolby-vision-enhancement-layer-chroma-and-denoise).
* **4:2:2:** luma only.
* **With Double Stream** (opt-in, chosen in the Rescale pipeline editor; it runs at this
  plugin's preset strength, [double.md](double.md#what-ships)): the luma net steps aside where the
  doubler runs. The chroma net still runs (`_rca_shader`, `luxacris/player_shaders.py`).

**Status line** (`PlayerWindow._artifact_status`, `luxacris/player_shaders.py`):

| Case | Text |
|---|---|
| running, Auto | `Restore detail-preserving · matrix cores · auto · 8.1 Mb/s H.264 · 1920×1080 8-bit 4:2:0 SDR` |
| running, forced | `Restore compressed video · 1920×1080 8-bit 4:2:0 SDR` |
| Auto chose off | `Artifact removal off · auto · <reason>` (`Blu-ray remux`, `… Mb/s HEVC: high quality source`, `measuring the video bitrate`) |
| warm-up pending | `Artifact removal off · auto · Restore detail-preserving once it is prepared for this GPU (one time) · <reason>` |
| warm-up pending, forced (Direct3D 11) | `Artifact removal off · Restore compressed video once it is prepared for this GPU (one time)` |
| format bypass | `Artifact removal off · <reason>` |
| before the first frame (video-params holds only the size) | `Artifact removal off · waiting for the first frame` |
| shader failed | `Artifact removal off · Restore shader failed on this GPU` |
| passes did not run | `Artifact removal off · Restore did not run on the decoded frames (decoder …)` |
| not writable | `Artifact removal off · Restore shader could not be written` |

With Double Stream, the running line ends in ` · luma restored while doubling`.

**Off means off.** In all of the cases below no remover runs, nothing replaces
it, and the line says why:

* the switch is off, or Compare (B) is held;
* Auto chose off, or the format is bypassed;
* the GPU failed to compile the shader (for the rest of the file);
* the file could not be written;
* the passes did not run. The player reads `vo-passes` every 2.5 s once a second
  of video has played since the shader was applied. Only a newly rendered frame
  counts, and the second miss switches it off (`_check_hooks`, `luxacris/player_passes.py`).

**First compile.** With an empty shader cache it takes about 1.4 s on Vulkan. On Direct3D 11
it takes 13 s with a quiet CPU and 34-42 s with a busy one, over 90 % of it in FXC (HLSL to
DXBC). Programs are cached in `%TEMP%\LuxAcris\GpuShaders` (`config.GPU_SHADER_CACHE`).

* Under Auto, and on Direct3D 11 also for a preset chosen by hand, `shader_warmup.RcaWarmup`
  compiles them in a hidden second mpv while the picture plays without Restore. The row reads
  `Auto · preparing…` (a hand-picked preset: `Preparing for this GPU…`), and the picture says
  `Preparing Restore for this GPU (one time) · it turns on when ready`, then
  `Restore is ready and on` (`PlayerWindow._say_preparing`). Jobs time out after
  240 s (`shader_warmup.TIMEOUT`) and are recorded in `luxacris-rca-warm.json`.
* Three seconds after launch it also prepares 8-bit `nv12` and 10-bit `p010` BT.709 SDR at both
  buffer buckets (`shader_warmup.PREWARM`). A job the open video waits for goes first.
* On Vulkan a preset chosen by hand applies at once and compiles in the player.
* **The HDR output, ahead (Direct3D 11).** libplacebo compiles into a hook only the part of the
  output target the video's own conversion needs (GLSL compared). A PQ video's hooks are the same
  on the SDR and the HDR output. With earlier mpv builds an SDR video's carried the SDR white of the
  output and an HLG video's changed with the output, so for them turning Windows HDR on translated
  every Restore and Deband program again while the picture held (20 programs, about 19 s of FXC for a
  320×180 clip on the test PC (RX 9070 XT)). With build 20261114 an SDR video's Restore and Deband
  programs are the same on both outputs (a 1080p clip, GLSL compared); an HLG video's were not
  measured again. With Windows HDR off on a display that supports it and the output on Auto, the
  player warms what an SDR or HLG video runs (Restore, Deband, Denoise, Double, Chroma) for the output
  Windows HDR would give, as `shader_warmup.AheadClass` jobs (`display_output.hdr_ahead`): PQ,
  BT.2020, the calibrated peak, and the SDR white Windows keeps for HDR mode
  (`DisplayInfo.stored_sdr_white_nits`) or Brighter SDR's, with the hook formats the player's picture
  has, as its own warm-ups. Programs that are the same on both outputs load from the cache, and the
  jobs' record lets the plugins join after the switch without warming them again.
  * The jobs start `HDR_AHEAD_MS` (30 s) into the video, once no other warm-up runs and Fit to this
    GPU has its first reading (at most 60 s, `HDR_AHEAD_FIT_MS`), last in the queue, at idle
    priority (CPU and GPU). Nothing waits for them; the Playback log says
    `Shader warm-up: Restore prepared ahead for the HDR output (Windows HDR off now) …`.
  * Not warmed ahead: PQ video, whose hooks are the same programs on either output (GLSL compared),
    and SDR video when Windows does not say its white, since its HDR target is then not known.
    Expand to HDR and a display whose HDR black is above 0 are not warmed ahead either; neither case
    is measured.
  * mpv does not report the white, so the record keys an SDR job on a PQ output by its target and
    the white its mpv was given (`shader_warmup.with_white`). After Brighter SDR's white changes,
    nothing counts as warm and Auto Restore steps aside until its programs are ready again.
  * A new video drops the queued ahead jobs and stops a running one (`RcaWarmup.drop_ahead`). A crash
    of an ahead job's mpv ends only the ahead jobs, outside the session's `CRASHES`.
  * **Identity.** The switch has two targets: its first frames carry the black the display reports
    with Windows HDR off, then the HDR output's. Each job is warmed for both, with the black forced
    (`first_frames`). The record counts a PQ or HLG black up to 1e-06 as one (`HDR_BLACK`); a job
    whose mpv reports another target fails (`OTHER_TARGET`, in the Playback log) instead of counting
    as done. `tests/test_hdr_ahead.py` holds the options and the record, and with
    `LUXACRIS_INTEGRATION=1` and `LUXACRIS_GPU_API=d3d11` checks that after the warm-up a player given
    the HDR output's target loads every Restore and Deband program from the cache, each one an ahead
    job compiled (the same GLSL text: an SDR video's are also the SDR output's, so the cache alone would
    not show it). Ahead jobs waiting or running when the picture changes (another plugin or video,
    Compare, a shader of your own turned on or off) stop, unrecorded, and this picture's are asked for
    later. On a real HDR
    display the switch loaded all 40 hook programs of an SDR clip from the cache. HLG video's two
    targets are not measured.

## Matrix cores

On Vulkan, a second variant runs the 3×3 16→16 layers, and chroma's first and
last layers, on cooperative matrices (`luxacris/rca/mma.py`). The decision is
`matrix_cores.decide` (`luxacris/matrix_cores.py`).

* The allow-list is by adapter name (`matrix_cores.allowed`): AMD RDNA 3/4, and
  NVIDIA RTX, TITAN V/RTX and Tesla/A/H/L parts.
* Once the device probe answers, the GPU must also offer a 16×16×16 fp16 shape.
* Direct3D 11 and OpenGL run the plain passes.
* The output differs from the plain passes by at most one fp16 step.

| Case | Segment after the preset name (`_rca_path`, `luxacris/player_shaders.py`) |
|---|---|
| matrix variant runs | `matrix cores · ` |
| Vulkan, GPU not allowed | `without matrix cores (not used on this GPU: <reason>) · ` |
| Vulkan, the matrix cores failed the check on this GPU ([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)) | `without matrix cores (not used on this GPU: in Restore their picture differs from the plain passes') · ` / `(… in Double they did not get through the check)`: the plugin whose passes it was, Restore or Double |
| Vulkan, that check found Restore's matrix passes slower than its plain ones ([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)) | `without matrix cores (not used on this GPU: in Restore they are slower than the plain passes here) · ` |
| matrix shader failed in mpv / its warm-up compile failed / it could not be written | `without matrix cores (its shader failed)` / `(its shader did not compile)` / `(its shader could not be written)` |
| Direct3D 11 / OpenGL | nothing |

A matrix failure switches to the plain passes for the session, with a Playback-log
line; a plain failure then turns Restore off. The probe, the allow-list and
failure attribution are shared with Double: see
[Matrix cores and shader failures](../dev/architecture.md#matrix-cores-and-shader-failures).

## Measured against

One GPU (RX 9070 XT), the shipped weights, the frozen evaluation set: frames of six films (four 8-bit SDR,
two PQ), kept out of the training data but for one SDR film, half of which is in it (the other half is
in the set). Each clip is seven frames encoded with the codec's
default in-loop filters; one P or B frame is scored against the source. The sets are made
differently:

* **8-bit SDR** (1080p frames): high quality x264 CRF 16 and 20, x265 CRF 20; compressed
  x264 CRF 26/32/38, x265 CRF 28/34/40, VP9, AV1, MPEG-2 and MJPEG.
* **10-bit PQ** (UHD frames downscaled 2×2 for a cleaner truth): high quality x265 CRF 16 and 20;
  compressed x265 CRF 26/32/38, x264 CRF 28 and 36, VP9 and AV1.
* **12-bit PQ** (the same PQ frames at 12 bits): high quality x265 CRF 16; compressed x265
  CRF 24/30/36 and AV1.
* **Clean:** the source itself, where Restore should change nothing.

Each set gets its matching preset: detail-preserving on high quality and clean, compressed on
compressed. Over the six coded sets luma PSNR rises by 0.15-0.38 dB and chroma PSNR by
0.29-0.83 dB.

**madVR's artifact removal** (RCA, madVR 0.92.17, strength 2, quality very high, fed the same frames
as 4:2:0 YUV). Gain over the decoded input, luma PSNR / chroma PSNR in dB / SSIM ×10⁻³:

| Set (clips) | Restore | madVR very high |
|---|---|---|
| 8-bit SDR, high quality (60) | +0.333 / +0.293 / 1.83 | +0.269 / −0.024 / 1.41 |
| 8-bit SDR, compressed (260) | +0.381 / +0.649 / 3.82 | +0.073 / +0.017 / 0.78 |
| 10-bit PQ, high quality (12) | +0.145 / +0.363 / 0.29 | +0.062 / −0.007 / 0.09 |
| 10-bit PQ, compressed (42) | +0.228 / +0.826 / 1.14 | +0.024 / +0.002 / 0.09 |
| 12-bit PQ, high quality (6) | +0.177 / +0.326 / 0.32 | +0.075 / −0.011 / 0.10 |
| 12-bit PQ, compressed (24) | +0.183 / +0.671 / 0.85 | +0.024 / +0.003 / 0.06 |

madVR at medium quality scores at or below very high on every set.

On clean frames Restore changes the picture less (change in codes RMS / SSIM change ×10⁻³, lower
is better): 8-bit SDR (20 clips) 0.397 / −1.33 against madVR very high 0.433 / −1.81 (medium
0.455 / −2.17); 10-bit PQ (6) 0.124 / −0.20 against 0.208 / −0.60; 12-bit PQ (6) 0.124 / −0.23
against 0.204 / −0.62.

**Where madVR is ahead:**

* **Texture-error ratio** (the error on textured areas against the input's, lower is better), on the
  three high-quality sets: madVR very high 0.938 / 0.967 / 0.954 (8-bit SDR / 10-bit PQ / 12-bit
  PQ), Restore 0.942 / 0.976 / 0.971. Both leave texture almost as it was.
* **Synthetic test pictures** (edges and text, ramps, texture tiles, gratings, panning). Restore
  leads in luma and chroma on every set except 12-bit PQ compressed luma: +0.012 dB against madVR's
  +0.046 (chroma +0.40 against 0.00). On 12-bit PQ high quality its luma is −0.047 dB, worse than
  the input, though less so than madVR's (−0.113).
* **Inside a 2× upscaling chain** (compressed validation scenes; the upscaler is part of the
  result), madVR's artifact removal with NGU Sharp very high leads Restore with FSRCNNX on text and
  on live PQ at the detail strength ([double.md](double.md#measured-against), "Compressed input").

**Cost**, at 4K by displaced work: a steady GPU load runs beside the renderer, and the throughput it
loses, paired against Off, is the cost; it works the same for madVR and mpv. Restore (plain passes,
mpv on Direct3D 11)
2.03 ms per frame at 8 bits and 1.96 ms at 10 bits; madVR medium 6.9 ms (6.4-7.7 ms at 10 bits)
and very high 35.3 ms (33.3-34.8 ms). madVR medium costs 3.4× Restore, very high 17×. The figures in
"Cost" below are pass timers, another method (1.586 ms on matrix cores at 4K): they are not set
beside madVR's.

Not measured against: madVR's artifact removal at strengths other than 2 (strength 2 ran at medium
and very high); any other deblocking or artifact-removal filter; neural restoration models (FBCNN,
SCUNet, DRUNet, SwinIR or any other).

## Cost

The test PC (RX 9070 XT), 4K output, summed per-pass GPU timers, median of 3 rounds:

| Source | Matrix cores (Vulkan) | Plain (Vulkan) | Plain (Direct3D 11) |
|---|---|---|---|
| 1920×1080 8-bit 4:2:0 | 0.431 ms | 0.670 ms | 0.964 ms |
| 1920×1080 10-bit 4:2:0 | 0.432 ms | 0.677 ms | 0.963 ms |
| 1920×1080 8-bit 4:2:2 (luma only) | 0.267 ms | 0.415 ms | 0.648 ms |
| 3840×2160 8-bit 4:2:0 | 1.586 ms | 2.163 ms | 3.712 ms |

By displaced work, and against madVR: "Measured against".

The first compile is paid in the background warm-up, not by the picture ("First compile" above).

**Fit to this GPU** ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)).
Where the frame does not fit on this GPU, Auto gives up Restore's chroma first: on a 4:2:0 source
Restore then runs its luma net alone, the 4:2:2 shader's passes (the luma-only row above: 0.267
against 0.431 ms on matrix cores at 1080p). That costs its chroma gain (the 0.29-0.83 dB above)
and keeps the luma gain. The next step is Restore off.

* Both are taken before Double's step, which costs more fidelity, where they are enough.
* Before Upscale, where Restore runs beside Double Movie, Double Stream may take Double Movie's place
  and restore luma itself; Restore's luma net steps aside and its chroma net keeps running
  ([double.md](double.md), "Too slow").
* Where only Double's step is enough, it is taken alone and Restore keeps running.

The row then reads `Restore · compressed · luma only` or `Off · too slow on this GPU`, the status
`Restore compressed video · luma only for this GPU · …` or `Artifact removal off · Restore too slow on
this GPU`. Keep my choices never does either.

## Limits and known gaps

* A bitrate is not a quality. Grainy film at a high rate can be worse than clean
  film at a lower one. On the cleanest encodes of one flat-colour animated series
  even the detail preset measured worse than off (−0.07 to −0.70 dB); no other
  flat-colour series was measured, so whether this holds for such animation in
  general is not known.
* In other mpv players (the shader pack, "Other mpv/libplacebo players" below), whose dynamic
  peak detection reads its measurement back every frame as upstream's does, 4K120 HDR video at 10
  or 12 bits on Direct3D 11 dropped 185-358 of about 1200 frames a round with Restore on (measured
  on the player's mpv build with its own option off). It dropped none without Restore, with peak
  detection off, or on Vulkan. The player's mpv build keeps that measurement on the GPU
  ([design 8](../local-player-design.md#8-hdr--dolby-vision-display-output), "No frame waits
  for the peak detection"): with it Restore dropped none at 10 or 12 bits, and in one session
  Restore took the same 3.39-3.41 ms a frame either way. Measured on an RX 9070 XT, Restore's
  shader alone in mpv with an SDR target (PQ tone-mapped to SDR), two rounds each. Not measured:
  the player's own run (its other options and plugins), an HDR target, other clips.
* Matrix-core speed is measured only on the RX 9070 XT.
* madVR's artifact removal is slightly better on the texture-error ratio on all three high-quality
  sets, and on synthetic 12-bit PQ compressed luma ("Measured against").
* Part of the SDR evaluation set is still pictures: of the ten frames picked from two of the SDR
  films, five are one keyframe repeated, so the scored P frame copies it.
* The PQ sets come from two films. 12-bit PQ is those frames encoded at 12 bits, not 12-bit
  masters. HLG has no quality measurement.
* The shipped weights: `restore-luma-2026-09-30`, `restore-chroma-2026-09-30`.

## Code

* Every generated file starts with the hook-interface header (plugin, interface version, hooks,
  options): [hook-interface.md](hook-interface.md).
* `luxacris/rca/__init__.py`: `video_format`, `compile_class` and `shader_file`,
  which writes `rca-<w>x<h>-<bits>bit-<sub>-<sdr|hdr>-<preset>-[xdbl-][mma-]<sha12>.glsl`.
* `luxacris/rca/shader.py` and `glsl.py`: the generator. `mma.py`: the matrix
  variant. `auto.py`: Auto. `weights/{luma,chroma}.json`: the weights.
* `luxacris/shader_warmup.py`: the background compile. `luxacris/matrix_cores.py`:
  the matrix-core decision. `luxacris/hook_gate.py`: the plane gates.
* Pass names: `RCA Y L0`–`L4`, `RCA Y guide` and `RCA C L0`–`L4`. The matrix
  variant appends ` mma`.

**Other mpv/libplacebo players** (`luxacris/rca/__main__.py`; plain variant, one
size and depth; add `--luma-only` for 4:2:2):

    python -m luxacris.rca 3840 2160 --bits 10 --hdr --preset detail -o luxacris-restore.glsl

The file's header names it `// Lux Acris Restore (detail, HDR) for 3840x2160 10-bit; …`, as the
player's own shaders do.

## Tests

| File | Covers | Needs |
|---|---|---|
| `tests/test_rca.py` | generator, formats, buckets, cache names, CLI, Auto rule, bitrate estimate | routine |
| `tests/test_rca_mma.py` | matrix generator, plain/matrix identity, gates, allow-list, statuses, fallbacks | routine; real probe: `LUXACRIS_INTEGRATION=1` |
| `tests/test_shader_warmup.py` | compile classes, jobs, queue, warm record | routine; real warm-up: `LUXACRIS_INTEGRATION=1` |
| `tests/test_hdr_ahead.py` | the HDR output warmed ahead: its target, the forced blacks, the white in the record, the queue, idle priority, crashes; the real warm-up's programs the HDR player's, by their text | routine; real: `LUXACRIS_INTEGRATION=1`, `LUXACRIS_GPU_API=d3d11` |
| `tests/test_auto_choices.py`, `test_shader_fallbacks.py`, `test_no_silent_fallbacks.py` | Auto's signals; which effect a failure turns off; visible reasons | routine |
| `tests/test_browser_shaders.py`, `test_web_glsl.py` | the browser's Restore is these passes translated; a change to them, the weights, the strengths or the plan's dispatch makes the checked-in script stale; the player's glue, the Y guide hook and each hook's grid are pinned ("review the browser glue") | routine; in the browser: `tests/test_browser_processing_gpu.py`, `LUXACRIS_INTEGRATION=1` |
| `tests/test_rca_player.py` | real mpv: 11 passes first, presets, Compare, DV P7, GPU failure, Auto on real H.264 | `LUXACRIS_INTEGRATION=1` |
| `tests/test_rca_mma_player.py` | real mpv: matrix on Vulkan, plain on Direct3D 11, both variants failing | `LUXACRIS_INTEGRATION=1` |
| `tests/test_golden_frames.py` (`restore`, `restore-luma`, `restore-pq`, and `-mma` of each on Vulkan; the chains) | golden frames against stored references, Vulkan and Direct3D 11 (the list and how they are measured: [dev/testing.md](../dev/testing.md#golden-frames)): compressed on H.264, luma only (Fit to this GPU's step), 10-bit HEVC tagged PQ on a PQ output | `LUXACRIS_INTEGRATION=1` (`restore-mma` and Vulkan `chain-odd` in the tier; the rest release) |
