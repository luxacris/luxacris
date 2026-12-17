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
| Rescale off | `Off` | `<scale> · Mitchell` |

**Off means off, with mpv's baseline.** In each of these cases mpv's
`dscale=mitchell` runs and the row names it:

* Rescale is off, or Compare (B) is held;
* the ratio is outside the range;
* the video's transfer is not known, or a name it does not know (`player_stages.downscale_off`);
* the GPU failed to compile the shader (`downscale_failed`, reset per file);
* the file could not be written (`downscale_error`);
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

### 10-bit HDR output and SDR output

On 15 December 2026 we tested the original release, the first optimization and the current version on Windows
with an RX 9070 XT and the player's mpv build 20261215. PQ and HLG inputs were 10-bit and rendered to
10-bit BT.2020 PQ. SDR inputs were 8-bit and rendered to 10-bit BT.709 with gamma 2.2. These are off-screen
render targets. The native Windows surfaces were tagged SDR. The tests cover the PQ image
before presentation. They did not switch the desktop to HDR or measure the panel.

Each row gives median GPU milliseconds for scaling. The speed factor is the median paired ratio from
13 rounds in forward and reverse order. Built-in scaler passes can include color processing.
The last column includes the base scaler and all four passes of igv's SSimDownscaler.

| API | Size | Input | Original → current (ms) | Speed | Mitchell | Lanczos | SSimDownscaler |
|---|---|---|---|---|---|---|---|
| Vulkan | 5120×2880 → 3840×2160 | pq | 0.6049 → 0.5268 | 1.151× | 0.4211 | 0.4820 | 1.0098 |
| Vulkan | 3840×2160 → 2560×1440 | pq | 0.3071 → 0.2488 | 1.234× | 0.2194 | 0.3302 | 0.4985 |
| Vulkan | 3840×2160 → 1920×1080 | pq | 0.2518 → 0.2337 | 1.078× | 0.1377 | 0.1909 | 0.3339 |
| Vulkan | 3840×2160 → 1280×720 | pq | 0.3690 → 0.2411 | 1.535× | 0.1197 | 0.1771 | 0.2776 |
| Vulkan | 3840×2160 → 3827×2153 | pq | 0.4355 → 0.4149 | 1.051× | 0.3215 | 0.3731 | 0.8142 |
| Vulkan | 3840×2160 → 2303×1295 | pq | 0.2997 → 0.2839 | 1.056× | 0.2112 | 0.3061 | 0.4520 |
| Vulkan | 3840×2160 → 550×310 | pq | 0.6384 → 0.3558 | 1.794× | 0.1571 | 0.2748 | 0.2941 |
| Vulkan | 3840×2160 → 2560×1440 | hlg | 0.3070 → 0.2830 | 1.082× | 0.2370 | 0.3481 | 0.4968 |
| Vulkan | 3840×2160 → 1280×720 | srgb | 0.3526 → 0.2196 | 1.602× | 0.1106 | 0.1671 | 0.2774 |
| Direct3D 11 | 3840×2160 → 1280×720 | pq | 0.5730 → 0.3751 | 1.531× | 0.1857 | 0.2756 | 0.4453 |
| Vulkan | 1920×1080 → 1280×720 | bt.1886 | 0.0782 → 0.0640 | 1.223× | 0.0554 | 0.0835 | 0.1384 |
| Vulkan | 2560×1440 → 1920×1080 | srgb | 0.1482 → 0.1253 | 1.183× | 0.1006 | 0.1159 | 0.2688 |
| Direct3D 11 | 5120×2880 → 3840×2160 | pq | 0.9047 → 0.7590 | 1.192× | 0.6169 | 0.7073 | 1.4646 |
| Vulkan | 3840×2160 → 1280×720 | hlg | 0.3645 → 0.3507 | 1.039× | 0.1194 | 0.1759 | 0.2774 |
| Direct3D 11 | 3840×2160 → 1280×720 | srgb | 0.5181 → 0.3254 | 1.585× | 0.1650 | 0.2480 | 0.4164 |

The original took longer in every round of each row. Mitchell remained faster throughout.
The largest reductions and HLG at 720p show where SSimDownscaler can be faster. The Direct3D 11
720p PQ comparison against SSimDownscaler varied too much to call. The other rows favored Downscale.
These comparisons cover GPU time on this setup. No Linux measurements are available here.

The tested pictures and moving sequences matched the original pixel for pixel. In short 4K Dolby Vision/PQ
film runs at 720p with a warm shader cache, the sum of fresh GPU passes per frame went from
0.7213 to 0.5853 ms on Vulkan and 1.9802 to 1.7916 ms on Direct3D 11. With the shader disk cache
disabled, the median wait from script load to the first playback restart on Direct3D 11 rose from
518 to 645 ms and there were more mistimed frames. With a warmed cache it went from 215 to 220 ms
with no mistimed frames in those visits. These short runs give a startup and pacing check only.

### First optimization

The following measurements compare the original and the first optimization. Here “current” means
that intermediate version. The table above supersedes them for the shipping version.

