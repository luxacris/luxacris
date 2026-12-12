# Sharpen

Sharpen is an adaptive luma sharpener. It sharpens edges, lines and detail, and
leaves flat areas, grain, noise and compression artifacts alone. It is one
compute pass, hooked at `OUTPUT` or `CONVERTED` ("Its stage"), on the displayed
signal: sRGB or gamma on an SDR output, PQ or HLG on an HDR output. It runs at
output size, after every scaler, so it behaves the same for upscaled, 1:1 and
downscaled pictures. It is the `sharpen` stage of `config.PIPELINE`
(`luxacris/config.py`): after Motion where it hooks OUTPUT, before Motion where
it hooks CONVERTED; before Dither. Subtitles and the OSD are drawn after OUTPUT
and are not sharpened.

**Its stage.** mpv renders the OUTPUT stage for every picture it shows: under
display sync, at every refresh, so a 24 fps film on a 120 Hz display is
sharpened five times per frame. Fit to this GPU counts the renders a new frame
pays within its budget, and its step `Sharpen off` saves them: one at 24 fps on
120 Hz, where the budget is the lead a new frame is rendered ahead by; the
refreshes per frame where the frame is shorter than that lead (1.5 at 40 fps on
60 Hz; one where each frame is shown at one refresh; design 11.20). Only the
player's own Sharpen counts in that step: a shader of yours named like its
passes counts in the frame, never in `Sharpen off`. Where the player's own mpv build has the
`CONVERTED` stage (`libplacebo-0017-*`, `config.SHARPEN_CONVERTED_PATCH`),
Motion runs no form for frames faster than the refreshes and the output is not limited range, Sharpen hooks `CONVERTED`
instead: the picture before libplacebo's frame mixer, which keeps the result
with the frame, so it runs once per video frame. Measured on full-range SDR and
PQ outputs: the same picture as at OUTPUT, bit for bit. On a limited-range
output OUTPUT reads the signal in its limited codes (up to half an 8-bit code
apart on a test pattern of bars with Medium, measured), so Sharpen stays there; beside Motion's forms for frames
faster than the refreshes too, after them. Beside Motion's other
forms it is at CONVERTED, before Motion, which takes the sharpened frames: about 0.7-1.0 ms of GPU a film frame less
at 4K on a fast GPU, and judged on the picture the same or a little better than after Motion. At CONVERTED,
subtitles blended into the video (`blend-subtitles`, which the player does not
set) are drawn after it and are not sharpened. The shader is the same but for
its `//!HOOK` line; its file name ends in `-converted-<sha12>`.

## What ships

**Switch and choices.** Post-processing has a "Sharpening" switch, on by default
(`luxacris/app.py`), with a strength choice, `config.SHARPENERS`
(`luxacris/config.py`):

| Label | Value | Effect |
|---|---|---|
| Auto (default) | `auto` | Medium for streams; for a local file the strength measured for its class (Auto rule) |
| Low | `low` | amount 1.0 |
| Medium | `medium` | amount 2.0 |
| High | `high` | amount 3.0 |

The choice is available in the Post-processing panel, in the in-player settings
menu (a chevron opens the strength page) and in the browser extension's menu.

**Presets** (`sharpen.PRESETS`, `luxacris/sharpen.py`). The presets differ in amount only. All
three leave differences smaller than 1.5 units as they are, sharpen texture half as much as edges
and lines, and keep a thin line from standing out from its neighbours by more than a quarter of the
local range. The units are steps of the output signal (`UNITS`): 1/255 for SDR,
0.5/255 for PQ and 0.8/255 for HLG.

**HDR amount** (`sharpen.hdr_amount`, `HDR_SCALE`). A PQ source (mpv's `video-params/gamma`, HDR10 and
Dolby Vision, HDR10+ alike: all read as PQ) shown on a PQ output gets a quarter of each strength's amount:

| Strength | Amount | HDR amount |
|---|---|---|
| Low | 1.0 | 0.25 |
| Medium | 2.0 | 0.5 |
| High | 3.0 | 0.75 |

* The choice in the menu stays Auto, Low, Medium or High; the HDR amount is automatic, is never saved, and the
  status says it (`HDR amount`).
