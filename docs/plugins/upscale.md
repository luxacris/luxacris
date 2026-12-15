# Upscale

Upscale enlarges the picture, at any enlargement, not only 2×. Compared with the player's Lanczos it keeps
more of the source's detail and makes fewer halos, and its halos are at or below those of Jinc AR (mpv's
setting closest to madVR's non-learned Jinc AR, `jinc-ar.4`, calibrated against madVR's 2× captures) in the group means at
every measured enlargement (measured below). It is part of Rescale, on by default. Licence: GPL-3.0-only
(the README's "Licence"). It is the `upscale` stage of `config.PIPELINE` (`luxacris/config.py`): after
Denoise, Restore, Deband, custom shaders, Chroma and Double, before Downscale, Motion, Sharpen and Dither.

On other sites, the extension can enlarge SDR video in the page with Upscale when its GPU timing fits.
See [picture processing in the browser](../dev/browser-processing.md).

## What ships

**Rescale.** Post-processing has one scaling switch, Rescale (on by default; saved as `rescale`), in the
Post-processing panel, the in-player settings menu and the browser's in-page menu (all three from
`player_ui.picture_rows`). It runs the scaling policy, a table of ratio bands per axis
(`config.RESCALE_BANDS`, `config.RescalePolicy`;
[plugins/double.md](double.md#the-choice-and-when-it-runs)): Upscale enlarges up to Double's threshold (inclusive; 1.6× by default) and,
after Double, above 2×. There is no separate Upscaling choice; the per-band choice is the Rescale pipeline
editor's ([design 11.18](../local-player-design.md#1118-rescale-pipeline-editor)): from 1× up to Double's
threshold, Upscale or Lanczos (mpv's scaler, only with Double off). It reads and writes the same policy
(`rescalePolicy`, which holds only the fields that differ from the defaults: `config.rescale_overrides`).
1:1 is in Upscale's band (1 to Double's threshold, inclusive); nothing runs there.

**When it runs.** With Rescale on, the shader is in `glsl-shaders` (`PlayerWindow._upscale_shader`). It
acts at any enlargement (`picture_status.Scaling.upscales`):
the window's picture against the source rectangle, per axis, after any crop and with the axes swapped for a
90/270° rotation (as for Downscale and Double; so a cropped 2.39:1 film counts by its picture, not by
the whole decoded frame). An enlargement is no axis shrinking and at least one growing, by any amount:

| Window against the picture | What enlarges |
|---|---|
| both axes larger | Upscale |
| one axis larger, the other the same (an anamorphic 1440×1080 or 720×480 at its height or width) | Upscale on the larger axis; the other is unchanged |
| one axis larger, the other smaller | mpv's Mitchell on both (`stretched one way`, the Rescale row) |
| the same size, or smaller | nothing to enlarge |

Chroma is enlarged before Upscale by the policy's `chroma`: Chroma · detail by default, Spline36 (mpv's
`cscale`) where it cannot run or where chosen
([design 11.18](../local-player-design.md#1118-rescale-pipeline-editor)).

**With Double.** Above Double's threshold (1.6× by default) Double runs first and Upscale follows it in the chain (`config.PIPELINE`).
It then enlarges the doubled picture only for what is left above 2×; above the threshold up to 2×
Downscale shrinks the doubled picture instead. Where Double cannot run (off for
this source, failed, being prepared, or too slow on this GPU), Upscale enlarges the whole way and the row
says why. After Double, Upscale runs rather than Lanczos · sharp, at a lower cost: on the frozen set it is
level with it from 2.25× to 3.75× and 0.04 dB ahead at 4.5× (Measured against, Against Double); earlier
scaling-chain measurements up to 6× found it level at 3× and 0.05–0.11 dB ahead from 3.5× to 6×.

**Status** (the Rescale row, `picture_status.rescale`; the I overlay's lines, `picture_status.upscaling`
and `after_doubler`):

| Case | Row | Line |
|---|---|---|
| running | `On · Upscale` | `<scale> · Upscale` |
| after Double | `On · Double → Upscale` | `<doubled> → <window> · Upscale` (a second Upscaling line) |
| not enlarging | `On · Not needed (1:1)`, or the shrinking chain | — |
| one axis growing, the other shrinking | `On · Mitchell (stretched one way)` | — |
| shader failed | `On · Lanczos (Upscale failed on this GPU)` | `<scale> · Lanczos · Upscale failed on this GPU` |
| file not writable | `On · Lanczos (Upscale shader could not be written)` | as above |
| its passes did not run where it enlarges | `On · Lanczos (Upscale did not run)` | `<scale> · Lanczos · Upscale did not run` |
| Rescale off | `Off` | `<scale> · bilinear` |

**Off means off.** Rescale off or Compare (B) loads no Upscale shader. A failure that names its passes
(`luxacris upscale <n>`, its textures, the file `upscale-*`; `plugin_shaders.SHADER_NAMES`) drops it for
the rest of the file (`upscale_failed`, reset per file); Lanczos (mpv's `scale` with Rescale on) enlarges
and the row says so. A failure naming no shader is blamed on it only after Restore, Double (while it
doubles), Denoise and Deband, and only while it enlarges this picture (`PlayerWindow._shader_culprit`).

**Checked at run time**, as Restore is: where it enlarges (the picture, or the doubled one; the player's
`_scaler_expected`), its passes must show in two `vo-passes` reads of newly rendered frames once a second
of video has played. If they do not, it is off for the rest of the file (Lanczos enlarges, and the row
says `Upscale did not run`) and the Playback log says
`Player: Upscale did not run at this picture size (<scale>); switched off for this video.` It is checked
again at each new picture size where it enlarges; a read asked before a resize or a new chain gives no
verdict. Where Double did not run, Upscale after it is not blamed with it. A frame's pass list that is
full with Double's passes can cut Upscale's off: after four such frames it stays unverified at that size
([design 11.10](../local-player-design.md#1110-vulkan-video-by-default); `tests/test_scaler_hooks.py`).

## Measured against

Conditions: one GPU (RX 9070 XT). The frozen set: 36 scenes (21 live action, of them 12 8-bit SDR and 9
10-bit PQ; 9 anime; 6 text), each shrunk from its original by four common mastering filters (synthetic)
and enlarged back. PSNR-Y on luma; PQ is scored as code values, not through an HDR output. The frozen set
was used once as a pre-check of a candidate; otherwise nothing was tuned on it. **M**: captured on the
GPU; **C**: computed by the shader's numerical model, which matches the GPU captures within 0.003 dB and
0.001 halo at 3× and reads up to 0.08 dB high and 0.007 halo low below 1.5×. The competitors:

* mpv's `ewa_lanczossharp`, the player's Lanczos;
* mpv's Spline36;
* Jinc AR: mpv's `--scale=ewa_lanczos --scale-antiring=0.4 --sigmoid-upscaling=no`, the mpv setting
  closest to madVR's Jinc AR captures at 2× (not madVR itself).

Acceptance criteria against Lanczos at an enlargement: mean PSNR-Y up by more
than 0.02 dB and no group down by more than 0.03 dB; mean GMSD not higher, mean edge F1 at most 0.002
lower, mean halo at most 2 % higher, sharpness at most 0.01 further from 1; no group's frame-to-frame
error more than 2 % higher; real time on both APIs.

Gain over the player's Lanczos (PSNR-Y); halo as Lanczos → Upscale, with Jinc AR's beside it; edge F1 as
Lanczos → Upscale:

| Enlargement | | Mean | Live SDR | Live PQ | Anime | Text | Halo (Jinc AR) | Edge F1 | Acceptance criteria |
|---|---|---|---|---|---|---|---|---|---|
| 1.01× | M | +1.26 dB | +1.12 | +1.14 | +0.92 | +1.84 | 0.215 → 0.157 (0.178) | 0.9739 → 0.9699 | fails (edges) |
| 1.03× | C | +1.41 dB | +1.20 | +1.32 | +1.05 | +2.05 | 0.234 → 0.168 (0.197) | 0.9715 → 0.9688 | fails (edges) |
| 1.07× | C | +1.47 dB | +1.25 | +1.47 | +1.07 | +2.08 | 0.233 → 0.153 (0.188) | 0.9705 → 0.9683 | fails (edges) |
| 1.11× | M | +1.34 dB | +1.21 | +1.39 | +0.90 | +1.84 | 0.262 → 0.161 (0.204) | 0.9636 → 0.9608 | fails (edges) |
| 1.2× | C | +1.28 dB | +1.14 | +1.42 | +0.99 | +1.57 | 0.302 → 0.177 (0.223) | 0.9653 → 0.9642 | passes |
| 1.33× (width only) | M | +0.86 dB | +0.85 | +0.97 | +0.74 | +0.88 | 0.255 → 0.145 (0.183) | 0.9702 → 0.9691 | passes |
| 1.33× | C | +1.11 dB | +0.93 | +1.26 | +1.05 | +1.19 | 0.336 → 0.191 (0.239) | 0.9595 → 0.9622 | passes |
| 1.33× (height only) | M | +0.83 dB | +0.82 | +0.88 | +0.61 | +1.03 | 0.264 → 0.135 (0.177) | 0.9672 → 0.9665 | passes |
| 1.5× | C | +0.98 dB | +0.82 | +1.11 | +1.11 | +0.87 | 0.369 → 0.209 (0.261) | 0.9481 → 0.9564 | passes |
| 1.88× | C | +0.80 dB | +0.60 | +0.91 | +1.12 | +0.57 | 0.416 → 0.254 (0.296) | 0.8971 → 0.9312 | passes |
| 2× | C | +0.74 dB | +0.48 | +0.82 | +1.10 | +0.54 | 0.451 → 0.241 (0.313) | 0.8900 → 0.9145 | passes |
| 2.25× | C | +0.72 dB | +0.51 | +0.80 | +1.05 | +0.50 | 0.492 → 0.288 (0.337) | 0.8645 → 0.8965 | passes |
| 3× | M | +0.59 dB | +0.40 | +0.65 | +0.87 | +0.44 | 0.770 → 0.479 (0.522) | 0.7846 → 0.8359 | passes |
| 3.75× | C | +0.53 dB | +0.42 | +0.58 | +0.78 | +0.35 | 1.072 → 0.746 (0.838) | 0.6764 → 0.7518 | passes |
| 4.5× | C | +0.47 dB | +0.42 | +0.51 | +0.66 | +0.29 | 1.545 → 1.166 (1.348) | 0.5713 → 0.6594 | passes |

* **Lanczos.** From 1.2× up Upscale improves every group, structure (GMSD), edges, halos and
  frame-to-frame stability, and passes the acceptance criteria. The gain shrinks as the enlargement grows (+1.11 dB
  mean at 1.33×, +0.47 dB at 4.5×).
* **Spline36.** Upscale is ahead at every enlargement measured: +0.36 to +1.0 dB mean from 1.11× to 4.5×,
  on the same captures.
* **Jinc AR.** Upscale keeps more detail (+0.54 to +1.83 dB) with less halo at every enlargement: 0.76–0.92
  of Jinc AR's. Jinc AR is below Lanczos in PSNR at every enlargement.
* **Losses.** Below 1.2× edge F1 is 0.0022–0.0040 below Lanczos's, beyond the acceptance criteria's 0.002, while
  every group gains 0.9–2.1 dB; it runs there all the same. Spline36 costs less (below). Lux Acris's own
  Double chain is ahead at every enlargement measured from 1.56× up; at 1.56× and 1.6× Upscale alone runs
  (Against Double).
* **Against Double.** Above Double's threshold (1.6× by default) the player runs Double's chain (Double
  Movie, measured on Vulkan), which is ahead of Upscale alone in every group at every enlargement measured,
  1.67× to 4.5×: +0.82 to +1.41 dB mean, +0.05 to +0.54 dB on live action, +1.1 to +3.6 dB on anime and
  text, with better structure, edges, sharpness and frame-to-frame stability. It has more halo up to 3.75×
  (1.67×: 0.317 against 0.204) and less at 4.5× (0.941 against 1.167). After Double, Upscale is level with Lanczos: −0.01 to +0.01 dB mean
  from 2.25× to 3.75×, +0.04 dB at 4.5×, every group within 0.1 dB. Around the threshold the chain is
  ahead in every group too: at 1.56×, 1.6× and 1.63×, +1.01 to +1.06 dB mean, +0.035 to +0.190 dB on live
  action, +0.99 to +3.03 dB on anime and text, with more halo; at 1.56× and at 1.6× itself Upscale alone
  runs. Below that, Upscale alone is level with Double + Downscale on live action or ahead (at 1.5× level on
  SDR and 0.17 dB ahead on PQ; from 1.11× to 1.33× ahead on both), while the chain leads on anime and text
  from 1.2×; an earlier Upscale ran there at a twentieth of the chain's cost or less. Not measured: between
  1.5× and 1.56×, Double Stream and Double Max, Direct3D 11.
* **madVR itself** was captured only at 2× against an earlier Upscale, so no madVR figure is given for the
  shipped one.
* **Formats.** 8-bit SDR and 10-bit PQ (as code values). HLG and 12-bit were not measured.

**Cost of Upscale alone** on the RX 9070 XT, in milliseconds per frame, with 10-bit PQ input
and 10-bit PQ output. Each row compares interleaved visits on the same renderer. The passes
column counts Upscale's own GPU time. The extra columns measure the change in GPU time
over bilinear up to the diagnostic output pass, excluding that pass and subsequent
work. The chroma setting stays the same. The default Rescale chain can run
Double instead. In particular, Double alone handles an exact doubling when available.

| API | Source → window | Previous passes | Current passes | Current extra | Spline36 extra |
|---|---|---|---|---|---|
| Vulkan | 1280×720 → 3840×2160 | 0.2910 | 0.2909 | 0.3273 | 0.1621 |
| Vulkan | 1920×1080 → 3840×2160 | 0.3105 | 0.1795 | 0.1795 | 0.2188 |
| Vulkan | 1920×1080 → 3840×2160 (film) | 0.3135 | 0.1820 | 0.1882 | 0.1999 |
| Vulkan | 2560×1440 → 3840×2160 | 0.3272 | 0.1970 | 0.1975 | 0.2222 |
| Direct3D 11 | 1920×1080 → 3840×2160 | 0.3628 | 0.3631 | 0.3626 | 0.2844 |

On this Windows machine in December 2026, Upscale had lower extra cost
than Spline36 at 1.5× and 2× on Vulkan. The film result depends on where
timing ends. Including all GPU passes in that benchmark favors Spline36.
Spline36 also led at 3× and on Direct3D 11, whose shader is unchanged.

**Complete playback.** In a separate comparison on the same film excerpt
with Vulkan hardware decoding, 4K HDR output, Double unavailable and no
audio, a fresh frame from 1080p took 0.9808 ms with Upscale and 0.8866 ms
with Spline36. From 1440p the times were 1.0409 and 0.9435 ms. Spline36
also led with a muted audio clock. In these runs mpv combined Spline36
with color processing in one of its passes.

For 720p → 4K HDR with Rescale at its defaults,
Double ran first. Upscale then enlarged by 1.5×. Total GPU time for a fresh
frame fell from 2.5085 to 2.3918 ms in that short playback test.

At exactly 1.5× and 2× on both axes, the Vulkan picture can differ slightly
from the previous version. In the SDR and HDR samples, the largest raw
channel difference was 0.4995 of a full-range 10-bit code in HDR. After
clipping to the display range, the reference display model gave a maximum
color difference of 0.5017 ΔE ITP. A value of 1
signals a potentially noticeable difference. The stored reference frames
for Upscale alone and after Double on odd dimensions still match on both
APIs. These measurements do not predict performance on other drivers.

**Earlier cost measurements** for the previous implementation (RX 9070 XT, ms per frame over bilinear, median of 4 rounds):

| Source → window | Lanczos D3D11 | Jinc AR D3D11 | Upscale D3D11 | Lanczos Vulkan | Jinc AR Vulkan | Upscale Vulkan |
|---|---|---|---|---|---|---|
| 1920×1080 → 3840×2160 | 0.93 | 1.02 | 0.73 | 0.64 | 0.76 | 0.36 |
| 1280×720 → 3840×2160 | 0.93 | 1.14 | 0.59 | 0.92 | 0.87 | 0.34 |

In those runs Upscale cost less than Lanczos and Jinc AR on both APIs. Spline36 cost less than Upscale at 0.12 ms on Vulkan
and 0.32 ms on Direct3D 11 at 1920×1080 → 3840×2160, in an earlier run.

**Earlier cross-API comparison, before the December 2026 Vulkan change.** On a 384×216 pattern of sharp edges (levels 60 and 190) enlarged
1.25× to 3×, and 1.5× on one axis each way, one paused frame captured on each API with 16-bit
screenshots: Upscale's pictures on Vulkan and Direct3D 11 were 68.4–68.5 dB apart (PSNR) and differed by at
most 0.23 of an 8-bit code, where mpv's own bilinear and Lanczos differ by 0.12 and 0.13. Its edges lie
within 0.0002 px of each other and within 0.002 px of their geometric positions on both APIs
(`test_both_apis_give_the_same_picture_at_sharp_edges`).

Not measured against: learned (neural) upscalers; madVR itself with the shipped Upscale, or at any
enlargement but 2×.

## Limits and known gaps

* Chroma is enlarged by the policy's chroma upscaler (Chroma · detail by default, Spline36 where it
  cannot run), not by Upscale.
* Above Double's threshold (1.6× by default) up to 2× it does not run while Double runs (Downscale takes
  the doubled picture).
* Below 1.2× edge F1 falls short of the acceptance criteria; it runs there all the same (Measured against, Losses).
* Saved settings from earlier builds: an Upscaling choice (Lanczos, Spline36, Double) becomes Rescale
  on. Lanczos can be chosen again in the Rescale pipeline editor, from 1× with Double off; Spline36
  cannot.
* Preparation: the background warm-up has no Upscale job; the local player's first-launch preparation
  prepares it for SDR, PQ and HLG sources, on screen while Rescale is on.
  On Vulkan this includes general enlargement, 1.5× and 2×
  ([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)). With an
  empty shader cache on Direct3D 11 the chain with Upscale compiled in 0.3 s, less than with Lanczos
  (0.7–0.8 s).

## Code

* Every generated file starts with the hook-interface header (plugin, interface version, hooks, options):
  [hook-interface.md](hook-interface.md).
* `luxacris/upscale.py`: `generate` and `shader_file`, which writes `upscale-<sha12>.glsl` into the
  shader cache, and when it runs (both axes growing, the width only, the height only).
  Another mpv-based player can use `shader_file(directory, api='vulkan')` or
  `shader_file(directory, api='d3d11')` to match that renderer's reference picture.
  Omitting the API keeps the previous renderer-independent shader.
* `luxacris/config.py`: `UPSCALER`, `RESCALE_SCALER`, `RESCALE_BANDS`, `RescalePolicy`, `rescale_policy`,
  `with_upscaler`.
* `luxacris/picture_status.py`: `upscaling`, `rescale`, `enlarger`, `after_doubler`, `upscale_runs`,
  `Scaling.upscales`.
* `luxacris/player_shaders.py`: `_upscale_shader`; `luxacris/player_stages.py`: `_upscale_state`,
  `_upscale_chosen`; `luxacris/player_picture.py`: `_saved_rescale_policy`.

## Tests

| File | Covers | Needs |
|---|---|---|
| `tests/test_upscale.py` | the shader runs at any enlargement (width, height or both) and not at 1:1 or while an axis shrinks, a neutral header and no other comment, names in the shader and the generator that say nothing (`test_shader_names_are_neutral_tokens`, `test_generator_names_and_comments_say_nothing`), a ramp stays a ramp, content-hashed file, pass names, stage order, the Rescale row per ratio (1.0 to 6×) against the policy table, Rescale on by default, Compare, GPU failure and unwritable file (Lanczos, said), settings from before Rescale moved once (chroma kept but "auto", Double Max kept, saved policy data kept; an invalid field said and replaced, the others kept), only what differs from the defaults saved, a Double model the build lacks kept and off with its reason, the keys of older extensions, the policy table and its checks; Rescale off loads no Upscale; the summary says Upscale only while it runs; a failure naming no shader is Downscale's while the picture shrinks; a new file clears a failure; chroma and the light note under Lanczos | routine |
| `tests/test_scaler_hooks.py` | the run-time check: expected only where it enlarges, judged again at each size, off and said when its passes are missing | routine |
| `tests/test_upscale.py::test_upscale_runs_on_the_gpu_only_while_enlarging` | real mpv, with a saved policy without Double (the editor's hook): on Vulkan it runs only while enlarging (1.1×, 2.5×, one axis kept each way, a 2.39:1 crop counted by the crop, rotated), the row agrees at each size, a ramp stays a ramp; Direct3D 11 runs 1.1×, the one-axis cases and the ramp (where it runs does not depend on the API) | `LUXACRIS_INTEGRATION=1` |
| `tests/test_upscale.py::test_both_apis_give_the_same_picture_at_sharp_edges` | sharp edges at 1.5×, 2× and 2.5× on Vulkan and Direct3D 11: the same edge positions (within 0.05 px of each other and of the geometric ones) and a whole-frame comparison within 1 code at 1.5× and 2× | `LUXACRIS_INTEGRATION=1` |
| `tests/test_golden_frames.py` (case `upscale`, 480×270 in a 640×360 window; after Double on an odd-sized source in `chain-odd`) | the picture matches its stored reference on Vulkan and Direct3D 11 | `LUXACRIS_INTEGRATION=1` (Direct3D 11: release) |
| `tests/test_plugin_shaders.py` | `plugin_shaders.REGISTRY` makes the shader and knows its passes | routine |
