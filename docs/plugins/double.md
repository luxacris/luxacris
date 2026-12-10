# Double

Double is the learned luma doubler. It doubles the luma plane on the source grid, and mpv scales the
doubled picture the rest of the way to the window. On other sites the browser extension runs Double
Movie's plain path in the page, the player's passes translated to WGSL
([dev/browser-processing.md](../dev/browser-processing.md)).

## Summary

Double Movie, for clean sources, is the default and Auto's only model. Double Stream (opt-in) and Double
Max ship beside it. On the frozen set Double Movie beats madVR NGU Sharp very high on mean PSNR, GMSD,
edge F1 and halo. It matches NGU and FSRCNNX on live action (within 0.05 dB), leads them on text, and
trails NGU on live PQ and anime, and FSRCNNX on anime. Double Max, on GPUs with Vulkan matrix cores, is
ahead of both in every group (Measured against). On the RX 9070 XT Double Movie costs 3.25 ms per 1080p →
2160p frame on Vulkan matrix cores and 7.08 ms on Direct3D 11.

## What ships

| Tier | Model | State |
|---|---|---|
| Double Movie | `clean`: clean sources, films, high-rate web video | Ships, the default. `luxacris/doubler/weights/a.json` |
| Double Stream | `streamed`: streamed sources; restores and doubles in one network | Ships opt-in only, `luxacris/doubler/weights/b.json`. Known limit: three gates waived (below) |
| Double Max | `max`: Blu-ray tier, 4K60 on matrix cores | Ships, `luxacris/doubler/weights/a60.json`; Vulkan matrix cores only |

* **Double Movie** has about 44k multiply-adds per source pixel. Its weights passed every ship gate.
* **Double Stream** restores the luma and doubles it in one network. Auto never takes it (`choose`,
  `luxacris/doubler/__init__.py`). The viewer chooses it in the Rescale pipeline of either desktop
  player (`config.DOUBLER_STREAM`, saved `double-stream`; label `Double Stream · faster, less faithful`,
  with a note of its limits): in its editor window, and on YouTube in the page's menu while the desktop
  player shows the video in the page. Fit to this GPU may take it in Double Movie's place ("Too slow").
  * **Strength** (`PlayerWindow._doubler_choice`, `SIGMA`): that of the Restore preset that applies
    (detail 1.0 SDR / 0.4 HDR, compressed 3.0 / 1.5), else the detail strength. Until Restore's Auto
    has decided, Double waits, so the strength never changes under the picture. Restore's luma net
    steps aside wherever it doubles; its chroma net and guide still run.
  * **Speed.** With Restore beside it, about 40 % less GPU time than Restore + Double Movie at 1080p →
    2160p on Direct3D 11 and Vulkan matrix cores (its ship gate's timings; in the player 32–59 % of the
    whole frame, Cost).
  * **Known limit: three gates waived**, for these weights alone and because it is opt-in:
    * compressed: up to 0.089 dB short of the best reference chain in four cells of live SDR and live
      PQ; it leads every chain on anime, text and the mean (39.561 against 39.237 dB at the detail
      strength);
    * clean: 1.731 dB below Double Movie on the clean validation scenes (43.952 dB mean at the detail
      strength; live PQ the furthest, −2.35 dB);
    * temporal: 6–14 % more flicker than Double Movie in every group, about 20 % more shimmer on live PQ
      and anime, and a noise gain of 0.78 against 1.04.
* **Double Max** is a larger network, about 200k multiply-adds per source pixel. Its weights passed every
  ship gate. On the frozen set: 43.006 dB mean PSNR-Y (Double Movie 42.258, NGU Sharp very high 42.015),
  0.75 dB ahead of Double Movie; GMSD 0.0076, edge F1 0.93679 (Double Movie 0.93670), halo 0.263. It
  costs 12.80 ms on Vulkan matrix cores at 1080p → 2160p (budget 13.0 ms).
  * **Known limit: thin shimmer margins.** Its shimmer is about Double Movie's (live SDR +1.1 %, anime
    +1.2 %), inside the gate's 2 % limit by 0.9 and 0.8 points, from one measurement.