* Why: on a sharp UHD master shown upscaled (halved with Lanczos, then upscaled 2× by mpv: a good
  1080p master on a 4K screen), the full Medium amount cost 1.9-3.6 dB of PSNR in PQ on the tuning
  sets, against 0.54 dB on sharp SDR masters (numpy reference model). A quarter is the largest
  scale at which Medium costs no more on sharp PQ masters than on sharp SDR ones on the tuning sets.
  On the evaluation set's PQ frames ("Measured against") it brings that loss from 0.98 to 0.12 dB
  for the GPU shader (0.95 to 0.04 dB for the reference model). The price is about two thirds of the
  gain on soft PQ masters ("Limits").
* The standard amounts apply to SDR output (including tone-mapped PQ video),
  SDR video on a PQ output and HLG. None of these cases has measured truth.

**Auto rule** (`sharpen.choose`, `sharpen.auto_local`, `luxacris/sharpen.py`):

* A stream (a source starting with `http://` or `https://`,
  `PlayerWindow._streamed`) gets Medium (`AUTO_STREAM`).
* A local file takes the strength measured for its class (`Source`, `PlayerWindow._sharpen_source`): the
  source's quality as Restore's Auto reads it (high quality, compressed, heavily compressed; not known where
  Restore has no reading), the scale (the shown size over the source's, the smaller of width and height),
  whether Double enlarges it, whether Restore runs, and whether Sharpen runs at the HDR amount ("HDR" below):

| Source | 1:1 (scale below 1.25) | Enlarged |
|---|---|---|
| high quality, or quality not known | off | Low on SDR enlarged 1.75–2.5× without Double; otherwise off |
| compressed | Medium | Medium |
| heavily compressed | Medium | High on HDR with Restore; Low on SDR without Restore or Double; otherwise Medium |

* Double and Restore are read as they run, Fit to this GPU's steps included (Upscale in place of Double, Restore
  off): the strength is the one measured for the chain that runs. The chain's cache key names the Sharpen the
  chain would run without the steps, as it names Restore and Double (`_tier_wants`). A change of the class while
  a file plays (a resize, Double or Restore turned on or off, Restore's reading, a step) applies the new strength
  (`PlayerWindow._sharpen_due`).
* "SDR" in the table is every case without the HDR amount: HLG, PQ video tone-mapped to an SDR output and SDR
  video on a PQ output take the SDR picks too, which were not measured on them (no measured truth, above).
* Your own doubler (Your shaders) counts as Upscale: Sharpen on top of it is not measured.
* Low, Medium and High apply to any source.

**Output signal** (`sharpen.transfer`). The transfer is read from
mpv's `video-target-params/gamma`: `pq`, `hlg`, else SDR. It is SDR until the
first frame. A `linear` (scRGB) output turns sharpening off. A change of the
target gamma, such as Windows HDR being toggled, regenerates the shader; so does a
new file whose source is or is not PQ (the HDR amount).

**Status line** (`PlayerWindow._sharpen_setting`, `luxacris/player_shaders.py`):

| Case | Text |
|---|---|
| Auto, stream | `Medium · auto · stream · SDR output` |
| Auto, stream, PQ source on a PQ output | `Medium · HDR amount · auto · stream · PQ output` |
| chosen strength | `Low · SDR output` |
| chosen strength, SDR video on a PQ output | `Low · PQ output` |
| switch off or Compare | `Sharpening off` |
| Auto, local file | `Medium · auto · compressed source · SDR output`, `Sharpening off · auto · high-quality source, left as mastered`; the reasons: `enlarged about 2×`, `enlarged by Double`, `heavily compressed source, with Restore` or `without Restore`, `source quality not known` |
| linear-light output | `Sharpening off · linear-light output` (with `auto · ` under Auto) |
| shader failed | `Sharpening off · shader failed on this GPU` (with `auto · ` under Auto); the row reads `Off · failed on this GPU` |
| file not writable | `Sharpening off · shader could not be written: …`; the row reads `Off · shader could not be written` (not Auto's choice) |
| Fit to this GPU's step `Sharpen off` (on as shipped, after every other step but mpv built-in in place of Deband, [design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)) | `Sharpening off · too slow on this GPU` |

With the HDR amount the Post-processing row (`Medium · HDR amount`, `Auto · Medium · HDR amount`) and the I
overlay's line (`Medium · HDR amount · at output size, PQ signal`) say it too (`picture_status.sharpening`,
`SHARPEN_HDR`). The browser's in-page menu shows the same row and status (the host sends them).

**Off means off.** With the switch off, under Compare (B), or when a choice
cannot run, no shader is loaded. That is mpv's own picture, bit for bit
(`config.with_sharpener`, `luxacris/config.py`). Nothing is substituted.

* A GPU that fails to compile the shader turns only Sharpen off, for that file.
  `sharpen_failed` is reset when a new file starts.
* A failure naming a `luxacris sharpen` pass is Sharpen's (`SHADER_NAMES`,
  `luxacris/plugin_shaders.py`).

