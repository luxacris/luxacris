# Dither

Dither reduces the finished picture to the display's bit depth. Its own method
is a GPU error diffusion: a tile-parallel Floyd–Steinberg with a blue-noise
threshold, a vector quantiser that picks a vertex of the colour's red↔cyan simplex by that threshold
(a fixed split of the colour's cube cell; not the split with the lowest expected perceptual error, which
in a CPU model of this error diffusion scores 1.5–3.5 % lower on a colour test scene and the same on texture,
ramps and flats; the shader with that split is not measured), and a pattern that
turns or mirrors with every rendered picture. It is one
`//!HOOK OUTPUT` compute pass, plus a 1×1 calibration pass (does storing the picture in fp16 truncate here? its
texture declares four components, so it is stored in the picture's format also with libplacebo's
`compact_hook_fbos`: [design 11.9](../local-player-design.md#119-vulkan-by-default)). The vertex choice weighs
the channels by BT.709 luma (`dither.BT709`) on every output, an HDR10 one in BT.2020 too. For faster video,
above 60 pictures a second at 10 bits, and on other output depths the player uses
libplacebo's own blue noise instead. The error
diffusion is the `dither` stage of `config.PIPELINE`, always last
(`luxacris/config.py`).

## What ships

**Choices.** Dithering is always on. The choices are `config.DITHERS`
(`luxacris/config.py`):

| Label | Value | Method |
|---|---|---|
| Auto (default) | `auto` | error diffusion for video up to 30 fps on 8-bit output, and on 10-bit output where mpv's output stages are 32-bit float; libplacebo temporal blue noise otherwise |
| Error diffusion | `ed` | error diffusion at the output depth, 8 bits if unknown |
| Blue noise | `temporal` | libplacebo blue noise, a new pattern every frame (`libplacebo-opts=dither_temporal=yes`) |

Static blue noise (`static`, mpv's default) is no choice of the menu: it is what Compare's plain side shows. A
setting, a preset or a video's own choice saved as `static`, and a preset of a file from the Fit to this GPU flow page
that names it (`bns`), read as Blue noise (`config.FOLDED_CHOICES`), with no message; the page reads its own saved
and imported presets the same way.

**Blue noise in the player's build.** libplacebo 0031 has the dither read its matrix at a window coordinate
the draw passes over the rectangle it draws, where upstream reads `gl_FragCoord`: the same coordinate, so the
same pixels, at a lower cost ([Cost](#cost)). A compute pass reads `gl_FragCoord` as before. An mpv without the
patch dithers as upstream does.

**Rule** (`dither.plan`, `luxacris/dither.py`), in order:

1. `static` (Compare's plain side) gives static blue noise.
2. `temporal`, or a session where the error-diffusion shader has failed, gives
   temporal blue noise.
3. A floating-point output (`rgba16hf`, `rgba32f`) gives temporal blue noise,
   even when error diffusion was chosen.
4. `ed` gives error diffusion at the output depth, or 8 bits if the depth is unknown.
5. `auto` gives error diffusion when the picture rate is not above 30.5 fps
   (`FILM_FPS`) and the output is 8-bit, or 10-bit with the output stages in
   32-bit float (below), on SDR, PQ and HLG outputs alike, except:
   * every 10-bit output keeps temporal blue noise while mpv renders more than
     60 pictures a second (`ED10_RENDERS`, with 1 % to spare, `RENDERS_MARGIN`:
     a 60.002 Hz display counts as 60). Under display sync that is the display's
     rate; with the audio clock the picture rate times the playback speed, at
     most the display's rate. Error diffusion runs at every output
     render (see [Cost](#cost)). Under display sync without Motion, Fit
     to this GPU counts the output stages' whole render a new frame pays, at
     every refresh, but not whether one refresh's render fits a refresh
     ("Limits"); on a PQ
     output the pattern turning at every refresh also does better on smooth
     colour above 60 Hz.

   The picture rate is what mpv renders
   after deinterlacing (`PlayerWindow.picture_rate`, the rate Motion and Refresh
   rate use): 1080i25 deinterlaced is 50, a progressive picture marked interlaced
   that Deinterlacing Auto leaves alone is 25. An unknown rate counts as film
   rate. Everything else gets temporal blue noise. A change of the rate (mpv
   starts or stops deinterlacing), of the video sync or of the display's rate
   plans again.

**32-bit output stages.** The OUTPUT hook reads the picture from a 16-bit float
texture, which keeps only about ¼ code of precision above half signal at 10
bits; error diffusion would carry that rounding into its output. mpv builds that
carry libplacebo's `output_fbos_float32` option (`mpv_build.carries`, the
build's `libplacebo-0008` patch) can make the last stages 32-bit float. The
player asks for them (`config.with_output_float32`, in `libplacebo-opts`) only
where the 10-bit error diffusion may run: Error diffusion chosen at 10 bits;
Auto before the first frame, and where its plan would be the 10-bit error
diffusion. When the plan drops the 32-bit stages, the running output returns
to 16-bit float, including while Fit measures the picture.

* libplacebo confirms the option only in logs the player does not read. So Auto
  counts the stages as there once mpv has shown two frames after the option was
  sent (`STAGES_FRAMES`: time-pos and target-params changes; the first may have
  been rendered before) and no refusal followed for 300 ms (`STAGES_SETTLE_MS`).
  Until then it keeps blue noise and says it is checking. A wait counted from
  rendered frames is enough because libplacebo looks for the format in
  `pass_init`, at every render with the option on, and warns at each one that
  finds none: a refusal is in the log by the first render's end. mpv reports
  no render as such: a new position counts as one only while the window can be
  drawn (not minimised, not hidden, not the YouTube player's window hidden over
  the page), where time-pos moves on without a render; the output target
  reported counts always.
* A GPU with no 32-bit float format that can serve as the stages makes
  libplacebo warn (`config.OUTPUT_FLOAT32_REFUSED`). The player then drops the
  option for the session, says so once in the player's notes, and Auto keeps
  blue noise at 10 bits. Error diffusion chosen at 10 bits still runs, on the
  16-bit stages.
* On a build without the option Auto keeps blue noise at 10 bits and says why.

**Output depth** (`dither.output_depth`). The depth is the swapchain
format from mpv's `video-target-params/pixelformat`, capped by the display's
DXGI BitsPerColor. On Direct3D 11 mpv's `dither-depth=auto` comes to that
depth itself; on Vulkan `auto` takes the display's depth without the
swapchain's cap, so there the player passes this depth to mpv
(`dither-depth=<bits>`). A float swapchain has no depth to give: `auto`.

* Direct3D 11 and Vulkan report `rgba8`/`bgra8` or `rgb10a2`/`bgr10a2`. Both
  choose a 10-bit swapchain for SDR too, so the cap matters on an 8-bit desktop.
* OpenGL reports `fbo`: the depth is unknown, so Auto uses blue noise.
* Before the first frame the depth is unknown.

The Output line (in both players: the HDR output page and the I overlay, and the
YouTube player's Advanced stats; `display_integration.DisplayIntegration`) names
the same depth (`picture_status.depth_label`): `8-bit (10-bit swapchain)` on an
8-bit desktop behind `rgb10a2`, the format's depth (`10-bit`, `16-bit float`)
otherwise. Both players re-plan the depth when the monitor is probed again
(`DisplayIntegration.probe`). An 8-bit display was tested only as a simulated one (DXGI
BitsPerColor 8), not on a real 8-bit screen.

**The pattern over time.** The threshold pattern takes the next of its eight orientations with every picture
mpv renders (libplacebo's `frame`, which counts the file's passes, two a render): once a video frame with the
audio clock, every refresh under display sync (a 24 fps film at 120 Hz: five a frame), and on each redraw of a
paused frame. A screenshot is a render of its own, so it shows the next pattern, not the one on screen.

With error diffusion running, mpv is set to `dither=no` and
`dither-depth=<bits>`; otherwise to `dither=fruit` and `dither-depth=auto`, on
Vulkan `dither-depth=<bits>` of the output depth (above); Compare (B) keeps
`auto` (`dither.properties`, `player_shaders`).

**Status** (the menu value's tooltip and the stats line; `dither.plan`):

| Case | Text |
|---|---|
| error diffusion, Auto | `Error diffusion · 8-bit output · 25 fps video` (the rate it used; without it while the rate is unknown) |
| error diffusion, chosen | `Error diffusion · 8-bit`, or `Error diffusion · 8-bit (output depth unknown)` |
| error diffusion, chosen, on an output of another depth (a 6-bit panel) | `libplacebo temporal blue noise · error diffusion not made for 6-bit output` |
| Auto, not film rate | `libplacebo temporal blue noise · 59.94 fps video`, `· 50 fps video (deinterlaced)` |
| error diffusion, Auto, 10-bit | `Error diffusion · 10-bit output · 24 fps video` |
| Auto, 10-bit, no 32-bit output stages | `libplacebo temporal blue noise · 10-bit output · this mpv's build lacks 32-bit output stages`, `· checking the 32-bit output stages`, `· no 32-bit output stages on this GPU` |
| Auto, 10-bit, above 60 renders a second | `libplacebo temporal blue noise · 10-bit output · display sync at 120 Hz`; with the audio clock at a playback speed, `· 75 pictures a second` |
| Auto, another depth | `libplacebo temporal blue noise · 6-bit output` |
| Auto, depth unknown | `libplacebo temporal blue noise · output depth unknown` |
| float output | `libplacebo temporal blue noise · floating-point output` |
| shader failed | `libplacebo temporal blue noise · error diffusion failed on this GPU` |
| file not writable | `libplacebo temporal blue noise · error diffusion unavailable: …` (`luxacris/player_shaders.py`) |
| Compare's plain side | `libplacebo static blue noise` |
| Fit to this GPU's first step `Blue noise in place of error diffusion at 10 bits`, and its candidate step `Blue noise in place of error diffusion` at 8 bits (off as shipped; [design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)) | `libplacebo temporal blue noise · error diffusion too slow on this GPU`; the row reads `Blue noise · too slow on this GPU` |

**Fallbacks.** There is no undithered output: libplacebo's dither is mpv's
baseline. When error diffusion cannot run, temporal blue noise runs and the
status says why.

* A failure that names `LUXACRIS_DITHER` (its textures) or a `luxacris dither` pass sets `dither_failed` for the
  session (`luxacris/player_failures.py`).
* `config.with_dither` refuses an error-diffusion plan without its shader
  (`luxacris/config.py`), so no fallback happens silently.

## Cost

Measured on 13 December 2026 on one Radeon RX 9070 XT at 3840 × 2160.
Both tests used an `rgb10a2` swapchain. The depth below is the number of bits
used to quantise each colour channel. There was no physical 8-bit panel test.
The 8-bit test doubled 1080p SDR to 4K at 120 Hz. The 10-bit test used
2160p PQ with Restore and 32-bit output stages at 60 Hz. Both used the
player’s picture settings on tagged synthetic clips. The tests ran
off-screen with display sync. They measure steady rendering time.

The first two columns of times include calibration and error diffusion.
The last two include every pass on a redraw. Each time is the median of
six visits in alternating order, with a median over each visit.

| Output | API | Previous Dither | Dither now | Speedup | Previous redraw | Redraw now |
|---|---|---:|---:|---:|---:|---:|
| 8 bits | Direct3D 11 | 0.7807 ms | 0.2873 ms | 2.717× | 1.0769 ms | 0.5295 ms |
| 8 bits | Vulkan | 0.7792 ms | 0.2224 ms | 3.503× | 1.0574 ms | 0.4480 ms |
| 10 bits | Direct3D 11 | 1.4043 ms | 0.4391 ms | 3.198× | 1.9814 ms | 0.9388 ms |
| 10 bits | Vulkan | 1.3923 ms | 0.3660 ms | 3.804× | 1.9369 ms | 0.8339 ms |

**Output check.** The previous and current shaders produced identical
16-bit image readbacks in 32 pairs of 4K frames (265,420,800 pixel comparisons).
These included film crops, gradients, random RGB and the code limits at
both depths on both APIs, in all eight orientations. The separate moving
film crops matched too. Each pair compares the two shaders on the same
driver path, separately for Direct3D 11 and Vulkan on that GPU.

With the audio clock the output runs once per video frame. Under display
sync it also runs on redraws. For example, a 24 fps film at 120 Hz pays
for Dither 120 times a second. Decoding and earlier filters have their
own costs, so the speedup here applies to Dither alone.

**Compared with temporal blue noise.** libplacebo can apply it in the
output pass. At 8 bits in the SDR redraws above, the extra time over
dithering off was 0.0364 ms for temporal blue noise and 0.4856 ms for error
diffusion on Direct3D 11, and 0.0188 ms and 0.4113 ms on Vulkan. These
differences include the extra work around the Dither passes.

At 10 bits, switching to error diffusion also changes the
output stages from 16 to 32 bits. Here is the extra GPU time per redraw
at 120 Hz with the same two sources and a 10-bit output for both. These
are means over four runs of each setting.

| Source | API | Blue noise on 16-bit stages | Error diffusion on 32-bit stages | Extra time |
|---|---|---:|---:|---:|
| 1080p SDR | Direct3D 11 | 0.0931 ms | 1.0377 ms | +0.9446 ms |
| 1080p SDR | Vulkan | 0.0673 ms | 0.8840 ms | +0.8167 ms |
| 2160p PQ | Direct3D 11 | 0.0845 ms | 0.9356 ms | +0.8511 ms |
| 2160p PQ | Vulkan | 0.0642 ms | 0.8265 ms | +0.7623 ms |

**Blue noise in the player's build.** Measured on 18 December 2026 on the same RX 9070 XT at 3840 × 2160, on
redraws at 120 Hz under display sync with the player's picture settings: the 8-bit clip doubled from 1080p SDR, the
10-bit one 2160p PQ, both on 16-bit output stages. The time is the extra over dithering off: each run's median of
six rounds of visits in both orders, the mean of two runs on mpv build 20261224 and two on build 20261225
(libplacebo 0031), run in the order 20261224, 20261225, 20261225, 20261224. The range covers every round of both
runs.

| Output | API | Blue noise, build 20261224 | Blue noise, build 20261225 | Range, 20261224 | Range, 20261225 |
|---|---|---:|---:|---:|---:|
| 8 bits | Direct3D 11 | 0.0414 ms | 0.0058 ms | 0.0373–0.0456 ms | 0.0055–0.0062 ms |
| 8 bits | Vulkan | 0.0208 ms | 0.0029 ms | 0.0204–0.0216 ms | 0.0022–0.0033 ms |
| 10 bits | Direct3D 11 | 0.0447 ms | 0.0058 ms | 0.0446–0.0452 ms | 0.0056–0.0061 ms |
| 10 bits | Vulkan | 0.0123 ms | 0.0009 ms | 0.0119–0.0129 ms | 0.0004–0.0011 ms |

Static blue noise, which Compare shows, went from 0.0119–0.0438 ms to 0.0007–0.0034 ms in the same runs. Both
builds wrote the same pixels: off-screen shots of still and turning blue noise at 8 and 10 bits on both APIs, the
picture in the window's corner, at an odd offset, letterboxed and scaled, turned 90 degrees, and enlarged by a polar
scaler (whose output pass is a compute pass), with flat, ramp and film pictures, were equal in 60 of 60 cases.
The player's build is 20261227, which carries 0031 as measured here and the measured HDR peak's smoothing on enlarged
video (`libplacebo-0010-*`, [design 8](../local-player-design.md#8-hdr--dolby-vision-display-output)); its shots equal
20261224's in the same 60 cases.

Auto still uses blue noise above 60 renders a second at 10 bits. Fit to
this GPU still gives up 10-bit error diffusion first if the frame
doesn’t fit. See [Limits](#limits-and-known-gaps).

**How Fit prices the step.** The player measures the two Dither passes on your
GPU. Switching to temporal blue noise also changes the surrounding output
passes. The table shows how much output time that switch saved per millisecond
of Dither on the same RX 9070 XT on 13 December 2026. Both APIs rendered both
clips at both depths. Fresh frames used the audio clock. Redraws used 120 Hz
at 8 bits and 60 Hz at 10 bits. At 10 bits the switch also released the
32-bit output stages.

| Depth | Where Dither ran | Observed saving per ms | Initial estimate |
|---|---|---:|---:|
| 8 bits | Fresh frame | 1.152–1.527 ms | 1.15 ms |
| 8 bits | Redraw | 1.323–1.752 ms | 1.30 ms |
| 10 bits | Fresh frame | 1.394–1.860 ms | 1.35 ms |
| 10 bits | Redraw | 1.871–2.076 ms | 1.85 ms |

Each measurement used four pairs of runs in alternating order. For each
row we left out one pair at a time and rounded the lowest remaining ratio
down to a multiple of 0.05. The replacement still has to draw the picture.
On redraws we also measured the fraction of total time saved, including
manual 10-bit diffusion on 16-bit stages. The smallest fraction rounded
down to 80%. When the charged redraw time is known, Fit sets aside built-in
Sharpen and limits the predicted saving to 80% of the remaining time. Savings can differ on other
hardware or with other output shaders. Fit remeasures the chain after taking
a step. A step it skips gets no such check.

An earlier Direct3D 11 test of libplacebo’s own error diffusion
(`--dither=error-diffusion`, Sierra Lite) measured 10.6 ms per frame on the
RX 9070 XT at 3840 × 2160 with a 120 fps source. That separate run is
historical. All speedups above use the preceding Lux Acris shader as the reference.

**First compile.** GPU preparation includes both depths as background
jobs. If a matching shader has yet to compile, the first picture that
uses it waits for the compiler. These timings exclude that wait.

## Measured against

One GPU (RX 9070 XT), synthetic scenes with an exact float truth: ramps over 2-32 codes, flat
levels and colour fractions, sub-code random texture on a ramp, and a smooth multi-hue field, at an
SDR 8-bit mid level (100) and dark level (16), and at HDR10 (PQ, P3 in BT.2020, 10-bit output). The
metric is spatio-temporal ΔE_ITP (ITU-R BT.2124; 1 is about one just-noticeable difference): the
picture is filtered as the eye sees it in space and over time, each video frame held for 120/fps
refreshes. Lower is better.

madVR 0.92.17 ran at its default settings, with its dither set to ordered (120 fps) or to error
diffusion 2 with coloured noise and a new pattern every frame (24 fps, madVR's ED2). Its output
carries a constant offset (about +0.045 code for ordered, +0.01-0.02 for ED2), which is subtracted
here; that favours madVR. Its 10-bit rows apply its captured error field at 10-bit steps; they are
not native 10-bit captures.

**120 fps: Auto against madVR ordered.** At this rate Auto picks libplacebo's temporal blue noise,
not the plugin's error diffusion, so these rows are libplacebo's dither as Auto chooses it:

| Setup | Scenes | Auto (libplacebo temporal) | madVR ordered |
|---|---|---|---|
| SDR 8-bit mid | texture / ramps / colour / flats | 0.0213 / 0.0102 / 0.0097 / 0.0098 | 0.0508 / 0.0285 / 0.0258 / 0.0268 |
| SDR 8-bit dark | texture / ramps / colour | 0.0575 / 0.0314 / 0.0299 | 0.1321 / 0.0731 / 0.0672 |
| HDR10, 10-bit | texture / ramps / colour | 0.0117 / 0.0057 / 0.0062 | 0.0278 / 0.0159 / 0.0164 |

Auto is 2.2-2.8× lower in every row.

**24 fps: Auto against madVR ED2.** Auto runs the error diffusion on 8-bit output; the 10-bit row is
libplacebo's temporal blue noise, which Auto uses on 10-bit output without 32-bit output stages (with
them, the error diffusion: 0.0116 / 0.0105 / 0.0114, below):

| Setup | Scenes | Auto | madVR ED2 |
|---|---|---|---|
| SDR 8-bit mid (error diffusion) | texture / ramps / colour / flats | 0.0174 / 0.0221 / 0.0179 / 0.0271 | 0.0200 / 0.0274 / 0.0218 / 0.0302 |
| SDR 8-bit dark (error diffusion) | texture / ramps / colour | 0.0481 / 0.0446 / 0.0452 | 0.0543 / 0.0707 / 0.0575 |
| HDR10, 10-bit (libplacebo temporal) | texture / ramps / colour | 0.0224 / 0.0106 / 0.0116 | 0.0120 / 0.0161 / 0.0138 |

Those rows hold one pattern a video frame, as the audio clock renders. Under display sync the pattern turns
with every refresh, and the same model gives, SDR 8-bit mid texture / ramps / colour / flats, 0.0114 / 0.0181 /
0.0124 / 0.0245, and dark texture / ramps / colour 0.0340 / 0.0310 / 0.0317 (a still picture at 120 Hz).

**10 bits on the 32-bit output stages: error diffusion against libplacebo's temporal blue noise.**
The same model, the error diffusion's input exact as on those stages (the GPU output equals the model
within 0.0001):

| Setup | Scenes | 24 fps: blue noise / error diffusion | display sync, 120 Hz | display sync, 60 Hz |
|---|---|---|---|---|
| HDR10, 10-bit | texture / ramps / colour | 0.0224 / 0.0106 / 0.0116 → 0.0116 / 0.0105 / 0.0114 | 0.0117 / 0.0056 / 0.0062 → 0.0071 / 0.0058 / 0.0068 | 0.0160 / 0.0076 / 0.0083 → 0.0088 / 0.0077 / 0.0086 |
| SDR on a 10-bit output, mid (400 of 1023) | texture / ramps / colour / flats | 0.0103 / 0.0049 / 0.0046 / 0.0046 → 0.0042 / 0.0038 / 0.0040 / 0.0036 | 0.0053 / 0.0026 / 0.0024 / 0.0024 → 0.0026 / 0.0021 / 0.0023 / 0.0019 | 0.0073 / 0.0035 / 0.0033 / 0.0033 → 0.0032 / 0.0027 / 0.0030 / 0.0026 |
| SDR on a 10-bit output, dark (64) | texture / ramps / colour | 0.0268 / 0.0126 / 0.0121 → 0.0110 / 0.0099 / 0.0105 | 0.0140 / 0.0068 / 0.0065 → 0.0069 / 0.0056 / 0.0063 | 0.0191 / 0.0091 / 0.0087 → 0.0084 / 0.0073 / 0.0079 |
| HLG output, 10-bit, reference white (767) | texture / ramps / colour | 0.0143 / 0.0068 / 0.0069 → 0.0066 / 0.0060 / 0.0064 | 0.0074 / 0.0036 / 0.0037 → 0.0041 / 0.0033 / 0.0038 | 0.0102 / 0.0049 / 0.0049 → 0.0051 / 0.0044 / 0.0049 |

HLG video on a PQ output gives the HDR10 rows. The HLG output row is a 1000-nit HLG display at reference
white; at 5 nits (code 198) and at 810 nits (990) the error diffusion stands as well. It halves the error on
fine texture and is lower or within 0.0005 everywhere, except PQ colour under display sync above 75 Hz: +0.0006
from 90 Hz at the darkest of the three PQ levels measured (5 nits), from 120 Hz at the other two, up to +0.0008 at
144 Hz. On the HLG output it stays within 0.0005 at 120 Hz too (colour +0.0002 at most). Auto keeps blue noise on
every 10-bit output above 60 renders a second (for the cost too: "Rule").

**Where it is behind:**

* HDR10 texture at 24 fps where Auto keeps libplacebo's dither (an mpv without 32-bit output
  stages): 0.0224 against madVR ED2's 0.0120. With the 32-bit stages the error diffusion gives
  0.0116 ("Limits").
* Against mpv's default (libplacebo static blue noise), SDR 8-bit mid, texture / ramps / colour /
  flats 0.0519 / 0.0243 / 0.0233 / 0.0233: the error diffusion at 24 fps is 3× lower on texture,
  lower on ramps and colour, and higher on flats (0.0271).
* libplacebo's temporal blue noise at 24 fps beats the shipped error diffusion on ramps (0.0192
  against 0.0221) and flats (0.0183 against 0.0271); Auto still uses error diffusion at 24 fps on
  8-bit output for its texture.

**Cost**, by displaced work (a steady compute load in another process; the throughput each renderer
takes from it, paired against dither off; the same 640×360 → 3840×2160 120 fps clip): madVR ordered
+0.70 ms per frame and ED2 +0.97 ms (ranges 0.4-1.7 ms: the method is noisy here); libplacebo's
temporal blue noise about 0; the error diffusion +0.8-1.5 ms (measured on an earlier tile size, one clean cycle). The earlier error diffusion cost about what ED2 did, within the method’s noise. Under that
load madVR kept 92-107 fps with ordered and 57-72 fps with ED2 (of 120); mpv kept 120 fps with no
drops in every mode. See [Cost](#cost) for the current shader’s pass timings.

madVR was not measured on real films.

Not measured against: neural dithering; mpv's `ordered` dither and libplacebo's error diffusion for
quality. HLG only on a 1000-nit display (its curve changes with the
display's peak).

## Limits and known gaps

* **10-bit output.** Auto runs the error diffusion at 10 bits only on an mpv
  build with 32-bit output stages, and not above 60 renders a second
  ("Rule"). Elsewhere 10-bit output gets
  libplacebo's fused dither, which on HDR fine texture at 24 fps loses to
  madVR's error diffusion. The generator writes only 8- and 10-bit shaders.
* **HDR desktop.** With Windows HDR on, the swapchain is 10-bit even for SDR
  video, so Auto's 10-bit rule applies to SDR video too.
* **OpenGL** reports no depth. Error diffusion can be chosen explicitly there,
  and then assumes 8 bits.
* **Cost and precision.** The timings cover Direct3D 11 and Vulkan on one GPU; blue noise's lower cost
  in the player's build is not measured on a second GPU.
  Floating-point evaluation at a rounding boundary can differ across drivers.
  The error then affects later pixels in the same tile.
* **Fit to this GPU** ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers))
  takes the error diffusion at 10 bits off first, before Chroma, where the frame
  does not fit (`dither10`). With the audio clock the new frame pays for Dither.
  Under display sync the output stages run at every refresh. When the refreshes
  count against the frame, their number depends on playback speed (1.5 renders
  per frame at 40 fps on 60 Hz). Under the lead, the new frame pays for one
  output render. When the frame ahead sets the budget, every refresh already has
  its time reserved. A cheaper refresh helps only to the extent that it gives
  the new frame more time. Frames shown for a single refresh pay for one render.
  Fit uses the [measured savings](#cost) for the fresh and redraw portions
  of Dither separately. With Motion, it uses the fresh estimate for the
  single Dither charge. The Motion budget (`motion_budget`) already includes
  the output stages at every refresh.
  Without Motion the same output render includes Dither at either depth, Room and
  Sharpen at Output, your Output shaders and libplacebo's own passes. Dither's
  Auto setting limits 10-bit error diffusion to 60 renders a second. The step keeps the chain's cache
  key (the key holds Dither as it runs without the step). At 8 bits the step
  `Blue noise in place of error diffusion` stays a candidate, off as shipped.
* **After Sharpen or Motion.** Where the error diffusion runs at 10 bits, their
  OUTPUT hooks run on the 32-bit stages too; that combination has no
  measurement or golden frame.

## Code

* Every generated file starts with the hook-interface header (plugin, interface version, hooks, options): [hook-interface.md](hook-interface.md).
* `luxacris/dither.py`:
  * `plan`, `output_depth`, `format_depth`, `float_format` and `properties`;
  * `generate` and `shader_file`, which writes
    `dither-ed-<bits>bit-<sha12>.glsl`; their `phase` fixes the pattern at one orientation (the tests' golden
    frames; the player never sets it).
* `luxacris/config.py`: `with_output_float32` (the 32-bit output stages in
  `libplacebo-opts`), `OUTPUT_FLOAT32_PATCH`, `OUTPUT_FLOAT32_REFUSED`.
* `luxacris/player_shaders.py`: `_output_stages`, `_output_float32_wanted`, `_renders`, and the check
  after the first frames (`_stages_rendered`, `_stages_settled`, `_output_float32_refused`).
* `luxacris/shader_warmup.py`: Dither's 10-bit warm-up job asks for the 32-bit stages where the
  player does, and not after the player found them refused.
* `luxacris/shaders/luxacris-bluenoise128.r16`: the 128×128 void-and-cluster threshold
  mask (`MASK`). `package_check` requires it.
* Two 28 × 248 tiles with a 4-pixel halo share a 64-thread workgroup
  (`TILE`, `HALO`, `STACK`). Each thread fetches two input pixels at a time
  and diffuses the first pixel’s error before quantising the second. It
  reads one new error from the preceding row at each step and retains the
  previous two. The errors stay in floating point. Only finished integer
  RGB codes are packed into a shared buffer for writes in 8 × 4 rectangles.
  The write schedule depends on the 28 rows, 248 columns and four-pixel
  halo. When `(step & 7) == 2`, the 16 slots hold the rectangle’s pixels
  from steps `step − 14` through `step − 1`. Changing the tile or halo
  requires checking the write positions and the lifetime of those slots.
  The BT.709 vertex order is known, so the shader can test the threshold
  directly against the three colour boundaries.
* There is no command-line tool for other players.

## Tests

| File | Covers | Needs |
|---|---|---|
| `tests/test_dither.py` | depth parsing and the display cap, Auto rules (10 bits: the output stages, SDR, PQ and HLG outputs alike, the renders a second under display sync and at a playback speed, the margin), float output, mpv properties, the 32-bit stages asked for only where the 10-bit error diffusion may run and checked on frames rendered after they were asked for, a refusal, Fit's first step, a build without them, last place in the chain, mask, generated shader text, content-hashed file | routine |
| `tests/test_mpv_patches_mpv.py` (`test_dither_at_10_bits_reads_the_exact_picture_on_32_bit_output_stages`) | real mpv: the 10-bit error diffusion reads the exact picture with the 32-bit stages and a rounded one without them, Vulkan and Direct3D 11; a build without the option refuses it | `LUXACRIS_INTEGRATION=1` |
| `tests/test_no_silent_fallbacks.py` | an unwritable error-diffusion shader says so | routine |
| `tests/test_presets.py` (`test_a_saved_static_blue_noise_reads_as_blue_noise`, `test_an_import_keeps_the_players_rules_and_ladder_where_the_file_has_none_and_says_what_it_replaced`), `tests/test_local_film.py` (`test_a_videos_own_text_choice_is_kept_by_its_key`), `tests/test_fit_flow_page.py` | a setting, a preset, a video's own choice and a flow page file saved as static blue noise read as Blue noise, with no message; the flow page reads it so too | routine |
| `tests/test_dither_player.py` | real mpv: dithering follows the swapchain and runs on the GPU (at 10 bits, Auto's error diffusion on the 32-bit stages where the build has them); a simulated 8-bit display (DXGI BitsPerColor 8) gives error diffusion at 8 bits and an Output line naming 8-bit, on Vulkan and Direct3D 11 | `LUXACRIS_INTEGRATION=1` |
| `tests/test_picture_status.py`, `tests/test_tone_mapping.py` | the Output line's depth in both players, and after a monitor re-probe | routine |
| `tests/test_output_sizes_mpv.py` | error diffusion at wide, ultrawide and odd output sizes with the whole chain (two sizes per API; all 30 cases with `LUXACRIS_RELEASE_TESTS=1`) | `LUXACRIS_INTEGRATION=1` |
| `tests/test_golden_frames.py` (`dither`, `dither-10bit`; `chain-odd`, `chain-pq-dither`) | golden frames against stored references, Vulkan and Direct3D 11 (the list and how they are measured: [dev/testing.md](../dev/testing.md#golden-frames)): error diffusion to 8 bits, and to 10 bits (also in the PQ chain) taken as a 16-bit picture so its codes survive, the pattern at one orientation; at it, one picture over three starts; as shipped, a new one with every render | `LUXACRIS_INTEGRATION=1` (Vulkan `dither` and `chain-odd` in the tier; the rest release) |
