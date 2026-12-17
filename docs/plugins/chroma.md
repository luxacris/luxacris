# Chroma

Chroma is the chroma upscaler `Chroma · detail` of Rescale: for 4:2:0 video it brings the colour
to the picture's full resolution and keeps more colour detail at edges than Spline36 (thin coloured
lines, text on colour, anime outlines). It is the default chroma upscaler in both desktop players
(`config.DEFAULT_CHROMA`). It is the `chroma` stage of `config.PIPELINE`: after the user's own
shaders, before Double; where it is off, mpv's Spline36 scales the chroma. Licence: GPL-3.0-only
(the README's "Licence"). The editor where it is chosen:
[design 11.18](../local-player-design.md#1118-rescale-pipeline-editor).

This page says what it does, what it costs and when it is off. How it works is not described.

## What ships

* **Where it is chosen:** the Rescale pipeline editor's `Chroma upscaler` (`Chroma · detail`,
  `Spline36 · neutral`, `Bilinear`; `config.CHROMA_SCALERS`), and the browser's in-page page of the
  same name. It is on whenever Rescale is on, unless another chroma upscaler is chosen.
* Each renderer has a shader for each chroma siting. The player chooses the siting from the
  chroma location in the stream. It supports left (`mpeg2/4/h264`,
  and an untagged stream, which mpv shows as left), top-left (`uhd`) and centre (`mpeg1/jpeg`).
* **With Double:** where Double is chosen, Chroma runs as its variant made for Double, at every
  picture size ([double.md](double.md)).
* **What the viewer sees:** the chroma line of the I overlay reads `Chroma upscaling: 4:2:0 → 4:4:4 ·
  Chroma`, the editor's value `Chroma`; with the defaults the Rescale summary is `Defaults`, and Spline36
  chosen reads `Custom · chroma Spline36`.
* Vulkan and Direct3D 11 show the same picture, within one code; odd picture sizes and crops place
  the colour as even ones do.
* With Rescale off, or in Compare, the chroma is scaled plainly (bilinear), and no reason is shown.

## When it is off, and why

Off means off: where it cannot run, mpv's Spline36 scales the chroma, and the player says so, never
silently (`tests/test_no_silent_fallbacks.py` holds the rule for every stage). Each case is said in
the Playback log once per file (`Player: Chroma off: <why>; Spline36 scales the chroma`), on the
chroma line (`4:2:0 → 4:4:4 · Spline36 · Chroma off: <why>`), in the value (`Spline36 · Chroma off`), and
in the editor and the browser's pipeline pages (`Chroma is off for this video: <why>. Spline36 scales
the chroma.`).

| Case | `<why>` |
|---|---|
| not 4:2:0 (4:2:2, for example) | `4:2:0 video only` |
| 4:2:0 at a bit depth other than 8, 10 or 12 (16-bit, for example) | `16-bit video not supported` (and so on) |
| a chroma siting it is not made for (top, bottom-left, bottom) | `chroma siting top not supported` (and so on) |
| a Dolby Vision profile 7 enhancement layer the player could not identify | `Dolby Vision profile 7 (enhancement layer not identified)` |
| an HEVC PQ picture of a disc whose header could not be read (design 11.18) | `Dolby Vision not identified (the disc's header could not be read)` |
| one of Your shaders that runs and works on the chroma planes or resizes the luma plane (one that writes only its own texture does not count; read by `user_shaders.Shader.chroma_conflict`) | `one of your shaders works on the chroma or resizes the luma` |
| the shader file cannot be written | `shader could not be written` |
| a GPU failure of its shader, named by the failure or by libplacebo's compile log just before it | `failed on this GPU` (for the rest of the file) |
| its passes did not run (two `vo-passes` reads of newly rendered frames, as for Restore) | `did not run on the decoded frames (decoder …)` |

Video with full-resolution chroma (4:4:4, RGB) has none to upscale: the line says `Not needed`, and
nothing is off or logged. A failure that names no shader is blamed on it only after the larger
shaders that run (Restore, Double, Denoise, Deband, Upscale, Downscale), before Motion, Sharpen and
Dither (`PlayerWindow._shader_culprit`).

## Dolby Vision

Where mpv adds a Dolby Vision profile 7 video's full enhancement layer (FEL) to the picture, Chroma
runs on the base layer: its line ends `· on the Dolby Vision base layer`, and the
Playback log says once per file
`Player: Chroma runs on the Dolby Vision base layer (FEL): the enhancement layer is added after it`. The
layer is then added unchanged on top: measured on profile 7 FEL frames with version 1 of its shader, Chroma's
change to the picture is the same as with the layer off to within 0.05 codes RMS (cost on FEL at 2160p +0.02
to 0.05 ms). It runs
as on any video with a minimal enhancement layer (MEL), with "Enhancement layer" off, with the Dolby
Vision metadata off, and on profiles 5 and 8. A profile 7 file whose layer could not be identified keeps
it off (above). How the player tells the layers apart, and the measurements:
[design 11.18, "Dolby Vision enhancement layer"](../local-player-design.md#dolby-vision-enhancement-layer-chroma-and-denoise).
The layer is identified in Matroska, MP4, MPEG-TS and M2TS, a UHD Blu-ray's two-stream clips and folders
and disc images, from the header before the first frame.

## Cost

In tests through 13 December 2026 on a Radeon RX 9070 XT, Chroma version 3 ran
**2.12× to 3.69× as fast as version 2** in the player. We timed Chroma's own
GPU passes on 1080p and 2160p video and with Double Movie
enlarging 1080p to 2160p. Total GPU frame time fell in all six playback comparisons.

A separate test alternated both versions in one mpv session at those sizes with 8-bit 1080p
and 10-bit 2160p. Across all three chroma positions on Vulkan and Direct3D 11, the median
speedups for the 18 combinations ranged from 2.09× to 5.74×. Individual pairs varied, down to
1.66×. GPU work can overlap with Double and affect which pass gets charged for it. With
only the enlargement in place of Double, Chroma's doubled path measured 2.82× to 3.79×.

The table shows version 3 in the player. On each clip we ran Chroma and Spline36, then
repeated them in reverse order. Each entry is a mean in milliseconds per new frame. The 1080p source
uses left chroma. The 2160p source uses top-left chroma and reshaping. Spline36 shares a pass
with colour conversion. Its extra time is the time of its two passes less the conversion
Chroma pays separately. A negative figure in the last column means the whole frame ran
faster with Chroma. Double Movie's own time can move between visits.

| Case | Renderer | Chroma, ms | Colour conversion, ms | Spline36 extra, ms | Frame over Spline36, ms |
|---|---|---:|---:|---:|---:|
| 1080p | Vulkan | 0.0477 | 0.01764 | 0.05728 | -0.0065 |
| 1080p | Direct3D 11 | 0.0632 | 0.02042 | 0.09270 | -0.0310 |
| 2160p | Vulkan | 0.1508 | 0.10487 | 0.18706 | -0.0380 |
| 2160p | Direct3D 11 | 0.1853 | 0.14971 | 0.27879 | -0.0930 |
| 1080p → 2160p with Double | Vulkan | 0.1370 | 0.07877 | 0.16215 | -0.0115 |
| 1080p → 2160p with Double | Direct3D 11 | 0.2479 | 0.08604 | 0.26990 | -0.0865 |

**Against Spline36 and Bilinear, by source** (16 December 2026, the same card, in the player
off-screen on an SDR output at 23.976 fps): each setting visited twice in each order, whole frame per
new frame in ms, and in brackets the largest difference between the visits of one setting. The 2160p
sources with Double are doubled to 7680×4320. Profile 8 has reshaping; profile 7 has a full enhancement
layer (FEL), which mpv scales with Spline36 under Chroma and Spline36 and with Bilinear under Bilinear. Double
is off with that
layer ([double.md](double.md)), so its second rows are enlarged to 7680×4320 without it. The 1080p
rows on Vulkan add a second run with Bilinear: Chroma and Spline36 there are six visits each.

| Source | Renderer | Chroma | Spline36 | Bilinear |
|---|---|---:|---:|---:|
| 1080p SDR | Vulkan | 0.236 (0.007) | 0.249 (0.013) | 0.183 (0.003) |
| 1080p SDR | Direct3D 11 | 0.316 (0.075) | 0.356 (0.005) | 0.253 (0.003) |
| 1080p SDR, Double to 2160p | Vulkan | 3.668 (0.041) | 3.698 (0.072) | 3.551 (0.014) |
| 1080p SDR, Double to 2160p | Direct3D 11 | 10.811 (0.050) | 10.865 (0.050) | 10.650 (0.132) |
| 2160p HDR10, peak detection | Vulkan | 2.774 (0.377) | 2.868 (0.255) | 2.450 (0.024) |
| 2160p HDR10, peak detection | Direct3D 11 | 3.962 (0.462) | 4.098 (0.362) | 3.510 (0.007) |
| 2160p HDR10, Double | Vulkan | 16.471 (0.447) | 16.882 (1.228) | 15.343 (0.063) |
| 2160p HDR10, Double | Direct3D 11 | 30.752 (1.213) | 30.229 (1.125) | 29.216 (0.076) |
| 2160p Dolby Vision profile 8 | Vulkan | 0.520 (0.004) | 0.503 (0.002) | 0.339 (0.018) |
| 2160p Dolby Vision profile 8 | Direct3D 11 | 0.658 (0.004) | 0.740 (0.017) | 0.456 (0.002) |
| 2160p Dolby Vision profile 8, Double | Vulkan | 13.804 (0.118) | 13.771 (0.195) | 13.228 (0.040) |
| 2160p Dolby Vision profile 8, Double | Direct3D 11 | 27.808 (0.178) | 27.800 (0.039) | 27.818 (0.036) |
| 2160p Dolby Vision profile 7 FEL | Vulkan | 0.938 (0.012) | 1.133 (0.002) | 0.364 (0.002) |
| 2160p Dolby Vision profile 7 FEL | Direct3D 11 | 2.890 (2.976) | 1.453 (0.015) | 1.006 (0.993) |
| 2160p Dolby Vision profile 7 FEL, shown at 4320p | Vulkan | 3.413 (0.005) | 3.453 (0.167) | 2.760 (0.004) |
| 2160p Dolby Vision profile 7 FEL, shown at 4320p | Direct3D 11 | 4.719 (0.104) | 4.906 (0.000) | 8.319 (8.797) |

With each Chroma visit read against the Spline36 visit next to it in time (so a drift over the run
cancels), Spline36 in Chroma's place made the frame lighter in both pairs in 2 of the 16 cases: profile 8
alone on Vulkan, by 0.014 and 0.020 ms, and HDR10 doubled to 4320p on Direct3D 11, by 0.479 and 0.567 ms
of a 30 ms frame. Chroma was lighter in both pairs in 10 cases, and the two pairs disagree in the other 4.
The large differences on profile 7 with Direct3D 11 are one slow visit each (Chroma alone, Bilinear at
4320p); their other visits and the passes agree with the rest. So [Fit to this GPU](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)
has no step that runs Spline36 in Chroma's place. On a slower GPU this is not measured.

Bilinear in place of Spline36 (a candidate step, off unless allowed) acts only where Spline36 is the
chain's chroma scaler: chosen, or under Chroma where Chroma is off for the video. It never acts where
Chroma runs: neither in Chroma's place nor on the Spline36 passes that enlarge Dolby Vision's full
enhancement layer beside it, which Fit counts as no saving of Bilinear's. Fit counts it to save 64 % of
Spline36's passes, colour conversion included (`BILINEAR_SHARE` 0.36); this share can differ on another
GPU. Fit measures the chain again after a step.

Vulkan and OpenGL use the same Chroma file in the player and the shader pack.
Direct3D 11 uses the other file. OpenGL still uses Double's Direct3D 11 file.
If mpv starts with a different renderer than requested, the player updates pending
Chroma jobs before their helper starts.

The background warm-up (`shader_warmup.ChromaClass`) prepares it while it is chosen (1080p 8
and 10 bit after launch, then each video's own jobs), and the local player's first-launch screen prepares
its usual sitings on screen: SDR and HDR10, alone and, where Double goes on screen, with Double, 4 items
more than with Spline36
([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)). See
[design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers) for the order
in which Fit considers the steps.

## Measured against

The quality figures come from measurements on one Radeon RX 9070 XT. The source pictures are private.

**Version 3.** On 13 December 2026 we compared both Chroma versions and Spline36 with the same full-colour references.
At the picture's original size we tested three chroma positions and two downsampling filters on
Vulkan and Direct3D 11. We measured PSNR on both colour channels and averaged the two scores.
Across the 21 natural pictures, weighting live action in SDR, live action in HDR and anime equally,
Chroma gained +0.260 dB on Vulkan and +0.259 dB on Direct3D 11 over Spline36 on average.
The gain ranged from +0.209 to +0.322 dB across these 12 cases.
Each case's mean matched version 2 exactly.

Chroma beat Spline36 in 177 of 252 individual natural picture comparisons.
On HDR film samples with top-left chroma, Spline36 led by 0.012 to 0.021 dB
on average, as it did with version 2. The two versions gave identical RGB values across 447,897,600 pixels.
That pixel count includes the three text pictures and three pictures excluded from the quality
averages because they overlapped tuning material.

The wider study below used earlier versions of Chroma. It covers more filters, compression,
enlargement and frame-to-frame stability.

| Against | Result | Cost over it |
|---|---|---|
| mpv's Spline36 (the chroma upscaler in Chroma's place) | On the chroma planes about +0.19 to +0.57 dB on natural video without compression; little on live action from UHD HDR films (−0.02 to +0.19 dB, at the picture's size at most +0.07 dB) | See [Cost](#cost) for both renderers, including with Double |

* **Where the gain is measured.** On 24 pictures, none of them used to tune it: 21 frames of films and anime
  at half their size, where their colour is at full resolution, and three generated pictures of coloured
  text, all made 4:2:0 and not compressed again;
  every chroma siting, at the picture's size, enlarged 2× and with Double, six downsampling filters.
  Natural video is the mean of three groups' means (live action in SDR, live action from UHD HDR films,
  anime), not of the pictures: over the 21 natural pictures the range is +0.17 to +0.51 dB. Its low end is
  one downsampling filter alone, at the picture's size; its high end the mean of two filters, enlarged 2×.
  Single pictures gain more or less than the mean. The HDR pictures are 1920×1080 frames of UHD HDR films.
  In the one case of a wrongly tagged chroma siting that was measured (centre played as left) the mean gain
  is 0.13 dB. Direct3D 11 gives Vulkan's figures (measured at the picture's size and with Double).
* **Losses.** Frame-to-frame stability, measured on 19 sequences of films and episodes not used to tune it,
  each figure the mean of two downsampling filters: on live action it is within 0.14 dB of Spline36's on
  ten of eleven sequences and 0.56 dB better on the other. On anime it is below Spline36's on six of eight
  sequences: by less than 0.01 dB on one, by 0.05 to 0.54 dB on three, and by 1.0 and 1.2 dB on the two
  sequences of one episode (with one of the filters 0.6 and 0.1 dB, with the other 1.5 and 2.2 dB); it is
  0.12 and 0.74 dB better on two. On UHD HDR live action it gains little.
* **Compressed video.** After compression the gain on natural video is small: on the same pictures
  compressed as single frames (8-bit H.264 for SDR, 10-bit HEVC for HDR), +0.04 dB at CRF 20 and +0.01 dB
  at CRF 26, with no group's mean below Spline36's. Coloured text keeps +3.8 and +1.6 dB.
* **Formats.** 4:2:0 only, at 8, 10 and 12 bits. The GPU tests run 8-, 10- and 12-bit pictures on both APIs,
  decoded in software: a 10- or 12-bit ramp shows as the 8-bit one does, and on a detailed 10- or 12-bit
  picture Chroma's result stays close to Spline36's; 10-bit PQ and HLG also run inside the golden-frame chains. A GPU
  decoder's output gives Chroma's picture of software decoding, code for code away from the picture's edge, on both
  APIs: 8-bit H.264 (nv12) and 10-bit HEVC (p010), in the API's own frames (Vulkan's decoder, Direct3D 11's) and
  copied back to memory, and 12-bit AV1 (p012) from Direct3D 11's decoder, in its frames on Direct3D 11 and
  copied back on both. A 12-bit file no GPU decoder takes plays through software decoding with Chroma as usual:
  on the RX 9070 XT, 12-bit HEVC with every decoder asked, and 12-bit AV1 with only Vulkan's decoder asked (the
  player keeps it off for AV1).

Not measured against Chroma: KrigBilateral and one other third-party chroma shader (measured only
against Spline36, before Chroma), JointBilateral, ArtCNN's chroma shaders, madVR's chroma upscaling.

## Limits and known gaps

* **Anime:** on some anime it is less stable from frame to frame than Spline36: on the sequences measured
  by up to 1.2 dB as the mean of two downsampling filters, and by 2.2 dB with one of them (Measured
  against); not judged by eye.
* **4:2:2** is not served (Spline36 runs, said).
* **Padded frames:** with a decoder that hands over padded frames (Vulkan Video decoding H.264 1080p
  as 1920×1088), the bottom rows of the picture's chroma can differ slightly from an unpadded
  frame's (a row or two with version 1 of its shader; not measured again).
* **Compressed video:** most of the measured gain is on clean pictures; on compressed video it is small,
  except on coloured text (Measured against).
* **GPU support.** Version 3 needs compute shaders (see [the file header](hook-interface.md)). We checked Vulkan, Direct3D 11 and Windows OpenGL (`win`) on one Radeon RX 9070 XT. Rounding and speed can vary on other GPUs.
* **Dolby Vision FEL:** it works on the base layer, before the layer is added (above).
* The browser extension's own processing does not run it and claims no chroma choice
  ([dev/browser-processing.md](../dev/browser-processing.md)).

## Code

* `luxacris/chroma.py`: the sitings (`siting`), the shader files (`shader_path`, `shader_file`), the
  reasons (`FOR_420`, `CUSTOM`, `BASE_LAYER`).
* `luxacris/user_shaders.py`: the custom-shader check (`Shader.chroma_conflict`).
* `luxacris/config.py`: `CHROMA_PLUGIN`, `DEFAULT_CHROMA`, `CHROMA_SCALERS`, the `chroma` stage of `PIPELINE`.
* `luxacris/player_shaders.py`: `PlayerWindow._chroma_shader` (what runs and why not);
  `luxacris/player_stages.py`: `_chroma_line`, `_chroma_value`, `_chroma_status`; the run-time check
  (`_hooks_ran`, `luxacris/player_passes.py`) and the failure blame (`_shader_culprit`,
  `luxacris/player_failures.py`).
* `luxacris/shader_warmup.py`: `ChromaClass`; `luxacris/gpu_prepare.py`: its first-launch items.

## Tests

| File | Covers | Needs |
|---|---|---|
| `tests/test_chroma.py` | the default and the saved choices, the sitings, one file per siting and renderer, the variant for Double, its place before Double, the shader texts pinned by SHA-256 and the version they belong to (the header: [hook-interface.md](hook-interface.md)), which custom shaders turn it off, every off case and its texts, its failure blamed on it alone, Compare and Rescale off, Dolby Vision (FEL on the base layer, not identified off, a frame that adds the layer) | routine |
| `tests/test_shader_pack.py`, `tests/test_shader_pack_mpv.py` | the [shader pack](../user-guide/shader-pack.md) has the player's files and selects the right one for the renderer and video | routine and `LUXACRIS_INTEGRATION=1` |
| `tests/test_chroma_warmup.py` | the warm-up's jobs, waiting for the passes that run, only a chosen Chroma prepared | routine |
| `tests/test_chroma_gpu.py` | real mpv on Vulkan and Direct3D 11: each siting at the picture's size, an untagged stream as left, the doubled size with Double, the player running it by default, sharp edges against `tests/fixtures/chroma_edges.json`, odd sizes and crops, 10- and 12-bit pictures, a GPU decoder's output (nv12 and p010 in the API's frames and copied back, p012 in Direct3D 11's frames and copied back) against software decoding, 12-bit HEVC and AV1 files with each decoder asked. OpenGL checks the active passes for all three positions at both sizes | `LUXACRIS_INTEGRATION=1` |
| `tests/test_dv_enhancement_layer_mpv.py` | Dolby Vision profile 7 samples: MEL runs it, FEL runs it before the layer's pass | `LUXACRIS_INTEGRATION=1` |
| `tests/test_rescale_pipeline.py`, `tests/test_youtube_parity.py`, `tests/extension.test.cjs` | the editor's and the browser's Chroma upscaler pages | routine; `node --test tests/extension.test.cjs` |
| `tests/test_golden_frames.py` (`chroma`; the doubled form in `chain-pq`, `chain-pq-dither` and `chain-odd`) | golden frames against stored references, Vulkan and Direct3D 11 (the list and how they are measured: [dev/testing.md](../dev/testing.md#golden-frames)): Chroma · detail at the picture's size on chroma with detail of its own, and where Double runs | `LUXACRIS_INTEGRATION=1` (Vulkan: release) |