**Settings and browser.**

* The settings are `sharpen` (bool) and `sharpener` (the label). An unknown saved
  strength falls back to Auto (`luxacris/app.py`).
* The picture state still carries `sharpen: bool` for older extensions, plus
  `sharpener`, `sharpeners` and `sharpenStatus` (`picture_state`, `luxacris/player_picture.py`).
* On other sites the extension's picture processing runs the same pass in the page
  ([../dev/browser-processing.md](../dev/browser-processing.md)): the pass the player writes for an
  SDR output, translated to WGSL (`luxacris/web_sharpen.py`, `edge-extension/processing/sharpen.js`),
  on the picture as shown, after the levels, at the canvas's size. The popup's Sharpening row offers
  Auto, Off, Low, Medium and High. Newly enabled sites start on **Auto · Medium**, the player's
  stream strength. HDR video stays off in the browser.

## Cost

On 2026-12-12, on the RX 9070 XT, Medium at the HDR amount took less GPU time at both
hooks. The same 3840×2160 10-bit PQ clip played at native size. The test requested PQ
output on both APIs. Direct3D 11 used PQ, but Vulkan selected an SDR surface. The test
forced the PQ shader and HDR amount even there. Windows HDR was off during the
follow-up. For PQ sources Vulkan reported gamma 2.2 and a forced 10,000-nit peak.

Each row compares six visits to each version in one interleaved run. Times are medians in ms.
These first readings use the timer history at the end of each visit. The lab frame
totals include ewa_lanczossharp chroma scaling and exclude upload. Other plugins
were off. The player's frame time depends on its own scaling and processing chain.

| API | Hook | Sharpen before | Sharpen now | Less time | Lab frame before | Lab frame now |
|---|---|---:|---:|---:|---:|---:|
| Direct3D 11 | CONVERTED | 0.1547 | 0.1385 | 10.5% | 1.1824 | 1.1661 |
| Direct3D 11 | OUTPUT | 0.1547 | 0.1387 | 10.4% | 1.1828 | 1.1666 |
| Vulkan | CONVERTED | 0.1181 | 0.1127 | 4.6% | 0.8768 | 0.8698 |
| Vulkan | OUTPUT | 0.1182 | 0.1130 | 4.4% | 0.8774 | 0.8726 |

On one full frame of that clip at CONVERTED, the 16-bit RGB captures matched the previous
version pixel for pixel at Low, Medium and High on each API. The timings cover Medium only.

In a second comparison on the same GPU that day, these were the median reductions in
Sharpen time at CONVERTED (Direct3D 11 / Vulkan). Medium was selected directly. The
10-bit SDR control uses the 8-bit SDR samples stored at 10 bits. The PQ column uses
the HDR amount on both APIs, with SDR output on Vulkan as above.

The earlier timer readings included samples from the settling period and sometimes
from a previous visit. The comparison below uses only new samples between the first
and last readings of each visit. Each result compares the medians of six visit means.

| Source → display | 8-bit SDR | 10-bit SDR control | 10-bit PQ source |
|---|---:|---:|---:|
| 1080p → 1080p | 9.71%† / 4.94% | 10.04% / 3.40% | 9.71% / 4.27% |
| 1080p → 4K | 10.52% / 6.06% | 9.74% / 5.85% | 10.25% / 5.69% |
| 4K → 4K | 9.95% / 6.21% | 10.56% / 6.20% | 10.45% / 4.46% |

