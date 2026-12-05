# Downscale

Downscale shrinks the picture when it is shown smaller than its size. It runs only while the picture
shrinks on both axes. It is the `downscale` stage of `config.PIPELINE` (`luxacris/config.py`): after
Denoise, Restore, Deband, custom shaders, Chroma, Double and Upscale, before Motion, Sharpen and Dither.

On other sites, the extension can shrink SDR video in the page with Downscale when its GPU timing fits.
See [picture processing in the browser](../dev/browser-processing.md).

## What ships

**Switch.** Downscale is part of Rescale, Post-processing's one scaling switch, on by default
(saved as `rescale`; which scaler runs when:
[plugins/double.md](double.md#the-choice-and-when-it-runs)). There is no method choice. A saved
Downscaling setting from an earlier build becomes Rescale on, once; an older browser extension's
`downscaling` key turns Rescale on or off.

**When it runs.** The shader is in `glsl-shaders` whenever Rescale is on and the Rescale pipeline uses Downscale
(`config.RescalePolicy.downscales`). It
acts only while both axes shrink and neither ratio is at or below 1/7
(`R_MIN = 0.1429` in `luxacris/downscale.py`; `Scaling.downscale_range` in
`luxacris/picture_status.py`). Otherwise mpv's
`dscale=mitchell` runs, in linear light (`config.picture_properties`).

* It covers a window smaller than the video, and a chain that enlarges past the
  output: with Double running (above Double's threshold, 1.6× by default, up to 2×), the doubled picture is what gets
  downscaled (`PlayerWindow._after_doubler`), and the Rescale row reads
  "On · Double → Downscale".

**Transfers.** It runs on every transfer mpv names in `video-params/gamma` (`downscale.transfer`,
`downscale.TRANSFERS`): sRGB, BT.1886 and power gammas 1.8–2.8, linear, PQ (HDR10, and Dolby Vision
after reshaping), HLG, ProPhoto (`prophoto`), SMPTE ST 428 (`st428`), V-Log (`v-log`), S-Log1 (`s-log1`),
S-Log2 (`s-log2`) and scRGB (`scrgb`). On every transfer but PQ, signal above white (super-white, as S-Log
footage, HLG and SDR video can have) is kept as mpv keeps it, and signal below black comes out as in mpv
(PQ's signal above white is above 10,000 nits). For
a video whose transfer is not known, or a name a later mpv adds, Downscale is off and mpv's Mitchell
shrinks, said on the row (`player_stages.downscale_off`); it never runs as another transfer. The shaders
for sRGB, the gammas, linear, PQ and HLG are pinned byte for byte (`tests/test_downscale.py`).

**Status** (the Rescale row, `picture_status.rescale`; the I overlay's Downscaling line,
`picture_status.downscaling`):

| Case | Row | Line |
|---|---|---|
| running | `On · Downscale` (after Double: `On · Double → Downscale`) | `<scale> · Downscale` |
| the video's transfer a name it does not know (one a later mpv adds) | `On · Mitchell (<name> not supported)` | `<scale> · Mitchell · <name> not supported` |
| the video's transfer not known | `On · Mitchell (transfer not known)` | `<scale> · Mitchell · transfer not known` |
| not shrinking | `On · Not needed (1:1)`, or the enlarging chain | — |
| one axis only | `On · Mitchell (stretched one way)` | `<scale> · Mitchell · stretched one way` |
| ratio at or below 1/7 | `On · Mitchell (very small picture)` | `<scale> · Mitchell · very small picture` |
| shader failed | `On · Mitchell (Downscale failed on this GPU)` | `<scale> · Mitchell · Downscale failed on this GPU` |
| file not writable | `On · Mitchell (Downscale shader could not be written)` | `<scale> · Mitchell · Downscale shader could not be written` |
| its passes did not run where it shrinks | `On · Mitchell (Downscale did not run)` | `<scale> · Mitchell · Downscale did not run` |
| Fit to this GPU's last shipped step (before Sharpen off and mpv built-in in place of Deband): the frame does not fit this GPU | `On · Mitchell (Downscale too slow on this GPU)` | `<scale> · Mitchell · Downscale too slow on this GPU` |
| Rescale off | `Off` | `<scale> · Mitchell` |

**Off means off, with mpv's baseline.** In each of these cases mpv's
`dscale=mitchell` runs and the row names it:

* Rescale is off, or Compare (B) is held;
* the ratio is outside the range;
* the video's transfer is not known, or a name it does not know (`player_stages.downscale_off`);
* the GPU failed to compile the shader (`downscale_failed`, reset per file);
* the file could not be written (`downscale_error`);
* Fit to this GPU's step `Mitchell in place of Downscale`, the last of the shipped steps (Sharpen off and mpv
  built-in in place of Deband come after it), where the measured frame does not fit even with every shipped
  step before it that helps (for the rest of the file; undone when the frame's
  budget grows, as at a slower speed;
  [design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers));
* its passes did not run where it shrinks the picture (or the doubled one) into its range: checked at
  run time as Restore is, in two `vo-passes` reads of newly rendered frames, and again at each new
  picture size (`PlayerWindow._scaler_expected`, `tests/test_scaler_hooks.py`); not where Double did not run
  (nothing doubled to shrink), and a pass list full with Double's passes can leave it unverified
  ([design 11.10](../local-player-design.md#1110-vulkan-video-by-default)). It is then off for the
  rest of the file, and the Playback log says `Player: Downscale did not run at this picture size
  (<scale>); switched off for this video.`

A failure that names the shader (`downscale` or its textures,
`SHADER_NAMES`, `luxacris/plugin_shaders.py`) is Downscale's. A failure naming no
shader is attributed through the compile log before it. Without one, it is
blamed on the first running shader of Restore, Double (only while it doubles this
picture), Denoise, Deband, Upscale (only while it enlarges), Downscale (only while it
shrinks into its range), Chroma, Motion, Sharpen and Dither, in that order
(`PlayerWindow._shader_culprit`). Before the
picture size is known, blame that would reach Double, Upscale or Downscale waits for it
(which of them ran depends on the size), and is then given as above. A failure to read
a shader (`PARSE_FAILURE`) is blamed on the shader its printed source names, else on the
first of them that is loaded, at any size. It blames
no shader while one of Your shaders runs, or within 5 s of a fallback.

## Cost

RX 9070 XT, SDR, scaler passes only, libplacebo's GPU timers, medians of 7 interleaved rounds. The
Vulkan and Direct3D 11 columns come from two separate runs: Vulkan with Downscale and Mitchell
interleaved (rounds within 2.1 %), Direct3D 11 with Mitchell, Downscale and SSimDownscaler interleaved,
in the slow-clock state. Compare within one API, not across them:

| Setup | Vulkan: Mitchell | Vulkan: Downscale | Mitchell's share | Direct3D 11: Mitchell | Direct3D 11: Downscale | Direct3D 11: SSimDownscaler |
|---|---|---|---|---|---|---|
| 5120×2880 → 3840×2160 | 0.401 ms | 0.541 ms | 0.74 | 0.645 ms | 0.897 ms | 1.654 ms |
| 3840×2160 → 2560×1440 | 0.213 ms | 0.269 ms | 0.79 | 0.343 ms | 0.446 ms | 0.806 ms |
| 3840×2160 → 1920×1080 | 0.130 ms | 0.212 ms | 0.61 | 0.209 ms | 0.406 ms | 0.543 ms |
| 3840×2160 → 1280×720 | 0.116 ms | 0.322 ms | 0.36 | 0.188 ms | 0.572 ms | 0.461 ms |

In the player, on 4K films shown at 1080p and 1440p (an HDR10 film tone-mapped to the SDR desktop, an
SDR film), Downscale's own passes take 0.17–0.33 ms on Vulkan and 0.33–0.56 ms on Direct3D 11. On
Vulkan the whole frame costs the same with Downscale as with Mitchell (within 0.02 ms on the SDR film,
within the clock's swing on the HDR10 one); on Direct3D 11 Downscale costs 0.01–0.24 ms more a frame. So
Fit to this GPU estimates Mitchell's time in Downscale's place per API
([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)): on Direct3D 11
as `quality_tiers.MITCHELL_SHARE` (0.80) of Downscale's, on Vulkan as Downscale's own time
(`MITCHELL_SHARE_VULKAN` 1.0), so on Vulkan that step saves nothing and is never taken.

On the Vulkan HDR output (Windows HDR on, a real display), the whole frame with Downscale is within
0.1 ms of Mitchell's, on a 4K HDR10 film and a 4K anime series shown at 1080p and 1440p
(0.80–0.97 against 0.73–0.97 ms a frame).

First compile with an empty shader cache: 0.2 s on Direct3D 11 (0.6-0.9 s with a busy CPU) and about
0.2 s on Vulkan, once per GPU, display and API, in the player.

## Measured against

Conditions: one GPU (RX 9070 XT); **synthetic test pictures only**. The score is an observer-model
colour difference (ΔE_ITP weighted by contrast sensitivity at 60 pixels per degree; lower is better),
on an atlas of natural-like texture, faces, text and grain, and a diagnostic atlas of gratings, a zone
plate, edges and 1–3 px lines. Each atlas is rendered in 8-bit sRGB SDR, 10-bit PQ P3 (HDR10) and
12-bit PQ BT.2020. The 5120×2880 source is 720p content enlarged 4×, so it is a soft source; the window
setup starts from a 4K source. The competitors: madVR 0.92.17 in its own instance, SSIM 2D at 100 % with
relaxed anti-ringing (SSIM2D+AR) and Jinc with anti-ringing (Jinc+AR), each with its linear-light
setting both off and on; mpv 0.41 on Direct3D 11, its Mitchell, its Lanczos (plain: in linear light; and
in gamma light), its EWA LanczosSharp, and the SSimDownscaler shader (its settings not recorded).

5120×2880 → 3840×2160, natural atlas:

| Format | Downscale | madVR SSIM2D+AR | madVR Jinc+AR | mpv Mitchell | SSimDownscaler |
|---|---|---|---|---|---|
| 8-bit SDR | 0.207 | 0.284 | 0.416 | 0.528 | 0.744 |
| HDR10 | 1.326 | 1.633 | 2.139 | 3.127 | 3.341 |
| 12-bit PQ | 1.447 | 1.757 | 2.250 | 3.222 | 3.518 |

* **4K to a smaller window** (5/6 down to 1/3). In HDR10 and 12-bit PQ: the lowest score of every method
  measured from 2/3 down; at 5/6 and 3/4 madVR SSIM 2D with relaxed anti-ringing and its linear-light setting
  on scores 1–6 % lower (HDR10 2.988 against 3.099 at 5/6, 2.976 against 3.014 at 3/4; 12-bit PQ 2.984
  against 3.173 and 3.103 against 3.148). In SDR it is lowest at no ratio: mpv's Lanczos in gamma light scores
  lower at 5/6 (0.572 against 0.600) and 3/4 (0.544 against 0.552), as does mpv's EWA LanczosSharp at 3/4
  (0.542) and 1/2 (0.363 against 0.463), and mpv's plain Lanczos from 2/3 down (Losses). With compression
  damage in the source (CRF 28, ratio 3/4) it is lowest in all three formats (SDR 0.479 against madVR
  SSIM2D+AR's 0.543).
* **Fidelity**: the mean brightness of 1–3 px patterns moves by 0.19–0.73 % (madVR SSIM2D+AR 16–102 %,
  Jinc+AR 25–93 %, 6–80 % with their linear-light setting on; SSimDownscaler 4–68 %); mpv's Mitchell moves
  it less, 0.02–0.49 %. Ringing stays at or below 0.08 %, at every ratio and format of the window setup.
* **Losses.** madVR SSIM2D+AR scores lower on the diagnostic atlas at 5120×2880 → 4K in all three
  formats (0.162 against 0.194 in SDR, 0.672 against 0.813 in HDR10, 0.671 against 0.777 in 12-bit PQ), and
  so does it with its linear-light setting on (0.158, 0.684, 0.693); in SDR mpv's plain Lanczos too (0.185).
  In SDR, from 4K to a window, mpv's Lanczos in gamma light scores lower at 5/6 and 3/4, its EWA
  LanczosSharp at 3/4 and 1/2, and its plain Lanczos at 2/3 and below (it rings 25–29 % there). In HDR10 and
  12-bit PQ, madVR SSIM2D+AR with its linear-light setting on scores lower at 5/6 and 3/4.
  Fine-detail contrast is 0.81–0.91, against madVR SSIM2D+AR's 0.98 (Jinc+AR 0.68–0.76). On synthetic
  sub-pixel pans it shimmers more: 26.5, against Mitchell's 15.6 and madVR Jinc+AR's 20.4 (Lanczos
  28.5, madVR SSIM2D+AR 29.4).
* **On real films** the only comparison is with Mitchell. Played in the player, it shimmers 2.3–3.6
  times as much, for 0.4–1.4 % more detail that moves correctly (Limits). On still frames of three 4K
  HDR films, scored by the reference model rather than captured on the GPU, at ratios 1/2 and 2/3, its
  score is 2.3–3.1 times lower than Mitchell's.
* **Cost** against SSimDownscaler, Direct3D 11 (Cost): 0.897 against 1.654 ms at 5120×2880 → 4K
  (HDR10, in a faster-clock run: 0.51 against 0.96 ms), but 0.572 against 0.461 ms at 4K → 720p, a
  loss. madVR's cost cannot be read from its renderer; an estimate from the load it puts on the GPU
  is wide (SSIM2D+AR about 1 ms over bilinear at 5120×2880 → 4K, 95 % interval 0.11–2.18 ms).

Not measured against: madVR on real films; learned (neural) downscalers.

## Limits and known gaps

* Only both-axis shrinking above 1/7 uses it. One-axis and mixed scaling, and
  very small pictures, get Mitchell.
* Downscale shimmers more than Mitchell on sub-pixel motion (on synthetic pans, 8-bit
  SDR, ratios 3/4 and 1/2: Measured against). On film pans in the player (a 4K HDR10 film and a 4K SDR
  anime series, ratios 1/2 and 3/4, both APIs) it shimmers 2.3–3.6 times as much
  as Mitchell, for 0.4–1.4 % more detail that moves correctly.
* At 4K → 720p it costs more than SSimDownscaler.
* On an HDR output its cost was measured on Vulkan only (Cost).
* The comparisons with other scalers are on synthetic test pictures (Measured against).
* On sRGB, BT.1886, the power gammas and linear on mpv's SDR output, flat areas from 10-bit code 940 up are
  at full white, with Downscale and in mpv's own picture alike. With a test pass that halves the picture's
  signal after the shaders, flat areas up to 10-bit code 1019 (super-white) keep mpv's own picture within a
  code, on Vulkan and Direct3D 11; there mpv's own picture rises above the area at 940 by 7–13 codes (8-bit)
  at 1019. Edges and thin lines whose colour goes above white keep that signal too, as in mpv's own picture:
  on a BT.1886 test scene up to 25 codes (8-bit) brighter than with that signal clipped, mostly in blue.
* On an HLG or PQ video on mpv's SDR output with its peak detection on, flat areas from black (10-bit code
  64) up to code 1019 (super-white) keep mpv's own picture (its bilinear at half size) within a code, on
  Vulkan and Direct3D 11 (each case measured on both), with a black band in the picture (a twentieth of it)
  or letterbox bars too: the
  player's mpv build weights the HDR frame average by picture area (docs/dev/third-party.md), so the
  one-pixel edge any scaler leaves at a black area moves it only by its share of the picture (the band:
  HLG 0.5487 against 0.5497, PQ 0.6660 against 0.6674, mpv's own Mitchell, the player's scaler without
  Downscale, 0.5489 and 0.6664; letterbox bars of 92 to 138 rows: up to 0.0030 lower than bilinear).
* On ProPhoto, ST 428, the log curves and scRGB nothing was measured against other scalers. On the GPU
  (Vulkan and Direct3D 11), shown at half size on mpv's SDR output with its peak detection on (as the player
  runs it), its passes run; flat areas across the signal range up to 10-bit code 1019 (super-white) keep
  mpv's own picture within a code; and 1-pixel columns of two codes land within 2 codes of the reference
  level for the video's transfer, which Downscale's file for another transfer (BT.1886's on an S-Log2
  video) misses by more. Rendered against each other on a half-size test scene on a PQ output, Vulkan and
  Direct3D 11 differ by up to 14–23 codes in 8 bits (mean 0.14–0.34), as for PQ (18, mean 0.12) and HLG (15, mean 0.13).

## Code

* Every generated file starts with the hook-interface header (plugin, interface version, hooks, options):
  [hook-interface.md](hook-interface.md).
* `luxacris/downscale.py`:
  * `transfer`, `t0` (the reference the tests check the shader against) and `generate`;
  * `shader_file`, which writes `downscale-<trc>-<sha12>.glsl`.
  * The generated shader's pass names carry its prefix (`plugin_shaders.SHADER_NAMES`), and every
    other name in it is a neutral token (`tests/test_downscale.py`). Licence `GPL-3.0-only`.
* `luxacris/config.py`: `with_downscaler`.
* `luxacris/picture_status.py`: the `downscaling` stage and `Scaling.downscale_range`.
* `luxacris/package_check.py` (`CHAIN_PREFIXES`, `chain_problem`): the package check expects
  `downscale-` before `sharpen-`, in `config.PIPELINE` order.
* There is no command-line tool for other players. `shader_file(trc, directory)`
  is the API. The shader pack for other mpv players carries the BT.1886, PQ and HLG files; SDR video with
  another transfer gets no Downscale there and shrinks with mpv's own scaler
  ([user-guide/shader-pack.md](../user-guide/shader-pack.md), `scripts/build_shader_pack.py`
  `SDR_DOWNSCALE`).

## Tests

| File | Covers | Needs |
|---|---|---|
| `tests/test_downscale.py` | shader against its reference, transfer (every name mpv reports), every transfer but PQ against mpv's reference (super-white kept; HLG with a black band on the player's mpv build), the shader text of sRGB, the gammas, linear, PQ and HLG pinned, shader structure, content-hashed file, position after source-size effects, Rescale persistence and failure order | routine; `test_downscaler_runs_on_the_gpu_only_while_downscaling`, `test_downscale_runs_on_each_log_photo_and_scrgb_transfer_on_the_gpu` and `test_srgb_bt1886_gamma_and_linear_keep_signal_above_white_as_mpv_does_on_the_gpu` (two transfers in the tier, one on each API, the rest release), `test_a_videos_transfer_decides_downscales_output_on_the_gpu` and `test_hlg_keeps_signal_above_white_as_mpv_does_on_the_gpu` (both APIs) need `LUXACRIS_INTEGRATION=1` |
| `tests/test_no_silent_fallbacks.py` | an unwritable shader says why Mitchell runs; a transfer not known says why; passes that did not run | routine |
| `tests/test_scaler_hooks.py` | the run-time check: expected only where it shrinks into its range, off and said when its passes are missing | routine |
| `tests/test_picture_status.py` | the Downscaling line and the Rescale row | routine |
| `tests/test_picture_status_mpv.py` | real mpv: it runs only while both axes shrink; one axis makes `dscale` scale both | `LUXACRIS_INTEGRATION=1` |
| `tests/test_gpu_matrix.py` | real mpv on Direct3D 11, Vulkan and OpenGL: Downscale then Sharpen in `glsl-shaders` | `LUXACRIS_GPU_MATRIX=1` |
| `tests/test_golden_frames.py` (`downscale`, `downscale-pq`, `downscale-hlg`; `chain-hlg`) | golden frames against stored references, Vulkan and Direct3D 11 (the list and how they are measured: [dev/testing.md](../dev/testing.md#golden-frames)): SDR, and 10-bit PQ and HLG sources on a PQ output | `LUXACRIS_INTEGRATION=1` (Direct3D 11 `downscale` and `downscale-hlg` in the tier; the rest release) |