## The choice and when it runs

* Double is part of **Rescale**, the one scaling switch of Post-processing (on by default). The policy
  is a table of ratio bands per axis (`config.RESCALE_BANDS`, read through `config.RescalePolicy`):

  | Enlargement (per axis) | Chain |
  |---|---|
  | below 1 | Downscale |
  | 1 to 1.6, inclusive | Upscale (1:1 passes through) |
  | above 1.6, up to 2 | Double, then Downscale (exactly 2: Double alone) |
  | above 2 | Double, then Upscale |

* The doubler runs where the picture grows by **more than** Double's threshold on both axes: the
  Rescale pipeline editor's `Double from`, 1.6× by default (`ACTIVATE`, `luxacris/doubler/shader.py`;
  `runs_when`, `doubles`, `RescalePolicy.double_above`; [design 11.18](../local-player-design.md#1118-rescale-pipeline-editor)). The ratio is that
  of the shown picture to the source picture shown, after a crop and in the source's orientation under a
  rotation (`tests/test_doubler_rescale_gpu.py`): the W key's Crop 2.39:1 of 1080p (1920×804) shown at
  3840×1608 is doubled. The gate is part of the shader's file name and the player's cache key.
* Upscale and Downscale take the doubled picture the rest of the way: Upscale what is left above 2×,
  Downscale below 2×. mpv's `scale` stays ewa_lanczossharp (`config.RESCALE_SCALER`) for whatever
  neither takes (a failure, said).
* The chroma upscaler runs before Double. Chroma · detail, the default, writes the chroma at the doubled
  size where Double runs; with another chroma upscaler mpv's `cscale` scales it
  ([design 11.18](../local-player-design.md#1118-rescale-pipeline-editor)).
* Rescale off loads none of Double, Upscale and Downscale: mpv scales plainly, as Compare original
  shows it (`config.PLAIN_SCALER`).
* **Double Max** (`config.DOUBLER_MAX`, key `double-max`) is offered only in a build that ships
  `a60.json` (`config.SCALERS`). It runs only on matrix cores (`doubler.MATRIX_ONLY`): Vulkan on a GPU of
  the shared allow-list (`matrix_cores.decide`). It is never replaced by its plain variant
  (`PlayerWindow._matrix_only_off`), and by Double Movie only through Fit to this GPU's step, said.
  Auto takes it in Double Movie's place only through Fit to this GPU's step up ("Room to spare").

## Pipeline position

The order is one list, `config.PIPELINE`: denoise, restore, deband, custom (Your shaders at Source),
chroma, **double**, custom_double (a doubler of your own, in place of Double), upscale, downscale,
custom_scaled (Your shaders After scaling), motion, sharpen, custom_output (Your shaders at Output),
room, dither. Double hooks LUMA, so the source-size stages run before it. Upscale and Downscale, then
Motion, Sharpen and Dither, run after it (`with_doubler`).

## Off means off: status strings

Where the policy wants Double but it cannot run, Upscale enlarges instead and the Rescale row says why
(`picture_status.rescale`): "On · Upscale (Double …)" with one of:

* "off · Dolby Vision enhancement layer (FEL)" where mpv adds a full enhancement layer (composed at the
  source size after the LUMA hooks), "off · Dolby Vision profile 7 (enhancement layer not identified)",
  "off · Dolby Vision not identified (the disc's header could not be read)". It runs with a minimal
  layer (MEL), with "Enhancement layer" or the Dolby Vision metadata off, and on profiles 5 and 8
  ([design 11.18](../local-player-design.md#dolby-vision-enhancement-layer-chroma-and-denoise));
* "off · pixel format … not supported" (4:4:4 and RGB; it runs on 4:2:0 and 4:2:2);
* "off · waiting for the first frame" (the format is known from the first decoded frame);
* "off · Double Stream is not in this build", "off · Double Max is not in this build" (a saved model
  whose weights the build lacks; the Playback log names it too);
* "waiting for the source's codec and bitrate" (Double Stream, until Restore's Auto decides);
* "being prepared for this GPU (one time)", "shader being written", "shader could not be written";
* "failed on this GPU" (for the rest of the file);
* "did not run": where it doubles, its passes (`DBL `) were missing from two `vo-passes` reads of newly
  rendered frames. It is off for the rest of the file, and the Playback log says `Player: Double did
  not run at this picture size (1920×1080 → 3840×2160); switched off for this video.` It is checked
  only where the player says it doubles (`PlayerWindow._scaler_expected`), again at each new size
  ([design 11.10](../local-player-design.md#1110-vulkan-video-by-default));
* Double Max only: "off · Double Max needs matrix cores (…)", with "Vulkan only", "not used on this
  GPU: …" or "matrix cores failed: …".

A doubler of the user's own (Your shaders, placement `Doubler · in place of Double`) takes Double's place: Double
reads `off · <file>, your doubler, runs in its place` and the Rescale row names `<file> (your doubler)`
([design 11.32](../local-player-design.md#1132-your-shaders)).

While it runs, the row names the chain: "On · Double → Upscale", "On · Double → Downscale" or "On ·
Double" (exactly 2×). The I overlay's Upscaling line shows the doubler's own step, for example
"1920×1080 → 3840×2160 · Double Movie 2×"; the next step has a line of its own.

**Too slow.** Fit to this GPU decides from the measured pass times when a lighter model or Upscale
takes Double's place, for the rest of the file; Keep my choices never does
([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers): order,
estimates, measurements). Each step is said in the row, the Upscaling line and the Playback log:

* "On · Double (Double Movie in place of Double Max)".
* "On · Double (Double Stream in place of Double Movie)", only where Restore runs beside Double Movie:
  Double Stream doubles and restores the luma at the Restore preset's strength, Restore's luma net
  steps aside and its chroma net keeps running, and Artifact removal reads "Restore · compressed · luma
  by Double Stream". Where Double Stream cannot run, the step is not taken or is undone, said.
* "On · Upscale (Double too slow on this GPU)" (Double's chain leads Upscale by 1.4 dB mean of luma at 2×).

When no step makes the frame fit, nothing is given up and the row adds "(frames drop)". The next file
tries Double again. The doubler's time comes from mpv's `vo-passes` (`render_cost`); a reading without a
`DBL ` pass is no time, said as "no passes rendered", never 0 ms.

**Room to spare.** Where Double Movie is the model asked for and the measured frame leaves room, Fit to
this GPU puts Double Max in its place: on matrix cores, on mains power, never beside Motion's Smooth,
never from Double Stream or Double Max chosen in the pipeline editor. Double Max is kept only while its
own readings leave room;
otherwise Double Movie doubles again, and nothing else is given up for it
([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers), "The step up").
The row reads "On · Double (Double Max in place of Double Movie)", the Upscaling line
"… · Double Max 2× · in place of Double Movie (this GPU has room) · …". Keep my choices never takes it.

## Warm-up and matrix cores

* With an empty cache the Direct3D 11 programs take 24 s to compile with a quiet CPU and 74–97 s with a
  busy one; Vulkan translates them in about 4 s. So the background warm-up compiles them
  (`doubler.WarmClass`); with Rescale on at launch it warms SDR 8- and 10-bit 1080p.
* Rescale loads the doubler only where the window, or a window as large as this screen, can show the
  source past the gate (`PlayerWindow._doubler_reachable`). A source the screen cannot show past the gate
  (4K at 1:1 on a 4K screen) loads and prepares no doubler; its buffers would take about 1.06 GB.
* A GPU failure naming the doubler's passes (`DBL …`) turns it off for the file; one naming no shader is
  blamed on Double only while it doubles the picture (`PlayerWindow._shader_culprit`).
* On Vulkan, on a GPU of the shared allow-list, the matrix-core variant runs: the same network in fp16
  with fp32 accumulation. If it fails, the plain variant takes over (not for Double Max) and the line
  says "without matrix cores (…)"
  ([architecture.md](../dev/architecture.md#matrix-cores-and-shader-failures)). So it does on a GPU whose matrix
  cores fail the local player's check of them (their picture against the plain passes', and that they run
  at all, once per GPU, driver and build), and where that check finds Double's matrix passes slower than its plain ones. Double Max, which has no
  plain passes, is off in the first case and runs in the second ([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)).

## Padded planes

Vulkan Video hands LUMA over at the decoder's coded size (H.264 1080p arrives as 1920×1088). The hooks
accept any plane from the picture size up to 63 pixels larger (`hook_gate.plane_gate`). Only the picture
is doubled, and reads are clamped to it, so libplacebo's crop maps exactly onto the doubled picture.

## Cost

RX 9070 XT, 1080p → 2160p, 8-bit SDR, ms over mpv bilinear by mpv's pass timers (`vo-passes`). Each model
was timed by its ship gate beside Double Movie in the same session (Double Movie 3.20–3.25 ms on matrix
cores; 3.23 ms beside Double Max).

| Path | Double Movie | Double Stream | Double Max |
|---|---|---|---|
| Direct3D 11 | 7.08 ms | 4.43 ms (budget 5.0) | does not run |
| Vulkan, matrix cores (the default on an allow-listed GPU) | 3.25 ms | 2.02 ms (budget 2.5) | 12.80 ms (budget 13.0) |
| Vulkan, plain | 7.03 ms ("Gate layout") | 2.78 ms | does not run |

**In the player** (Fit to this GPU's measurement, 1080p 8-bit SDR at 23.976 fps shown at 2160p, Vulkan
matrix cores / plain Vulkan / Direct3D 11): Double Movie 3.28 / 7.81 / 13.44 ms, Double Stream 2.05 /
2.80 / 4.54 ms; Double Max 13.68 ms on matrix cores. With Restore, the whole frame takes 3.20 / 4.01 /
6.72 ms with Double Stream against 4.72 / 9.47 / 16.37 ms with Double Movie: 32 %, 58 % and 59 % less.

**4K on an 8K output** (23.976 fps, a 7680×4320 off-screen surface, not a display; whole frame per new
frame, of 41.7 ms): Double Movie and Double Stream keep up on both renderers (11.9–17.5 and 8.6–12.8 ms on
Vulkan matrix cores, 30.7–32.5 and 16.7–22.0 ms on Direct3D 11). Double Max keeps up on a 3840×1600 SDR
source (38.1–38.4 ms), not on 3840×2160 HDR10 (57.3–57.7 ms, 38–39 frames dropped in 8 s). Fit to this
GPU's step from Double Max to Double Movie was not measured at 8K.

**The competitors' cost** (1080p → 2160p, 8-bit). By the same pass timers FSRCNNX 16-0-4-1 takes about
4.8 ms on Direct3D 11 and 3.3 ms on Vulkan. madVR's NGU Sharp very high cannot be read by pass timers: it
takes 11.57 ms there by displaced work, the GPU time it takes from a load running beside it. Displaced
work reads a little over half what pass timers read (FSRCNNX on Direct3D 11: 4.82 ms by pass timers,
2.80 ms displaced), so the two do not compare directly.

## Quality

NGU was rendered by madVR 0.92.17 off-screen from the same low-resolution frames as every other method;
only luma is scored, on neutral-chroma clips. Double Movie's values come from the shipped shader in
hidden mpv.

**Frozen evaluation set**, clean inputs: PSNR-Y per group and their mean, plus mean GMSD and edge F1
over all 144 cases and mean halo over 140 of them (one scene has no halo value). Double Max: What ships.

| Method | Live SDR | Live PQ | Anime | Text | Mean | GMSD | Edge F1 | Halo |
|---|---|---|---|---|---|---|---|---|
| Double Movie | 44.553 | 45.283 | 46.691 | 32.504 | 42.258 | 0.0091 | 0.937 | 0.382 |
| NGU Sharp very high | 44.454 | 45.401 | 47.170 | 31.036 | 42.015 | 0.0117 | 0.935 | 0.420 |
| FSRCNNX 16-0-4-1 | 44.51 | 45.30 | 46.89 | 30.98 | | | | |
| Player Lanczos · sharp | 43.92 | 43.95 | 44.27 | 28.34 | | | | |

**Validation scenes** (224 frames), PSNR-Y:

| Method | Live SDR | Live PQ | Anime | Text | Mean |
|---|---|---|---|---|---|
| Double Movie | 45.410 | 52.533 | 47.451 | 37.339 | 45.683 |
| NGU Sharp very high | 45.363 | 52.545 | 47.150 | 35.090 | 45.037 |
| FSRCNNX 16-0-4-1 | 45.399 | 52.563 | 47.103 | 34.843 | 44.977 |

**Known weaknesses.**

* Five validation scenes trail NGU: one anime scene, two synthetic line-art scenes and two UHD film
  scenes. Their per-scene gaps are not given: the NGU capture they were scored against had a faulty
  frame.
* Live PQ and anime on the frozen set: Measured against, Losses.
* Shimmer on grain, rain and moving water, on the temporal clips: 0.221 with a noise gain of 1.04
  (FSRCNNX 0.228 and 1.02).

## Measured against

Conditions: one GPU (RX 9070 XT). Quality is PSNR-Y on the frozen set (Quality): 36 scenes, 12 live
action 8-bit SDR, 9 live action 10-bit PQ, 9 anime and 6 text, each a synthetic 2×
downscale of its original by four common kernels (640×360 doubled to 1280×720), clean, luma only, none
of them a real 1080p disc. Every cost figure is 1080p → 2160p.
Differences below about 0.05 dB on live action are within the set's noise. "Live action" is the
scene-weighted mean of the 21 live scenes. The competitors: madVR 0.92.17's NGU Sharp at very high,
rendered off-screen from the same low-resolution frames (the video untagged, so madVR's own HDR
handling is not used), and the mpv shader FSRCNNX x2 16-0-4-1 at its published settings (its row is
given to 0.01 dB).

Double Max and Double Movie minus each competitor, dB:

| Comparison | Live SDR | Live PQ | Live action (21) | Anime | Text | Mean |
|---|---|---|---|---|---|---|
| Double Max − NGU Sharp very high | +0.320 | +0.084 | +0.219 | +0.093 | +3.467 | +0.991 |
| Double Max − FSRCNNX | +0.26 | +0.19 | +0.23 | +0.37 | +3.52 | +1.09 |
| Double Movie − NGU Sharp very high | +0.099 | −0.118 | +0.006 | −0.479 | +1.468 | +0.243 |
| Double Movie − FSRCNNX | +0.04 | −0.02 | +0.02 | −0.20 | +1.52 | +0.34 |
| Double Movie − the player's Lanczos · sharp | +0.63 | +1.33 | +0.93 | +2.42 | +4.16 | +2.14 |

* **Double Max** is ahead of both in every group, on GPUs with Vulkan matrix cores (it runs nowhere
  else). Its leads over NGU on live PQ and anime are small (0.08 and 0.09 dB).
* **Double Movie** matches both on live action: +0.006 dB against NGU and +0.02 dB against FSRCNNX over
  the 21 live scenes, within the noise. It leads both on text by about 1.5 dB.
* **Losses.** Double Movie trails NGU on live PQ (0.12 dB) and anime (0.48 dB), and FSRCNNX on anime
  (0.20 dB; live PQ −0.02, within the noise). On the validation scenes, which chose the models, it
  trails both on live PQ too (52.533 against NGU 52.545 and FSRCNNX 52.563).
* **Fidelity**, on the same set: halo 0.382 against NGU's 0.420 (Double Max 0.263), GMSD 0.0091
  against 0.0117 (Double Max 0.0076). On the temporal clips Double Movie's shimmer is 0.221 against
  NGU's 0.251 and FSRCNNX's 0.228; its noise gain 1.04 is above FSRCNNX's 1.02 (NGU 1.10).
* **Other mpv shaders** (ArtCNN, CuNNy, RAVU) were never run beside Double Movie. In an earlier run on
  the frozen set they all trailed NGU Sharp very high on live action, anime and text (the closest,
  ArtCNN C4F32, by 0.15, 0.48 and 0.39 dB), so any comparison with them goes through NGU. By that route
  ArtCNN C4F32 is level with Double Movie on anime (both about 0.48 dB behind NGU). On box-downscaled
  input that run had ArtCNN C4F32 ahead of NGU.
* **Compressed input.** Double Stream on the compressed validation scenes (which chose the model), mean of
  the four groups at the detail strength: 39.561 dB, against Restore + FSRCNNX 39.237 and madVR RCA
  (strength 2, very high) + NGU Sharp very high 39.210. It has five small live-action losses, 0.004–0.089
  dB in four cells of live SDR and live PQ: against Restore + FSRCNNX (live SDR at both strengths, live PQ
  at the compressed one), Restore + ewa_lanczossharp (live SDR, compressed) and madVR RCA + NGU (live PQ
  at the detail strength, by 0.004 dB). In an earlier run, on live action at streaming-like rates and
  without Restore, every doubler then measured, NGU included, landed within 0.15 dB of a plain bicubic.
* **Cost** (Cost, "The competitors' cost"). Double Max takes 12.80 ms by pass timers on Vulkan matrix
  cores, NGU Sharp very high 11.57 ms in madVR by displaced work: the methods differ, so neither is
  called faster. Double Movie takes 3.25 ms on Vulkan matrix cores, about FSRCNNX's 3.3 ms; on
  Direct3D 11 it takes more, 7.08 ms against about 4.8 ms.
* **Formats.** 8-bit SDR and 10-bit PQ were measured. HLG, 12-bit, 4:2:2 and Dolby Vision have no
  quality measurement.

Not measured against: NNEDI3, Anime4K, super-xbr, Real-ESRGAN, SwinIR, RTX Video Super Resolution, TV
processors' own upscaling; no LPIPS score.

## Gate layout

The plain variant arranges Double Movie's work in one of two layouts, one per GPU API
(`doubler.GATE_LAST_IN`), because each API runs its own layout faster; the picture is the same up to
rounding. `doubler.layout(api, mma)` picks it from the
renderer the player uses (`PlayerWindow._renderer()`: mpv's GPU context, else `LUXACRIS_GPU_API`); an
unknown API gets Direct3D 11's. The Vulkan layout has its own file (`double-…-vk-<digest>.glsl`),
warm-up class (`WarmClass.api == 'vulkan'`) and preparation key (`double-clean-<kind>-<size>-vk`). The
matrix-core variant and Double Stream's and Double Max's files are the same in both layouts.

Measured (1080p → 2160p, 8-bit, pass timers, 8 interleaved rounds): plain Vulkan 7.03 ms with its own
layout against 9.24 ms with Direct3D 11's; Direct3D 11 7.05 ms with its own against 9.20 ms. On real
pictures the two layouts differ by at most 0.15 of an 8-bit code on Vulkan and 0.25 on Direct3D 11, less
than the two APIs differ from each other (0.27).

## Limits

* Luma only, and integer 2× only: other ratios add Upscale or Downscale after it.
* An anamorphic source shown wider than stored (PAL 16:9 DVD, 720×576 shown at 1920×1080: 2.67× wide,
  1.875× tall) is doubled, and the doubled 1440×1152 picture then grows on one axis and shrinks on the
  other, which Downscale does not take: mpv's Mitchell scales it, and the row says "On · Double →
  Mitchell (stretched one way)".
* Single-frame. No temporal stabilisation.
* At 23.976 fps Double Movie's pass time on Direct3D 11 reads almost twice its 120 fps figure (13.44
  against 7.05 ms); Fit to this GPU goes by what it reads in the player.
* The Vulkan gate layout was not compared with torch itself; both APIs pass shader = torch.
* Quality was measured on neutral-chroma clips. LPIPS was not run; GMSD stands in.
* The frozen set is small: 21 live-action, 9 anime and 6 text scenes.

## Shader header

Every generated file starts with the hook-interface header (plugin, interface version, hooks, the
model): [hook-interface.md](hook-interface.md).

## Tests

| Test | Needs |
|---|---|
| `tests/test_doubler.py` | routine |
| `tests/test_doubler_player.py` (also the gate layout per API) | routine; its warm-up tests `LUXACRIS_INTEGRATION=1` |
| `tests/test_scaler_hooks.py` (the run-time check of Double, Upscale and Downscale) | routine |
| `tests/test_quality_tiers.py` (Fit to this GPU's Double Stream step on a slower GPU, from this GPU's measured passes scaled) | routine, `b.json` |
| `tests/test_double_stream_mpv.py` (Double Stream chosen on a compressed file, both APIs; Auto with Double Movie) | `LUXACRIS_INTEGRATION=1`, `b.json` |
| `tests/test_quality_tiers_mpv.py` (the same step on the real GPU, Direct3D 11, at a slower GPU's budget) | `LUXACRIS_INTEGRATION=1`, `b.json` |
| `tests/test_doubler_rescale_gpu.py` (the gate under a crop and a rotation; the policy's passes at about 1.8×, 3× and a 2.39:1 crop) | `LUXACRIS_INTEGRATION=1` |
| `tests/test_picture_status_mpv.py::test_the_doubler_runs_where_picture_status_says` | `LUXACRIS_INTEGRATION=1` |
| `tests/test_doubler_seek.py` (10 seeks and the GUI stall, each model on the APIs it runs on) | `LUXACRIS_INTEGRATION=1` |
| `tests/test_doubler_padded.py` (H.264 1080p under Vulkan Video) | `LUXACRIS_INTEGRATION=1` |
| `tests/test_doubler_desktop.py` (real menu click on a hidden desktop) | `LUXACRIS_HIDDEN_DESKTOP_TESTS=1` |
| `tests/test_golden_frames.py` (`double`, `double-stream`, their `-mma`, `double-max-mma`, `double-stream-compressed`, `double-stream-pq`; `chain-pq`, `chain-pq-dither`, `chain-odd`; [dev/testing.md](../dev/testing.md#golden-frames)) | `LUXACRIS_INTEGRATION=1` (`double-mma` and Vulkan `chain-odd` in the tier; the rest release) |

The player tests skip when `a.json` is missing. Integration tests run the tests' mpv
([dev/testing.md](../dev/testing.md), the tiers' table).

## What a new weights file must pass

The training, capture and scoring tools are not part of this repository. A weights file ships only after
its gates, measured on captures through the real shader as the player runs it: the export round trip,
shader = torch within 0.02 dB, and a gate whose value is undefined (NaN) stops.

* **Double Movie**, against the shipped weights on the validation scenes: no group's mean PSNR-Y more
  than 0.03 dB lower; on the five watched scenes (those furthest behind NGU Sharp very high, Known
  weaknesses) no deficit to NGU more than 0.03 dB larger and their sum smaller; less halo; in each
  group shimmer and flicker at most 2 % higher, and the mean noise gain at most 2 % higher; cost at
  most 5 % higher. On the frozen set: against NGU Sharp very high a better mean PSNR-Y, GMSD and edge
  F1 and halo not higher; against the shipped weights a higher mean and no group more than 0.03 dB
  lower.
* **Double Max**, against the shipped Double Max: a higher mean PSNR-Y, no group more than 0.03 dB
  lower, GMSD, edge F1 and halo no worse, no group's shimmer higher, flicker and the mean noise gain at
  most 2 % higher; on the frozen set ahead of NGU Sharp very high and Double Movie on mean PSNR, GMSD
  and edge F1, halo not higher (one of the four against Double Movie may fall short by at most 0.002);
  cost at most 13.0 ms on Vulkan matrix cores.
* **Double Stream**, at each Restore preset's strength: ahead of Restore + FSRCNNX, Restore +
  ewa_lanczossharp and madVR RCA + NGU Sharp very high on the compressed validation scenes, per group
  and on the mean (one cell may be short by at most 0.03 dB); at most 0.1 dB below Double Movie on the
  clean ones; the temporal clips against Double Movie; cost at most 2.5 ms on Vulkan matrix cores and
  5.0 ms on Direct3D 11.
