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
* **One shader per chroma siting**, chosen from the stream's chroma location: left (`mpeg2/4/h264`,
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
| Fit to this GPU's step Spline36 in place of Chroma, where the frame does not fit | `too slow on this GPU` ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)) |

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

RX 9070 XT, GPU time per frame over Spline36 (this page owns these numbers, and Fit to this GPU's
inventory in [design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)
repeats them):

| Case | Vulkan | Direct3D 11 |
|---|---|---|
| at the picture's size, 1080p | about +0.05 ms | about +0.07 ms |
| at the picture's size, 2160p | about +0.14 ms | about +0.21 ms |
| with Double, 1080p → 2160p (whole frame) | about +0.4 ms | about +0.6 ms |

The rows at the picture's size were measured outside the player, on 1080p and on 2160p video, each shown at
its own size. With Double they were measured in the player (1080p video shown at 2160p, four visits each with
Chroma and with Spline36 in two runs): the whole frame takes 0.37 ms more with Double Movie on Vulkan matrix
cores, 0.41 ms on plain Vulkan, 0.45 ms with Double Max and 0.57 ms on Direct3D 11, each the mean of its two
runs. A run alone can read about 0.1 ms more or less (on Direct3D 11 0.47 and 0.68 ms), and a third run on
Direct3D 11 read 0.04 ms less with Chroma than with Spline36, where Double's own passes took 0.53 ms less in
its visits with Chroma: Double's own time moves, between runs and within one. Chroma's own passes take 0.53 ms
on Vulkan and 0.88 ms on Direct3D 11; mpv's
own chroma passes, which no longer run, take about 0.15 ms of that back on Vulkan and 0.35 ms on Direct3D 11.
The note of Fit to this GPU's step (`preset_menu.STEP_NOTES`) gives this table's savings. Fit itself counts
Chroma's own passes less its estimate of mpv's (`quality_tiers.saving`), which is no less than mpv's passes
took back in any run: the saving it predicts is at most what those passes saved.

First use compiles in about 0.1 s more on Direct3D 11 and in no measurable time on Vulkan (measured with
version 1 of its shader), so nothing waits for it. The background warm-up (`shader_warmup.ChromaClass`) prepares it while it is chosen (1080p 8
and 10 bit after launch, then each video's own jobs), and the local player's first-launch screen prepares
its usual sitings on screen: SDR and HDR10, alone and, where Double goes on screen, with Double, 4 items
more than with Spline36
([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)). Where the
frame does not fit, Spline36 in its place is one of the steps Fit to this GPU may take; the order of the steps:
[design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers).

## Measured against

The quality figures come from measurements whose data is not published. One GPU (RX 9070 XT) for the cost.

| Against | Result | Cost over it |
|---|---|---|
| mpv's Spline36 (the chroma upscaler in Chroma's place) | On the chroma planes about +0.19 to +0.57 dB on natural video without compression; little on live action from UHD HDR films (−0.02 to +0.19 dB, at the picture's size at most +0.07 dB) | +0.05 ms (Vulkan) and +0.07 ms (Direct3D 11) at 1080p; +0.14 ms and +0.21 ms at 2160p; +0.4 ms (Vulkan) and +0.6 ms (Direct3D 11) with Double (Cost) |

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
* **Direct3D 11** was measured at the picture's size and with Double only; on Vulkan it matches its reference.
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
| `tests/test_chroma.py` | the default and the saved choices, the sitings, one file per siting, the variant for Double, its place before Double, the shader texts pinned by SHA-256 and the version they belong to (the header: [hook-interface.md](hook-interface.md)), which custom shaders turn it off, every off case and its texts, its failure blamed on it alone, Compare and Rescale off, Dolby Vision (FEL on the base layer, not identified off, a frame that adds the layer) | routine |
| `tests/test_chroma_warmup.py` | the warm-up's jobs, waiting for the passes that run, only a chosen Chroma prepared | routine |
| `tests/test_chroma_gpu.py` | real mpv on Vulkan and Direct3D 11: each siting at the picture's size, an untagged stream as left, the doubled size with Double, the player running it by default, sharp edges against `tests/fixtures/chroma_edges.json`, odd sizes and crops, 10- and 12-bit pictures, a GPU decoder's output (nv12 and p010 in the API's frames and copied back, p012 in Direct3D 11's frames and copied back) against software decoding, 12-bit HEVC and AV1 files with each decoder asked | `LUXACRIS_INTEGRATION=1` |
| `tests/test_dv_enhancement_layer_mpv.py` | Dolby Vision profile 7 samples: MEL runs it, FEL runs it before the layer's pass | `LUXACRIS_INTEGRATION=1` |
| `tests/test_rescale_pipeline.py`, `tests/test_youtube_parity.py`, `tests/extension.test.cjs` | the editor's and the browser's Chroma upscaler pages | routine; `node --test tests/extension.test.cjs` |
| `tests/test_golden_frames.py` (`chroma`; the doubled form in `chain-pq`, `chain-pq-dither` and `chain-odd`) | golden frames against stored references, Vulkan and Direct3D 11 (the list and how they are measured: [dev/testing.md](../dev/testing.md#golden-frames)): Chroma · detail at the picture's size on chroma with detail of its own, and where Double runs | `LUXACRIS_INTEGRATION=1` (Vulkan: release) |