† Visit times overlapped. A repeat gave 7.73% less time, also with overlap.
The output size determines how many pixels Sharpen processes. With 1080p scaled to 4K
it sharpens the full 4K picture. The savings apply to the pass alone.

Earlier measurements before this change, on the same GPU with a 10-bit HDR desktop,
3840×2160 at 120 fps. Median Medium pass time:

| | Direct3D 11 | Vulkan |
|---|---|---|
| SDR, 4K→4K | 0.199 ms | 0.116 ms |
| PQ, 4K→4K | 0.190 ms | 0.124 ms |
| SDR, 1080p→4K | 0.190 ms | — |

* Any OUTPUT or CONVERTED hook makes libplacebo render into an rgba16f intermediate. That adds
  a pass of about 0.06 ms on Vulkan and 0.10 ms on Direct3D 11. Turning Sharpen
  on therefore cost about 0.18 ms on Vulkan and 0.29 ms on Direct3D 11.
* Cost does not depend on strength.
* Single numbers are ±20 %: the GPU was not idle during the runs. Medians within a
  run are comparable.
* First compile with an empty shader cache: 0.2 s on Direct3D 11 (0.5-0.9 s with a busy CPU) and about
  0.2 s on Vulkan, once per GPU, display and API, in the player.

## Measured against

One GPU (RX 9070 XT). **The evaluation set** is 30 frames from ten titles (seven SDR, two of
them anime; three UHD PQ films) plus synthetic text and lines, 210 cases in all (151 SDR, 59 PQ):
soft masters (blurred by 0.8 px), sharp and soft masters halved and upscaled 2× by mpv, pictures at
1:1, added noise and codec encodes. Sharpen's design was chosen on this set. **The tuning sets**,
on which the HDR amount was picked, are other films: three PQ films and eight 8-bit SDR films. Every frame goes through mpv with the player's scalers (Direct3D 11).

**Shader sharpeners on 8-bit SDR** (the shipped SDR shader is the one measured). CAS, RCAS,
adaptive-sharpen and LumaSharpen ran at one or two strengths each, not tuned; Medium's edge
sharpness (1.32) sits between CAS 0.6 (1.28) and adaptive-sharpen 0.5 (1.38). PSNR-Y change in dB
on soft masters, on soft masters upscaled and on sharp masters upscaled; overshoot on upscaled
edges in codes; noise gain in flat areas; flat-area change on clean pictures in codes:

| Method | Soft | Soft, upscaled | Sharp, upscaled | Overshoot | Noise gain | Flat change |
|---|---|---|---|---|---|---|
| Sharpen Medium | +2.58 | +1.10 | −0.39 | 0.52 | 1.08 | 0.62 |
| CAS 0.6 | +2.46 | +1.10 | −0.70 | 0.63 | 1.37 | 2.14 |
| RCAS 0.5 stops | +2.22 | +0.95 | −0.43 | 0.56 | 1.28 | 1.61 |
| adaptive-sharpen 0.5 | +2.53 | +1.10 | −1.54 | 0.62 | 1.25 | 0.87 |
| LumaSharpen 1.0 | +2.77 | +1.12 | −0.40 | 0.59 | 1.25 | 1.22 |

Medium also amplifies codec error less (1.13 against CAS 0.6 1.60 and adaptive-sharpen 0.5 1.22).
Shimmer on panned, upscaled pictures (ratio to no sharpening, five SDR and two PQ scenes, PQ at the
full amount): Low 1.17, Medium 1.32, CAS 0.6 1.50, RCAS 0.5 1.37, adaptive-sharpen 0.3 1.32,
LumaSharpen 1.0 1.37.

**Where they are ahead on SDR:**

* GMSD change (×10⁻³, more negative is better): Medium −7.8 against CAS 0.6 −11.3, RCAS 0.5 −9.6,
  adaptive-sharpen 0.5 −10.0 and LumaSharpen 1.0 −10.2. GMSD also counts sharpened noise as
  structure.
