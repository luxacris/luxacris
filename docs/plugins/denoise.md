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
fine texture; the names say so, because film grain is what a viewer chooses by. There is no Auto and no
word of degree: on Vulkan neither level is the cheaper one from run to run, and on Direct3D 11 at 720p
and 1080p the level that removes grain costs 6-18 % more (Cost). Fit to this GPU does not turn Denoise off
as shipped: `Denoise off` is a candidate step of its step-down ladder, off until the viewer turns it on,
whatever the level; `Denoise without Temporal` ships, where Temporal is on ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)).
Where it gives up another stage for Denoise, or frames drop with it, the row says so (below).

On the player's own mpv build it runs before the film grain a stream asks for (AV1, H.274), so it leaves that grain whole whatever the level: the player writes the file with its plane hooks moved to `LUMA_PREGRAIN` and `CHROMA_PREGRAIN` (`shader_forms.before_grain_file`; [design 11.12](../local-player-design.md#1112-pipeline-order-measured)). Its form after a Dolby Vision full enhancement layer hooks `MAIN` and stays after the grain.

**Where it runs.** 8-, 10- and 12-bit 4:2:0 and 4:2:2 video, any size from 16×16 up. 10- and 12-bit
4:2:0 from the GPU's decoders gives the picture software decoding gives, code for code at 16 bits (checked
keeping grain without and with Temporal, and removing it with Temporal): P010 from Vulkan Video and
Direct3D 11, P012 from Direct3D 11 (also copied back for the Vulkan renderer); with Vulkan Video's decoder
the picture's last row can differ by up to two 8-bit codes. 4:2:2 is checked with software decoding only.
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

Fit to this GPU's step `Denoise without Temporal` (shipped, after Spline36 in place of Chroma: design 11.20) turns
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

The pictures do not depend on the renderer: Vulkan and Direct3D 11 give identical pictures. Every GPU
measurement is on one GPU, the RX 9070 XT.

**What to expect.** On film with grain, the level that keeps grain changes little that the eye sees: on
the grain films measured it removes a median 2 % of the frame-to-frame noise and nothing of film-like
grain on live action. Its effect shows on camera noise. The level that removes grain visibly removes
grain and softens fine texture and detail in motion. On the evaluation set Temporal adds +0.08 to +0.55 dB
luma to the level that keeps grain and +0.13 to +0.87 dB to the other (as made; +0.05 to +0.52 dB after
encoding), makes the picture steadier from frame to frame, and keeps moving areas and the first frames
after a cut at least as good as the level alone, but for fast-moving animation and, by 0.002 dB, fast-moving
SDR video at the level that removes grain (Limits); the grain kept changes little (on five films with grain: 0.80
against 0.82 of the fine grain; 0.38 against 0.36). Temporal was not measured on the real films below; no ghosting was
measured.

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

**Cost.** Denoise takes 4.85-6.04 ms per 2160p HDR10 frame on Vulkan and 6.14-7.17 ms on Direct3D 11
(Cost). The FFmpeg filters run offline on the CPU; their speed was not compared.

Not measured against: BM3D at tuned settings, KNLMeans, neural denoisers (DnCNN, FFDNet, FastDVDnet,
DRUNet, SCUNet).

## Cost

GPU time of Denoise's own passes per frame on the test PC (RX 9070 XT), in the local player, films at
their own rate with the other plugins as shipped, each setting visited twice in turn; each run's median, the
ranges over three runs per renderer and two window sizes (1920×1080 and 3840×2160). The time follows the
source's size more than the window's: within a run the two window sizes differ by up to 0.2 ms at 720p,
0.7 ms at 1080p and 1.5 ms at 2160p. At film rate the GPU runs at lower clocks; one setting moves by up to
0.3 ms between runs at 720p, 0.5 ms at 1080p and 1.2 ms at 2160p.

| Source | Renderer | keeps grain | removes grain | Temporal adds (keeps grain / removes grain) |
|---|---|---|---|---|
| 1280×720 8-bit | Vulkan | 1.06-1.17 ms | 1.04-1.26 ms | +0.17-0.33 / +0.02-0.33 ms |
| 1920×1080 8-bit | Vulkan | 2.32-2.57 | 2.28-2.62 | +0.03-0.75 / +0.12-0.72 |
| 3840×2160 10-bit HDR10 | Vulkan | 4.85-6.04 | 4.96-5.65 | +0.21-0.94 / +0.29-1.28 |
| 1280×720 8-bit | Direct3D 11 | 1.32-1.42 | 1.42-1.52 | +0.18-0.25 / +0.05-0.24 |
| 1920×1080 8-bit | Direct3D 11 | 2.84-3.00 | 3.24-3.44 | +0.33-0.70 / +0.12-0.32 |
| 3840×2160 10-bit HDR10 | Direct3D 11 | 6.20-7.05 | 6.14-7.17 | +1.37-2.18 / +1.34-2.39 |

