# Denoise

Denoise reduces video noise and film grain. It needs no setting per video, and it leaves clean video
nearly untouched. It works on the decoded picture at the source size, before every other plugin: it
is the `denoise` stage of `config.PIPELINE` (`luxacris/config.py`), first, before Restore. It is off by
default.

Its method is not described. Licence: `GPL-3.0-only` (the README's "Licence").

## What ships

**Switch, level and Temporal.** Post-processing has a "Noise reduction" switch, off by default, after
Deinterlacing. Its page (the chevron) holds the level, the Temporal switch and the status.

| Level (`config.DENOISERS`) | Runs | Effect |
|---|---|---|
| Denoise · keeps grain (default) | `medium` | Takes out camera noise (low-light and small-sensor digital video). Film grain keeps its character. Clean video changes by at most 0.032 codes RMS on the evaluation set, 0.011-0.039 on two clean 1080p clips. |
| Denoise · removes grain | `strong` | Takes out much of the film grain and heavy noise: about half of the fine noise on the films measured. Softens fine texture and moving detail. Clean video changes by 0.33-0.49 codes RMS on the evaluation set, 0.60-0.70 on two clean 1080p clips. |

**Temporal** (off by default, for either level; `medium-temporal`, `strong-temporal`) makes the picture
steadier and a little cleaner at either level, moving areas and scene cuts included, with small exceptions (What to
expect, Limits). It
uses the next frame (the player's own mpv build) and adds no delay, so sound and subtitles need no shift.
Where a frame does not follow the one shown (a seek, a step back, a new file, Temporal turned on while the
video plays) it starts fresh from that frame; a paused frame does not change over redraws, nor when Temporal
is turned off and on again on it. It costs more GPU time (Cost)
and video memory (Limits). It does not run after a Dolby Vision full enhancement layer (Dolby Vision).

Picking a level turns Noise reduction on. Temporal changes only itself, so it never turns Noise
reduction on. While Noise reduction is off, the page's status line reads `Off: nothing runs. Turned on, it
uses Denoise · keeps grain.` (with ` · temporal` before the full stop while Temporal is on). The
Post-processing row says the level, with ` · temporal` when Temporal is on.

**Two levels.** One level leaves film grain as it is, the other removes about half of it at a cost to
fine texture; the names say so, because film grain is what a viewer chooses by. There is no Auto level. GPU time varies with the material and renderer ([Cost](#cost)).
Fit to this GPU does not turn Denoise off
as shipped: `Denoise off` is a candidate step of its step-down ladder, off until the viewer turns it on,
whatever the level; `Denoise without Temporal` ships, where Temporal is on ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)).
Where it gives up another stage for Denoise, or frames drop with it, the row says so (below).

On the player's own mpv build it runs before the film grain a stream asks for (AV1, H.274), so it leaves that grain whole whatever the level: the player writes the file with its plane hooks moved to `LUMA_PREGRAIN` and `CHROMA_PREGRAIN` (`shader_forms.before_grain_file`; [design 11.12](../local-player-design.md#1112-pipeline-order-measured)). Its form after a Dolby Vision full enhancement layer hooks `MAIN` and stays after the grain.

**Where it runs.** 8-, 10- and 12-bit 4:2:0 and 4:2:2 video, any size from 16×16 up. 10- and 12-bit
4:2:0 from the GPU decoders was compared with software decoding in all four settings at 640×360.
P010 came from Vulkan Video and Direct3D 11 and P012 from Direct3D 11 (also copied back for the Vulkan
renderer). The paused pictures matched at 16 bits except that Vulkan Video's last row can differ by up to
two 8-bit codes. 4:2:2 is checked with software decoding only.
On the test PC (RX 9070 XT) 8- and 10-bit 4:2:2 HEVC and H.264 decode in software, as planar 4:2:2 that
Denoise takes: the player's FFmpeg offers no Direct3D 11 decoder for 4:2:2 on any GPU, and the GPU's Vulkan
Video driver refuses those profiles. 12-bit HEVC also decodes in software there (12-bit AV1 decodes on the
GPU). Packed 4:2:2 (y210) can come only from a GPU decoder that takes 4:2:2 (not this one).
It does not run on:

| Case | Status text |
|---|---|
| switch off or Compare | `Noise reduction off` |
| 4:4:4, RGB or another unsupported pixel format | `Noise reduction off · pixel format yuv444p not supported` |
| before the first frame | `Noise reduction off · waiting for the first frame` |
| packed 4:2:2 from a GPU decoder (y210) | `Noise reduction off · pixel format y210 not supported` |
| a picture smaller than 16×16 | `Noise reduction off · picture too small` |
| no video | `Noise reduction off · no video` |
| Dolby Vision profile 7 whose enhancement layer the player could not identify | `Noise reduction off · Dolby Vision profile 7 (enhancement layer not identified)`, also once per file in the Playback log |
| an HEVC PQ picture of a disc whose header could not be read (design 11.18) | `Noise reduction off · Dolby Vision not identified (the disc's header could not be read)` |
| shader failed to compile or run | `Noise reduction off · Denoise failed on this GPU` |
| passes did not run on the decoded frames | `Noise reduction off · Denoise did not run on the decoded frames (decoder …)` |
| the form after the Dolby Vision enhancement layer did not run | `Noise reduction off · Denoise did not run after the Dolby Vision enhancement layer` |
| file not writable | `Noise reduction off · Denoise shader could not be written` |
| being prepared for this GPU (Direct3D 11, first use) | `Noise reduction off · Denoise · keeps grain once it is prepared for this GPU (one time)`; the row reads `Preparing for this GPU…` |
| Fit to this GPU's candidate step `Denoise off` (off as shipped, [design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)) | `Noise reduction off · Denoise too slow on this GPU`; the row reads `Off · too slow on this GPU` |

Fit to this GPU's step `Denoise without Temporal` (shipped, after Blue noise in place of error diffusion at 10 bits: design 11.20) turns
Temporal off, and the row reads `<level> · temporal too slow`, such as `Denoise · keeps grain · temporal too slow`.

Where Fit to this GPU gives up another stage for Denoise (the frame without Denoise's passes would need less), the row
and the status add what it cost, ` · costs Double on this GPU`, or ` · frames drop with it`, for example
`Denoise · keeps grain · costs Double on this GPU · 3840×2160 10-bit 4:2:0`; the Fit line, the Playback log and a
note once a launch say what Denoise takes ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers), "Where Denoise is why").

While it runs, the status says the level, Temporal and the format, for example
`Denoise · removes grain · temporal · 3840×2160 10-bit 4:2:0`. The I overlay says the same without the
format.

**Dolby Vision.** Denoise runs on profiles 5 and 8, on profile 7 with a minimal enhancement layer
(MEL), and with "Enhancement layer" or the Dolby Vision metadata off. With a full enhancement layer
(FEL) and both options on, Denoise runs on the picture with the layer added (at the source size,
before scaling), at the same level without Temporal
(`…-<strength>-el-<siting>-<sha12>.glsl`, `denoise.VideoFormat.after`); the status says
`after the Dolby Vision enhancement layer`. With Temporal on, the row, the status and the Playback log add
` · temporal not with the enhancement layer`, and Fit to this GPU counts no Temporal there. On profile 7 FEL frames with the level that removes grain, this
reaches 99.5-100 % of what Denoise changes on the reconstructed picture. Restore and Deband run after the
layer too on Vulkan with the player's mpv (off with FEL on Direct3D 11, and with an mpv without that
stage); Double is off with FEL. How the player
tells FEL from MEL:
[local-player-design.md](../local-player-design.md#dolby-vision-enhancement-layer-chroma-and-denoise).

**Off means off.** With the switch off, under Compare (B), or when Denoise cannot run for this video, no
shader is loaded and nothing is substituted (`config.with_denoiser`). A shader failure turns only Denoise
off, for that file; a failure naming a `luxacris denoise` pass is Denoise's (`plugin_shaders.SHADER_NAMES`).

**Settings and browser.** `denoise` (bool), `denoiser` (the level's label; an unknown saved level loads
as `Denoise · keeps grain`) and `denoiseTemporal` (bool). Each level with Temporal off or on is its own
shader file (`config.denoise_mode`). The browser's menu shows the same row and page
(`player_ui.picture_rows`). On other sites the extension runs both levels in the page, without Temporal
(the page has only the frame being shown), off until chosen: [browser processing](../dev/browser-processing.md).

## Measured results

GPU measurements are from one Radeon RX 9070 XT. The picture check in [Cost](#cost)
compares the two versions separately on Vulkan and Direct3D 11.

**What to expect.** On film with grain, the level that keeps grain changes little that the eye sees: on
the grain films measured it removes a median 2 % of the frame-to-frame noise and nothing of film-like
grain on live action. Its effect shows on camera noise. The level that removes grain visibly removes
grain and softens fine texture and detail in motion. On the evaluation set Temporal adds +0.08 to +0.55 dB
luma to the level that keeps grain and +0.13 to +0.87 dB to the other (as made; +0.05 to +0.52 dB after
encoding), makes the picture steadier from frame to frame, and keeps moving areas and the first frames
after a cut at least as good as the level alone, but for fast-moving animation and, by 0.002 dB, fast-moving
SDR video at the level that removes grain (Limits); the grain kept changes little (on five films with grain: 0.80
against 0.82 of the fine grain; 0.38 against 0.36). The real-film measurements below covered the two levels without Temporal.
These scores do not measure ghosting directly.

**On real film.** Eight 8-bit SDR films with noise or grain, two runs of 8 frames each, shot at the
source size in the local player with every other effect off; median [range], luma in 8-bit codes:

| Level | Noise removed | Fine noise removed | Fine texture kept | Moving detail kept | Picture changed (codes RMS) |
|---|---|---|---|---|---|
| keeps grain | 2.1 % [0-23] | 0.7 % [0-14] | 0.997 [0.89-1.00] | 1.000 [0.97-1.00] | 0.11 [0.02-0.67] |
| removes grain | 30 % [11-70] | 51 % [14-86] | 0.91 [0.49-0.98] | 0.94 [0.84-0.99] | 0.83 [0.66-1.61] |

**Against known clean frames.** 16-frame 1080p clips made from clean frames (an animation, a UHD master
made 1080p SDR) with synthetic noise added; luma PSNR gain over the noisy input:

| Clip | keeps grain | removes grain |
|---|---|---|
| animation, film-like grain σ 2 / 4 | +0.68 / +1.17 dB | +1.90 / +2.13 dB |
| animation, camera noise σ 4 | +4.82 | +6.20 |
| live action, film-like grain σ 2 / 4 | 0.00 / 0.00 | +1.75 / +0.93 |
| live action, camera noise σ 4 | +3.01 | +3.96 |

Temporal on these clips was measured only in its earlier form, which did not use the next frame.

**Evaluation set.** 512×512 clips (clean UHD HDR masters, the same made 1080p SDR, clean animation,
films with real grain, other noisy video) with Gaussian, sensor and grain noise at three levels, scored
as made and after x264/x265 CRF 18. A title is in one of two splits: the tuning set, on which every
setting was chosen, and the frozen evaluation set (504 cases), read after the settings were fixed.
Denoise is scored there through its CPU reference, which the GPU matches (below). Each level has a keep
rule: the conditions it must meet on the frozen set to ship (gain where there is noise, detail, clean
video, grain, real time, a GPU that matches the reference). Its clean-video rule is the limit on how
much a level may change clean video. The rules were written before the frozen-set result they judge,
but after a frozen-set reading of an earlier version of the two levels, and some were written knowing
it: the chroma rule of the level that removes grain is one (Limits, Accepted exceptions). One chroma
setting of the level that keeps grain was also chosen knowing that reading. So the levels are not fully
independent of the frozen set. The figures, with FFmpeg's on the same cases, are under Measured against;
the level that keeps grain helps in every case.

On the GPU, luma is 99.97-100 % within 0.1 code of the CPU reference; chroma meets its limits (99.85 % of
codes on SDR, 99.8 % on HDR) but for the exceptions in Limits. The chroma limits are not independent of
the GPU readings.

**Stage.** On encoded noisy video, Denoise before Restore gives the higher luma gain (+1.82 against +1.57
dB on SDR and animation, +0.62 against +0.55 dB on HDR, CRF 18); after harsher encodes the two orders tie.
So Denoise runs first.

## Measured against

FFmpeg's CPU denoisers `nlmeans` (s 2 and s 4), `hqdn3d` (4) and `bm3d` (σ 4 and σ 8), each at one fixed
strength for every noise level, on the same 504 cases of the frozen evaluation set (Evaluation set; the
levels are not fully independent of it). They are not tuned: they place Denoise among the usual CPU
filters. Denoise is scored through its CPU reference, which the GPU matches. The luma gains are measured
on synthetic noise added to clean clips, the clean-video change on the clean clips themselves; only the
grain kept is measured on films with real grain.

| Measure | keeps grain | removes grain | FFmpeg references |
|---|---|---|---|
| Clean video changed, codes RMS | at most 0.032 | 0.33-0.49 | 0.36-1.85 |
| Fine film grain kept (grain films) | 0.84 | 0.36 | 0.19-0.60 |
| Luma gain, SDR / animation, as made | +3.35 / +4.98 dB | +4.27 / +6.59 | `nlmeans` s 4 +2.52 / +4.25; `bm3d` σ 8 +1.56 / +2.35 |
| Luma gain, SDR / animation, after CRF 18 | +1.96 / +2.65 | +2.96 / +4.33 | `nlmeans` s 4 +2.19 / +3.51 |
| Luma gain, HDR, as made / after CRF 18 | +2.75 / +1.34 | +3.94 / +2.29 | `nlmeans` s 4 +0.16 / −0.70; `bm3d` σ 8 +2.28 as made |

None of the references meets the clean-video rule, which the level that keeps grain meets: each
changes clean video by more than the rule allows (0.397 codes RMS on SDR and animation, 0.124 on HDR)
and lowers its structural similarity by more (1.33×10⁻³ and 0.20×10⁻³), in every group, as made and
after encoding. The level
that removes grain changes clean video less than the least-changing reference that also removes grain,
in each group (0.62-0.92).

**Losses against `nlmeans` s 4** (the other references' gains after encoding are not compared here).
After encoding it gains more than the level that keeps grain on SDR and animation (+2.19 / +3.51 against
+1.96 / +2.65 dB); the level that removes grain stays ahead of it (+2.96 / +4.33).

**Cost.** The player timings below cover both levels with and without Temporal.
The offline CPU comparison did not measure the FFmpeg filters’ speed.

Not measured against: BM3D at tuned settings, KNLMeans, neural denoisers (DnCNN, FFDNet, FastDVDnet,
DRUNet, SCUNet).

## Cost

The measurements through 16 December 2026 are GPU milliseconds on one Radeon RX 9070 XT under
Windows. Later timings can fall outside these ranges. K keeps grain and R removes
grain. KT and RT add Temporal. The cost follows the source picture and varies with the content,
renderer, clock rate and other processing.

**In the player.** Each cell gives the range of Denoise time per source frame. The films played
at their recorded rates, with one additional run series at 2.5× speed.
With Rescale off and Keep my choices selected, the player visited each setting twice at each
window size (1920×1080 and 3840×2160) in each of three runs. Each reading is the median of those two visits. The HLG timing uses the same
10-bit PQ film with a different transfer tag. The two rows for the second 1080p film cover the
two playback rates. Each visit uses two intervals of 40 fresh GPU timings per Denoise pass.
[Fit to this GPU](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers) uses
these readings and a separate set at source size to estimate the time it can save by turning
Temporal off. The source-size set uses three new starts and two rounds per start on each of
four films at the recorded rate and five at about 60 fps. For each renderer and level, Fit takes
the smallest measured fraction saved when one of the six readings in a group is omitted and
rounds down to a hundredth. Hardware, clock rates and the film itself affect that estimate.

| Renderer | Film | K | R | KT | RT |
|---|---|---:|---:|---:|---:|
| Vulkan | 720p SDR | 0.45–0.47 | 0.46–0.48 | 0.56–0.58 | 0.57–0.58 |
| Vulkan | 1080p SDR | 0.83–0.86 | 0.83–0.86 | 1.08–1.10 | 1.08–1.11 |
| Vulkan | 1440×1080 SDR | 0.67–0.68 | 0.67–0.68 | 0.83–0.85 | 0.83–0.85 |
| Vulkan | 2160p PQ | 2.85–2.90 | 2.87–2.91 | 3.29–3.31 | 3.32–3.39 |
| Vulkan | 3840×1600 SDR | 2.20–2.22 | 2.21–2.22 | 2.51–2.53 | 2.56–2.58 |
| Vulkan | 2160p, tagged HLG | 2.86–2.92 | 2.84–2.91 | 3.30–3.33 | 3.34–3.40 |
| Vulkan | 1080p SDR, second film | 0.95–0.97 | 0.96–0.99 | 1.08–1.09 | 1.08–1.10 |
| Vulkan | 1080p SDR, second film at 2.5× | 0.93–1.04 | 0.94–1.04 | 1.08–1.09 | 1.08–1.10 |
| Direct3D 11 | 720p SDR | 0.43–0.50 | 0.44–0.47 | 0.50–0.56 | 0.51–0.58 |
| Direct3D 11 | 1080p SDR | 1.01–1.16 | 1.04–1.14 | 1.26–1.43 | 1.25–1.43 |
| Direct3D 11 | 1440×1080 SDR | 0.75–0.80 | 0.75–0.80 | 0.90–0.97 | 0.89–0.97 |
| Direct3D 11 | 2160p PQ | 3.62–3.73 | 3.64–3.74 | 4.47–4.50 | 4.45–4.50 |
| Direct3D 11 | 3840×1600 SDR | 2.86–2.96 | 2.87–2.93 | 3.38–3.41 | 3.38–3.41 |
| Direct3D 11 | 2160p, tagged HLG | 3.63–3.74 | 3.63–3.75 | 4.48–4.55 | 4.46–4.54 |
| Direct3D 11 | 1080p SDR, second film | 0.97–1.08 | 0.97–1.06 | 1.13–1.29 | 1.14–1.29 |
| Direct3D 11 | 1080p SDR, second film at 2.5× | 0.91–1.17 | 0.93–1.21 | 1.23–1.50 | 1.17–1.48 |

The two window sizes count together in the player estimate. On the second 1080p film at
2.5× on Vulkan, the 3840×2160 window saved less than predicted in all three runs at both levels.
With that window, turning Temporal off saved 0.064 ms per source frame for K and 0.065 for R on
average. Fit predicted 0.087 and 0.088 ms. In the 1920×1080 window the saving exceeded the estimate
in all three runs at both levels. The smaller window always came first, so these runs cannot
isolate the effect of window size.

**At higher rates.** A 23.976 fps 2160p 10-bit PQ film at 2.5× speed
requests 59.94 frames/s. The table compares the previous and current versions
with Restore, Deband, Chroma and 10-bit error diffusion held fixed. Each setting and version had three warm windows
of 10 s each, using a silent audio clock. Denoise time is per source frame. Whole-chain GPU time is
per output frame. The next two columns show off-screen submissions per second and the 99th percentile
of their intervals in ms. These are medians of the three measurements. The last column gives total
frame drops during the timed windows. Playback can slow without a counted drop.
No scan-out or on-screen smoothness measurement was made.

| Renderer | Mode | Denoise | Whole chain | Submissions/s | p99 ms | Frame drops |
|---|---|---:|---:|---:|---:|---:|
| Vulkan | K | 4.50 → 2.75 | 7.10 → 5.38 | 59.94 → 59.94 | 18.60 → 18.49 | 0 → 0 |
| Vulkan | R | 4.57 → 2.74 | 7.17 → 5.35 | 59.94 → 59.94 | 18.42 → 18.52 | 0 → 0 |
| Vulkan | KT | 4.94 → 3.27 | 7.54 → 5.85 | 59.93 → 59.94 | 18.66 → 18.43 | 32 → 0 |
| Vulkan | RT | 5.06 → 3.32 | 7.64 → 5.89 | 59.95 → 59.94 | 18.53 → 18.61 | 0 → 0 |
| Direct3D 11 | K | 4.87 → 3.85 | 11.62 → 10.59 | 59.94 → 59.94 | 18.62 → 18.47 | 0 → 0 |
| Direct3D 11 | R | 4.92 → 3.85 | 11.64 → 10.61 | 59.94 → 59.94 | 18.54 → 18.56 | 0 → 0 |
| Direct3D 11 | KT | 6.28 → 4.53 | 11.92 → 10.14 | 59.94 → 59.94 | 18.39 → 18.57 | 0 → 0 |
| Direct3D 11 | RT | 6.40 → 4.52 | 12.04 → 10.18 | 59.94 → 59.94 | 18.52 → 18.64 | 0 → 0 |

All 32 drops occurred in one visit with the previous version, with a 517 ms gap between submissions.
The cause is unknown. This comparison alone cannot establish that the new version reduces frame drops.

In separate stress tests at about 120 fps, Vulkan RT had one frame drop in each of four of 44 timed
windows across two inputs. The earlier version and the same chain with Denoise off each had zero in
44 windows. These inputs were selected for follow-up after the initial drops. Several processing
stages slowed briefly. The cause remains unclear.

**First use.** A separate 120 fps 2160p PQ pattern used the same processing stages,
an empty mpv shader cache on the first visit and its saved cache on the second. The driver's cache
was left intact. The ranges cover the four settings. Compile time sums the logged Denoise compiler
and pipeline calls, which can overlap. Restart measures the whole chain from script startup to
the first playback restart. These runs forced Denoise on at startup.

| Renderer | Cold compile ms | Warm compile ms | Cold restart s | Warm restart s |
|---|---:|---:|---:|---:|
| Vulkan | 287.6–310.2 | 1.4–2.3 | 1.36–1.41 | 0.44–0.46 |
| Direct3D 11 | 4189.3–4592.7 | 0.0–0.0 | 24.44–25.06 | 0.21–0.23 |

The local player prepares common formats on first launch, including both levels with and without
Temporal at 1080p and 2160p for SDR, 10-bit SDR, HDR10 and HLG. It also prepares both levels after
a Dolby Vision full enhancement layer and, if enabled, the chosen level at three common cropped sizes
([first launch](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)).
On Direct3D 11 a size that still needs preparation stays off with a status message while the player
prepares it in the background. The Vulkan player chooses a version for the device. When the
limits are unknown at first use, the player can start with the version for smaller GPUs and keep
it for that file. It uses conservative limits when several graphics devices could handle playback. All versions apply the same filter.

**Picture comparison.** On this system the two versions returned identical luma and chroma
samples on 25 test sequences on each renderer, in all four settings. Both Temporal settings
also matched on the saved state used by the next frame. The two renderers can differ slightly from
each other. Those differences also occurred with the earlier version. The checks included footage with motion,
grain, scene changes and paused redraws. They compare versions of the GPU filter. The limits of the
quality measurements against a clean picture and the separate reference still apply.

**Video memory.** Dedicated GPU memory in MiB for mpv, sampled after selecting one Temporal level
in a newly opened player on a film. Ranges cover both levels with two fresh players per level.
The last column shows the existing figures used in the memory check (Limits).

| Renderer | Source | Fresh players, MiB | Allowance before margin, MiB |
|---|---|---:|---:|
| Vulkan | 1080p SDR | 1076.7–1112.7 | 1432 |
| Vulkan | 2160p HDR10 | 2430.6–2507.6 | 2736 |
| Direct3D 11 | 1080p SDR | 581.1–581.6 | 504 |
| Direct3D 11 | 2160p HDR10 | 1978.2–2142.5 | 1876 |

## Limits and known gaps

* **Encoded noise.** After CRF 18 encoding the lightest noise is reduced very little by the level that
  keeps grain (0.00-0.38 dB).
* **Film grain** is reduced only a little by the level that keeps grain, and very faint noise is left as
  it is.
* **Accepted exceptions.** The level that removes grain loses 0.003-0.097 dB of chroma on six HDR cases
  of the faintest noise (luma gains). Its own chroma rule, which asks for no chroma loss on average per
  group rather than in every case, allows this. Keeps grain · temporal meets its rule on
  the frozen set. Removes grain · temporal misses it on fast-moving animation: 0.012 dB less luma gain
  than the level alone and a moving-area error 1.0010 of the level's (as made; after encoding it gains),
  and 0.002 dB less on fast-moving SDR as made; on the tuning set also on fast-moving HDR (0.041-0.058 dB
  less). No setting tried cleared this without
  giving up most of its gain elsewhere. Accepted.
* **GPU against the reference.** The level that removes grain reads 99.54-99.65 % on one SDR frame,
  below the 99.85 % limit; against the unrounded reference that frame is 99.80 %, the largest difference
  0.23 code. On 4:2:2 it reads from 99.772 % on one 10-bit frame and 99.799 % once on 12-bit, below
  99.8 %; against the unrounded reference every plane of the 12-bit and 4:2:2 frames is 100 % within 0.1
  code. Accepted. With Temporal, luma is 99.94-99.99 % within 0.1 code at both levels, and the level that
  keeps grain meets the chroma limits (lowest 99.854 % on SDR, 99.855 % on HDR). Removes grain ·
  temporal reads 99.67-99.83 % for one HDR chroma plane (limit 99.8 %) and 99.847-99.849 % for one SDR
  frame (limit 99.85 %), at most 0.26 code; against the unrounded reference HDR is 100 % and SDR 99.78-
  99.79 %. Accepted like the level's own. Temporal was not compared with the CPU reference on 12-bit or 4:2:2, nor any level on
  GPU-decoded nv16, p210 or p212 frames; GPU-decoded p010 and p012 frames give the picture software
  decoding gives (Where it runs).
* **12-bit, 4:2:2 and HLG** have no quality measurement. 12-bit and 4:2:2 have only the GPU-against-
  reference check, on a PQ evaluation clip scaled to 12-bit codes, its 4:2:2 chroma made from the 4:2:0
  clip's (software decoding). HLG is prepared on first use (First use); its cost is measured on a 3840×2160
  test clip (Cost), its picture is not.
* **Video memory.** Temporal stays off, saying ` · temporal needs more video memory`, on a GPU whose video memory is below
  the renderer's historical allowance (Vulkan 1432 and 2736 MiB, Direct3D 11 504 and
  1876 MiB), along the source's size, plus 1 GiB for the desktop and other programs; the 1 GiB is stated, not
  measured. An integrated GPU counts its shared memory too. It is known by Vulkan's device type, on Direct3D
  11 too once the player's Vulkan check at start has answered for that GPU; until then, and where there is no
  such answer (for example, the player told to use Direct3D 11), by its own memory: 512 MiB or less. An APU
  with more of its own then counts only that. Where the GPU's memory cannot be read, Temporal runs as chosen.
  The original figures were measured with one Temporal level in a newly opened player. Direct3D 11
  used more than its historical allowance in the recent measurements in [Cost](#cost), still within
  the allowance plus the margin. Memory can stay allocated after turning Denoise off, and visiting
  other levels, sizes or formats can add to it.
  If memory still runs out, Windows can move resources to system memory. The effect on frame time was
  not measured. If a texture cannot be made, the pass fails and Denoise turns off for the file with
  `Noise reduction off · Denoise failed on this GPU`.
* **Temporal at cuts and jumps.** Where a frame does not follow the one shown (a seek, a step back, a new
  file, Temporal turned on while the video plays) the picture is the same as a fresh start from that frame,
  on both renderers; turned off and on again on a paused frame, it shows the picture it showed. After a
  scene cut the first frames are at least as good as the level alone on the evaluation set; on the tuning
  set the level that removes grain reads the first frame after a cut 0.05-0.14 dB below it on HDR video.
  A change of window size was not probed.
* **Paused screenshots.** With Sync to the display on, mpv can render the next frame before
  the player pauses. A screenshot can then use less history than the first render of that frame.
  This also occurred with the earlier Denoise version. Repeated screenshots of the paused frame
  agreed. The picture on the display was not measured.
* **The file's last frame** has no next frame: there Temporal gains less (+0.01 to +0.52 dB over the
  level alone, about as much as Temporal without the next frame), and at the level that removes grain on
  fast motion 0.004-0.032 dB less than the level alone (tuning set).
* **Frame rate.** A zero drop count can accompany playback below the requested rate. See Cost for the
  separate submission rate on the 2160p HDR film. Results on other GPUs and on Linux are unknown.
* **Noisy shadows.** On video with much noisier shadows than the rest of the picture, some of the
  shadows' noise stays visible.
* **After a Dolby Vision full enhancement layer** the level that keeps grain was not measured (its golden
  frame `denoise-after` pins its pixels, not its effect). It never combines with Double, which is off
  wherever the full layer is added (`test_double_never_runs_with_the_form_after_the_layer`).
* **First use on Direct3D 11.** Denoise stays off while a new size is prepared. The browser
  prepares sizes beyond 1080p SDR when a video needs them.
* No command-line tool for other players: `denoise.shader_file` and `generate` are the API.

## Code

* Every generated file starts with the hook-interface header: [hook-interface.md](hook-interface.md).
* `luxacris/denoise.py`: `video_format`, `generate`, `shader_file`
  (`denoise-<w>x<h>-<bits>bit-<sub>-<strength>-<sha12>.glsl`; `STRENGTHS`; `AFTER_LAYER`, `SITES` for the
  form after the layer). Vulkan Video's padded frames run too. When generating a file for an unknown
  device, use `small=True` for the same program as the [shader pack](../user-guide/shader-pack.md).
  The default program requires 32 KiB of workgroup memory. `large=True` also needs at least 512
  invocations per workgroup in a 16×32 group. To match the player's selection for a Vulkan
  device meeting both limits, set `vulkan=True` and use `large=True` only with Temporal off.
  Direct3D 11 uses `large=True` at all four settings. The player chooses automatically.
* `luxacris/web_denoise.py`: the page's script on other sites (`edge-extension/processing/denoise.js`), from this
  generator in its large, default and small programs; the page runs the first the device's limits hold.
* `luxacris/config.py`: `DENOISERS`, `DEFAULT_DENOISER`, `DEFAULT_DENOISE_TEMPORAL`, `denoise_mode`,
  `with_denoiser`, `PIPELINE`.
* `luxacris/player_stages.py`: `_denoise_mode`, `_denoise_label`, `_denoise_value`;
  `luxacris/player_shaders.py`: `_denoise_shader`, `_denoise_status`, `_denoise_job`, `_denoise_waits`;
  `luxacris/app.py`: the settings load; `luxacris/browser_protocol.py`: `PICTURE`, `validate_picture`;
  `luxacris/shader_warmup.py`: `DenoiseClass`, `denoise_layout`, `denoise_class`, `denoise_prewarm`;
  `luxacris/player_ui.py`: the row and page.

## Tests

None of these tests compares the GPU's output with the CPU reference; those figures (Measured
results) come from a separate measurement.

| File | Covers | Needs |
|---|---|---|
| `tests/test_denoise.py` | formats and reasons, the two levels and Temporal (shader texts pinned), the generated shader, pipeline order, protocol, player wiring (off by default, runs first, status, failures, settings, the menu page) | routine |
| `tests/test_config.py`, `tests/test_picture_status.py`, `tests/test_shared_hooks.py` | pipeline order, menu values and pages | routine |
| `tests/test_denoise_warmup.py` | the background preparation; playback during preparation and the active passes of all four settings on Direct3D 11 | routine and `LUXACRIS_INTEGRATION=1` |
| `tests/test_golden_frames.py` (`denoise`, `denoise-strong`, `denoise-medium-temporal`, `denoise-strong-temporal`, `denoise-after`, `denoise-strong-after`, `chain-odd`) | Denoise's pixels against reference frames, Vulkan and Direct3D 11 ([dev/testing.md](../dev/testing.md#golden-frames)) | `LUXACRIS_INTEGRATION=1` |
| `tests/test_browser_shaders.py`, `tests/test_browser_processing_gpu.py` | the page's Denoise on other sites: its script pinned with the player's passes in each program it runs, whose workgroup and workgroup memory are the player's; both levels on the real GPU in each program, their outputs the same bit for bit | routine; the second `LUXACRIS_INTEGRATION=1` |
| `tests/test_dv_enhancement_layer_mpv.py` | real mpv, Dolby Vision profile 7 samples: MEL runs the planes' form, FEL composed the form after the layer | `LUXACRIS_INTEGRATION=1` |
| `tests/test_denoise_player.py` | real mpv: Denoise runs first, all its passes run, Temporal on matching pictures with different next frames, paused redraws and toggles mid-playback and at the end, history after playing to the last frame and after stepping forward, fresh starts after a seek or step back, Compare, failure, padded planes, with Upscale and Double; a GPU decoder's p010 and p012 against software decoding at the same frame (both renderers, all four settings) | `LUXACRIS_INTEGRATION=1` |