* Soft masters: LumaSharpen 1.0 gains +2.77 dB against Medium's +2.58.
* Line shimmer on synthetic text: Medium 1.51 against CAS 0.6 1.20; on twigs 1.65 against 1.60.
* Their other measured strengths, less sharp than Medium (edge sharpness 1.32), are ahead in some
  columns: CAS 0.3 (sharpness 1.21) and LumaSharpen 0.65 (1.18) lose less on sharp masters upscaled
  (−0.29 and −0.04 dB against −0.39); adaptive-sharpen 0.3 (1.25) overshoots less (0.46 against
  0.52) and changes flat areas less (0.59 against 0.62).

**PQ.** With the HDR amount Medium restores less than every baseline on soft PQ masters: +0.55 dB
(GPU shader; reference model +0.65) against CAS 0.6 +2.47, RCAS 0.5 +2.48, adaptive-sharpen 0.3
+2.03 and LumaSharpen 1.0 +2.74. It loses less on sharp PQ masters upscaled: −0.12 dB (reference
−0.04) against −1.18 to −2.33. The baselines ran at their own strengths on the same PQ frames and
were not re-run at a lower one.

**Cost** before the 2026-12-12 change, SDR, at 4K by pass timers (±20 %, "Cost"): Medium 0.116 ms on Vulkan and 0.199 ms on
Direct3D 11, against CAS 0.129 / 0.235, RCAS 0.079 / 0.138, adaptive-sharpen 0.553 / 0.778 and
LumaSharpen 0.126 / 0.229. RCAS is cheaper than Sharpen.

Not measured against: madVR's sharpening, NGU, or any neural or learned sharpener.

**Auto's classes.** Each strength ran on the tuning sets' frames as the player shows them (Upscale, Double
Movie and Double Max; 1:1, 1.5×, 2× and 3×), SDR and at the HDR amount, and on codec encodes of other clips
(shown 1:1 and 2×, with and without Restore). On a good master a strength is kept where it costs at most 0.10 dB
on sharp masters (on the mean and on every tuning set), gains at least 0.10 dB on soft ones, and adds no more
noise or overshoot than Medium at 2×: only Low on SDR enlarged 2× by Upscale passed (−0.07 dB sharp, +0.63
soft; on the evaluation set +0.01 dB against off; at 1.5× there −0.71). At 1.5× every strength costs 0.46 dB or
more on sharp masters; on top of Double Movie or Double Max every strength costs 0.2–3.2 dB, since they restore
that detail themselves; at 3× and at the HDR amount nothing passed. On the encodes a strength is kept where the
codec error it adds on screen is no more than Medium's on a compressed source: Medium everywhere, Low on a
heavily compressed SDR source enlarged by Upscale without Restore (Medium's 0.163 code against a bound of
0.156), High on a heavily compressed source at the HDR amount with Restore.

## Limits and known gaps

* On a sharp master shown upscaled with `ewa_lanczossharp`, every sharpener lowers
  PSNR. Medium costs 0.39 dB on the evaluation set's sharp SDR masters ("Measured against"), which
  is why Auto leaves a high-quality local file alone but for Low on SDR enlarged about 2× by Upscale.
* At 3× no strength passed on good masters: Low gains under 0.10 dB on soft ones, Medium and High overshoot past
  the bound, which is Medium's at 2× at every scale. A bound per scale is not measured.
* Auto's classes come from Restore's reading of the bitrate; a source Restore has no reading for takes the
  high-quality picks.
* The rgba16f intermediate differs from no hook by RMS 0.034–0.083 codes, max
  0.25 code.
* In PQ it restores less than the shader sharpeners measured ("Measured against"). With the HDR
  amount a soft PQ master (blurred by 0.8 px) gets about a third of the full amount's gain: Medium
  +1.50 against +5.22 dB on one PQ film of the tuning sets, +0.55 against +1.86 dB on the
  evaluation set's PQ frames (GPU shader).
* SDR video on a PQ output (Windows HDR on) keeps the SDR amounts with the PQ unit: that case was not measured
  against a reference.
* The HDR amount was measured on PQ renders with nothing tone-mapped (a 10000-nit PQ target). The player
  usually tone-maps a PQ source to the display's peak first, still in PQ, and Sharpen then works on the
  compressed highlights; that case, and Dolby Vision or HDR10+ references, were not measured.