**HLG and 10-bit SDR** were measured in another series: one 3840×2160 10-bit HEVC test clip at 120 fps, decoded
by the GPU, tagged three ways (BT.709 SDR, BT.2020 PQ, BT.2020 HLG), the window at the source size, three runs per
renderer. Its times are lower than the table's, likely because the GPU runs at higher clocks at 120 fps than at a
film's rate, and a test clip is not a film: compare them within the series.

| Tag | Renderer | keeps grain | removes grain | Temporal adds (keeps grain / removes grain) |
|---|---|---|---|---|
| SDR | Vulkan | 4.52-4.55 ms | 4.58-4.72 ms | +0.27-0.34 / +0.15-0.28 ms |
| PQ | Vulkan | 4.59-4.63 | 4.57-4.62 | -0.05 to -0.03 / -0.01 to +0.00 |
| HLG | Vulkan | 4.51-4.63 | 4.46-4.67 | -0.06 to +0.04 / -0.08 to +0.12 |
| SDR | Direct3D 11 | 4.94-4.99 | 4.91-4.96 | +0.15-0.25 / +0.21-0.30 |
| PQ | Direct3D 11 | 4.56-4.65 | 4.59-4.65 | +0.19-0.32 / +0.25-0.28 |
| HLG | Direct3D 11 | 4.61-4.66 | 4.62-4.67 | +0.19-0.27 / +0.20-0.27 |

HLG costs what PQ costs: on each renderer and level the two ranges overlap. On Vulkan with PQ or HLG, Temporal's
passes ran but added no measurable time on this clip, unlike the HDR10 film in the table above (+0.21-0.94 /
+0.29-1.28 ms). On that film, measured again, Temporal adds time with either transfer: read as PQ and, tagged,
as HLG, decoded by the GPU at the film's rate, three runs per renderer at a 1920×1080 and a 3840×2160 window:

| Transfer | Renderer | keeps grain | removes grain | Temporal adds (keeps grain / removes grain) |
|---|---|---|---|---|
| PQ | Vulkan | 4.72-4.93 ms | 4.78-5.11 ms | +0.44-1.13 / +0.49-1.65 ms |
| HLG | Vulkan | 4.73-5.47 | 4.83-6.23 | +0.06-1.58 / +0.20-0.81 |
| PQ | Direct3D 11 | 6.16-6.78 | 6.11-7.09 | +1.62-2.10 / +1.55-2.41 |
| HLG | Direct3D 11 | 6.27-7.14 | 6.35-7.23 | +1.71-2.70 / +1.90-2.19 |

On the film too, HLG costs what PQ costs: on each renderer and level the ranges overlap. Fit to this GPU's saving
for Denoise without Temporal counts these readings ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)).

**The levels:** on Vulkan one or the other is ahead from run to run (-7 to +13 %); on Direct3D 11 the level
that removes grain costs 6-11 % more at 720p and 13-18 % more at 1080p, and about the same at 2160p (-2 to
+7 %).

**Temporal** makes Denoise's passes 1-37 % longer than the same level alone: on Vulkan 2-32 % at 720p, 1-32 %
at 1080p and 3-23 % at 2160p; on Direct3D 11 3-19 %, 3-24 % and 19-37 %. An earlier run at film rate (four
rounds, with the default plugins) measured 13-31 %.