15 December 2026, RX 9070 XT on Windows with the player's mpv build 20261215. GPU time in milliseconds for the scaling passes. Each size and source transfer
had ten rounds, alternating the previous and current Downscale, a repeat of the previous version,
Mitchell and Lanczos, then reversing the order. Times are medians. Speed compares the two versions
within each round and takes the median across rounds. The built-in passes can include peak detection, gamut mapping and color encoding.
Sources were 10-bit for PQ and HLG and 8-bit for SDR. Output was RGB10A2, gamma 2.2 except for
Direct3D 11 with PQ or HLG input, where it was PQ.

| API | Size | Input | Downscale, previous → current | Speed | Mitchell | Lanczos |
|---|---|---|---|---|---|---|
| Vulkan | 5120×2880 → 3840×2160 | pq | 0.6062 → 0.5276 | 1.148× | 0.4215 | 0.4824 |
| Vulkan | 3840×2160 → 2560×1440 | pq | 0.3042 → 0.2464 | 1.236× | 0.2183 | 0.3295 |
| Vulkan | 3840×2160 → 1920×1080 | pq | 0.2510 → 0.2322 | 1.082× | 0.1374 | 0.1909 |
| Vulkan | 3840×2160 → 1280×720 | pq | 0.3638 → 0.3504 | 1.039× | 0.1177 | 0.1746 |
| Vulkan | 3840×2160 → 3827×2153 | pq | 0.4298 → 0.4091 | 1.051× | 0.3194 | 0.3706 |
| Vulkan | 3840×2160 → 2303×1295 | pq | 0.2976 → 0.2824 | 1.054× | 0.2108 | 0.3048 |
| Vulkan | 3840×2160 → 550×310 | pq | 0.6334 → 0.6098 | 1.038× | 0.1554 | 0.2720 |
| Vulkan | 2560×1440 → 1920×1080 | srgb | 0.1477 → 0.1251 | 1.184× | 0.1003 | 0.1154 |
| Vulkan | 1920×1080 → 1280×720 | bt.1886 | 0.0783 → 0.0639 | 1.224× | 0.0554 | 0.0835 |
| Direct3D 11 | 5120×2880 → 3840×2160 | pq | 0.9017 → 0.7569 | 1.192× | 0.6148 | 0.7055 |
| Direct3D 11 | 3840×2160 → 1920×1080 | pq | 0.3739 → 0.3441 | 1.087× | 0.1964 | 0.2819 |
| Direct3D 11 | 3840×2160 → 2560×1440 | srgb | 0.4201 → 0.3141 | 1.332× | 0.3017 | 0.4664 |
| Vulkan | 3840×2160 → 2560×1440 | hlg | 0.3020 → 0.2781 | 1.086× | 0.2336 | 0.3448 |
| Direct3D 11 | 3840×2160 → 1280×720 | hlg | 0.5321 → 0.4994 | 1.063× | 0.1786 | 0.2615 |

The 31 test pictures per API matched the previous version exactly, including all supported transfers.
In short 4K HDR10 film runs at 1080p with a silent audio clock, the sum of fresh GPU passes per frame went from
0.6355 to 0.6082 ms on Vulkan and 1.8732 to 1.8452 ms on Direct3D 11. With the shader disk cache
disabled, the median wait from script load to the first playback restart on Direct3D 11 rose from
408 to 436 ms. In a separate 1080p SDR test at 1.75× with Double Movie on Vulkan matrix cores,
the fresh frame took 3.6488 ms before and 3.6257 ms after, against 3.5479 ms with Double then Mitchell.
A paused film frame with Double matched the previous version exactly on both Vulkan paths and Direct3D 11.

### Earlier measurements and Fit estimates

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
within the clock's swing on the HDR10 one); on Direct3D 11 Downscale cost 0.01–0.24 ms more a frame then.

**Against Mitchell, whole frames, 16 December 2026** (the same card and build as the tables above, in the
player off-screen on an SDR output at 23.976 fps, Downscale and Mitchell each visited three times in
alternation): what Mitchell in Downscale's place saved per frame, and in brackets the largest difference
between the visits of one setting (Downscale's / Mitchell's). A negative figure: Mitchell's frame took longer.

| Source | Shown at | Vulkan | Direct3D 11 |
|---|---|---:|---:|
| 3840×2160 Dolby Vision, tone-mapped | 2560×1440 | +0.033 (0.041 / 0.063) | −0.012 (0.014 / 0.070) |
| 3840×2160 Dolby Vision, tone-mapped | 1920×1080 | +0.054 (0.026 / 0.077) | −0.027 (0.018 / 0.078) |
| 3840×2160 Dolby Vision, tone-mapped | 1280×720 | +0.046 (0.014 / 0.061) | −0.018 (0.048 / 0.034) |
| 3840×1600 SDR | 2560×1066 | +0.001 (0.012 / 0.011) | −0.039 (0.022 / 0.039) |
| 3840×1600 SDR | 1920×800 | −0.042 (0.002 / 0.004) | −0.026 (0.005 / 0.103) |
| 3840×1600 SDR | 1280×533 | −0.016 (0.003 / 0.010) | −0.003 (0.060 / 0.046) |

Mitchell's whole frame saved nothing beyond the visits'
differences in any case, on either renderer, at 1.5×, 2× and 3× down. So Fit to this GPU has no step that
runs Mitchell in Downscale's place
([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)).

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
* In the earlier 4K → 720p comparison it cost more than SSimDownscaler.
* The current Vulkan timings cover SDR output only. The real HDR display timings are for the previous version (Cost).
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
