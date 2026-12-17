# Motion

Motion adds pictures between the video's frames when the display is faster than the video, so
motion looks smoother than when each frame is simply held; where the video's frames come faster than the
display's refreshes, it uses every frame below 2 frames a refresh and, short of whole ratios, evens the movement
out below 4, with some frames not shown. It is a generated GPU shader for mpv (gpu-next), on any GPU and on
both Direct3D 11 and Vulkan (frames faster than the refreshes: the player's own mpv build). It is the `motion` stage of
`config.PIPELINE` (`luxacris/config.py`): after Downscale, before Dither, so
it works on the picture at the output size; Sharpen runs before it where Sharpen's stage is `CONVERTED`, else
after it ([sharpen.md](sharpen.md), "Its stage").

Its method is not described. Licence: `GPL-3.0-only` (the README's "Licence").

## What ships

**Modes.** Both players follow Auto where nothing is saved. In the YouTube page, Auto gives Remove judder
when frames would show for uneven times at the current display rate and playback speed. At 60 Hz this includes
24, 25 and 50 fps. At 120 Hz, 24 fps is already even. Either player's own window also checks whether Match has a usable
mode at the video's rate or a whole multiple. A saved choice, including Off, stays in effect.
See [design 11.17](../local-player-design.md#1117-motion-frame-rate-interpolation), Default.

| Mode | Effect |
|---|---|
| Off | No shader: mpv's picture, bit for bit. |
| Remove judder | Every frame is on screen for the same time (24 fps on a 60 Hz display no longer alternates 3 and 2 refreshes). The film look stays: there is no extra smoothness. Saved as `even`. |
| Partial | Smoother, part of the way. |
| Smooth | Fully smooth: at the display's own rate, a new picture on every refresh. |

The choice is in the Post-processing panel (row Motion, after Rescale), the in-player settings
menu (page Motion) and the browser extension's menu, in both players. In the menus Motion is a switch
(its Off) with the modes on its page: off, the page keeps the mode last in effect ticked (saved as
`motionMode`; Remove judder until one is chosen), and turning the switch on puts it back. A mode that cannot help for
the video playing is greyed there, with the reason as its tip: Remove judder where every frame already
shows for the same time (24p on 120 Hz), Partial and Smooth where the display has no step for the video
(below).

**Pictures per second** (Partial and Smooth; `luxacris.motion_rate`). Partial and Smooth show a new
picture every 1, 2, 3… refreshes: the steps divide the display's rate and are at least 1.5 times the
video's (`motion_rate.MIN_RATIO`), since a smaller step adds little over Off. The video's rate is its
frames a second times the playback speed (24p at 1.25× is 30 fps), and the steps follow a speed change at
once. On 120 Hz, at 1×:

| Video | Steps |
|---|---|
| 23.976, 24 and 25 fps | 120, 60, 40 fps |
| 29.97 and 30 fps | 120, 60 fps |
| 50, 59.94 and 60 fps | 120 fps |

On 60 Hz, 23.976p to 30p get 60 fps; 50p and faster get none. Each step is labelled with its ratio to
the video (`60 fps · 2.5×`). The Motion page's slider Pictures per second (shown while Partial or Smooth is
chosen) has the steps for this video. The choice is saved as a cap (`motionRate`, the rate of
the step picked, the highest one too; with none saved each video takes its highest step): each video takes
the highest step at or below the cap, and where the cap is below a video's lowest step Motion is off for that
video and says so (`Off · capped at 60 fps, below this video's lowest step (120 fps)`). The cap belongs to
the player, not to a preset. A step below the display's rate shows each picture for whole refreshes, so
nothing is uneven; where each frame takes a whole number of refreshes that the step divides (30p on 120 Hz
at 60 fps), the pictures fall at the same places in every frame (`tests/test_motion_mpv.py`). A lower step takes less of the
GPU (measured). At the display's own rate the shader is the single-step one, pass for
pass (`tests/test_motion.py`).

**Frames faster than the refreshes** (`motion.FASTER`, `player_motion.motion_offered`). Where a video comes
at more than 1 and less than 2 frames a refresh (150 fps on 120 Hz, 60p at 1.25× on 60 Hz, 24p at 6× on
120 Hz), mpv shows one frame a refresh and skips the rest, so movement goes on by one frame on some refreshes
and by two on others. There Partial and Smooth show one picture a refresh, every frame used, and the
movement goes on by the same amount every refresh (`Smooth · every frame used`). Partial and Smooth are the
same there (Partial's look is that of a slower video); Remove judder is not needed. The Pictures per
second slider has the display's rate alone (`120 fps · 0.8×`); a cap below it turns Motion off as for any
video (`Off · capped at 60 fps, …`).

- **Two forms.** The full form where it fits this GPU, a lighter one elsewhere (`motion.FULL`,
  `motion.LIGHTER`), both on Direct3D 11 and Vulkan. The line both are judged against: the whole frame's
  mean render at or under 0.85 of a refresh (`player_motion.FASTER_LINE`, 7.1 ms at 120 Hz). At a file's
  start Fit to this GPU's cache decides (Auto): the full form where its whole frame measured before on this
  GPU is at or under the line, else the lighter one; without an entry the full form up to 1920×1080 output and
  the lighter one above (`FULL_UP_TO`). While it plays, Fit's readings (two in a row over the line, written to
  the cache) step the full form to the lighter one for the rest of the file at that size and rate; over the line
  the lighter one stays, and Fit's own steps for the other stages judge it against a refresh. Motion's own
  too-slow rule (below: late frames) steps the full form to the lighter one and the lighter one to off; the
  lighter one found too slow (once the check below finds the shortfall Motion's) is kept in Fit's cache (Auto,
  by size, display and video rate), and once two
  separate plays within 7 days found it so, the next file there starts with Motion off and frames skipped, said
  in the Playback log (one play under a load beside the player is not lasting; nothing is kept while Fit tries
  a step). Readings
  within two readings' samples of mpv saying a shader held the render (`Spent … ms translating HLSL to DXBC`)
  take no step, and neither do Fit's own steps for the other stages: measured on Direct3D 11 during a resize,
  148.8 ms a refresh against 6.1. The player reads mpv's warnings only, and libplacebo warns for a shader over
  1 s: a shorter one (10 ms to 1 s) counts in the reading (500 ms adds about 2 ms to a reading's mean of 256
  renders) and can step the full form down for the file. Readings over the line count at one size and rate only. A speed or rate
  change judges again. The lighter form says so (`Smooth · every frame used, lighter for this GPU`); where
  neither fits, Motion says so (`Smooth · frames skipped: faster than this GPU`, the row and the line) and mpv
  skips frames as without Motion.
- **Whole ratios** (2, 3 frames a refresh) keep mpv's skipping: it is already even (`Not needed · the display
  is not faster than the video`).
- **Between 2 and 4 frames a refresh,** short of a whole ratio (`motion.OVER`: 300 fps on 120 Hz, 60p at 2.5×
  on 60 Hz): the lighter form alone (`motion.OVER2` up to 3 frames a refresh, `motion.OVER3` up to 4), with the
  same steps (too slow: `Smooth · frames skipped: faster than this GPU`; Fit to this GPU does not choose a form
  there). Not every frame is used there, so some frames are
  never shown (one in every two refreshes at 2.5 frames a refresh, one or two a refresh at 3.5), and the status says
  so (`Smooth · evened out, some frames not shown`, `player_motion.OVER_SHOWN`). On a hardware decoder with a fixed
  pool of surfaces (Direct3D 11's own, `d3d11va`; not a copy-back decoder, nor Vulkan Video) the player makes the
  pool larger the first time it is needed (`hwdec-extra-frames` 8 or 10, against mpv's 6;
  `player_motion.POOL`): between 2 and 4 frames a refresh, and between 1 and 2
  behind a stage that reads the next frame itself (Denoise's Temporal, a shader of your own). mpv starts decoding
  again once, and the Playback log says so (`Motion: the hardware decoder keeps 8 frames beyond its own for the
  frames ahead …`). The setting stays for the files after, and is set again in a new mpv process.
- **Above 4 frames a refresh,** short of a whole ratio: mpv's skipping, with its status (`Off · frames
  skipped`; the line `Off · frames skipped: more than 4 frames a refresh`; Partial and Smooth greyed with
  `more than 4 frames a refresh`).
- **Every frame as the chain renders it.** The frames mpv skips reach Motion as the chain renders them up to
  Motion's stage: through Denoise, Restore, Deband, Chroma, Double, Upscale, Downscale, shaders of your own and
  mpv's debanding, at any size of the picture, for HDR video and on an HDR output, deinterlaced, turned by 180°,
  cropped, zoomed, and in any format mpv decodes (`mpv_build.MARKS`, `libplacebo-0021`). The player's default
  chain keeps the forms on. Where a stage before Motion reads frames after the picture itself (Denoise's
  Temporal, a shader of your own that binds `NEXT_LUMA` …), its frames ahead and Motion's together may come to at
  most 3 (`player_motion.MOST_AHEAD`): over that, Motion is off there and names the stages (`Off · frames
  skipped: not with Denoise yet`, several joined with "and"); Motion's own count is
  `player_motion.FORM_AHEAD`.
- **Needs the player's own mpv build.** With another mpv, Motion is off there and says why
  (`Off · frames skipped: this mpv build does not pass every frame to Motion`). Off too for a video turned by 90°
  or 270° (`not for a video turned by 90° yet`: no frame ahead is rendered for it) and above 3840×2160 between 2
  and 4 frames a refresh. Nothing takes Motion's place in any of them (off means off).

**Camera cuts.** At a cut Motion makes no picture between the two shots: the old shot's last frame
stays on screen until the new shot's first frame is due, then the new shot starts, as a player
without Motion shows it. Inside each shot Motion works as everywhere else. A fade or a dissolve is
not a cut: Motion keeps adding pictures through it (Camera cuts, below). Repeated frames (held-frame
animation, still shots) are held, never mixed.

**Held frames.** Moving film is not taken for held-frame animation: grainy, slow or unevenly
moving film keeps its pictures between frames at every output size, at Smooth and Partial and at Remove
judder (measured with 25 fps film on a 120 Hz display; not at 60 Hz), and so does film right after a
start, a seek or a cut into a shot that starts slowly. What remains: single held frames (1 to 5 in
20-25 s of film) and the first two frames at a seek; at Remove judder that hold also took the last
frame before the jump in 8 of 12 seek runs (3 frames in a row). For the first 1.5 s after a start, a
seek, switching Motion on, a dropped frame or a step back, Motion holds no frame of held-frame animation
either: there it adds pictures between the drawings until it holds them again (Held frames, below).

**Display rate.** Motion uses the rate the display runs at, followed when it changes while a player runs (the
desktop's rate changed in Windows' settings or by another program, a move to another monitor). In both players the
Auto answer, Motion's steps and the choices on its page follow the new rate within about two seconds. Where the mode the player switched to
is changed outside it (another program, Windows' settings), the display is left at that mode and its steps
divide that rate (the Motion page says so); the player switches it no more until the Refresh rate choice
changes. Both players use these rules in their own fullscreen windows. While windowed or playing in the YouTube page, the display keeps its rate.

- Partial and Smooth run the display at its highest mode while they are on, whatever Match the display to
  the video is and whatever it switched to; their steps (and the Motion page's greying) divide that mode
  from the start, before any Motion mode is on. Remove judder runs it at a whole multiple of the video's
  rate where Match is off (the rate it runs at when that is one, else the highest, an exact multiple before
  a near one), and takes Match's mode where Match is on; there Remove judder has nothing left to do. Where
  Remove judder stands in for Partial or Smooth (every step too slow, below), the display goes to that
  whole multiple too (25p: 100 Hz), not to the highest mode.
- Picking the mode is the consent: a one-line notice says so (`Refresh rate 120 Hz for Motion · 60 Hz again
  when Motion is off`). The display comes back when Motion is off for any reason: its mode, Compare, a cap
  below the video's steps, too slow on this GPU, a failure, a linear-light output, an output size it does
  not support, still frames, or a shader that could not be written.
- The mode is picked at a file's start for the video's rate at the speed the file starts at (the saved
  speed), Match's too (24p at a saved 1.25× takes a 30 Hz mode). A speed change during play never switches
  the display (each switch blanks the TV for seconds): it keeps its mode, and while the video's rate at the
  current speed is above the display's, the Refresh rate page and row say frames are skipped (`Frames
  skipped: 30 fps on a 24 Hz display`, `On · frames skipped`), at a file's start too. A rate with no mode
  is named with the rate it came from (`No 26.4 fps mode on this display (24 fps at 1.1×)`). Where the rate
  reaches the display's, Motion is off with its reason (`Not needed · the display is not faster than the
  video`); above it, below 2 frames a refresh, Partial and Smooth use every frame (above), and the page and
  row no longer say frames are skipped while they do.
- **At Match's mode, with Motion off or on Remove judder** (Even motion at faster speeds, on the Refresh rate page,
  on by default): while Match the display to the video holds the display at the video's mode (switched for it, or
  the display already at it, in full screen) and a faster speed puts the video's rate above the display's, the forms
  for frames faster than the refreshes run at that mode (24p on 24 Hz above 1× and short of 2×: the full or the
  lighter form; above 2×, short of 4×: `motion.OVER2`, `motion.OVER3`), one picture a refresh, every frame used
  below 2 frames a refresh (`Every frame used`) and above it with some frames not shown (`Evened out, some frames
  not shown`), and the display keeps its mode. Back at the display's rate or below they stop. Whole ratios (2×, 3×,
  4× on the matched mode) and more than 4 frames a refresh keep mpv's skipping, as above. Their rules are those
  above: the cases they cannot run in (stages before Motion that read too many frames ahead, a video turned by 90°,
  a picture above 3840×2160 at over 2 frames a refresh, the mpv build) leave Motion off with the reason (`Off ·
  frames skipped: not with Denoise yet`) and the Refresh rate page and row keep saying frames are skipped; Fit to
  this GPU judges them at this display rate (its line: 0.85 of a 24 Hz refresh, 35.4 ms); the sound and subtitles
  are delayed by Motion's own delay while they run; Pictures per second's cap (Partial's and Smooth's) does not
  apply. The player's default chain (Chroma, Deband) keeps the forms on there too. Partial and Smooth keep their own
  rule (the display's highest mode); the switch off, or Match off, frames are skipped as before.

It is built for displays up to at least 144 Hz; it is measured at 60 and 120 Hz, not at 144 Hz.

**Sound and subtitles.** While Motion runs, the players delay sound and subtitles by Motion's own
delay (`motion.lag`), so they stay in step with the picture. At a step below the display's rate (Partial
and Smooth) they are delayed by half a picture's hold more, (n − 1) / 2 refreshes for a picture every n
refreshes (`player_motion.motion_lag`): on 120 Hz 4.2 ms at 60 pictures a second and 8.3 ms at 40, the time
those pictures reach the screen later than at 120 (measured, below). In the local player this comes on top of
the viewer's own audio delay, which the I overlay keeps showing alone. Whether a viewer notices the
difference was not tested. On Vulkan the sound, not the subtitles, also waits the 3 refreshes each picture
takes to be shown under display sync, 25 ms at 120 Hz (the local player's design, 10.5).

**Sync.** While Motion has pictures to add, the player sets `video-sync=display-resample`, or
`display-vdrop` while the sound is bitstreamed; otherwise the viewer's own choice comes back. The local
player's Sync row reads `On · for Motion`. When mpv reports display sync inactive, Motion is off
(`Off · display sync not active`) until it is active again; replies in the first 1.5 s after a change
are ignored.

**A GPU that cannot keep up.** Once a second the player reads mpv's display-rate estimate (`estimated-display-fps`,
a mean over 1000 refreshes), its late-frame count (`vo-delayed-frame-count`) and the refreshes it paces a frame for
(`vsync-ratio`). When at 8 reads in a row the estimate is below 0.9 × the display rate, and the late count rose or
mpv paced the frames by that estimate (`vsync-ratio` × the video's rate × the speed within 5 % of it: once its
recent refreshes are steady, mpv paces frames by its own estimate and no longer counts them late), Partial and
Smooth take their next step down (`Smooth · 60 fps (120 fps too slow on this GPU)`), then Remove judder in their
place (`Remove judder (Smooth too slow on this GPU)`, `Not needed (…)` where it has nothing to do), and Remove
judder turns off (`Off · too slow on this GPU`), for that output size, mode and display rate until the file
changes (the rate the steps divide: in either player's own fullscreen window the highest mode, whatever the display runs at
meanwhile; not per speed); the log says what mpv showed and what comes next. The Pictures per second slider greys
the steps found too slow and skips them. After any change the reads count only once 1000 of the display's
refreshes and 1.5 s have passed. A short stall does not step Motion down (Limits). Where the frames come faster
than the refreshes, the same reads step the full form to the lighter one, then off (above).
Where a step leaves Motion off (Remove judder off, or frames skipped), mpv is read on, with display sync kept from
the step on for the reads (mpv's count of the refreshes it shows stands still without it; the Sync row reads `On ·
for Motion` meanwhile, and the viewer's own Sync comes back once they end): once 1.5 s and 1000 refreshes at the
share mpv showed before the step have passed (sooner, mpv's mean still holds Motion's own; at least 0.25 × the
display rate: 34.8 s at most at 120 Hz), the median of 3 reads must reach 0.9 × the display rate, or 0.05 × it more
than the reads that made the first step there. Reads while Compare is on do not count, and the wait starts again.
Else the shortfall is there without Motion: every step at that output size, mode, rate and speed is undone, the log
says so (`Motion: mpv showed 55.2 of 120 refreshes a second with Smooth and 56.4 with Motion off at 3840x2160: the
shortfall is there without Motion, Smooth again`), and until the file changes the rule there counts only reads below
0.9 × what mpv showed with Motion off. A step at that line is Motion's own: it stays without reads after it, so the
steps never come and go. A change of size, mode, rate or speed during the reads ends them; the step stays and its
entry in Fit's cache is written.
Fit to this GPU lowers Partial's and Smooth's step first too: where the whole frame is over its budget, the
next lower step at or above 36 fps (on 120 Hz: 120, 60, 40), said the same way, before it steps any other
plugin down (design 11.20, "Motion's rate first").

**Status** (the Motion row, the menu page and the I overlay's `Motion:` line):

| Case | Row | Line |
|---|---|---|
| running (Partial, Smooth) | `Smooth · 60 fps` | `Smooth · 60 fps · 2.5× · 23.976 fps on 120 Hz` |
| running (Remove judder) | `Remove judder` | `Remove judder · 23.976 fps on 60 Hz` |
| frames faster than the refreshes | `Smooth · every frame used` | `Smooth · every frame used · 150 fps on 120 Hz` |
| the same, the lighter form | `Smooth · every frame used, lighter for this GPU` | `Smooth · every frame used, lighter for this GPU · 150 fps on 120 Hz` |
| between 2 and 4 frames a refresh (not whole) | `Smooth · evened out, some frames not shown` | `Smooth · evened out, some frames not shown · 300 fps on 120 Hz` |
| the same, neither form fits | `Smooth · frames skipped: faster than this GPU` | the same |
| at Match's mode, Motion off or Remove judder (Even motion at faster speeds) | `Every frame used` (`Every frame used, lighter for this GPU`; above 2 frames a refresh: `Evened out, some frames not shown`) | `Every frame used · 36 fps on 24 Hz` |
| the same, cannot run there | `Off · frames skipped` | `Off · frames skipped: not with Denoise yet`, `Off · frames skipped: not for a video turned by 90° yet` (the reasons above; `Off · frames skipped: faster than this GPU`) |
| above 4 frames a refresh (not whole) | `Off · frames skipped` | `Off · frames skipped: more than 4 frames a refresh` |
| frames faster, not for this video or mpv | `Off · frames skipped` | `Off · frames skipped: ` and the reason (above) |
| a step or the mode stepped down | `Smooth · 60 fps (120 fps too slow on this GPU)` | the line, then ` (120 fps too slow on this GPU)` |
| display not faster than the video | `Not needed` | `Not needed · the display is not faster than the video` |
| no step for Partial or Smooth (50p on 60 Hz) | `Not needed` | `Not needed · the display is not 1.5 times the video's rate` |
| Remove judder at a whole multiple (24 → 120 Hz) | `Not needed` | `Not needed · every frame is already shown for the same time` |
| the cap below the video's lowest step | `Off · capped at 60 fps` | `Off · capped at 60 fps, below this video's lowest step (120 fps)` |
| mpv not syncing to the display | `Off · display sync not active` | as row |
| display or video rate unknown | `Off · display rate unknown`, `Off · video rate unknown` | as row |
| slower than 2 frames per second | `Off · still frames` | as row |
| linear-light output | `Off · linear-light output` | as row |
| output size outside 16×16 to 7680×4320 | `Off · output size not supported` | as row |
| shader failed | `Off · failed on this GPU` | `Off · Motion failed on this GPU` |
| mpv ran no Motion pass at the output size | `Off · did not run` | `Off · did not run at the output size` |
| the GPU cannot keep up at this size | `Off · too slow on this GPU` | `Off · too slow on this GPU at this size` |
| file not writable | `Off · shader could not be written` | with the error |
| size not known yet | `Off · …` | `Off · waiting for the picture size` |

Deinterlaced video: Motion works at the rate mpv renders, one frame per field (true 1080i29.97 reads
`Smooth · 59.94 fps on 120 Hz`).

**Off means off.** Off and Compare (B) load no Motion shader and restore the viewer's sync and
delays. A failure naming Motion's passes (`luxacris motion`, `MOTION_*`; `plugin_shaders.SHADER_NAMES`) turns
it off for the rest of the file (`motion_failed`, reset per file); nothing takes its place. A
seek starts it afresh; a pause shows mpv's frame.

## Measured against

**Metric and sets.** Luma PSNR in dB: frames are dropped from real footage, rebuilt, and scored against
the dropped ones. Every score in this section is 8-bit luma at 1920×1080 (PQ material on its PQ code
values); there is no 10- or 12-bit quality score. Two sets of real footage: 39 segments of films and
anime with every other frame dropped (×2, 1 883 rebuilt frames), and 26 cases from open 60 and 120 fps
test clips (×2 from 60 and 120 fps; ×5 from the 120 fps clip, which is 24 fps on 120 Hz). Neither set
is kept apart from tuning: the film and anime set chose Motion's settings, and there is no frozen
quality split. Motion is scored through its CPU reference, which the GPU shader matches (Measured). The
pairs at cuts were not scored with the current cut handling (pictures inside a shot are the same bit for bit),
nor with the current held-frame rule (Held frames, below: the films score the same, the anime 0.23 dB lower
on average).

**References**, on the same frames:

* FFmpeg `minterpolate`
  (`mi_mode=mci:mc_mode=aobmc:me_mode=bidir:me=epzs:vsbmc=1:scd=fdiff`, offline on the CPU); its frame
  figures cover 1 844 of the 1 883 frames;
* AMD AMF frame-rate conversion (FRC) at its best profile (super, blend fallback), on the film and
  anime set only (its frame figures cover 1 805 of the 1 883 frames); it only doubles (×2);
* blend, a 50/50 mix of the two frames (what mpv's frame mixing shows halfway), and repeat, the
  earlier frame held.

| Set | repeat | blend | AMD FRC | minterpolate | Motion |
|---|---|---|---|---|---|
| Films and anime, ×2 (39 segments) | 36.63 | 38.70 | 39.98 | 40.44 | **41.20** |
| — hard motion (12 segments) | 28.83 | 31.15 | 33.47 | 33.54 | **34.37** |
| — 5th percentile frame | 23.71 | 25.90 | 26.57 | 26.48 | **26.69** |
| Open 60 and 120 fps clips (26 cases) | 28.10 | 31.09 | not run | 38.20 | **40.30** |
| — 24 fps on 120 Hz (×5, the 120 fps clip) | 31.41 | 34.34 | not run | 37.58 | **39.23** |

**Losses.**

* A synthetic fence (a repeating pattern moving by about its own period): 27.36 dB (×2) and 27.43 dB
  (×5), below `minterpolate` (29.11 and 29.25) and blending (28.32 and 28.09).
* 8 of the 26 open-clip cases are below `minterpolate`, by 0.06-0.94 dB; on the 120 fps clip at ×2 the
  mean is 0.04 dB below it (42.92 against 42.96).
* Films and anime: two segments are 0.56 and 0.80 dB below `minterpolate`, every other one within 0.13
  dB of it or ahead; on held-frame anime two of four segments are about 0.3 dB below holding the frame.
* 2 of the 39 film and anime segments are below blending on their mean.
* 11.2 % of frames are more than 1 dB below blending (`minterpolate` 11.0 %, AMD FRC 15.2 %).
* So Motion misses its acceptance criteria (mean scores, broken frames, cuts and held frames against
  the best reference) on the fence, the 120 fps clip at ×2, the share of such frames and the two
  held-frame segments.

**Cost.** On a 120 Hz display, a 23.976 fps film shown at 60 pictures a second used
0.58 ms of Motion GPU time per refresh on Vulkan at 2160p 10-bit, down from 2.28 ms on
the previous version. The other stages share the GPU. See the [player timings](#motion-timings)
for the cost of the whole picture and the limits of these measurements. The CPU reference
`minterpolate` runs offline at 0.3-0.6 frames a second at 1080p on the CPU (each job decoding a 4K
source).

Not measured against: SVP, VapourSynth MVTools, RIFE, FILM, DAIN, IFRNet, EMA-VFI, AMT, TV motion
smoothing; no LPIPS or FloLPIPS score.

## Measured

At the output size on the GPU (2160p, halfway between two frames of a 30 fps input made from three of
the open 60 fps clips):

| Clip | API | repeat | blend | Motion |
|---|---|---|---|---|
| open 60 fps clip A | Vulkan | 33.24 | 38.00 | **42.55** |
| open 60 fps clip B | Vulkan | 22.45 | 25.96 | **38.40** |
| open 60 fps clip C | Direct3D 11 | 24.85 | 27.82 | **30.63** |

The GPU shader matches its CPU reference: on moving film, mean difference 0.005 code values, largest
2.6, 80.6 dB, the same on Direct3D 11 and Vulkan; the worst frames are 48.3 dB across cuts and 45.0 dB
on held frames.

### Motion timings

Measured 2026-12-14 on a Radeon RX 9070 XT, Windows, 120 Hz, bundled mpv build 20261215.
We tested the off-screen player on Vulkan four times per version in forward and reverse
order. Each pair used the same clip, settings and other plugins. Fit to this GPU was set to Keep my choices.
Dither used Error diffusion. Double and resizing ran where the picture needed them.
In the tables, Motion counts only its own passes. Fit to this GPU includes the other work
on each refresh in its Motion reading, including Dither.

The tables give median GPU milliseconds across visits, using the player's pass timers.
Motion and the whole chain are shown per refresh. The chain includes the work on new frames at the playback rate. Time freed
per picture counts all the refreshes that picture occupies. For example, 60 pictures a second
on this display gives each picture two refreshes. These are averages over a stream. Individual
frames can cost more.

| Input and output | Pictures/s | Motion before | Motion now | Freed per picture | Chain before | Chain now |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4K Dolby Vision film → 2160p 10-bit PQ | 60 | 2.28 | 0.58 | 3.40 | 4.49 | 2.82 |
| Same film, Smooth at 120 | 120 | 3.21 | 0.61 | 2.60 | 5.30 | 2.80 |
| 4K SDR 60 fps, 1.5× → 2160p 10-bit | 120 | 4.08 | 0.79 | 3.29 | 9.76 | 6.55 |
| 4K HDR10 60 fps, 1.5× → 2160p 10-bit PQ | 120 | 4.21 | 0.87 | 3.34 | 9.96 | 6.60 |
| 720p SDR 24 fps → 2160p 10-bit | 60 | 2.32 | 0.58 | 3.47 | 3.85 | 2.15 |
| 1080p SDR 24 fps → 2160p 10-bit | 60 | 2.30 | 0.55 | 3.50 | 4.23 | 2.48 |
| 4K SDR 24 fps → 2160p 10-bit | 60 | 2.29 | 0.55 | 3.48 | 4.49 | 2.79 |
| 1080p SDR 24 fps → 2160p 8-bit | 60 | 1.87 | 0.48 | 2.78 | 3.35 | 1.99 |
| 1080p SDR 24 fps → 1080p 8-bit | 60 | 0.98 | 0.28 | 1.39 | 1.54 | 0.85 |
| 1080p SDR 24 fps → 1080p 10-bit | 60 | 1.13 | 0.30 | 1.64 | 1.75 | 0.93 |

The film runs at 23.976 fps. The 60 fps clips at 1.5× supply 90
frames a second. Those rows use Remove judder at the display rate. The other rows use Smooth.
The rates in the table are the requested picture rates. HDR used a PQ output target in the
player. The tests left the monitor mode alone.

With the 4K SDR clip at 1.5×, the player counted 468 dropped
frames over 20.91 s with the previous version and 0
over 20.89 s with this one. The median submission rate went from
89.84 to 120.00 per second. Intervals longer
than one and a half refreshes still occurred. These off-screen readings cannot tell how long
each picture stayed on the monitor.

**Automatic choices.** In separate tests with Fit set to Auto, we played 4K 60 fps
clips at 1.5× to a 10-bit target. The previous version turned Motion off as too slow
in all 12 visits. The new version kept Remove judder and Error diffusion in all 12,
eight with SDR and four with HDR. The HDR runs were close to the available GPU time.

**Direct3D 11.** Motion alone in the same build, without the other plugins. Median GPU
milliseconds per refresh on the same PC. The last row uses Remove judder, the others Smooth.

| Output | Frames/s at speed | Pictures/s | Before | Now |
| --- | ---: | ---: | ---: | ---: |
| 1080p 8-bit SDR | 23.976 | 120 | 1.40 | 0.53 |
| 2160p 10-bit PQ | 23.976 | 60 | 2.99 | 0.61 |
| 2160p 10-bit PQ | 23.976 | 120 | 4.66 | 0.81 |
| 2160p 10-bit SDR | 90 | 120 | 4.99 | 0.88 |

A first use with an empty Direct3D 11 shader cache can take longer to start. The timing
table measures playback after startup. These measurements do not establish costs on Linux,
on another GPU or at another display rate.

### Earlier measurements

The costs and on-screen pacing below were recorded before this update. Use the
[Motion timings](#motion-timings) above for the current version.

**Cost** (the test PC, RX 9070 XT, display at 120 Hz; GPU ms per render of Motion's own passes, mpv's
pass timers; 6 s of playback per row; in the two cost groups the measurement finds: the render where a
new frame arrives, and the renders between):

| Output, API | new frame | between | 23.976 fps, ms per s | 59.94 fps, ms per s |
|---|---|---|---|---|
| 1080p Vulkan | 3.3 | 0.76 (Remove judder 0.23) | 151 | 240 |
| 2160p Vulkan | 4.1 | 2.5 (Remove judder 0.45) | 336 | 393 |
| 1080p Direct3D 11 | 5.2 | 0.85 (Remove judder 0.13) | 207 | 365 |
| 2160p Direct3D 11 | 6.0 | 3.1 (Remove judder 0.37) | 444 | 549 |

Partial and Smooth cost the same (within 0.03 ms). Timings vary up to 2x between runs on the test PC.

By level (the same PC at 120 Hz, a live-action film, 20-25 s per run, the levels interleaved, two runs
each on the player's build 20261029; average GPU ms per render of Motion's passes, and ms per second; Remove
judder with the film at 25 fps, where it runs):

| Output, API | Smooth | Partial | Remove judder (25 fps) |
|---|---|---|---|
| 1080p Vulkan | 1.29 (155 ms per s) | 1.30 (156) | 0.96 (116) |
| 2160p Vulkan | 2.86 (344) | 2.86 (344) | 1.57 (188) |
| 1080p Direct3D 11 | 1.78 (213) | 1.78 (214) | 1.38 (165) |
| 2160p Direct3D 11 | 3.75 (450) | 3.77 (452) | 2.07 (249) |

No frame was dropped in these 48 runs; 2 frames were late (1080p Direct3D 11, Partial, build 20261029),
none elsewhere.

In the local player on a 1080p film at 23.976, 24, 25, 29.97, 50 and 59.94 fps and true 1080i29.97
(Smooth, off-screen windows on the 120 Hz desktop, Fit to this GPU's decisions off), the same costs read
within 5-10 % of the table, a little higher:

* **Vulkan:** 159-253 ms of GPU a second at 1080p, 355-480 at 2160p; no frame late or dropped; the
  largest render 6.3 ms.
* **Direct3D 11:** 217-414 ms a second at 1080p, 466-624 at 2160p; no frame dropped, at most one late
  frame in an 8 s visit (5 of 40 visits). At 2160p, 25 and 50 fps, the render where a new frame arrives
  takes 8.8-9.0 ms, longer than a 120 Hz refresh (8.33 ms); mpv counted no late frame there.
* Remove judder runs only where the frames do not fall evenly on the display (25 and 50 fps on 120 Hz:
  121-470 ms a second); elsewhere it says `Not needed` and adds nothing. Off: 5-35 ms a second.
* At 60 Hz, on a real HDR display (the same clips, 1080p and 2160p windows), Smooth runs at 23.976,
  24, 25, 29.97 and 50 fps with no frame dropped or late. At 59.94 fps and true 1080i29.97 (59.94
  after deinterlacing) the row reads `Not needed` (the display is not faster than the video), and so
  does Remove judder at 29.97 fps (every frame is already shown for the same time). Its GPU cost at 60
  Hz is not measured; computed from the 120 Hz rows, 2160p Vulkan at 23.976 fps takes about 190 ms a
  second at 60 Hz and 400 at 144 Hz.

**On-screen pacing** (PresentMon, Vulkan, 120 Hz). In a 640×360 window, 12 s per level: Off, Remove
judder, Partial and Smooth alike show 120.1 presents a second, each on screen for 8.334 ms on average
(p99 8.54-8.63 ms), none dropped and none longer than 1.5 refreshes. Full screen on a real HDR display
(1080p 23.976 fps with Double Max to 3840×2160, Smooth, SDR): every one of 1432-1435 presents in 12 s
was shown for exactly one refresh, none unshown. Not measured on Direct3D 11.

### Camera cuts

On 31 film segments of 60 s (live action and animation, SDR and HDR; 45 836 frame pairs, 31.9 min) with 289 cuts labelled by eye. The cut settings were tuned on 11
of the segments (91 cuts). The other 20 (198 cuts) were labelled afterwards, but one change was made
after seeing their results (with it none of their cuts is missed and 5 false cuts show, without it 16),
so the figures below are partly tuning-set figures:

* **Missed:** 1 of 289 cuts (between two very busy shots): there Motion makes up one picture between
  the two shots.
* **False cuts that show:** 8, about 1 every 4 minutes (flashes, fast pans, a flickering picture, one drawing in animation, the first frame of a whip pan). Each shows that one frame pair as a player without Motion does (one judder step). 7 more fall
  inside held-frame animation, where they do not show.
* **Not cuts:** dissolves of 6, 12 and 24 frames, fades out to black, burned-in subtitles and captions,
  flicker, dark handheld footage and the other fast pans: Motion goes on
  adding pictures through them. In 2 of 3 fades in from black (6 and 12 frames) the first faint frame is
  treated as a cut, so black stays for that one frame.
* Subtitles drawn by the player come after Motion, so they never count.

In real mpv on both renderers (1920×1080 output, 23 clips from the segments) the old frame is held at
all 18 labelled cuts tested. The cut handling costs under 1 % of Motion's GPU time (+0.02-0.07 ms per new
frame, the renders between unchanged within ±0.02 ms; RX 9070 XT at 120 Hz, Smooth, 23.976 fps, 1080p and
2160p).

### Held frames

Moving film shown as held frames is a stutter: the same picture for several frames (8-14 frames is
0.3-0.6 s), where a player without Motion moves on.

* **In real mpv** (120 Hz, the player's own playback in an off-screen window; 4 live-action clips of
  20-25 s, 13 runs: Vulkan at 960×540, 1920×1080 and 3840×2160, with a seek and with Motion switched on
  during play, Direct3D 11 at 1920×1080 and 3840×2160): no stutters (without the rule, 22 of
  2-14 frames, in the first second after a start or a seek and on slow grainy shots). Single held
  frames are not counted, nor the first two frames at a seek.
  On two anime clips of 30 s the held frames are the same after the first 1.5 s, within one frame.
* **At Partial and Remove judder** (the same 13 runs and two anime clips, both shaders in turn; Remove
  judder with the film played at 25 fps, where it runs on a 120 Hz display): before, the same 22
  stutters at each level as at Smooth; now none. Not counted, as at Smooth: single held frames and the
  first one or two frames at a seek (3 repeats of each seek run), the same before and now; at Remove
  judder also the frames it holds (about one in five at 25 fps on 120 Hz). At Remove judder the hold at
  a seek also took the last frame before the jump in 8 of the 12 seek runs (3 frames in a row), the
  same before and now; at Partial it did not. Anime: the held frames the same after the first 1.5 s,
  within one frame (at Partial: 417 held frames before, 411 now, on one clip; 194 and 194 on the
  other).
* **On 31 film segments of 60 s** (26 live-action, 38 213 frame pairs; 5 anime), through Motion's CPU
  reference at 960×540, 1920×1080 and 3840×2160 (there the film scaled up by FFmpeg, standing in for the
  player): moving live-action pairs held, before 19, 10 and 9; now 0 at every size. Held anime pairs at
  1920×1080: 3 523 before, 3 299 now (119 of the difference in the first 35 frame pairs, 1.5 s, of a segment).
* **Quality** (the ×2 film and anime set of Measured against): the 33 film segments score the same to
  0.001 dB; the 6 anime segments 0.23 dB lower on average (the most 0.68 dB), nearly all of it in the
  first 1.5 s of each segment; after it 0.01 dB higher on average, one segment 0.42 dB lower. The whole
  set: 0.04 dB lower on the mean of its segments; the 5th percentile frame the same.
* **After a cut** (real mpv at 120 Hz as above, each run with the shader before and now; 190 segments of
  moving film: a clean computer-animated film at 30, 50 and 60 fps and 50i (88) and two live-action films
  at 25 and 59.94 fps (54), each at 1920×1080 and 3840×2160, and the 4 clips of the first bullet (48, at
  960×540 and 1920×1080); Vulkan and Direct3D 11, Smooth and Partial at every step, Remove judder at 25
  and 50 fps; the 30 s anime clip at Smooth and Partial, 4 steps each): before, a cut into a shot whose
  first frames change little was held for 11-13 frames (0.2-0.25 s with no pictures between frames); now
  it is not. Stutters 33 before, 11 now: 8 where the film itself nearly repeats its frames, away from a
  cut, and 3 at one slow shot at Partial 60 fps at 3840×2160. Moving frames held: 1 232 before, 992 now.
  The 4 clips of the first bullet: no stutters before or now, 91 and 92 moving frames held. Anime: the
  same 24 held stretches. After the cut before its longest one, into a shot drawn on threes, the hold
  starts 3 frames later (0.5 s after the cut, 0.375 s before: pictures between one more pair of drawings);
  that stretch also ends 3 frames sooner, inside a still shot (its frames differ by under 0.3 of 255 on
  average), where holding cannot be seen. 1 356 held frames, 1 407 before.
* **After switching Motion on and after a dropped frame** (anime, Vulkan, 1920×1080): switched on
  during play, Motion holds the drawings from 1.7 s after it (before: from 0.2 s); 413 held frames in
  30 s before, 385 now. A clip with single frames dropped: in the 1.5 s after a drop inside held
  animation, 31 of 35 frames held before, 1 and 2 now (two drops). After a step back: not measured.
* **How often the 1.5 s come:** at each start, seek, switch of Motion on and step back, and at each
  dropped frame. Measured only in the test harness (Motion alone, off-screen, 120 Hz, RX 9070 XT): no
  frame dropped in 41 min of playback (100 runs, both renderers), and 32 min of the film segments have
  no missing frame, so there the 1.5 s came only with what the viewer did. Late frames did not start
  them (seen in runs that had some, up to 44 in a run; not tested on their own). Dropped frames on
  slower PCs or with heavier chains (Motion with Restore or Double, at a 4K output): not measured. Each
  dropped frame adds the 1.5 s once: on held animation they score 1.0 dB lower on average at a start
  (the ×2 set, the most 3.3 dB), about 0.03 dB of a minute's average per drop. The quality after
  switching Motion on or after a drop is not scored.
* **Cost** (mpv's pass timers for Motion's passes, averaged over all renders; interleaved runs): up to
  0.02 ms more on Vulkan (1080p 1.28 to 1.30 ms, 2160p 2.86 to 2.87) and 0.04 ms more on Direct3D 11
  (1080p 1.75 to 1.79, 2160p 3.74 to 3.77); no frame dropped or late.

### HDR film on an SDR output

On the screen, Motion's pictures halfway are as bright as their two frames (within 0.1 of 255 on 21 of
23 clips, a flash and a handheld clip up to 1.2 darker; both renderers), but screenshots of HDR video
on an SDR output taken while Motion runs with "HDR PNG at the video's size" (when the window has the video's
size) hold the frame itself where the screen shows a picture between frames. "As shown (tone-mapped)" is
rendered for the screen's own target, in PNG and in JPEG (the player makes the JPEG from that render), and
keeps Motion's pictures as the screen shows them (both renderers), as screenshots of SDR video do (between 3
and 4 frames a refresh, the frame itself). This costs 0.003-0.007 ms between frames and up to 0.03 ms at a new frame, about 1 ms of GPU
a second at 23.976 fps on 120 Hz (RX 9070 XT, 1080p and 2160p, both renderers).

A PQ output is only simulated, on the SDR desktop (mpv's target set to PQ, BT.2020, 1000 nits; 3 HDR
and 3 SDR clips, both renderers): there the pictures halfway are as bright as their frames (HDR video
−0.05 to −0.01 of 255, SDR video −0.06 to −0.00), and screenshots show what the screen shows. Not
measured with Windows HDR on.

### Frames faster than the refreshes

The results in this section predate the [current timings](#motion-timings).

Measured on the RX 9070 XT at 120 Hz, the player's mpv builds 20261030 and 20261031, off-screen
(`tests/test_motion_mpv.py`).

- **Even movement.** A pan at 150 fps (1.25 frames a refresh; the steps from each refresh's picture to the next,
  their spread over their mean): skipping 0.346-0.347, the lighter and the full form 0.000, on both renderers,
  every refresh moving the pan 5.00 pixels on average (1.25 frames). Late and mistimed frames 0; dropped frames
  the same for all three (mpv's skipping, 30 a second).
- **In time, in the player** (a 1920×1080 H.264 clip at 150 fps, the GPU's own decoder, the full form, 10 s runs
  from 5 s after Motion turned on): no late or mistimed frame, and 303-305 dropped frames in 10 s, as many as
  mpv's skipping alone, on both renderers. Counted from 1.5 s after Motion turned on, two Direct3D 11 runs had 1
  late frame. Motion's passes take 5.4 ms a refresh on Direct3D 11 and 6.1 ms on Vulkan (the whole frame
  6.1-6.2 and 6.4 ms, of 8.3). The lighter form takes 4.0-4.3 ms on Vulkan and 5.4 ms on Direct3D 11 at
  1920×1080, and 5.9-6.9 ms on both at 3840×2160.
- **Every frame, as decoded.** The frames mpv skips reach Motion from hardware decoding (NV12, P010) in their
  places and in the colours mpv shows the other frames in (within 6 codes). This also holds behind a stage that
  changes the planes' sizes before Motion.
- **Film, behind the stages before Motion.** A 40-frame real-film segment
  at 120 fps (the reference, every frame shown) and at 150 fps, the player's default chain at 1920×1080 (Chroma,
  Deband) and 3840×2160 (also Upscale), reads of a 400×400 crop at random times, each picture's frame told by
  a code in the letterbox; build 20261031. At 1920×1080 the lighter form, its phase held (the golden tests'
  forced phase), shows the frames mpv skips as the chain renders them: 63.1 dB to the chain's rendering of the
  same frame and 53.6 dB to its rendering without the stages, which differ by 52.6 dB (Direct3D 11). The check
  says nothing of the full form there (41 dB to either rendering). At 3840×2160 the frames mpv skips, against the others, read 1.1 dB lower and 3.7 % less
  detailed on Vulkan, and no lower on Direct3D 11 (no rendering without the stages to compare there).
- **The two forms on film** (the same segment, 1920×1080, no stage before Motion, each form on both renderers):
  as it plays, the full form's pictures carry 0.61-0.62 of the frames' detail (mean absolute Laplacian of the
  crop), the lighter form's 0.85-0.86 and mpv's skipping 1.00-1.03, on both renderers alike. The segment is 24p
  film's frames at 150 fps (as 24p at 6× speed on 120 Hz), larger steps between frames than true 150 fps footage.
- **The sound later by half the hold.** The steps' pictures reach the screen later than at the display's rate by
  3.9-4.4 ms at 60 pictures a second and 8.0-8.6 ms at 40 (Partial and Smooth, both renderers, four runs),
  against the 4.2 and 8.3 ms the players add to the sound. Whether a viewer notices the change was not tested.
- **Between 2 and 4 frames a refresh** (build 20261107, 120 Hz, both renderers). The pan at 300 and 420 fps (2.5
  and 3.5 frames a refresh): skipping 0.200-0.378 and 0.143, the form for there 0.000, every refresh moving the
  pan 10.00 and 14.00 pixels on average; no late or mistimed frame, dropped frames as many as skipping's. In the
  player (a 1920×1080 H.264 clip at 300 and 420 fps, the GPU's own decoder, 10 s runs from 5 s after Motion
  turned on): no late or mistimed frame, dropped frames within 8 of mpv's skipping alone (1822-3045 in 10 s);
  Motion's passes take 5.3-5.4 ms a refresh on Direct3D 11 and 4.3 ms on Vulkan. On Direct3D 11 (`d3d11va`)
  the pool was made larger once each run (8, 10) and mpv never said it held more frames than the pool.
- **Every frame as the chain renders it: cost, memory and Fit** (build 20261108, both renderers, off-screen). Three
  cases: no stage before Motion (`plain`), the default chain at the video's size (`chain`: Chroma, Deband), and a
  1920×1080 video on 3840×2160 (`up`: also Upscale, Double and Downscale); 1920×1080 and 3840×2160, at 120 Hz with
  clips at 150, 300 and 420 fps, and at Match's 24 Hz with a 24 fps clip at 1.5×, 2.5× and 3.5×.
  - Motion's passes: 2.1-6.7 ms a refresh in every case and on both renderers (one reading, Direct3D 11 `up` at 3.5×
    on 24 Hz, 0.38 ms, is not counted). The whole frame at 120 Hz: 3.9-8.2 ms without Upscale, but for Vulkan's
    `chain` at 3840×2160 and 420 fps (18.0 ms); with Upscale 7.1-7.6 ms on Vulkan at 150 and 300 fps and 8.0-24.0 ms
    on Direct3D 11 (over the 8.3 ms of a refresh, 49-70 late frames in 10 s). On 24 Hz the whole frame is read on
    Vulkan only: 4.5-12.0 ms without Upscale, 15.2-21.6 ms with it.
  - The memory of the frames ahead (the GPU's dedicated memory with Motion on, less with it off, the same process):
    200-470 MB at 1920×1080 (680-750 MB on Vulkan's `plain` at 24 Hz), 650-1730 MB at 3840×2160 on Direct3D 11 and
    890-2040 MB on Vulkan. On Direct3D 11 at 3840×2160 the lighter form holds 650-1070 MB and the forms between 2
    and 4 frames a refresh 1200-1730 MB; Vulkan shows no such order.
  - Fit to this GPU over 60 s at 120 Hz (3840×2160): within the refresh (`chain` on Direct3D 11 at 150, 300 and
    420 fps, 6.9-7.1 ms, and on Vulkan at 150, 7.2 ms) the form stays on for the whole run (at 300 and 420 fps
    the one for 2 to 4 frames a refresh), with up to 24 late frames in the first 12 s and 0-2 after. Vulkan's
    `chain` at 300 fps (9.2 ms, over the refresh) also kept its form: 113 late frames in the first 12 s, 2 in the
    50 s after. Over it
    (`up` on both renderers at every rate, Vulkan's `chain` at 420 fps), Motion's too-slow rule turned the form
    off (`frames skipped: faster than this GPU`) 13-23 s after Motion turned on, with 60-138 late frames until
    then and none after; Fit's own steps took out Double or Chroma in four of those runs, before or with it.

## Limits and known gaps

* Quality: the losses against `minterpolate`, blending and holding the frame are listed under Measured
  against (Losses). Quality is scored on tuning sets only, in 8-bit.
* Computed from the 120 Hz measurements, not measured: at 2160p on 144 Hz the refresh where a new
  frame arrives leaves about 4.8 ms of its 6.9 ms for the other plugins on Direct3D 11 (its picture
  there 2.1 ms) and 5.4 ms on Vulkan, the players' default (1.5 ms); with mpv rendering ahead, Fit to
  this GPU gives the new frame more ([design 11.20](../local-player-design.md#1120-fit-to-this-gpu-automatic-quality-tiers)).
  144 Hz is not measured: the test display offers no mode above 120 Hz.
* Too slow: the rule rests on 2160p at 120 Hz with GPU load added after Motion. Keeping up (2-4 ms
  added), the count never starts; not keeping up (8 ms or more), 21 or more reads in a row count and
  Motion first steps down about 17 s after it started (simulated on the measured series). A stall of 1 s
  gives at most 1 such read in a row, one of 4 s at most 5, so neither steps Motion down; one of about
  7 s would. On Vulkan, mpv paced the frames by its own estimate 10 s (16 ms added) and 18 s (32 ms added)
  after the file loaded and from then on counted almost no late frames; the late count alone would not
  have stepped Motion down at 16 ms added, nor after a pause at 32 ms. Counting the reads where mpv paces
  the frames by its estimate, Motion first steps down about 17 s after it started and 17-18 s after a
  pause, on both renderers, with the picture kept in step with a sound track and without; the stalls
  still give at most 1 and 5 reads in a row: without sound mpv paces a stall at the display rate; with
  it, its pace comes back through its estimate within about one read.
  Untested: a steady share between 0.7 and 0.97 of the display rate, other display rates, a GPU
  slower than the RX 9070 XT, and mpv at below-normal priority on a fully busy CPU (there mpv, starved of
  CPU, misses refreshes with Motion alone).
* Too slow with Motion off too: film at 3840×2160 (HEVC 10-bit PQ) at 300 and 420 fps on 120 Hz showed 53-56
  and 38-39 refreshes a second with Motion off and 55-56 and 39-40 with its forms, on both renderers; why fewer
  show without Motion is not measured. The check after a step (A GPU that cannot keep up) gives the form back
  there. A day later on the same PC that film showed 87-113 with Motion off and 108-113 with the form (Vulkan,
  300 fps), and no step was taken, so the check is tested with mpv's readings, not on the film. Its margin,
  0.05 of the display rate (6 of 120), is twice the widest spread seen with Motion off in one run (53-56):
  where Motion adds less than that to a shortfall that is there without it, Motion stays on.
* Camera cuts (above): about one false cut that shows every 4 minutes, 1 of 289 cuts missed, and a short
  fade in from black holds black for one frame.
* Held frames (above): for the first 1.5 s after a start, a seek, switching Motion on, a dropped frame
  or a step back, held-frame animation gets pictures between its drawings instead of being held; past
  it, one of 6 anime segments scores 0.42 dB lower than before.
* HDR PNGs at the video's size of HDR video on an SDR output taken while Motion runs show the frame, not
  the picture between frames on the screen (above). A PQ output is only simulated. Not measured: Motion's pictures and
  screenshots with Windows HDR on, and the SDR copy of a video-size shot on an HDR output. When the
  output's target changes while a film plays (a tone-mapping choice, Windows HDR switched), or the
  setting of an effect before Motion changes while a frame is shown, the pictures between the next two
  frames may not match them for that one frame's time; not measured.
* Not scored with LPIPS or FloLPIPS.
* Between 2 and 4 frames a refresh (above): its evenness measured at 1920×1080 and 120 Hz only, on a test pan
  and a test clip, not on film (the cost and memory at 3840×2160: Measured, Every frame as the chain renders
  it); not measured: the pause while mpv starts decoding again for the larger pool, a speed change into the
  range while a film plays, and other GPUs.
* Frames faster than the refreshes (above): the frames mpv skips reach the forms as the chain renders them, checked
  against the chain's own pictures on test clips (`tests/test_mpv_patches_mpv.py`: shaders at the plane stages and
  at another size, mpv's debanding, HDR video and output, a crop, zoom, a turn by 180°, deinterlacing, other
  formats). On one film segment (below) the lighter form at the video's size behind Chroma and Deband showed them
  so; the full form there, both forms at another size, Denoise, Restore and mpv's debanding were not checked on
  film. On that film the full form's pictures are softer than the lighter form's (0.61-0.62 of the frames' detail
  against 0.85-0.86, above), though the rule prefers it where it fits. Not measured either: other films, 60 and 144
  Hz displays (120 Hz only), other GPUs, the forms' cost per size in the player beyond the runs above, and where Fit
  to this GPU's other steps would have made room for the full form (the full form steps down first). Prepared
  ahead in the background part of the preparation, at the picture a 16:9 video takes on the full screen only
  (Preparation, below): in a window of another size, for a picture of another size or shape (a film wider than 16:9
  shows bands), or before the background part has run, a form's first use on Direct3D 11 compiles while the film
  plays, about 2 s a shader. Fit's step from the full to the lighter form while playing, from an empty shader
  cache after the full form ran (two runs each): on Direct3D 11 three shader compiles over 10 ms, 432-440 ms in
  all, the longest 395-401 ms, none over 1 s; on Vulkan one of 16 ms. In the 15 s from Fit's change no more frames
  were dropped than no refresh can show, and 2-3 (Direct3D 11) or 2 (Vulkan) were late.
* Late frames at a file's start where the chain with a form is over the refresh: Fit to this GPU judges the form
  while it runs, so where the whole frame does not fit (a 1920×1080 video on 3840×2160 with Upscale, Double and
  Downscale, both renderers, and Vulkan's default chain at 3840×2160 and 420 fps; 120 Hz) each file starts with the
  form and Motion's too-slow rule turns it off 13-23 s later, with 60-138 late frames until then; Vulkan's default
  chain at 3840×2160 and 300 fps (9.2 ms, over the 8.3 ms) keeps its form, with 113 late frames in the first 12 s
  and 2 in the 50 s after (Measured, Every frame as the chain renders it).
* One late frame on Direct3D 11, now and then: with frames faster than the refreshes, a 10 s run in the player
  (`tests/test_motion_mpv.py`, the GPU's own decoder) has 1 late frame in about one of five runs, on build
  20261107 and 20261108 alike (5 of 21 Direct3D 11 runs); Vulkan had none.
  Not found: what makes it late. The tests that count late frames fail in such a run.
* The sound with frames faster than the refreshes: while a form runs, the player delays the sound and subtitles
  by one source frame (6.7 ms at 150 fps). Whether the pictures are that much later on the screen is not
  measured: a first test read 1 ms earlier for one form on each renderer and errors of whole periods for the
  other, and stays off until it reads consistently.
* The sound later at the steps below the display's rate: measured on the screen (below); whether a viewer notices
  the difference was not tested.
* Preparation: no warm-up in the player; the first-launch preparation compiles it at the picture a 16:9 video
  takes on the screen (the screen's size on a 16:9 screen; on a 16:10 screen of 1920×1200, 1920×1080) for each
  output transfer, both the shader at the display's rate and the one for fewer pictures a second: on
  screen while Motion is on (SDR and HDR10 sources), HLG and the rest after it, in the background ([design 11.22](../local-player-design.md#1122-preparing-for-this-gpu-the-first-launch-screen)).
  On Direct3D 11 with an empty shader cache its slowest pass took 0.70-0.73 s to translate (one compiler
  event on the RX 9070 XT, not the time to start). Its four forms for frames faster than the refreshes (the
  full and the lighter form, over 2 and over 3 frames a refresh; the last two up to 3840×2160) come in the
  background for every source kind and output transfer, Motion on or off: a 24p film at its own speed never runs
  them. Each job runs its form at the middle of its frames a refresh, where its passes run
  (`tests/test_prepare_mpv.py`, both renderers).

## Code

* Every generated file starts with the hook-interface header (plugin, interface version, hooks, params):
  [hook-interface.md](hook-interface.md).
* `luxacris/motion.py`: `generate` and `shader_file` (`motion-<w>x<h>-<trc>-<sha12>.glsl` in
  the shader cache; `stepped`: `motion-<w>x<h>-<trc>-s-<sha12>.glsl`, for a step below the display's rate),
  `shader_opts` (`step`) (the live `glsl-shader-opts`), `lag`, `has_new_pictures`,
  `vsyncs_per_frame`, `size_supported`. Frames faster than the refreshes: `FASTER`, `frames_per_refresh`,
  `faster_runs`, `FULL`, `LIGHTER` (`generate(..., faster=)`, `shader_file(..., faster=)`:
  `motion-<w>x<h>-<trc>-f<form>-<sha12>.glsl`; `shader_name` without writing), `shader_opts(faster=)`,
  `SOURCE_MAX`. The module docstring is the API for another
  mpv-based player.
* `luxacris/motion_rate.py`: the pictures-per-second steps (`steps`, `MIN_RATIO`), the cap (`resolve`,
  `read_cap`) and the labels.
* `luxacris/config.py`: `MOTION_LEVELS`, `DEFAULT_MOTION`, `MOTION_RATE_SETTING`, `with_motion`.
* `luxacris/player_shaders.py`: `_motion_setting`; `luxacris/player_motion.py`: `motion_plan` (`MotionPlan`:
  the mode, its step, the step down), `motion_cap`, `set_motion_cap`, `motion_steps`, `motion_wish`,
  `motion_menu`, `_motion_value`,
  `motion_sync_mode`, `apply_video_sync`, `audio_delay`, `_send_delays`, `_send_motion_opts`,
  `_motion_restart`, `_motion_poll`, `_motion_delayed_reply`, `_motion_rate_reply`, `_motion_rate_reset`
  (too slow; `MOTION_SLOW_SHARE`, `MOTION_SLOW_POLLS`, `MOTION_VSYNC_SAMPLES`; the reads after a step that left
  Motion off: `_motion_where`, `_motion_check_start`, `_motion_check_reply`, `_motion_check_end`,
  `_motion_ran_name`, `MOTION_CHECK_POLLS`, `MOTION_GAIN_SHARE`, `MOTION_CHECK_FLOOR`), `motion_lag` (the half
  hold).
  Frames faster than the refreshes: `motion_offered`, `faster_off`, `frames_read_ahead`, `FASTER_LINE`,
  `FULL_UP_TO`, `_motion_faster_plan`, `motion_faster_key`, `_motion_fit_reading`, `_motion_cache_judge`,
  `_motion_faster_down`, `_motion_log_line` (`STALL`, `STALL_READS`), `_motion_next_frames` (`EVERY_FRAME_PATCH`),
  `_motion_faster_blocked` (`MOST_AHEAD`, `FORM_AHEAD`, `BEFORE_STAGES`), `_motion_pool` (`POOL`);
  `luxacris/player_fit.py`: `_cost_from`, `_tier_tracked`, `_tier_store`, `_tier_lookup` call them;
  `luxacris/local_refresh.py`: `skipped`.
* `luxacris/local_app.py`: `audio_delay` (viewer's delay plus Motion's), `video_sync_choice`,
  `audio_bitstreamed`, `motion_display_hz`; `luxacris/local_refresh.py`: the Sync row and Motion's
  display rate (`evaluate`, `motion_target_hz`, `motion_note`; `display_mode.highest_mode`, `multiple_mode`).
* `luxacris/player_ui.py`: the Motion page with its Pictures per second slider (`luxacris/step_slider.py`), `MOTION_TIP`, `MOTION_RATE_TIP`.

Motion is in `plugin_shaders.REGISTRY`, through which the shader pack, the test pack and the checks make its file
(`plugin_shaders.shader_file`); its options are not the registry's: the player sets them from its live rates
when they change (`_send_motion_opts`; [hook-interface.md](hook-interface.md)).

## Tests

| File | Covers | Needs |
|---|---|---|
| `tests/test_motion.py` | shader header (no comments), neutral names in the shader and the generator, size gate, options, file name, the stepped shader (the other's passes unchanged); the steps, the cap and the labels; render phase; both players: statuses, sync asked for only while it runs or may run, too slow (the steps down, Remove judder, off; steps undone where Motion off shows no more), the cap per video, the greyed modes, delays, seek and pause, failure, Compare, settings, the menu page, the browser protocol; the local Sync row and the viewer changing Sync while Motion runs | routine |
| `tests/test_motion_faster.py` | frames faster than the refreshes: the cases by frames a refresh (whole, over 2, between), the forms on behind the chain's stages, in any format, for HDR video and output, turned by 180°, zoomed, at another size, the statuses and lines, the options, each off reason (no build, a turn by 90°, above 3840×2160 over 2 frames a refresh), whole ratios, Fit's readings (two in a row at one size and rate; the full form to the lighter one, never off; Keep my choices takes none; none after a shader compile, for Fit's own steps too), a stage that reads the next frame itself (off over 3 frames ahead, named; the pool), the cache at the start, the too-slow rule (full, lighter, off; after a step that left the form off, mpv read on under display sync: a shortfall there without Motion gives it back and moves the rule's line there only, a step at that line stays unchecked, a GPU that cannot keep up keeps the step and only then its cache entry, at the bounds too, a change during the reads ends them and writes it, Motion turned off then gives the viewer's sync back, never sent between the step and the reads; the reads wait for 1000 refreshes at the share before the step, a quarter at least, again after a seek and after Compare, whose reads do not count; at Match's mode the log names it), a speed change judging again; the sound later by half the hold at 60 and 40 | routine |
| `tests/test_refresh_rate.py`, `tests/test_display_mode.py` | Both windows request the highest mode for Partial and Smooth and return to Match on Auto. The local window also tests the steps offered before and after a switch, the whole multiple used for Remove judder, and the notice when it takes the place of Partial. It covers returning the display after Motion stops, Compare, a cap below the steps, Match on and off, the rate at the file's starting speed, later speed changes and skipped frames. These tests use a fake display-mode API. | routine |
| `tests/test_no_silent_fallbacks.py` | a shader that cannot be written: off, says so, asks for no display sync; frames faster than the refreshes without the player's mpv build: skipped, says so | routine |
| `tests/test_motion_mpv.py` | real mpv on Direct3D 11 and Vulkan: the shader compiles and runs; phase 1 is the frame itself (> 45 dB), halfway is close to the true halfway picture (> 35 dB, 6 dB above a blend); at a known cut the old shot stays (> 45 dB); HDR video on the SDR output: halfway as bright as its frames on the screen (within 0.25 of 255), mpv's screenshot the frame itself, and rendered for the screen's own target the screen's picture, the picture between frames included (> 50 dB, both renderers); a still dissolve keeps its in-between pictures (Vulkan); on the display's real refreshes (Vulkan), Off shows only the frames, Smooth a picture between frames on all but about one refresh per frame, Partial some pictures Smooth never shows, Remove judder (display not a whole multiple of the video) pictures between frames on few refreshes; pictures per second (Vulkan, 96 Hz or more): at steps 2 and 3 each picture stays 2 and 3 refreshes, and 30 fps on 120 Hz at 60 pictures a second shows its pictures at the same places in every frame; the stepped shader at one refresh a picture shows what the other does (both renderers); held frames (Vulkan, stepped, the phase forced): grainy film moving unevenly, film after a still start and film after a cut into a shot that starts still keep their pictures between frames, animation drawn on twos is held, also across a cut; the steps' pictures later on the screen by half their hold (60 and 40 on 120 Hz, Partial and Smooth, both renderers, within 1 ms); frames faster than the refreshes (both renderers, 120 Hz): a pan even with both forms and uneven with skipping (0.08 and 0.25 its limits), no more late, mistimed or dropped frames; a form with the player's default chain (Motion's passes running), the full form without it, presentation at 1920×1080 with no late or mistimed frame and no drops beyond mpv's skips, Fit's step to the lighter form (its compiles printed), a form at another size; between 3 and 4 frames a refresh a render of the same frame again (mpv's screenshot, the phase 0) shows the frame before or the frame itself, never a frame ahead (both renderers); the frames mpv skips in their colours and places from the GPU's decoder (NV12 8-bit, P010 10-bit; also behind a stage that changes the planes' sizes); no foreground change | `LUXACRIS_INTEGRATION=1` |
| `tests/test_config.py`, `tests/test_shared_hooks.py`, `tests/test_youtube_parity.py` | stage order, hook titles, the same rows in both players | routine |
| `tests/test_golden_frames.py` (`motion`) | golden frames against stored references, Vulkan and Direct3D 11 (the list and how they are measured: [dev/testing.md](../dev/testing.md#golden-frames)): Smooth halfway between two frames of a pan, the phase forced, two frames after the first | `LUXACRIS_INTEGRATION=1` (Direct3D 11: release) |