At 23.976 fps a 2160p film keeps the GPU busy with Denoise for about 12-14 % of every second on Vulkan and
15-17 % on Direct3D 11 (the table's 2160p times without Temporal, 23.976 frames a second). At 2160p HDR,
59.94 fps (other runs, with the GPU at the higher clocks of a faster rate), with the default plugins,
Denoise adds 4.4-4.5 ms to the whole frame on Vulkan and 5.8-5.9 ms on Direct3D 11, with no dropped frames.
On Vulkan every Denoise setting keeps 59.9 frames a second at 1080p and 2160p; on Direct3D 11 at 2160p and
59.94 fps a later run measured the video below real time with every setting, Temporal or not: 42-56 frames a
second over three runs, none dropped, against 59.94 without Denoise (Limits). After a Dolby Vision full
enhancement layer it costs 0.5-0.75 ms more per 2160p frame.

**First use.** The GPU compiles Denoise once per video size: 1-4 s on Vulkan, where it applies at once,
and 10-25 s on Direct3D 11, where it is prepared in the background (`luxacris/shader_warmup.py`) and stays
off meanwhile, saying so. The local player's first-launch preparation covers both levels, with and
without Temporal, at 1080p and 4K for SDR, 10-bit SDR, HDR10 and HLG, the form after the Dolby Vision
enhancement layer (each level, which runs there without Temporal), and with Denoise on the level in use at three common cropped sizes
(`gpu_prepare.CROPPED_SIZES`;
[design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)).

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
  99.79 %. Accepted like the level's own. Temporal was not checked on 12-bit or 4:2:2, nor any level on
  GPU-decoded nv16, p210 or p212 frames; GPU-decoded p010 and p012 frames give the picture software
  decoding gives (Where it runs).
* **12-bit, 4:2:2 and HLG** have no quality measurement. 12-bit and 4:2:2 have only the GPU-against-
  reference check, on a PQ evaluation clip scaled to 12-bit codes, its 4:2:2 chroma made from the 4:2:0
  clip's (software decoding). HLG is prepared on first use (First use); its cost is measured on a 3840×2160
  test clip (Cost), its picture is not.
* **Video memory** (mpv's dedicated video memory, Windows' GPU process counters, a 5 s clip). Denoise without
  Temporal adds 18-324 MiB on Direct3D 11 and 37-644 MiB on Vulkan over no Denoise, 1080p to 4320p. Temporal
  adds, over the same level without it: Direct3D 11 +101 MiB at 1080p and +369 MiB at 2160p HDR10; Vulkan +223
  and +865 MiB (4:2:2 and 4320p not measured). The whole player then used up to 1432 MiB at 1080p and 2736 MiB
  at 2160p on Vulkan, 504 and 1347 MiB on Direct3D 11. On films (a 1080p SDR and a 2160p HDR10 one, a player
  just opened, one Temporal level, either level) it used 1166 and 2523 MiB on Vulkan, 402 and 1732 MiB on
  Direct3D 11, the mean of two players (on Direct3D 11 at 2160p they read up to 70 MiB apart, the highest 1754
  MiB); one more Direct3D 11 player on the 2160p film read 1876 MiB, the same after 8 minutes of play (Vulkan
  2530). Temporal stays off, saying ` · temporal needs more video memory`, on a GPU whose video memory is below
  the renderer's figure, the largest reading at each size (Vulkan 1432 and 2736 MiB, Direct3D 11 504 and
  1876 MiB), along the source's size, plus 1 GiB for the desktop and other programs; the 1 GiB is stated, not
  measured. An integrated GPU counts its shared memory too. It is known by Vulkan's device type, on Direct3D
  11 too once the player's Vulkan check at start has answered for that GPU; until then, and where there is no
  such answer (for example, the player told to use Direct3D 11), by its own memory: 512 MiB or less. An APU
  with more of its own then counts only that. Where the GPU's memory cannot be read, Temporal runs as chosen.
  The figure is one Temporal level in a player just opened: the memory a level takes is kept until the player
  closes or restarts its renderer, even with Denoise turned off, and each level and video size or format used
  adds its own. With a 1080p and a 2160p film and both levels in about 3 minutes, the player used up to 489
  MiB (Direct3D 11) and 909 MiB (Vulkan) more than with one level on the 2160p film in a player just opened,
  and up to 322 and 695 MiB more than the figure; one level played on for 8 minutes used the same, but a
  level that came back after about 2 minutes of each step once used more. If memory still runs out,
  Windows usually moves memory to the system first (slower frames, not measured); if a texture cannot be made,
  mpv drops the pass and Denoise turns off for the file: `Noise reduction off · Denoise failed on this GPU`.
* **Temporal at cuts and jumps.** Where a frame does not follow the one shown (a seek, a step back, a new
  file, Temporal turned on while the video plays) the picture is the same as a fresh start from that frame,
  on both renderers; turned off and on again on a paused frame, it shows the picture it showed. After a
  scene cut the first frames are at least as good as the level alone on the evaluation set; on the tuning
  set the level that removes grain reads the first frame after a cut 0.05-0.14 dB below it on HDR video.
  A change of window size was not probed.