* Line cores cost some temporal stability on text and twigs: on synthetic text, panned by a fraction of
  a pixel and upscaled, Medium shimmers 1.51 times as much as no sharpening.
* There is no command-line tool for other players. `sharpen.shader_file` and
  `generate` are the API.

## Code

* Every generated file starts with the hook-interface header (plugin, interface version, hooks,
  options): [hook-interface.md](hook-interface.md).
* `luxacris/sharpen.py`:
  * `transfer`, `choose`, `preset` and `generate`;
  * `hdr_amount` and `HDR_SCALE` (the HDR amount);
  * `shader_file`, which writes `sharpen-<strength>-<sdr|pq|hlg>-<sha12>.glsl`, or
    `sharpen-<strength>-pq-hdr-<sha12>.glsl` with the HDR amount (pass `luxacris sharpen (<strength> hdr)`).
* `luxacris/config.py`: `with_sharpener` and `SHARPENERS`.
* `luxacris/picture_status.py`: the `sharpening` stage line.
* `luxacris/package_check.py`: expects `sharpen-` after `downscale-`.
* `luxacris/web_sharpen.py`: the browser's Sharpen (`edge-extension/processing/sharpen.js`), the
  SDR pass of each strength translated by `luxacris/web_glsl.py`.

## Tests

When it was measured, the shader's output was compared with a numpy reference model: the GLSL within
0.023 code RMS, the render through mpv (with the rgba16f intermediate) within 0.08. The tests below
pin the generated shaders by digest and their pixels as golden frames.

| File | Covers | Needs |
|---|---|---|
| `tests/test_sharpen.py` | generator, Auto policy, presets, file naming, protocol, player wiring, menu page, HDR and linear output, failure, settings; the HDR amount: when it applies, the shipped shaders pinned by digest, status, off and Compare, saved setting | routine |
| `tests/test_config.py`, `tests/test_picture_status.py`, `tests/test_player.py`, `tests/test_shared_hooks.py` | pipeline order, status lines, player state | routine |
| `tests/test_no_silent_fallbacks.py` | an unwritable shader: no sharpener at all, the status and row say why, a chosen strength and Auto alike; in the browser, a pass the translation cannot express keeps Sharpen off with the reason | routine |
| `tests/test_browser_shaders.py`, `tests/extension.test.cjs` | the browser's Sharpen: the player's SDR pass translated per strength, stale when the player's changes; its place in the page's chain, its gate at the screen's size or a larger visible picture's, the popup row | routine |
| `tests/test_browser_processing_gpu.py` | the browser's Sharpen on the real GPU: in the page's chain, and each strength against the player's pass computed on the CPU (max 0.00049) | integration |
| `tests/extension.test.cjs` | the extension's strength page | `node --test tests/extension.test.cjs` |
| `tests/test_picture_status_mpv.py` | real mpv: it runs after every scaler, Downscale included, at all sizes, and the tone-map pass on HDR | `LUXACRIS_INTEGRATION=1` |
| `tests/test_sharpen_pq_mpv.py` | the real local player with a PQ HEVC file on an HDR10 output: it chooses the HDR amount itself, its pass runs and the status says it; the output switched to SDR mid-play runs the SDR shader, back to HDR10 the HDR amount; Compare loads none. Direct3D 11 off-screen, Vulkan on the hidden desktop | `LUXACRIS_INTEGRATION=1`; Vulkan: `LUXACRIS_HIDDEN_DESKTOP_TESTS=1` (`tests/test_hdr_hidden_desktop.py`) |
| `tests/test_golden_frames.py` | golden frames: `sharpen` (SDR, Medium), `sharpen-pq` (the HDR amount's pixels, Medium, PQ in and out; the player's choice is test_sharpen_pq_mpv's) and `sharpen-sdr-pq` (SDR video on a PQ output: the preset's amount on the PQ signal) on both APIs, and in `chain-odd` | `LUXACRIS_INTEGRATION=1` |
| `tests/test_gpu_matrix.py` | real mpv on Direct3D 11, Vulkan and OpenGL: Downscale then Sharpen in `glsl-shaders` | `LUXACRIS_GPU_MATRIX=1` |