* **The file's last frame** has no next frame: there Temporal gains less (+0.01 to +0.52 dB over the
  level alone, about as much as Temporal without the next frame), and at the level that removes grain on
  fast motion 0.004-0.032 dB less than the level alone (tuning set).
* **Direct3D 11 at 2160p and 60 frames a second** stays below real time with every Denoise setting, Temporal
  or not (42-56 frames a second, none dropped; Cost). Fit to this GPU's steps were not re-read for it.
* **Noisy shadows.** On video with much noisier shadows than the rest of the picture, some of the
  shadows' noise stays visible.
* **After a Dolby Vision full enhancement layer** the level that keeps grain was not measured (its golden
  frame `denoise-after` pins its pixels, not its effect). It never combines with Double, which is off
  wherever the full layer is added (`test_double_never_runs_with_the_form_after_the_layer`).
* **First use on Direct3D 11:** off for 10-25 s for a size the first launch did not prepare; Lux Acris
  for the browser prepares sizes beyond 1080p SDR when a video needs them.
* No command-line tool for other players: `denoise.shader_file` and `generate` are the API.

## Code

* Every generated file starts with the hook-interface header: [hook-interface.md](hook-interface.md).
* `luxacris/denoise.py`: `video_format`, `generate`, `shader_file`
  (`denoise-<w>x<h>-<bits>bit-<sub>-<strength>-<sha12>.glsl`; `STRENGTHS`; `AFTER_LAYER`, `SITES` for the
  form after the layer). Vulkan Video's padded frames run too.
* `luxacris/config.py`: `DENOISERS`, `DEFAULT_DENOISER`, `DEFAULT_DENOISE_TEMPORAL`, `denoise_mode`,
  `with_denoiser`, `PIPELINE`.
* `luxacris/player_stages.py`: `_denoise_mode`, `_denoise_label`, `_denoise_value`;
  `luxacris/player_shaders.py`: `_denoise_shader`, `_denoise_status`, `_denoise_job`, `_denoise_waits`;
  `luxacris/app.py`: the settings load; `luxacris/browser_protocol.py`: `PICTURE`, `validate_picture`;
  `luxacris/shader_warmup.py`: `DenoiseClass`, `denoise_class`, `denoise_prewarm`;
  `luxacris/player_ui.py`: the row and page.

## Tests

None of these tests compares the GPU's output with the CPU reference; those figures (Measured
results) come from a separate measurement.

| File | Covers | Needs |
|---|---|---|
| `tests/test_denoise.py` | formats and reasons, the two levels and Temporal (shader texts pinned), the generated shader, pipeline order, protocol, player wiring (off by default, runs first, status, failures, settings, the menu page) | routine |
| `tests/test_config.py`, `tests/test_picture_status.py`, `tests/test_shared_hooks.py` | pipeline order, menu values and pages | routine |
| `tests/test_denoise_warmup.py` | the background preparation; its last test on real Direct3D 11: the picture never stops while Denoise compiles | routine; last test `LUXACRIS_INTEGRATION=1` |
| `tests/test_golden_frames.py` (`denoise`, `denoise-strong`, `denoise-medium-temporal`, `denoise-strong-temporal`, `denoise-after`, `denoise-strong-after`, `chain-odd`) | Denoise's pixels against reference frames, Vulkan and Direct3D 11 ([dev/testing.md](../dev/testing.md#golden-frames)) | `LUXACRIS_INTEGRATION=1` |
| `tests/test_browser_shaders.py`, `tests/test_browser_processing_gpu.py` | the page's Denoise on other sites: its script pinned with the player's passes, both levels on the real GPU | routine; the second `LUXACRIS_INTEGRATION=1` |
| `tests/test_dv_enhancement_layer_mpv.py` | real mpv, Dolby Vision profile 7 samples: MEL runs the planes' form, FEL composed the form after the layer | `LUXACRIS_INTEGRATION=1` |
| `tests/test_denoise_player.py` | real mpv: Denoise runs first, all its passes run, Temporal paused (redraws identical; off and on again, the same picture; after playing and after a step forward not a fresh start's, after a seek and a step back a fresh start's), Compare, failure, padded planes, with Upscale and Double; a GPU decoder's p010 and p012 against software decoding at the same frame (both renderers, three settings) | `LUXACRIS_INTEGRATION=1` |
