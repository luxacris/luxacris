# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Fit to this GPU: automatic quality tiers from measured frame time (design 11.20).

Pure apart from the cache file and the adapter query: mpv's vo-passes in, a decision and
status texts out. No Qt, no mpv process. Both desktop players use it through
PlayerWindow (app.py); the browser keeps its own per-machine gate
(docs/dev/browser-processing.md).

- **What is measured.** The GPU time of the chain that plays, from mpv's own pass timers
  (``vo-passes``, the 'fresh' averages), on this GPU, at this source size, output size and
  output signal: the whole frame, and the passes of each plugin that has a lighter step
  (Double's ``DBL`` passes; Restore's ``RCA`` passes, and of them its chroma net and the
  luma copy it is guided by).
- **Chroma's time** is read too, for the step that runs Spline36 in its place.
- **The readings** take each pass's samples rendered since the picture last changed (mpv keeps
  a pass's last 256 samples across a change of what the pass runs), and a step is taken on the
  better of two readings in a row: one noisy reading never decides.
- **The budget** is one frame at the rate after mpv's filters and the playback speed (1000 / (fps x
  speed)), or one refresh when mpv times frames to the display and the frames come faster than the
  display (budget). While Motion runs on a faster display, a new film frame is judged against the
  frame's time with the pictures of every refresh in it, and Motion's pictures against one refresh
  (motion_budget).
- **The steps** (STEPS), each only where it saves time on this chain: ``restore_chroma``,
  Restore luma only (its chroma net does not run); ``restore``, Restore off (after luma only);
  ``denoise_temporal``, Denoise without its Temporal part (where the viewer turned Temporal on);
  ``chroma``, Spline36 in place of Chroma; ``max``, Double Movie in
  Double Max's place; ``stream``, Double Stream in place of Double Movie where
  Restore runs beside it (it restores luma itself, so Restore's luma net steps aside;
  a step for slower GPUs); ``double``, Upscale in Double's bands (docs/plugins/double.md "Too
  slow"); ``downscale``, Mitchell in place of Downscale (last); ``dither10``, libplacebo's temporal blue noise
  in place of Dither's error diffusion at 10 bits (taken first). Each step that puts one method in
  another's place is said, by its name (STEP_NAMES), on the row and the Fit line.
- **The decision** (decide) takes the first combination of steps in RANKED (combinations: in the ladder's order), the order of the
  fidelity each loses as measured (docs/local-player-design.md 11.20 has the numbers and their
  sources), that makes the measured frame fit, keeping every step already taken. Dither's error
  diffusion at 10 bits goes first (on fine HDR texture at 24 fps, about a hundredth of a just-noticeable
  difference on its own error measure, design 11.20). So a small overrun then costs Chroma's gain, then Denoise's
  Temporal gain, then Restore's chroma gain, then Double Max's lead, then Double
  Stream in Double Movie's place (where Restore runs), before Double, and a large one costs Double alone
  while Restore keeps running; Mitchell in place of Downscale comes last of the shipped steps, then Sharpen off and
  mpv built-in in place of Deband (on as shipped). When no combination fits, none is taken (frames drop whatever is given up, so nothing is given
  up) and the player says frames drop.
- **The cache** keeps the measured costs of a whole chain per rendering GPU and driver, power source
  (a laptop on its battery or with the energy saver on: power_source), mpv build,
  API, source format, output size and signal, mpv's own options, and the chain's shader files
  (their names carry a digest of their generator, weights and options), so a later launch decides
  before the first frame; a cached frame within NOISE of the budget is measured again instead. A
  change of the GPUs or drivers empties it (Cache.load); with no GPU identity it is not used.
  A chain as it runs with steps in effect has its own key (stepped_key) and decides the next
  steps for STEPPED_S after it was measured, then is measured again.
"""
from __future__ import annotations

import ctypes
import functools
import hashlib
import itertools
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import NamedTuple

from . import app_ids, atomic_file

# in pipeline order: how they are listed
STEPS = ('denoise_temporal', 'restore_chroma', 'restore', 'chroma', 'max', 'stream', 'double', 'downscale', 'dither10')
# The combinations, least fidelity lost first (design 11.20): Chroma's gain over Spline36 (chroma
# planes only, +0.19 to +0.57 dB on natural video without compression, far less on compressed video: midpoint
# 0.38) is ranked below Denoise's Temporal gain (luma, +0.08 to +0.55 dB at
# the level that keeps grain, +0.13 to +0.87 dB at the other, on the evaluation set: midpoints 0.32 and 0.50; it is
# a step only where the viewer turned Temporal on), which is below Restore's chroma gain (midpoint 0.56), below all of
# Restore (its luma gain, at most 0.38 dB, is smaller than Double Max's lead over Double Movie, 0.75 dB,
# which is smaller than Double's lead over Upscale, 1.4 dB); then Double Movie in Double Max's place, then
# Double Stream in Double Movie's place, then Upscale in Double's, each with the lighter steps again in the
# same order (Double Max steps to Double Movie first; Double Stream, for slower GPUs, comes before Upscale).
# Double Stream comes after all of Restore and Double Max's lead: it is 1.7 dB
# below Double Movie on clean scenes, with more flicker, but where Restore runs (a compressed source) it
# leads Restore with a mpv scaler by about 1 dB (design 11.20). It is taken only with Restore running
# (its strength is Restore's preset), so never with Restore off. Mitchell in place of Downscale comes last of them:
# its error on its own measure is 1.7-2.5 times Downscale's, far more than any other step's (design
# 11.20). A step that saves nothing on this chain is left out (decide), so on a chain without Double Max
# 'max' never shows, and 'max' or 'stream' taken with 'double' saves nothing more (Upscale replaces
# whichever model runs); 'double' combinations hold them so that they can follow either.
_LIGHT = tuple(chroma + temporal + restore for restore in ((), ('restore_chroma',), ('restore_chroma', 'restore'))
               for temporal in ((), ('denoise_temporal',)) for chroma in ((), ('chroma',)))
_RESTORING = tuple(light for light in _LIGHT if 'restore' not in light)      # Restore still runs
_SCALED = tuple(light + double for double in ((), ('max',), ('stream',), ('max', 'stream'), ('max', 'stream', 'double'))
                for light in (_RESTORING if double in (('stream',), ('max', 'stream')) else _LIGHT))
_BY_FIDELITY = _SCALED + tuple(steps + ('downscale',) for steps in _SCALED)
# Dither's error diffusion at 10 bits first (design 11.20): every combination above, without it and then with it
RANKED = tuple(c for steps in _BY_FIDELITY for c in (steps, steps + ('dither10',)))
# While Motion's Partial or Smooth runs (design 11.20, "Motion's rate first"): past Motion's own pictures a second
# (MOTION_FLOOR), Double's steps alone first, Double Movie in Double Max's place, Double Stream in Double Movie's
# (where Restore runs), Upscale in Double's; then RANKED.
_DOUBLE_FIRST = ((), ('max',), ('stream',), ('max', 'stream'), ('max', 'stream', 'double'))
MOTION_RANKED = _DOUBLE_FIRST + tuple(c for c in RANKED if c not in _DOUBLE_FIRST)
# How each step is named in rows, lines and the Playback log (docs/dev/names.md: bare plugin names).
STEP_NAMES = {'double': 'Upscale in place of Double', 'restore_chroma': 'Restore luma only', 'restore': 'Restore off',
              'denoise_temporal': 'Denoise without Temporal',
              'chroma': 'Spline36 in place of Chroma', 'max': 'Double Movie in place of Double Max',
              'stream': 'Double Stream in place of Double Movie', 'downscale': 'Mitchell in place of Downscale',
              'dither10': 'Blue noise in place of error diffusion at 10 bits'}
# The candidate steps (design 11.20 "Presets"): offered in the step-down ladder, never ranked automatically.
# None has a measured fidelity cost on the scale the rank rests on (dB PSNR of the planes it changes): Deband's
# and Dither's gains are measured on banding and error measures of their own, Denoise's and Sharpen's depend on
# the source and its master, and Bilinear's lead over Spline36 is measured outside the player. Their savings are
# measured in the player (the shares below). On, they come after the shipped steps in the ladder's order (the
# viewer may move them); Motion's pictures a second step first (MOTION_FLOOR), past them Motion keeps its own
# too-slow rule (11.17) and is not a step. Sharpen off and mpv built-in in place of Deband are on as shipped
# (ON_AS_SHIPPED), the ladder's last two steps: Sharpen's Auto runs on local files by their class, and both
# save little (Sharpen 0.1-0.2 ms at 2160p), so they go only after every other step; the others are off until
# the viewer turns them on.
CANDIDATES = ('bilinear', 'dither', 'denoise', 'sharpen', 'deband')
STEP_NAMES.update({'deband': 'mpv built-in in place of Deband', 'bilinear': 'Bilinear in place of Spline36',
                   'dither': 'Blue noise in place of error diffusion', 'denoise': 'Denoise off', 'sharpen': 'Sharpen off'})
# Every step in pipeline order (how rows, lines and the Playback log list them).
ALL_STEPS = ('denoise_temporal', 'denoise', 'restore_chroma', 'restore', 'deband', 'chroma', 'bilinear', 'max',
             'stream', 'double', 'downscale', 'sharpen', 'dither10', 'dither')
# The step-down ladder's order as shipped: the shipped steps by the fidelity each loses (RANKED's order), then
# the candidates.
LADDER = ('dither10', 'chroma', 'denoise_temporal', 'restore_chroma', 'restore', 'max', 'stream', 'double',
          'downscale') + CANDIDATES
SHIPPED = frozenset(STEPS)
# The steps on in the shipped ladder (presets.default_ladder): the shipped steps, and the two candidates last.
ON_AS_SHIPPED = SHIPPED | {'sharpen', 'deband'}
# The stages a step gives something of up (a preset's lock on any of them keeps the step from being taken).
# Double Stream in Double Movie's place takes Restore's luma net's place too, so a lock on Restore holds it.
STEP_STAGES = {'chroma': ('chroma',), 'restore_chroma': ('restore',), 'restore': ('restore',), 'max': ('double',),
               'stream': ('double', 'restore'), 'double': ('double',), 'downscale': ('downscale',),
               'deband': ('deband',), 'bilinear': ('chroma',), 'dither': ('dither',), 'dither10': ('dither',),
               'denoise_temporal': ('denoise',), 'denoise': ('denoise',), 'sharpen': ('sharpen',)}
# A step that holds another: Restore off turns its chroma net off too; Denoise off its temporal part; Upscale in
# Double's place replaces whichever model runs (Double Movie's and Double Stream's steps then save nothing).
IMPLIES = {'restore': ('restore_chroma',), 'denoise': ('denoise_temporal',), 'double': ('max', 'stream')}
# A step that acts on what another step put in place: Double Stream in place of the Double Movie that Double
# Max's step runs; Bilinear in place of the Spline36 that Chroma's step runs. Undoing the other undoes it.
BUILDS_ON = {'stream': ('max',), 'bilinear': ('chroma',)}
# The fidelity each shipped step gives up, in dB, for the ladder's Least total loss mode only: the midpoints of
# the ranges design 11.20 cites (Chroma +0.19 to +0.57 dB on the chroma planes, measured outside the player;
# Restore's chroma gain dC +0.29 to +0.83 dB and luma gain dY +0.15 to +0.38 dB; Denoise's Temporal gain +0.08 to
# +0.87 dB luma over both levels, on the evaluation set), Double Max's
# measured lead (0.75 dB), and Double's lead over Upscale at the scale (UPSCALE_LEAD). Sharpen off: the midpoint of
# what the Auto strength measured in dB gives on masters (Low on SDR enlarged 2× by Upscale: -0.07 dB on sharp
# masters to +0.63 dB on soft ones; its other strengths are chosen on codec error, not on this scale). Double
# Stream, Mitchell and the other candidates have no figure on this scale (None: Least total loss counts them as
# unknown). Dither's 10-bit error diffusion has no dB figure (its gain is on its own error measure): 0, as it goes
# first.
LOSS_DB = {'chroma': 0.38, 'denoise_temporal': 0.48, 'restore_chroma': 0.56, 'restore': 0.27, 'max': 0.75,
           'dither10': 0.0, 'sharpen': 0.28}
# Double's chain over Upscale (version 1), mean PSNR-Y by scale (measured).
UPSCALE_LEAD = ((1.333, 0.439), (1.5, 0.875), (1.875, 1.182), (2.0, 1.403), (2.25, 1.260), (3.0, 1.012),
                (3.75, 0.879), (4.5, 0.792))
MODES = ('ranked', 'prune', 'cumulative', 'least')
# While Motion's Partial or Smooth runs, Fit lowers its pictures a second first, down to the lowest step (the
# display's rate divided by a whole number) at or above this, and only then takes the steps below
# (PlayerWindow._tier_motion_down).
MOTION_FLOOR = 36.0
SLOW_READINGS = 2           # readings in a row that do not fit before a step (as Double's "too slow")
# A single GPU timing is taken as ±20 % (the GPU's clocks change, and playback beside it): a cached
# whole frame within this of the budget does not decide from the cache; the chain runs and is measured.
NOISE = 0.20
# While Motion runs (motion_budget): mpv renders pictures ahead (swapchain-depth, 3 by mpv's default, which the
# players keep), so a run of k refreshes may take a little more than k refreshes to render before one is shown
# late. MOTION_LEAD is where late pictures started, measured (design 11.20;
# Vulkan, 120 Hz: late ones from 2.09-2.25 refreshes for one refresh, the edge moving from visit to visit;
# Direct3D 11: from 2.19-2.90). MOTION_PACE is the share of a film frame's time where late pictures started at 50 fps
# (late at 0.87, none at 0.77). MOTION_MARGIN is Motion's own margin under both: the lead's edge moved by about
# 8 % between visits (2.09 to 2.25), rounded up to 10 % (lead 2.0, pace 0.79). Runs of up to LEAD_WINDOW
# refreshes are checked (longer ones approach keeping pace). Under display sync without Motion the same lead holds
# the new frame (budget's `sync`): late frames from 2.3-2.85 refreshes on both APIs, none at 1.8-2.3 (2160p 23.976
# on 120 Hz, swapchain-depth 3; design 11.20). Where libplacebo renders the next frame ahead, keeping pace reaches
# further: MOTION_PACE_AHEAD is where late pictures started with it (2160p, 24, 25, 30 and 50 fps on 120 Hz, both
# APIs: from 0.95 to 1.0 of a film frame's time; design 11.20). Under display sync without Motion it ran no frame
# late up to SYNC_AHEAD_SEEN of the film frame (24p on 120 Hz, per API: Vulkan 0.755, Direct3D 11 0.652), the most
# load reached: its edge is not measured, so the budget there goes no higher (another API: the lowest).
MOTION_LEAD = 2.2
MOTION_PACE = 0.87
MOTION_PACE_AHEAD = 0.95
SYNC_AHEAD_SEEN = {'vulkan': 0.75, 'd3d11': 0.65}
MOTION_MARGIN = 0.10
LEAD_WINDOW = 64
# libplacebo's log line (our build: libplacebo 0024, mpv's --next-frame-ahead, which the players set where the build
# carries it) when it starts or stops rendering the next frame ahead, in the refreshes before it (ahead_budget);
# the off line names why ('Next frame ahead: off (a frame mixer)'). AHEAD_HOLDS: reasons that hold for a moment
# (paused, a still, the file's end, a seek's first frame, mpv not syncing to the display, which the players check
# themselves), which keep the state as it was. Not "a frame the hooks read after it is missing or not plain": also
# for good where a plane hook reads the next frame and the frames are hardware-decoded (acquired), which the line
# cannot tell from the file's end.
AHEAD_ON = 'Next frame ahead: on'
AHEAD_OFF = 'Next frame ahead: off'
AHEAD_HOLDS = ('(not asked)', '(no next frame linked)')
# a change of the state starts the readings again once it has held AHEAD_SETTLE_MS (player_fit._tier_ahead_line): at
# each seam of a looped clip (the calibration's) libplacebo says off (a frame without a signature) and on again within
# 0.1 s (on screen: 0.094 s the longest of 42), which restarted Fit's readings at each loop; 0.25 s is over twice that
AHEAD_SETTLE_MS = 250
AHEAD_FRAMES = 48           # film frames ahead_budget plays through (the cadence of 24p on 60 Hz or 25p on 120 Hz)
AHEAD_SETTLED = 4           # its first frames, before the queue is in step, are not judged
MIN_BUDGET_MS = 0.1
SAMPLES = 256               # mpv keeps a pass's last 256 timer samples (vo-passes 'samples'; measured)
MIN_SAMPLES = 8             # fewer samples since a change are no reading yet
VERSION = 5                 # older readings do not separate a step's fresh and repeated work
MAX_ENTRIES = 256           # the cache keeps the most recently measured chains (a storage bound, not a target)
CACHE_ENV = 'LUXACRIS_GPU_FIT_CACHE'
# A stepped chain's readings (stepped_key) decide again for this long after they were measured, then the step is
# played and measured again (design 11.20): a step taken once under a load beside the player
# is not lasting, and a step that is right costs its detour (two readings, about 4 s) at most once a week per
# chain. A choice, not a measurement (a new driver, every few weeks, measures everything again anyway).
STEPPED_S = 7 * 24 * 3600
# A stepped chain's entry within NOISE over the budget decides only once separate plays stored it over the budget
# this many times within STEPPED_S of the first, with no play between whose readings fitted: one noisy
# pair never becomes a lasting step, and in that zone the detour comes at most twice
# per chain (once outside it).
CONFIRM_PLAYS = 2

# Pass names (vo-passes 'desc'): docs/dev/names.md "Shader pass names". The matrix-core variants end in ' mma'.
DOUBLE_PASSES = ('DBL ',)
RESTORE_PASSES = ('RCA ',)
RESTORE_CHROMA_PASSES = ('RCA C ', 'RCA Y guide', 'RCA after the layer 2')   # shader_forms.after_layer's chroma
CHROMA_PASSES = ('luxacris chroma ',)          # chroma.PREFIX
DOWNSCALE_PASSES = ('luxacris downscale ',)       # downscale's //!DESC
DEBAND_PASSES = ('PMP ',)                     # pmp_deband.shader.PASS_PREFIX
DITHER_PASSES = ('luxacris dither',)              # dither's //!DESC (error diffusion and its calibration)
DENOISE_PASSES = ('luxacris denoise',)            # denoise.PASS_PREFIX
SHARPEN_PASSES = ('luxacris sharpen',)            # sharpen's //!DESC
SPLINE36_CHROMA = 'upscaling (spline36)'      # in mpv's own pass names where Spline36 scales the chroma
MOTION_PASSES = ('luxacris motion',)             # motion.PREFIX
# Under display sync mpv resamples the sound so that each frame takes whole refreshes where the frames' rate is
# within this share of a refresh rate's (video-sync-max-video-change, 1 % by mpv's default, which the players keep):
# frames at the display's rate or faster are each shown at one refresh, and mpv renders them whole, their output
# stages in the new frame's render (player_fit._output_renders). RENDERS_SAME: a cached reading charged another
# count of the output stages' renders (Costs.renders) by more than this share is not read (Cache.get).
SYNC_RESAMPLE = 0.01
RENDERS_SAME = 0.02


class Costs(NamedTuple):
    """GPU time per rendered frame, in ms, from one vo-passes reply: the whole frame, Double's
    passes, Restore's passes, and the part of Restore's that its luma-only step leaves out.
    luma_back: what Restore's luma net would add when Upscale takes Double's place, where Double
    Stream restores luma instead of it (not read from mpv: restore_luma_estimate; 0 elsewhere).
    chroma: Chroma's passes (0 where they did not run).
    movie: what Double Movie would take in Double Max's place, where Double Max doubles (not read from
    mpv: movie_estimate; 0 elsewhere). downscale: Downscale's passes (0 where they did not run).
    stream: what Double Stream would take in Double Movie's place, where Double Movie (or Double Max)
    doubles beside Restore's luma net and Double Stream can run here (not read from mpv: stream_estimate;
    0 elsewhere, and never taken from the cache: the player sets it for the chain as it is now).
    mitchell: what Mitchell would take in Downscale's place on the API mpv renders with (not read from mpv:
    mitchell_estimate; never taken from the cache; 0: MITCHELL_SHARE of Downscale's)."""
    frame: float
    double: float = 0.0
    restore: float = 0.0
    restore_chroma: float = 0.0
    luma_back: float = 0.0
    chroma: float = 0.0
    movie: float = 0.0
    downscale: float = 0.0
    stream: float = 0.0
    mitchell: float = 0.0
    # the candidate steps' stages (0 where they did not run): Deband's passes, the error diffusion's and
    # Sharpen's (with, under display sync, their passes in the output stages' renders a new frame pays:
    # output_charges), Denoise's, and mpv's Spline36 chroma passes; temporal: Denoise's temporal part
    # where it runs (not read from mpv: temporal_estimate; never taken from the cache); builtin: mpv's built-in
    # deband in Deband's place on the API mpv renders with (builtin_deband_estimate; never taken from the cache)
    deband: float = 0.0
    dither: float = 0.0
    denoise: float = 0.0
    # Dither's error diffusion at 10 bits: its passes of a new frame (fresh; under display sync those in the
    # output stages' renders it pays, vo-passes' redraw list: output_charges; while Motion's rule applies the
    # redraw list's, for its saving alone; 0 where it does not run)
    dither10: float = 0.0
    sharpen: float = 0.0
    spline36: float = 0.0
    temporal: float = 0.0
    builtin: float = 0.0
    # the mean render of a refresh's picture (mpv's redraw passes, one every refresh: Motion's, or under display
    # sync the output stages') and that picture's render at the refresh where a new frame arrives (the largest
    # `share` of them, costs), which the budget for the new frame takes into account (motion_budget; under display
    # sync without Motion, one render charged under the lead or reserved every refresh when rendering ahead;
    # 0: none read)
    between: float = 0.0
    arrival: float = 0.0
    # the new frame's passes in their order, each its share of their time (rounded; (): none read): where the next
    # frame is rendered ahead libplacebo issues them, whole, over the refreshes before it (ahead_budget)
    passes: tuple = ()
    # the output stages' renders the frame was charged (costs' `per_frame`; 1 where none was due: the audio
    # clock, Motion's rule; 0 where they were due and none was charged, a redraw list not known to be renewed:
    # player_fit._tier_costs): a cached reading is of that count only (Cache.get), and one of 0 is not stored
    renders: float = 1.0
    # Without Motion, the measured frame including one whole output render. Retained across budgets:
    # the lead charges it to the frame, the frame-ahead budget already includes it at every refresh.
    frame_with_output: float = 0.0

    output_budgeted: bool = False    # the chosen limit already reserves every output render
    redraw_sharpen: float = 0.0      # Sharpen and Dither in one whole output render, included in the stage totals
    redraw_dither: float = 0.0
    # The redraw passes charged in frame, including fractional repeats. Unlike between,
    # this remains available when the player does not budget a full render per refresh.
    redraw_total: float = 0.0
    chroma_back: float = 0.0  # estimated Spline36 time over colour decoding, from this frame's decoder
    chroma_decode: float = 0.0  # colour conversion Spline36 or Bilinear would absorb

    @property
    def built_in_redraw_sharpen(self):
        """The output time switching Sharpen off can save, including for saved readings.
        A shader of the viewer's can use the same pass name while built-in Sharpen is off."""
        return self.redraw_sharpen if self.sharpen else 0.0


# Restore's luma net's GPU time as a share of Double Stream's, measured in the player on the RX 9070 XT
# (Restore's passes less its chroma part beside Double Movie,
# against Double Stream's passes in its place; 720p and 1080p sources, 8- and 10-bit): Vulkan matrix
# cores 0.13 at 1080p -> 2160p and 0.20 at 720p -> 1440p and 2160p, plain Vulkan 0.15-0.18, Direct3D 11
# 0.13-0.15. The largest, rounded up. Both
# follow the source pixels. Used only for a prediction (an estimate on another GPU): the next reading
# measures it.
RESTORE_LUMA_SHARE = 0.21


# Where Chroma runs, replacing it brings back Spline36's two passes. One includes the colour
# decoding that Chroma pays separately. Estimate their extra time from that decoder on this
# frame. Keep the older estimates as lower bounds, also used without a separate timer.
# The reference GPU, with and without reshaping, and the measurements behind the bounds
# are in docs/plugins/chroma.md, Cost.
SPLINE36_SHARE = 0.74
SPLINE36_DOUBLED_SHARE = 0.42
SPLINE36_BY_DECODE = {'color decoding': 4.6, 'color decoding, reshaping': 1.9,
                      'color decoding, color encoding': 4.2}


# Double Movie's GPU time as a share of Double Max's, both on Vulkan matrix cores (Double Max runs only
# there) at 1080p -> 2160p on the RX 9070 XT, timed in one session by Double Max's ship gate: 3.23 of
# 12.80 ms by the pass timers (0.252), 2.90 of 12.70 ms by throughput (0.228); docs/plugins/double.md,
# "Cost". The larger, rounded up, so the saving predicted is the smallest measured. In the player
# (by the passes): 0.238-0.243 (3.30 of 13.68 ms at 1080p -> 2160p, 1.51 of 6.35 at 720p ->
# 1440p), so it stays. Used only for a prediction (an estimate on another GPU): the next reading measures it.
MOVIE_SHARE = 0.26


# Mitchell's scaling (mpv's dscale) as a share of Downscale's time, where Mitchell takes its place, at the
# four ratios of docs/plugins/downscale.md, "Cost", on the RX 9070 XT: Vulkan 0.74 / 0.79 / 0.61 / 0.36
# and Direct3D 11 0.72 / 0.77 / 0.51 / 0.33, by the passes. The largest, rounded up, so the
# saving predicted is the smallest measured. By the whole frame in the player (2160p HDR10 and HLG and a
# 1440p source shown at 1080p and 1440p): Direct3D 11 0.53-0.80, the
# same share. Used only for a prediction: the next reading measures it.
MITCHELL_SHARE = 0.80

# On Vulkan the whole frame saved 0.00-0.03 ms there (Downscale's passes 0.15-0.32 ms; shares 0.87-1.00 with
# matrix cores, 0.90-1.00 without): with Mitchell, vo-passes show a pass more besides its two scaling passes. So
# on Vulkan Mitchell in Downscale's place saves nothing measurable, and is not taken.
MITCHELL_SHARE_VULKAN = 1.0


def mitchell_estimate(downscale_ms, api):
    """Mitchell's time in Downscale's place (Downscale's measured downscale_ms) on api, mpv's rendering API
    ('vulkan', 'd3d11'; another or unknown: Direct3D 11's share)."""
    share = MITCHELL_SHARE_VULKAN if api == 'vulkan' else MITCHELL_SHARE
    return share * downscale_ms if downscale_ms else 0.0


# Double Stream's GPU time as a share of Double Movie's, per renderer: the largest measured in the player on
# the RX 9070 XT with the shipped Double Stream, rounded up, so the saving predicted is the smallest measured.
# Fit acts only on a GPU that cannot keep up, so the full-load readings are the regime that matters. Direct3D
# 11: 0.42-0.44 at 113-120 fps (tests/test_quality_tiers_mpv.py, 1080p60 at 1.89x-2.0x: 3.96-4.22 of 9.52 ms;
# 0.439 at 113 fps), 0.331-0.344 at 23.976 fps (1080p sources shown at 3840x2160, 720p at 2560x1440 and
# 3840x2160, 5 cells), and 0.635 by the ship gate's own timing (not the player). Plain Vulkan 0.350-0.358 and
# matrix cores 0.487-0.626, by the passes only: no full-load reading yet. A share too small is corrected only
# within a play (stepped readings are not cached): a GPU would take Double Stream, drop frames for about 4 s
# and take Upscale, at every play; erring towards Upscale never drops frames. What it costs: at 23.976 fps, if
# the true share is 0.338, a GPU about 5.6-6.2 times as slow on Direct3D 11 takes Upscale where Double Stream
# would fit (design 11.20, Known gaps). Used only for a prediction (an estimate on another GPU): the next
# reading measures it.
STREAM_SHARE_D3D11 = 0.45
STREAM_SHARE_VULKAN = 0.36              # Vulkan without the matrix-core programs (a GPU without them)
STREAM_SHARE_MMA = 0.63                 # Vulkan with them


def stream_share(api, mma=False):
    """Double Stream's share of Double Movie's time on api, mpv's rendering API ('vulkan', 'd3d11'), with the
    matrix-core programs (mma, Vulkan only) or not; another or unknown API: the largest share."""
    if api == 'vulkan':
        return STREAM_SHARE_MMA if mma else STREAM_SHARE_VULKAN
    if api == 'd3d11':
        return STREAM_SHARE_D3D11
    return max(STREAM_SHARE_D3D11, STREAM_SHARE_VULKAN, STREAM_SHARE_MMA)


def stream_estimate(double_ms, api, mma=False):
    """Double Stream's time in Double Movie's place, from Double Movie's (measured or estimated) double_ms,
    on api with or without the matrix-core programs (stream_share)."""
    return stream_share(api, mma) * double_ms if double_ms else 0.0


def movie_from_stream(stream_ms, api, mma=False):
    """Double Movie's time where Double Stream runs in its place as Fit to this GPU's step, from Double
    Stream's measured stream_ms on api (stream_share): the basis of Upscale's estimate there."""
    return stream_ms / stream_share(api, mma) if stream_ms else 0.0


def movie_estimate(double_ms):
    """Double Movie's time in Double Max's place, from Double Max's measured double_ms."""
    return MOVIE_SHARE * double_ms if double_ms else 0.0


# The step up (design 11.20, "The step up"): Double Max's time predicted from Double Movie's measured time, before
# Double Max has run on this chain. Double Movie's share of Double Max's time (MOVIE_SHARE's measurements): 0.228
# by throughput, 0.238-0.252 by the passes. The smallest, rounded down, so the time predicted is the largest
# measured. Used only to decide whether Double Max is tried: its own readings decide then.
MAX_SHARE = 0.22
UP_NAME = 'Double Max in place of Double Movie'
UP_STEPS = ('up',)      # the cache entry's `stepped` of a chain read with the step up: it ages as a stepped chain's


def max_estimate(movie_ms):
    """Double Max's time in Double Movie's place, from Double Movie's measured movie_ms."""
    return movie_ms / MAX_SHARE if movie_ms else 0.0


def up_frame(cost):
    """The whole frame expected with Double Max in Double Movie's place, from a reading of the chain with Double
    Movie; None where Double Movie's passes were not timed."""
    if not cost.double:
        return None
    return cost.frame - cost.double + max_estimate(cost.double)


def room(frame, budget_ms):
    """The frame fits the budget beyond the readings' noise (NOISE): the step up is taken, and kept, only then."""
    return frame is not None and bool(budget_ms) and frame * (1 + NOISE) <= budget_ms


# The candidate steps' shares, measured in the player on the RX 9070 XT:
# what runs in a stage's place as a share of the stage's passes, the largest measured (so the saving predicted is
# the smallest measured), rounded up. Used only for a prediction: the next reading measures it.
# Shown at 3840x2160 from a 1080p SDR and a 2160p HDR10 source, on Vulkan matrix cores, plain Vulkan and
# Direct3D 11; by the passes (the whole frame swings with the clocks); each figure is the mean of a cell's two
# runs, and a share is the largest of those means, rounded up:
BUILTIN_DEBAND_SHARE = 0.60            # Vulkan: 0.27-0.59 of Deband's passes
BUILTIN_DEBAND_SHARE_D3D11 = 1.30      # 0.57-1.30; 1.30 the 2160p source's two-run mean (1.29 and 1.32): more
                                       # than Deband there, so it saves nothing
# Switching to temporal blue noise also removes work around the two Dither passes.
# Saving per ms of those passes on the RX 9070 XT, rounded down separately for
# fresh frames and redraws (docs/plugins/dither.md, Cost). Fit reads the chain again
# after taking the step. It cannot correct an underestimate when it skips the step.
DITHER_FRESH_SAVING = {'dither': 1.15, 'dither10': 1.35}
DITHER_REDRAW_SAVING = {'dither': 1.30, 'dither10': 1.85}
# The blue-noise render still takes time. In particular, manual 10-bit diffusion
# can already be using 16-bit stages, leaving less work to save.
DITHER_REDRAW_LIMIT = 0.80
# Temporal's part of Denoise's passes per renderer and level ('medium' keeps grain, 'strong' removes it), over
# three runs at two window sizes, 720p to 2160p sources (the 2160p film over six runs on two days, and read as HLG
# too): the smallest with any one reading left out, rounded down, as it is the saving
TEMPORAL_SHARE = {('vulkan', 'medium'): 0.09, ('vulkan', 'strong'): 0.10, ('d3d11', 'medium'): 0.13,
                  ('d3d11', 'strong'): 0.04}
BILINEAR_SHARE = 0.36                  # Bilinear: 0.23-0.36 of Spline36's passes


def builtin_deband_estimate(deband_ms, api):
    """mpv's built-in deband's time in Deband's place (Deband's measured deband_ms) on api ('vulkan', 'd3d11';
    another or unknown: the larger share, Direct3D 11's)."""
    share = BUILTIN_DEBAND_SHARE if api == 'vulkan' else BUILTIN_DEBAND_SHARE_D3D11
    return share * deband_ms if deband_ms else 0.0


def temporal_estimate(denoise_ms, api=None, level=None):
    """What Denoise's Temporal part takes of Denoise's passes (denoise_ms, with Temporal on) on api ('vulkan',
    'd3d11') at level ('medium', 'strong'); another or unknown renderer or level: the smallest share."""
    share = TEMPORAL_SHARE.get((api, level), min(TEMPORAL_SHARE.values()))
    return share * denoise_ms if denoise_ms else 0.0


def restore_luma_estimate(double_ms):
    """Restore's luma net's time where Double Stream (measured double_ms) gives way to Upscale."""
    return RESTORE_LUMA_SHARE * double_ms if double_ms else 0.0


def costs(vo_passes, newest=None, refreshes=None, share=None, per_frame=None, direct=False):
    """Costs from mpv's vo-passes, or None without timings. `newest`: only each pass's last `newest`
    samples count (those rendered since the picture changed: mpv keeps a pass's samples when what
    it runs changes, so its average mixes the old chain or size in for up to SAMPLES frames); fewer
    than MIN_SAMPLES are no reading, and so is a pass without samples then (_recent). A timer that has not
    answered reads as about 2^56 ns (seen on Direct3D 11): such a reply is no measurement (as
    picture_status.render_cost). The refreshes' pictures (between, arrival: refresh_pictures) from the last
    `refreshes` redraw renders (None: `newest`), `share` of them at a new frame's refresh. `per_frame`: the output
    stages' renders a new frame pays under display sync (output_charges, with `direct`), added whole to the frame,
    and Dither's and Sharpen's passes in them to their own costs; None where the redraw list is not read (the
    audio clock, a redraw list mpv no longer renews, and Motion's rule: `refreshes`, whose pictures hold them).
    With one whole output render charged, between and arrival both use that same render's measured time."""
    fresh = vo_passes.get('fresh') if isinstance(vo_passes, dict) else None
    if not isinstance(fresh, list) or (newest is not None and newest < MIN_SAMPLES):
        return None
    times = [(str(p.get('desc', '')), _recent(p, newest)) for p in fresh
             if isinstance(p, dict) and isinstance(p.get('avg'), (int, float))]
    if not times or any(v is None or not 0 <= v < 1e9 for _, v in times):
        return None
    redraw = vo_passes.get('redraw')
    between, arrival = refresh_pictures(redraw, refreshes if refreshes is not None else newest, share)
    charged = refreshes is None and per_frame is not None
    out = output_charges(fresh, redraw, newest, per_frame, direct) if charged else []
    if out is None:
        return None
    redraw_total = sum(ms for _, ms in out)
    if charged and per_frame == 1 and not direct and between:
        # An untimed-window reading uses each pass's reported average. Use precisely the render
        # included in the total, even when that average differs from the samples still listed.
        between = arrival = redraw_total

    def ms(prefixes):
        return sum(v for desc, v in times if desc.startswith(prefixes)) / 1e6

    def ms_out(prefixes):
        return sum(v for desc, v in out if desc.startswith(prefixes))
    # Under Motion, a refresh's picture already includes Dither. Read its passes for the
    # depth-specific saving, without charging them again to the new frame.
    dithering = [(desc, ns / 1e6) for desc, ns in times if desc.startswith(DITHER_PASSES)]
    dithering.extend((desc, ms) for desc, ms in out if desc.startswith(DITHER_PASSES))
    if (refreshes is not None and isinstance(redraw, list)
            and not any('8-bit' in desc or '10-bit' in desc for desc, _ in dithering)):
        # The calibration pass alone does not identify the depth. Use the render with the dither pass.
        rows = [p for p in redraw if isinstance(p, dict) and str(p.get('desc', '')).startswith(DITHER_PASSES)]
        if rows:
            dithering = output_charges([], rows, refreshes) or []
    dither = sum(ms for _, ms in dithering)
    ten = any('10-bit' in desc for desc, _ in dithering)
    chroma = ms(CHROMA_PASSES)
    back = decode = 0.0
    if chroma:
        for desc, ns in times:
            if desc in SPLINE36_BY_DECODE:
                decode += ns / 1e6
                back += ns * SPLINE36_BY_DECODE[desc] / 1e6
    return Costs(sum(v for _, v in times) / 1e6 + redraw_total, ms(DOUBLE_PASSES), ms(RESTORE_PASSES),
                 ms(RESTORE_CHROMA_PASSES), chroma=chroma, chroma_back=back, chroma_decode=decode,
                 downscale=ms(DOWNSCALE_PASSES), deband=ms(DEBAND_PASSES), dither=0.0 if ten else dither,
                 denoise=ms(DENOISE_PASSES), sharpen=ms(SHARPEN_PASSES) + ms_out(SHARPEN_PASSES),
                 dither10=dither if ten else 0.0,
                 spline36=sum(v for desc, v in times if SPLINE36_CHROMA in desc) / 1e6, between=between,
                 arrival=arrival, passes=pass_shares(v for _, v in times),
                 renders=float(per_frame) if charged else 1.0,
                 redraw_sharpen=ms_out(SHARPEN_PASSES), redraw_dither=ms_out(DITHER_PASSES), redraw_total=redraw_total)


def _recent(p, newest):
    """A vo-passes pass's time, in ns: the mean of its last `newest` samples (those rendered since the picture
    changed, costs), else its average; None where `newest` is asked and the pass has an empty samples list
    (libplacebo's for a pass with no timings: its average 0 is no time)."""
    samples = p.get('samples')
    if newest is not None and isinstance(samples, list):
        recent = [v for v in samples[-newest:] if isinstance(v, (int, float))]     # oldest first
        return sum(recent) / len(recent) if recent else None
    return p['avg']


def output_charges(fresh, redraw, newest=None, renders=1.0, direct=False):
    """[(desc, ms)]: the output stages' renders a new frame pays under display sync, `renders` of them (the
    refreshes per new frame, or 1 where only its own counts: player_fit._output_renders). mpv renders them at
    every refresh from the frame mixer's cache (vo-passes' redraw list, libplacebo's blend stage), and each of
    their passes counts: libplacebo's own (frame mixing with the colour encoding, its dithering, the OSD's overlay,
    nameless ones) and the output stages' hooks (Dither, Room, Sharpen at Output, the user's Output shaders), each
    by its last `newest` samples (_recent). `direct`: frames shown at one refresh, which mpv renders whole where
    it does not cache them, their output stages in the fresh list (player_fit._output_direct): a pass named there
    too counts renders - 1 (where a pass of the frame's own stages has a hook's name, that hook loses one render
    there); one the fresh list does not name counts every render: the fresh list is the last new frame's render,
    which names the output stages' hooks only where that frame was rendered whole, not where it came from the
    cache (frame mixing and its dithering, which run only at the cached frames' renders, 2 x (renders - 1),
    count (2 - renders) renders more than they run). [] without a redraw list; None where a timer has not
    answered (about 2^56 ns, as in costs) or a pass has no samples."""
    if not isinstance(redraw, list):
        return []
    ran = {str(p.get('desc', '')) for p in fresh or () if isinstance(p, dict)} if direct else set()
    charges = []
    for p in redraw:
        if not isinstance(p, dict) or not isinstance(p.get('avg'), (int, float)):
            continue
        value = _recent(p, newest)
        if value is None or not 0 <= value < 1e9:
            return None
        desc = str(p.get('desc', ''))
        charges.append((desc, value / 1e6 * (renders - 1 if desc in ran else renders)))
    return charges


def pass_shares(times):
    """Costs.passes from the new frame's pass times in their order: each one's share of their sum, rounded."""
    times = [float(v) for v in times]
    total = sum(times)
    return tuple(round(v / total, 4) for v in times) if total > 0 else ()


def refresh_pictures(passes, count=None, share=None):
    """While Motion runs: (mean, at a new frame's refresh) render of a refresh's picture, in ms, from mpv's redraw
    passes (one picture every refresh), (0, 0) where there are none or a timer has not answered. Each render's
    time is the sum of its passes' samples, aligned from the newest (`count`: how many renders, those since the
    picture changed; None: all kept); at a new frame's refresh: the mean of the largest `share` of them (the
    refreshes where a new frame arrives, rate / display: measured the dearer ones, design 11.20); without
    samples, or without `share`, the mean."""
    if not isinstance(passes, list):
        return 0.0, 0.0
    rows, mean = [], 0.0
    for p in passes:
        if not isinstance(p, dict) or not isinstance(p.get('avg'), (int, float)):
            continue
        if not 0 <= p['avg'] < 1e9:
            return 0.0, 0.0
        samples = [v for v in (p.get('samples') or []) if isinstance(v, (int, float))]
        if count is not None:
            samples = samples[-max(1, int(count)):]
        if any(not 0 <= v < 1e9 for v in samples):
            return 0.0, 0.0
        rows.append(samples)
        mean += sum(samples) / len(samples) if samples else p['avg']
    if not rows:
        return 0.0, 0.0
    mean /= 1e6
    n = min(len(r) for r in rows)
    if not share or n < MIN_SAMPLES:
        return mean, mean
    renders = sorted((sum(r[len(r) - n + i] for r in rows) / 1e6 for i in range(n)), reverse=True)
    top = renders[:max(1, math.ceil(min(1.0, share) * n - 1e-9))]
    return mean, max(mean, sum(top) / len(top))


def better(previous, current, margin=1.0):
    """The (cost, budget) reading closer to fitting its own limit, including any room required."""
    if previous is None:
        return current
    return min(previous, current, key=lambda pair: margin * pair[0].frame - pair[1])


def near(cost, budget_ms):
    """The cached whole frame is over the budget by no more than a single timing's noise (NOISE):
    the cache does not decide; the chain runs and is measured again."""
    return budget_ms < cost.frame <= budget_ms * (1 + NOISE)


def budget(fps, display_fps=None, motion=False, speed=1.0, between=None, sync=False, ahead=(), api=None):
    """The time the whole frame Fit to this GPU measures (one new frame's render) may take, in ms: one frame at
    the playback speed (`fps`: the rate after mpv's filters, one frame per field where it deinterlaces; at speed
    s the frames come s times as often), or one refresh where the display is slower than the frames: mpv then
    renders one frame per refresh and drops the rest unrendered, under display sync and audio sync alike
    (measured at 2x to 4x, design 11.20). While Motion runs (`motion`) and the frames come slower than the
    display, the new frame shares each film frame's time with a picture every refresh (`between`: their render,
    (mean, at a new frame's refresh) in ms, Costs.between and Costs.arrival; a number: both the same):
    motion_budget. One refresh while those are not known yet, where the frames come as fast as the display or
    faster, or without a frame rate. Under display sync without Motion (`sync`) and a display faster than the
    frames, mpv repeats each frame and renders it ahead by the same lead: no more than sync_lead. Where libplacebo
    renders the next frame ahead (`ahead`: the new frame's passes, Costs.passes; (): not rendered ahead, or not
    read), its chain spreads over the refreshes before it: with Motion, ahead_budget where that is more
    (motion_budget); under display sync without Motion, ahead_budget with the repeated refreshes' renders as its
    pictures (`between`, read from mpv's redraws: the output stages; 0.10-0.13 ms measured with none there), up to
    SYNC_AHEAD_SEEN of the frame on the API (`api`, the render API; another or None: the lowest), where that is more
    than the lead leaves after its one output render; the lead while those renders are not read. None while the rate is unknown (with Motion: the
    display's rate)."""
    if motion:
        if not display_fps or display_fps <= 0:
            return None
        rate = motion_new_frames(fps, display_fps, motion, speed, between)
        if rate is None:
            return 1000.0 / float(display_fps)
        mean, arrival = pictures(between)
        return motion_budget(rate, float(display_fps), mean, arrival, ahead)
    if not fps or fps <= 0:
        return None
    rate = float(fps) * (float(speed) if speed and speed > 0 else 1.0)
    if display_fps and 0 < display_fps < rate:
        rate = float(display_fps)
    if sync and display_fps and display_fps > rate:
        mean, arrival = pictures(between)
        return repeated_budget(rate, display_fps, mean, arrival, ahead if mean else (), api).ms
    return 1000.0 / rate


class RepeatedBudget(NamedTuple):
    ms: float
    ahead: bool

    def fresh_ms(self, redraw):
        return self.ms if self.ahead else self.ms - redraw


def repeated_budget(rate, hz, mean, arrival, passes, api):
    """Compare time for fresh work. The lead includes one output render, the spread reserves them all."""
    period = 1000.0 / rate
    lead = RepeatedBudget(min(period, sync_lead(hz)), False)
    spread = ahead_budget(rate, hz, mean, arrival, passes) if passes else None
    if spread is not None:
        cap = SYNC_AHEAD_SEEN.get(api, min(SYNC_AHEAD_SEEN.values())) * period
        spread = min(spread, cap)
        if spread > lead.fresh_ms(mean):
            return RepeatedBudget(spread, True)
    return lead


def sync_lead(display_fps):
    """The new frame's budget under display sync without Motion, in ms: mpv shows it at the refresh after the
    one it was asked at, rendered ahead by MOTION_LEAD refreshes, kept MOTION_MARGIN under them (measured, design
    11.20: Fit's whole film frame had frames late from 2.3 refreshes at 24p on 120 Hz)."""
    return MOTION_LEAD / (1 + MOTION_MARGIN) * 1000.0 / float(display_fps)


def shown_ms(rate, display_fps):
    """A frame's time on the display under display sync, in ms: a whole number of refreshes where mpv resamples
    the video to it (its speed factor, the refreshes a frame over their whole number, within SYNC_RESAMPLE:
    59.5 fps on 120 Hz is two refreshes, 16.67 ms; 59.403 fps is not, 1.01005), else the frame's own."""
    rate, display_fps = float(rate), float(display_fps)
    refreshes = round(display_fps / rate)
    if refreshes >= 1 and abs(display_fps / (rate * refreshes) - 1) <= SYNC_RESAMPLE:
        return refreshes * 1000.0 / display_fps
    return 1000.0 / rate


def pictures(between):
    """(mean, at a new frame's refresh) from budget's `between`; (0, 0) when not read."""
    if isinstance(between, (tuple, list)):
        mean = float(between[0] or 0.0) if between else 0.0
        arrival = float(between[1] or 0.0) if len(between) > 1 else 0.0
    else:
        mean = arrival = float(between or 0.0)
    return (mean, max(arrival, mean)) if mean > 0 else (0.0, 0.0)


def motion_new_frames(fps, display_fps=None, motion=False, speed=1.0, between=None):
    """The new frames a second the budget is of while Motion's rule applies (motion_budget: the frames come
    slower than the display and the refreshes' pictures were read), else None."""
    if not motion or not display_fps or display_fps <= 0 or not fps or fps <= 0 or not pictures(between)[0]:
        return None
    rate = float(fps) * (float(speed) if speed and speed > 0 else 1.0)
    return rate if rate < display_fps else None


def motion_budget(rate, display_fps, mean, arrival=None, ahead=()):
    """The new frame's budget while Motion runs, in ms: a new film frame is judged against
    the frame's time, Motion's pictures in between against one refresh. `rate`: new frames a second, below the
    display's; `mean`: the mean render of a refresh's picture (mpv renders one every refresh); `arrival`: that
    picture's render at the refresh where a new frame arrives (more than the others, measured; None: the mean).

    That refresh renders the new frame (F) and its picture (A); the others their picture (M, from the mean). The
    smaller of two limits holds:
    - Keeping pace: a film frame's time holds its new frame and every refresh's picture in it,
      F + n·mean <= MOTION_PACE·T / (1 + MOTION_MARGIN) (n = display / rate refreshes per film frame,
      T = 1000 / rate).
    - No refresh shown late: mpv renders ahead, so a refresh's render may run past its refresh while the
      pictures before it are already rendered (measured, design 11.20).
      Any k refreshes in a row, with the most new frames k refreshes can hold (j = ceil(k·rate / display)), must
      render within k - 1 + MOTION_LEAD / (1 + MOTION_MARGIN) refreshes:
      j·(F + A) + (k - j)·M <= (k - 1 + MOTION_LEAD / (1 + MOTION_MARGIN))·R, for k up to LEAD_WINDOW (longer
      runs approach keeping pace).
    Where libplacebo renders the next frame ahead (`ahead`: the new frame's passes, Costs.passes; (): not), the
    budget is ahead_budget's where that is more, keeping pace at MOTION_PACE_AHEAD (measured with it).
    MOTION_PACE and MOTION_LEAD are where late pictures started (measured, design 11.20); MOTION_MARGIN is the
    spread of that edge between visits, kept to spare.
    Never below MIN_BUDGET_MS: a budget so small that nothing fits (the refreshes' pictures take the time
    themselves: Motion's own rule, 11.17) says frames drop and gives nothing up."""
    refresh = 1000.0 / display_fps
    arrival = max(mean, arrival if arrival is not None else mean)
    share = rate / display_fps                          # refreshes where a new frame arrives
    middle = max(0.0, (mean - share * arrival) / (1 - share))
    margin = 1 + MOTION_MARGIN
    allowed = MOTION_PACE * 1000.0 / rate / margin - display_fps / rate * mean     # keeping pace
    lead = MOTION_LEAD / margin
    for k in range(1, LEAD_WINDOW + 1):
        news = math.ceil(k * share - 1e-9)
        time = (k - 1 + lead) * refresh
        allowed = min(allowed, (time - news * arrival - (k - news) * middle) / news)
    spread = ahead_budget(rate, display_fps, mean, arrival, ahead)
    if spread is not None:
        allowed = max(allowed, spread)
    return max(MIN_BUDGET_MS, allowed)


def ahead_issue(passes, calls):
    """The share of the next frame's chain each of its `calls` refreshes issues where libplacebo renders it ahead
    (libplacebo 0023 pl_gpu_record_issue, 0024): `passes`, their shares in order (Costs.passes); each refresh
    issues whole passes while it has issued less than what is left over the refreshes left (a pass of no time goes
    with the one before it); the last issues the rest."""
    left, i, out = float(sum(passes)), 0, []
    for calls_left in range(calls, 0, -1):
        amount, issued = left / calls_left, 0.0
        while i < len(passes) and (calls_left == 1 or issued < amount or not passes[i]):
            issued += passes[i]
            i += 1
        left = max(left - issued, 0.0)
        out.append(issued)
    return out


def ahead_budget(rate, display_fps, mean, arrival, passes):
    """The new frame's budget where libplacebo renders the next frame ahead, in ms, or None where that gives
    nothing (a frame shown fewer than two refreshes, no passes read). `rate`: new frames a second; `mean`: the mean
    render of a refresh's picture (Motion's, mpv's redraw passes);
    `arrival`: that picture's render at a new frame's refresh (None: the mean); `passes`: Costs.passes.

    The next frame's chain is issued over the current frame's refreshes (num_vsyncs: the cadence of `rate` on
    `display_fps`), each refresh its picture first, then its share (ahead_issue), and the GPU runs them in order;
    a picture is late where it ends more than MOTION_LEAD / (1 + MOTION_MARGIN) refreshes after its refresh (the
    lead mpv renders by, design 11.20). The largest whole frame with no picture late over AHEAD_FRAMES frames,
    keeping pace as motion_budget does, at the pace measured with the frame ahead
    (F + n·mean <= MOTION_PACE_AHEAD·T / (1 + MOTION_MARGIN)). Measured
    (24p on 120 Hz with Motion, the frame ahead on): late from 27-30 ms where the chain was 8 equal
    passes (the frame's 41.7 ms less Motion's five pictures and each refresh's own work), 18-24 ms where it was
    one; this queue without the margin, with a picture of 3 ms, gives 27.0 and 20.7 ms. That measurement did not record the
    probe's picture times: 3 ms is what its "41.7 ms less five pictures" gives; at 2.5 ms one pass would sit at the
    measured late edge, not under it (the pace was measured with 8 equal passes only: one pass is not checked)."""
    passes = tuple(passes or ())
    if not passes or not rate or rate <= 0 or not display_fps or display_fps <= rate or sum(passes) <= 0:
        return None
    mean = max(0.0, float(mean))
    arrival = max(mean, float(arrival) if arrival is not None else mean)
    share = rate / display_fps
    middle = max(0.0, (mean - share * arrival) / (1 - share))
    edge = _ahead_edge(round(float(rate), 3), round(float(display_fps), 3), round(middle, 2), round(arrival, 2),
                       passes)
    if edge is None:
        return None
    return min(edge, MOTION_PACE_AHEAD * 1000.0 / rate / (1 + MOTION_MARGIN) - display_fps / rate * mean)


@functools.lru_cache(maxsize=64)
def _ahead_edge(rate, display_fps, mean, arrival, passes):
    total = sum(passes)
    passes = tuple(v / total for v in passes)
    per = display_fps / rate
    calls = [math.floor((f + 1) * per + 1e-9) - math.floor(f * per + 1e-9) for f in range(AHEAD_FRAMES)]
    if min(calls) < 2:
        return None
    shares = {n: ahead_issue(passes, n) for n in set(calls)}
    refresh = 1000.0 / display_fps
    lead = MOTION_LEAD / (1 + MOTION_MARGIN) * refresh

    def late(frame):
        gpu = t = 0.0
        for f, n in enumerate(calls):
            for c, share in enumerate(shares[n]):
                gpu = max(gpu, t) + (arrival if c == 0 else mean)
                if f >= AHEAD_SETTLED and gpu - t > lead:
                    return True
                gpu += share * frame
                t += refresh
        return False

    low, high = 0.0, 1000.0 / rate
    if not late(high):
        return high
    for _ in range(40):
        middle = (low + high) / 2
        low, high = (low, middle) if late(middle) else (middle, high)
    return low if low > 0 else None


def downscale_after_double(scale):
    """Downscale can shrink only the doubled picture here (the window enlarges the source): Upscale in
    Double's place enlarges to the window directly, so Downscale's passes go with Double's."""
    return scale is not None and bool(getattr(scale, 'up', False))


def upscale_estimate(double_ms, scale):
    """Upscale's GPU time in Double's place, estimated from Double's measured time
    (picture_status.UPSCALE_SHARE, measured on the RX 9070 XT; an estimate elsewhere)."""
    from .picture_status import UPSCALE_SHARE
    if scale is None or not double_ms:
        return 0.0
    doubled = 4 * scale.source[0] * scale.source[1]
    return UPSCALE_SHARE * double_ms * max(1.0, scale.shown[0] * scale.shown[1] / doubled)


# The steps saving() reads of the steps taken with a step: what one step saves depends on no other.
SAVING_READS = frozenset({'chroma', 'bilinear', 'denoise_temporal', 'double', 'max', 'restore'})


def _redraw_dither_saving(step, cost, redraw):
    estimate = redraw * DITHER_REDRAW_SAVING[step]
    charged = cost.redraw_total or cost.renders * cost.between  # earlier saved readings have only between
    if charged:
        available = max(0.0, charged - cost.built_in_redraw_sharpen)
        estimate = min(estimate, available * DITHER_REDRAW_LIMIT)
    return estimate


def _spline36(cost, steps):
    share = SPLINE36_DOUBLED_SHARE if cost.double and 'double' not in steps else SPLINE36_SHARE
    return max(cost.chroma * share, cost.chroma_back)


def saving(step, cost, scale=None, steps=()):
    """The ms a step saves on the chain cost was measured on (0 where the chain has nothing it
    takes away: Double not doubling, Restore not running, a 4:2:2 Restore without a chroma net,
    Chroma not running, Double Max not the model, Double Stream unable to take Double Movie's place,
    Downscale not shrinking). `steps`: the steps taken with it. Upscale in place of Double Stream gives Restore's luma net back (cost.luma_back), which
    Restore off, taken with it, then saves as well. Spline36 in place of Chroma saves Chroma's passes
    less Spline36's estimated time (_spline36), Double Movie in Double Max's place, Double Max's
    less Double Movie's (cost.movie); Mitchell in Downscale's place, Downscale's less Mitchell's
    (cost.mitchell, estimated for the API; else MITCHELL_SHARE). Double Stream in Double Movie's place saves Double Movie's time (Double Max's
    estimated Double Movie, with 'max') less Double Stream's (cost.stream, estimated from it) and Restore's
    luma net, which steps aside while Double Stream doubles; only where that net runs (Restore on). Upscale
    in place of Double replaces whichever model runs (Upscale estimated from Double Movie's time) and, where
    Downscale shrinks the doubled picture, Downscale's passes too."""
    if step == 'chroma':
        return max(0.0, cost.chroma - _spline36(cost, steps))
    if step == 'max':
        return 0.0 if 'double' in steps or not cost.movie else max(0.0, cost.double - cost.movie)
    if step == 'stream':
        luma = cost.restore - cost.restore_chroma
        if 'double' in steps or 'restore' in steps or not cost.stream or luma <= 0:
            return 0.0
        if cost.movie and 'max' not in steps:
            return 0.0      # Double Max doubles: Double Stream takes only Double Movie's place
        return max(0.0, (cost.movie or cost.double) - cost.stream + luma)
    if step == 'downscale':
        if 'double' in steps and cost.double and downscale_after_double(scale):
            return 0.0      # gone with Double (saving 'double')
        return max(0.0, cost.downscale - (cost.mitchell or cost.downscale * MITCHELL_SHARE))
    if step == 'double':
        if not cost.double:
            return 0.0
        gone = cost.downscale if downscale_after_double(scale) else 0.0
        return max(0.0, cost.double + gone - upscale_estimate(cost.movie or cost.double, scale) - cost.luma_back)
    if step == 'restore_chroma':
        return max(0.0, cost.restore_chroma)
    if step == 'restore':
        return max(0.0, cost.restore - cost.restore_chroma) + (cost.luma_back if 'double' in steps else 0.0)
    # the candidate steps: what each stage's passes take less what runs in their place
    if step == 'deband':
        return max(0.0, cost.deband - (cost.builtin or cost.deband * BUILTIN_DEBAND_SHARE_D3D11))
    if step in DITHER_FRESH_SAVING:
        total = getattr(cost, step)
        redraw = min(total, cost.redraw_dither)
        return max(0.0, (total - redraw) * DITHER_FRESH_SAVING[step] + _redraw_dither_saving(step, cost, redraw))
    if step == 'denoise_temporal':
        return max(0.0, cost.temporal)
    if step == 'denoise':
        return max(0.0, cost.denoise - (cost.temporal if 'denoise_temporal' in steps else 0.0))
    if step == 'sharpen':
        return max(0.0, cost.sharpen)
    if step == 'bilinear':
        spline36 = cost.spline36
        if not spline36 and 'chroma' in steps and cost.chroma:
            # The share is of both Spline36 passes, including colour conversion. The Chroma
            # step already claims any saving down to Spline36. Never credit that part twice.
            extra = _spline36(cost, steps)
            bilinear = (extra + cost.chroma_decode) * BILINEAR_SHARE
            return max(0.0, min(extra, cost.chroma) + cost.chroma_decode - bilinear)
        return max(0.0, spline36 * (1 - BILINEAR_SHARE))
    raise ValueError(step)


class OutputGains(NamedTuple):
    """Extra time for fresh work after removing output work, including a shared cap on two steps."""
    dither_step: str
    sharpen: float
    dither: float
    both: float

    def gain(self, steps):
        if self.dither_step in steps:
            return self.both if 'sharpen' in steps else self.dither
        return self.sharpen if 'sharpen' in steps else 0.0


def with_repeated_output(cost, renders):
    """Reprice a frame measured with one output render when undoing earlier Fit steps.
    Charge every extra refresh even if some frames render whole. Keep both steps'
    redraw savings on the same number of renders as the cost they can save."""
    extra = renders - 1
    depth = 'dither10' if cost.dither10 else 'dither'
    return cost._replace(frame=cost.frame_with_output + extra * cost.between, renders=renders,
                         redraw_total=cost.between * renders, redraw_dither=cost.redraw_dither * renders,
                         redraw_sharpen=cost.redraw_sharpen * renders,
                         sharpen=cost.sharpen + extra * cost.built_in_redraw_sharpen,
                         **{depth: getattr(cost, depth) + extra * cost.redraw_dither})


def output_projection(cost, rate, hz, api):
    """Separate what the steps remove from the fresh frame and what they free in its budget."""
    sharpen = cost.built_in_redraw_sharpen
    depth = 'dither10' if cost.dither10 else 'dither'
    dither = min(getattr(cost, depth), cost.redraw_dither)
    if not (sharpen or dither):
        return cost, None
    fresh = cost._replace(sharpen=cost.sharpen - sharpen, redraw_dither=0.0,
                          **{depth: getattr(cost, depth) - dither})
    dither_saved = _redraw_dither_saving(depth, cost, dither)

    def capacity(saved):
        redraw = max(0.0, cost.between - saved)
        return repeated_budget(rate, hz, redraw, redraw, cost.passes, api).fresh_ms(redraw)

    before = capacity(0.0)
    return fresh, OutputGains(depth, capacity(sharpen) - before, capacity(dither_saved) - before,
                              capacity(sharpen + dither_saved) - before)


def predict(cost, steps, scale=None, output=None):
    """Predicted frame at the original limit: less fresh work and any extra time a cheaper refresh allows."""
    saved = sum(saving(step, cost, scale, steps) for step in steps)
    return cost.frame - saved - (output.gain(steps) if output else 0)


class Decision(NamedTuple):
    steps: tuple        # the steps to take now, in order (empty: none)
    fits: bool          # the frame fits the budget with them
    frame: float        # the whole frame they leave, in ms (predicted)


def _through(decision, groups, parents):
    """Keep the ladder entry through which each implied change was taken, before zero savings are forgotten."""
    if parents is not None:
        for group in groups:
            for parent in group:
                for step in IMPLIES.get(parent, ()):
                    if step in group and step in decision.steps:
                        parents[step] = parent
    return decision


def decide(cost, budget_ms, scale=None, taken=(), whole=False, plan=None, motion=False, parents=None, output=None):
    """The steps to take now: those of the first combination (in the plan's mode; ranked: combinations, RANKED or
    MOTION_RANKED with `motion` (Motion's Partial or Smooth runs) then the candidates on) that
    holds every step taken and whose predicted frame fits budget_ms, less the steps taken and those that save
    nothing on this chain. A step the plan does not allow is never taken (what an allowed step holds is taken
    with it: Restore off turns Restore's chroma net off too, IMPLIES). If supplied, the empty dict `parents`
    receives the ladder entry responsible for each implied step, for later plan changes. `whole`: cost is of the whole chain (the
    cache), so the steps taken still save their part of it; otherwise cost is a reading of the chain as it runs
    with them, and they save nothing more. None when the frame fits as it is, or when no combination would make
    it fit: then nothing is given up (fits False), unless the plan says 'most': then every step it allows that
    saves is taken, and fits stays False."""
    plan = plan or DEFAULT_PLAN
    now = predict(cost, taken, scale, output) if whole else cost.frame
    if now <= budget_ms:
        return Decision((), True, now)
    taken = tuple(taken)
    allowed = set(plan.allowed) | set(taken)
    known = {}

    def save(step, reads):
        """saving() on this chain, once per step and `reads` (the steps taken with it that saving() reads)."""
        key = (step, reads)
        if key not in known:
            known[key] = saving(step, cost, scale, reads)
        return known[key]

    def frame_of(steps):
        steps = tuple(steps) + (taken if whole else ())        # predict(), each saving read once
        reads = SAVING_READS.intersection(steps)
        return cost.frame - sum(save(step, reads) for step in steps) - (output.gain(steps) if output else 0)

    def saves(step, reads):
        if step == 'chroma' and 'bilinear' in reads and cost.chroma and not cost.spline36:
            # Spline36 alone may be slower. Retain the step that enables Bilinear if the pair saves time.
            return save('bilinear', reads) > 0
        return save(step, reads) > 0 or (output is not None and output.gain((step,)) > 0)

    if plan.mode in ('cumulative', 'prune'):
        return _in_order(plan, taken, allowed, frame_of, saves, budget_ms, now, parents)
    # each combination's steps that save on this chain; a set of steps judged once (another combination that
    # leaves the same steps gives the same frame and rank)
    judged = set()
    if plan.mode == 'least':
        best = None
        lost = {}
        for reads, open_ in _judged(plan, frozenset(allowed), taken, False):
            steps = tuple(step for step in open_ if saves(step, reads))
            if not steps or steps in judged:
                continue
            judged.add(steps)
            frame = frame_of(steps)
            if frame > budget_ms:
                continue
            for s in steps:
                if s not in lost:
                    lost[s] = loss(s, scale)
            losses = [lost[s] for s in steps]
            rank = (sum(x is None for x in losses), sum(x for x in losses if x is not None), len(steps))
            if best is None or rank < best[0]:
                best = (rank, steps, frame, open_)
        if best is not None:
            _, steps, frame, open_ = best
            return _through(Decision(ordered(steps), True, frame), (taken + open_,), parents)
    else:
        for reads, open_ in _judged(plan, frozenset(allowed), taken, motion):
            steps = tuple(step for step in open_ if saves(step, reads))
            if not steps or steps in judged:
                continue
            judged.add(steps)
            frame = frame_of(steps)
            if frame <= budget_ms:
                return _through(Decision(ordered(steps), True, frame), (taken + open_,), parents)
    every = closure([s for s in plan.order if s in allowed] + list(taken))
    decision = _most(plan, tuple(s for s in every if s not in taken and saves(s, every)),
                     frame_of, now)
    return _through(decision, (every,), parents)


@functools.lru_cache(maxsize=16)
def _judged(plan, allowed, taken, motion):
    """What decide() judges for a plan, the steps it may take (`allowed`, the taken ones among them) and those
    taken, whatever the chain costs: per combination, in the mode's order, (reads, open): the steps saving() reads
    of it (SAVING_READS) and its steps not taken. Only a combination that holds every step taken and no step the
    plan does not allow (unless an allowed step holds it, IMPLIES) is judged. Ranked: combinations(plan, motion).
    'least': each set of the free steps (allowed, not taken) that holds what its steps hold, with the taken ones;
    the other sets are the same combination again (about two thirds of the 2^n with the whole ladder on)."""
    def held(step, combination):
        return any(step in IMPLIES.get(other, ()) for other in combination if other in allowed)

    def judged(combination):
        return set(taken) <= set(combination) and not any(
            step not in allowed and not held(step, combination) for step in combination)

    if plan.mode == 'least':
        # each set as bits over ALL_STEPS (pipeline order): closure() of the set and the taken steps, built up
        # from the set less its lowest step
        free = [s for s in plan.order if s in allowed and s not in taken]
        bit = {s: 1 << i for i, s in enumerate(ALL_STEPS)}
        index = {s: i for i, s in enumerate(free)}
        holds = [sum(1 << index[t] for t in IMPLIES.get(s, ()) if t in index) for s in free]
        adds = [bit[s] | sum(bit[t] for t in IMPLIES.get(s, ())) for s in free]
        start = sum({bit[s] for s in closure(taken)})
        closed, bits = [0] * (1 << len(free)), [start] * (1 << len(free))
        steps_of = {}
        found = []
        for mask in range(1, 1 << len(free)):
            low = mask & -mask
            closed[mask] = closed[mask ^ low] | low | holds[low.bit_length() - 1]
            bits[mask] = bits[mask ^ low] | adds[low.bit_length() - 1]
            if closed[mask] == mask:
                b = bits[mask]
                if b not in steps_of:
                    steps_of[b] = tuple(s for s in ALL_STEPS if b & bit[s])
                found.append(steps_of[b])
    else:
        found = combinations(plan, motion)
    reads_of = {}
    out = []
    for c in found:
        if judged(c):
            reads = SAVING_READS.intersection(c)
            out.append((reads_of.setdefault(reads, reads), tuple(s for s in c if s not in taken)))
    return tuple(out)


def _in_order(plan, taken, allowed, frame_of, saves, budget_ms, now, parents=None):
    """The ladder's In order modes: each step in the ladder's order (with what it holds) until the frame fits;
    'prune' then gives back each earlier step the frame no longer needs, the latest first."""
    held = closure(taken)
    steps, added = list(held), []
    frame = frame_of([step for step in held if step not in taken])
    while frame > budget_ms:
        remaining = [step for step in plan.order if step in allowed and step not in steps]
        # A step already taken can mask both alternatives separately (Double Stream, versus giving up
        # Double and Restore together). After the single steps, consider those pairs in ladder order.
        pairs = itertools.combinations(remaining, 2) if steps else ()
        choices = [(s,) for s in remaining]
        if 'chroma' in remaining and 'bilinear' in remaining:
            # Spline36 may cost more than Chroma. If only Bilinear helps, try both as soon as
            # the ladder has reached both steps, before giving up anything further down.
            at = max(remaining.index('chroma'), remaining.index('bilinear')) + 1
            choices.insert(at, ('chroma', 'bilinear'))
        for group in itertools.chain(choices, pairs):
            trial = list(closure([*steps, *group]))
            trial_frame = frame_of([s for s in trial if s not in taken])
            if trial_frame >= frame:
                continue
            added.append([s for s in trial if s not in steps])
            steps, frame = trial, trial_frame
            break       # another step can change what an earlier one saves
        else:
            break       # no remaining step lowers this frame
    if frame <= budget_ms and plan.mode == 'prune':
        for group in reversed(added[:-1]):
            keep = [s for s in steps if s not in group]
            if any(g in IMPLIES.get(s, ()) for s in keep for g in group):
                continue        # still held by a later step
            trial = frame_of([s for s in keep if s not in taken])
            if trial <= budget_ms:
                steps, frame = keep, trial
    chosen = tuple(s for s in steps if s not in taken and saves(s, tuple(steps)))
    if frame <= budget_ms and chosen:
        decision = Decision(ordered(chosen), True, frame)
    else:
        decision = _most(plan, chosen, frame_of, now)
    # Keep the ladder entry for newly counted passes (e.g. Restore off's chroma on a new track)
    # even when this decision didn't take that entry itself.
    return _through(decision, [held, *added], parents)


def _most(plan, steps, frame_of, now):
    """When no combination fits: nothing is given up (frames drop) or, with plan.nothing 'most', every step that
    saves is taken (frames still drop)."""
    if plan.nothing == 'most' and steps:
        return Decision(ordered(steps), False, frame_of(steps))
    return Decision((), False, now)


def ordered(steps):
    """steps in pipeline order (ALL_STEPS), each once."""
    return tuple(step for step in ALL_STEPS if step in steps)


class Cause(NamedTuple):
    """Denoise is why Fit to this GPU gives something up (denoise_cause)."""
    ms: float           # Denoise's passes per frame (measured)
    steps: tuple        # the steps the frame would need without Denoise, in pipeline order (empty: none)
    drops: bool         # frames drop with Denoise, and would not without it


# Denoise's own steps: what Fit to this GPU gives up of Denoise is not given up for it
DENOISE_STEPS = ('denoise_temporal', 'denoise')


def denoise_cause(cost, budget_ms, decision, scale=None, taken=(), whole=False, plan=None, motion=False, output=None):
    """Denoise's part in `decision` (decide's, on the same arguments): a Cause where, with Denoise's passes taken out
    of the frame, the decision would give up less (an earlier combination of the plan's, or none) or the frame
    would fit where it does not; its steps are those it would then take (less those taken). None where Denoise does
    not run, where its passes are not why (the same steps without them, or the frame would not fit either), and
    where Fit to this GPU turns Denoise off (its own row says so). Denoise without Temporal is Denoise's own step,
    never counted as given up for it."""
    if cost.denoise <= 0 or 'denoise' in taken or 'denoise' in decision.steps:
        return None
    without = cost._replace(frame=cost.frame - cost.denoise, denoise=0.0, temporal=0.0)
    alt = decide(without, budget_ms, scale, taken, whole, plan, motion, output=output)
    if not alt.fits:
        return None
    others = {step for step in decision.steps if step not in DENOISE_STEPS}
    if decision.fits and set(alt.steps) == others:
        return None
    return Cause(cost.denoise, ordered(alt.steps), not decision.fits)


def upscale_lead(ratio):
    """Double's lead over Upscale in dB at this scale (UPSCALE_LEAD, interpolated; the ends held)."""
    if not ratio:
        return None
    table = UPSCALE_LEAD
    if ratio <= table[0][0]:
        return table[0][1]
    for (r0, v0), (r1, v1) in zip(table, table[1:]):
        if ratio <= r1:
            return v0 + (v1 - v0) * (ratio - r0) / (r1 - r0)
    return table[-1][1]


def loss(step, scale=None):
    """The fidelity a step gives up in dB (LOSS_DB; Double's from UPSCALE_LEAD at the scale), or None: no figure
    on the rank's scale."""
    if step == 'double':
        source = getattr(scale, 'source', None)
        return upscale_lead(scale.shown[1] / source[1]) if source and source[1] else None
    return LOSS_DB.get(step)


class Plan(NamedTuple):
    """How Fit to this GPU steps down for the preset in effect: the ladder's order, the steps it
    may take now (on in the ladder, their condition holds, no lock of the preset holds their stage), how the
    ladder runs (MODES) and what it does when no step makes the frame fit ('nothing': give up nothing and say
    frames drop; 'most': take every step that saves, frames still drop)."""
    order: tuple = LADDER
    allowed: frozenset = ON_AS_SHIPPED
    mode: str = 'ranked'
    nothing: str = 'nothing'


DEFAULT_PLAN = Plan()


def closure(steps):
    """steps with every step they hold (IMPLIES), in pipeline order."""
    out = set(steps)
    for step in tuple(out):
        out.update(IMPLIES.get(step, ()))
    return ordered(out)


def _colex(order, usable):
    """Every combination of the `usable` steps (with what they hold), ranked as the players rank them: by the
    latest step it holds in `order`, then the next latest, and so on (the empty one first)."""
    index = {step: i for i, step in enumerate(order)}
    usable = [s for s in order if s in usable]
    seen, out = set(), []
    for mask in range(1 << len(usable)):
        combo = frozenset(closure([s for i, s in enumerate(usable) if mask >> i & 1]))
        if combo not in seen:
            seen.add(combo)
            out.append(combo)
    out.sort(key=lambda c: sorted((index.get(s, len(order)) for s in c), reverse=True))
    return [ordered(c) for c in out]


@functools.lru_cache(maxsize=16)
def combinations(plan, motion=False):
    """The combinations the ranked mode tries, in order: where the ladder keeps the shipped steps first in their
    shipped order, RANKED (MOTION_RANKED with `motion`), then again with each combination of the candidates that
    are on (colex, in the ladder's order: the shipped ladder's Sharpen off, then mpv built-in in place of Deband,
    last); else the colex order of the whole ladder."""
    head = plan.order[:len(STEPS)]
    if head == LADDER[:len(STEPS)]:
        extra = [s for s in plan.order[len(STEPS):] if s in plan.allowed]
        # a candidate may hold a shipped step (Denoise off holds Denoise without Temporal): each combination once
        seen, out = set(), []
        for x in _colex(extra, extra):
            for c in (MOTION_RANKED if motion else RANKED):
                if frozenset(c) | frozenset(x) not in seen:
                    seen.add(frozenset(c) | frozenset(x))
                    out.append(tuple(c) + tuple(s for s in x if s not in c))
        return tuple(out)
    return tuple(_colex(plan.order, set(plan.allowed) | SHIPPED))


# --------------------------------------------------------------------------------------- status texts
def timing(frame, budget_ms, fps, between=None, hz=None, synced=False, ahead=False):
    """'14.0 of 16.7 ms per frame at 59.94 fps'; while Motion's rule applies (motion_budget: `between`, the
    refreshes' pictures, at `hz`), the new frame against its budget and Motion's pictures against a refresh:
    '9.5 of 11.7 ms per new frame at 23.976 fps · Motion 2.2 of 8.3 ms a refresh at 120 Hz'. Under display sync
    with the lead as the budget (`synced`, sync_lead): '… per frame at 23.976 fps, 2 refreshes ahead'. Where the
    next frame is rendered ahead (`ahead`: the budget is ahead_budget's, with Motion or under display sync):
    '…, rendered ahead' after the new frame's part."""
    early = ', rendered ahead' if ahead else ''
    if between and hz:
        return (f'{frame:.1f} of {budget_ms:.1f} ms per new frame at {fps:g} fps{early} · '
                f'Motion {between:.1f} of {1000.0 / hz:.1f} ms a refresh at {hz:g} Hz')
    lead = f', {MOTION_LEAD / (1 + MOTION_MARGIN):g} refreshes ahead' if synced and not ahead else ''
    return f'{frame:.1f} of {budget_ms:.1f} ms per frame at {fps:g} fps{lead}{early}'


def shown(steps):
    """The steps taken that change what runs, in pipeline order: Double Movie in Double Max's place and Double
    Stream in Double Movie's say nothing once Upscale is in Double's place (no doubler runs), nor Denoise without
    Temporal once Denoise is off, or Restore luma only once Restore is off."""
    included = {step for entry in steps for step in IMPLIES.get(entry, ())}
    return tuple(step for step in ordered(steps) if step not in included)


def value(auto, steps, drops, measuring=False, up=False):
    """The Post-processing row's value: 'Auto', 'Auto · 1 step down', 'Auto · 1 step up' (`up`: the step up is in
    effect and nothing is stepped down), 'Auto · measuring…',
    'Auto · frames drop'; 'Keep my choices' (with ' · frames drop' while they do)."""
    steps = shown(steps)
    if not auto:
        return 'Keep my choices' + (' · frames drop' if drops else '')
    if steps:
        return f'Auto · {len(steps)} step{"s" if len(steps) > 1 else ""} down' + (' · frames drop' if drops else '')
    if drops:
        return 'Auto · frames drop'
    if up:
        return 'Auto · 1 step up'
    return 'Auto · measuring…' if measuring else 'Auto'


def line(auto, steps, drops, cost=None, budget_ms=None, fps=None, cached=False, measuring=False, preparing=(),
         stream_off='', motion=None, denoise=None, up=False, ahead=False):
    """What Fit to this GPU did for this video, for its page, the I overlay ('Fit to this GPU: '
    before it) and the tooltip; '' while there is nothing to say (no video, nothing measured).
    Only the steps that change what runs (shown); `preparing`: steps whose stand-in is being prepared.
    `stream_off`: why Double Stream could not take Double Movie's place, where Fit to this GPU gave up more
    (Upscale in Double's place) or frames drop: said at the end (off means off). `motion`: (the refreshes'
    pictures in ms, the display's rate) while Motion's rule for the new frame applies (timing). `denoise`: a Cause
    whose steps are all the frame would need without Denoise, where Denoise is why steps are taken or frames drop:
    'without Denoise (6.0 ms) the frame would fit with nothing given up' (denoise_without). `up`: the step up is
    in effect (UP_NAME), said where nothing is stepped down and no frame drops; `cached` is then of the step up."""
    when = timing(cost.frame, budget_ms, fps, *(motion or ()), ahead=ahead) if cost is not None and budget_ms and fps else ''
    steps = shown(steps)
    parts = []
    if not auto:
        parts = ['Keep my choices'] + (['frames drop'] if drops else []) + ([when] if when else [])
    elif steps:
        parts = [STEP_NAMES[step] + (' (being prepared)' if step in preparing else '') for step in steps]
        if cached:
            parts[-1] += ' (measured before on this GPU)'
        parts += ([when] if when else []) + (['frames still drop'] if drops else [])
    elif drops:
        parts = ['Frames drop'] + ([when] if when else []) + ['no lighter step makes the frame fit, so nothing is given up']
    elif up:
        parts = [UP_NAME + (' (measured before on this GPU)' if cached else '')] + ([when] if when else [])
    elif measuring:
        parts = ['Measuring this GPU…']
    elif when:
        parts = ['Everything runs', when]
    if denoise is not None and parts:
        parts.append(denoise_without(denoise, steps))
    if auto and stream_off and parts:
        parts.append(f'{STEP_NAMES["stream"]} not available: {stream_off}')
    return ' · '.join(parts)


# What each step gives up, where Denoise is why it was taken (the Noise reduction row: denoise_costs)
GIVEN_UP = {'restore_chroma': "Restore's chroma", 'restore': 'Restore', 'chroma': 'Chroma', 'max': 'Double Max',
            'stream': 'Double Movie', 'double': 'Double', 'downscale': 'Downscale', 'dither10': 'error diffusion',
            'deband': 'Deband', 'bilinear': 'Spline36', 'dither': 'error diffusion', 'sharpen': 'Sharpen'}


def denoise_needs(cause):
    """The names of the steps the frame would need without Denoise (Denoise's own steps are not among them)."""
    return [STEP_NAMES[step] for step in shown(cause.steps) if step not in DENOISE_STEPS]


def denoise_without(cause, steps):
    """The Fit line's part where Denoise is why (line): 'without Denoise (6.0 ms) the frame would fit', with what it
    would then need ('with Restore luma only'), or, where steps are taken, 'with nothing given up'."""
    rest = denoise_needs(cause)
    text = f'without Denoise ({cause.ms:.1f} ms) the frame would fit'
    return text + (f' with {", ".join(rest)}' if rest else ' with nothing given up' if shown(steps) else '')


def denoise_given(cause, steps):
    """The steps taken for Denoise's sake: those taken (shown) that the frame would not need without it, less
    Denoise's own; Restore's chroma is not named once all of Restore is."""
    return tuple(step for step in shown(steps) if step not in cause.steps and step not in DENOISE_STEPS)


def denoise_costs(cause, steps):
    """The Noise reduction row's and status's ending where Denoise is why: ' · costs Double on this GPU' (what was
    given up for it: denoise_given), else ' · frames drop with it'; '' without a cause."""
    if cause is None:
        return ''
    given = denoise_given(cause, steps)
    if given:
        return f' · costs {", ".join(dict.fromkeys(GIVEN_UP[step] for step in given))} on this GPU'
    return ' · frames drop with it' if cause.drops else ''


def denoise_note(cause, steps, budget_ms):
    """The player's note, once a launch, where Denoise is why (design 11.20): what was given up for it or that frames
    drop, what Denoise takes, and what the frame would need without it."""
    given = denoise_given(cause, steps)
    took = f'Denoise takes {cause.ms:.1f} ms of each {budget_ms:.1f} ms frame'
    rest = denoise_needs(cause)
    fit = 'Without it, the frame would fit' + (f' with {", ".join(rest)}' if rest else '')
    if given:
        what = ', '.join(dict.fromkeys(GIVEN_UP[step] for step in given))
        return f'Noise reduction costs {what} on this GPU: {took}. {fit}{"" if rest else " with nothing given up"}.'
    return f'Frames drop with Noise reduction on this GPU: {took}. {fit}.'


# --------------------------------------------------------------------------------------- the GPU
def gpu_identity():
    """The hardware graphics adapters as (name, vendor, device, driver version) tuples, from DXGI, in
    its order in the player's process (the first is Direct3D 11's default adapter; mpv is told to use
    it where there are several: d3d11_adapter). () where DXGI cannot say (another OS, no DXGI)."""
    if sys.platform != 'win32':
        return ()
    try:
        return _dxgi_identity()
    except Exception:       # noqa: BLE001 - no DXGI: nothing to key on
        return ()


_IDENTITY = []


def identity():
    """gpu_identity(), asked once per process."""
    if not _IDENTITY:
        _IDENTITY.append(gpu_identity())
    return _IDENTITY[0]


class _PowerStatus(ctypes.Structure):
    """SYSTEM_POWER_STATUS."""
    _fields_ = [('ac', ctypes.c_ubyte), ('battery', ctypes.c_ubyte), ('percent', ctypes.c_ubyte),
                ('saver', ctypes.c_ubyte), ('life', ctypes.c_ulong), ('full', ctypes.c_ulong)]


def system_power():
    """The power the PC runs on, as Windows says (GetSystemPowerStatus): 'battery' on a laptop's battery,
    'energy saver' with Windows' energy saver on (since Windows 11 24H2 it can be on with mains power too),
    'battery, energy saver' with both, '' on mains power with the saver off, on a PC without a battery, or where
    Windows cannot say. A laptop's GPU may run slower on its battery or with the saver on (not measured here)."""
    status = _power_status()
    if status is None:      # no answer: keyed as on mains power
        return ''
    return ', '.join(part for part, on in (('battery', status.ac == 0), ('energy saver', status.saver == 1)) if on)


def _power_status():
    """Windows' SYSTEM_POWER_STATUS, or None where it gives none (another system, the call fails)."""
    if sys.platform != 'win32':
        return None
    status = _PowerStatus()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return None
    except Exception:       # noqa: BLE001 - no answer
        return None
    return status


def system_mains():
    """Windows says the PC is on mains power (ACLineStatus 1, as a PC without a battery reports too). False on
    the battery and where Windows cannot say (255, no answer): what must not run on a battery asks this, while
    the cache's key (system_power) takes "cannot say" as mains power."""
    status = _power_status()
    return status is not None and status.ac == 1


def mains_power():
    """system_mains() at the moment of asking; tests pin it."""
    return system_mains()


def power_source():
    """system_power() at the moment of asking: part of a chain's cache key where it is not '' (on mains power
    with the energy saver off the key is as before, so a desktop's readings stay valid); tests pin it."""
    return system_power()


# GUID_POWER_SAVING_STATUS: the energy saver turned on or off (SYSTEM_POWER_STATUS's own documentation sends a
# change of it to this notification, not to PBT_APMPOWERSTATUSCHANGE).
_SAVER_GUID = (0xE00958C0, 0xC213, 0x4ACE, (0xAC, 0x77, 0xFE, 0xCC, 0xED, 0x2E, 0xEE, 0xA5))


class _Guid(ctypes.Structure):
    _fields_ = [('a', ctypes.c_ulong), ('b', ctypes.c_ushort), ('c', ctypes.c_ushort), ('d', ctypes.c_ubyte * 8)]


def notify_saver(hwnd):
    """Asks Windows to send the window `hwnd` WM_POWERBROADCAST (PBT_POWERSETTINGCHANGE) when the energy saver
    turns on or off: the handle to give stop_notify, or None where it cannot."""
    if sys.platform != 'win32' or not hwnd:
        return None
    a, b, c, d = _SAVER_GUID
    guid = _Guid(a, b, c, (ctypes.c_ubyte * 8)(*d))
    try:
        register = ctypes.WinDLL('user32').RegisterPowerSettingNotification     # its own copy: argtypes set here
        register.restype = ctypes.c_void_p
        register.argtypes = (ctypes.c_void_p, ctypes.POINTER(_Guid), ctypes.c_ulong)
        return register(hwnd, ctypes.byref(guid), 0) or None      # DEVICE_NOTIFY_WINDOW_HANDLE
    except Exception:       # noqa: BLE001 - not offered: the change is seen at the next status message or file
        return None


def stop_notify(handle):
    """Gives up a notify_saver handle: True where Windows did."""
    if not handle:
        return False
    try:
        return bool(ctypes.windll.user32.UnregisterPowerSettingNotification(ctypes.c_void_p(handle)))
    except Exception:       # noqa: BLE001
        return False


def d3d11_adapter(adapters=None):
    """The adapter the player tells mpv to render on with Direct3D 11 (`--d3d11-adapter`, gpu_api.arguments)
    where DXGI lists more than one: DXGI's first in the player's process (Windows puts the GPU preferred
    for the player first), by its description. mpv takes the first adapter whose description starts with
    the name given (case-insensitively), so a name another adapter's description also starts with is
    ambiguous: then nothing is passed (None), mpv takes its own default, and which GPU renders is not known
    (rendering_adapter). None with one adapter or none: mpv's default is then the only one."""
    adapters = identity() if adapters is None else adapters
    if len(adapters) < 2:
        return None
    first = adapters[0]
    name = str(first[0] or '')
    if not name or any(str(a[0] or '').lower().startswith(name.lower()) and tuple(a[1:3]) != tuple(first[1:3])
                       for a in adapters[1:]):
        return None
    return name


def rendering_adapter(api, vulkan_device=None):
    """The adapter mpv renders on, as a gpu_identity() tuple, or None while unknown: on Vulkan the
    device libplacebo picks (matrix_cores.device(), matched to DXGI's list by vendor and device for
    its driver version; None when the probe found none). On Direct3D 11 DXGI's first adapter: mpv's
    default, the only hardware adapter where there is one; with several, the one mpv is told to use
    (d3d11_adapter); None where its name is ambiguous, so nothing is passed and mpv's choice is not
    known (measured, never cached). Checked against mpv's own log (its Device ID line) in
    tests/test_quality_tiers_mpv.py."""
    adapters = identity()
    if api == 'vulkan':
        if vulkan_device is None:
            return None
        found = next((a for a in adapters if (a[1], a[2]) == (vulkan_device.vendor, vulkan_device.device_id)), None)
        return found or (vulkan_device.name, vulkan_device.vendor, vulkan_device.device_id, '')
    if len(adapters) > 1 and d3d11_adapter(adapters) is None:
        return None
    return adapters[0] if adapters else None


INTEGRATED_UP_TO = 512 << 20    # bytes of dedicated memory: up to this, DXGI's adapter is an integrated GPU's carve-out


_MEMORY = []


def adapter_memory():
    """{(vendor, device): (dedicated video memory, shared system memory)} in bytes for the hardware adapters,
    from DXGI, asked once per process; {} where DXGI cannot say."""
    if not _MEMORY:
        found = {}
        if sys.platform == 'win32':
            try:
                _dxgi_identity(found)
            except Exception:       # noqa: BLE001 - no DXGI: not known
                found = {}
        _MEMORY.append(found)
    return _MEMORY[0]


def video_memory(api, vulkan_device=None):
    """(bytes, integrated) of the GPU mpv renders on (rendering_adapter: the same adapter on Vulkan and
    Direct3D 11, found in DXGI's list by vendor and device), or None while not known. A discrete GPU counts
    its dedicated video memory. An integrated GPU renders from shared system memory: it counts its dedicated
    and shared memory together (DXGI's SharedSystemMemory, the part of system memory Windows lets it use).
    Integrated: by Vulkan's device type where `vulkan_device` comes from the Vulkan probe and is this adapter
    (an APU's carve-out may be set to several GiB; on Direct3D 11 matrix_cores.answered()), else by DXGI's
    dedicated memory up to INTEGRATED_UP_TO."""
    adapter = rendering_adapter(api, vulkan_device)
    if adapter is None:
        return None
    memory = adapter_memory().get((adapter[1], adapter[2]))
    if memory is None:
        return None
    dedicated, shared = memory
    if (vulkan_device is not None and getattr(vulkan_device, 'source', '') == 'vulkan'
            and (vulkan_device.vendor, vulkan_device.device_id) == (adapter[1], adapter[2])):
        integrated = not vulkan_device.discrete
    else:
        integrated = dedicated <= INTEGRATED_UP_TO
    return (dedicated + shared, True) if integrated else (dedicated, False)


def binary(path):
    """The mpv build, as its file's name, size and time: an update replaces the file (its passes and
    their cost may change). '' when there is no such file."""
    try:
        stat = Path(path).stat()
    except (OSError, TypeError):
        return ''
    return f'{Path(path).name}:{stat.st_size}:{int(stat.st_mtime)}'


def _dxgi_identity(memory=None):
    """gpu_identity()'s tuples; with `memory` (a dict) also each adapter's (dedicated, shared) memory in it,
    by (vendor, device) (adapter_memory)."""
    import ctypes as C
    from ctypes import wintypes as W
    from .display_probe import GUID, _guid, _method, _release

    class Desc1(C.Structure):
        _fields_ = [('Description', W.WCHAR * 128), ('VendorId', W.UINT), ('DeviceId', W.UINT),
                    ('SubSysId', W.UINT), ('Revision', W.UINT), ('DedicatedVideoMemory', C.c_size_t),
                    ('DedicatedSystemMemory', C.c_size_t), ('SharedSystemMemory', C.c_size_t),
                    ('Luid', C.c_uint64), ('Flags', W.UINT)]
    factory = C.c_void_p()
    create = C.windll.dxgi.CreateDXGIFactory1
    create.argtypes = [C.POINTER(GUID), C.POINTER(C.c_void_p)]
    if create(C.byref(_guid('770aae78-f26f-4dba-a829-253c83d1b387')), C.byref(factory)) < 0 or not factory:
        return ()
    found = []
    try:
        enum1 = _method(factory, 12, C.c_long, C.c_uint, C.POINTER(C.c_void_p))
        for i in range(16):
            adapter = C.c_void_p()
            if enum1(factory, i, C.byref(adapter)) < 0 or not adapter:
                break
            try:
                desc = Desc1()
                if _method(adapter, 10, C.c_long, C.POINTER(Desc1))(adapter, C.byref(desc)) < 0 or desc.Flags & 2:
                    continue        # DXGI_ADAPTER_FLAG_SOFTWARE: the Basic Render Driver
                umd = C.c_int64()
                # IDXGIAdapter::CheckInterfaceSupport(IID_IDXGIDevice): the user-mode driver's version
                check = _method(adapter, 9, C.c_long, C.POINTER(GUID), C.POINTER(C.c_int64))
                ok = check(adapter, C.byref(_guid('54ec77fa-1377-44e6-8c32-88fd5f44c84c')), C.byref(umd)) >= 0
                v = umd.value & 0xFFFFFFFFFFFFFFFF
                driver = f'{v >> 48}.{(v >> 32) & 0xFFFF}.{(v >> 16) & 0xFFFF}.{v & 0xFFFF}' if ok else ''
                found.append((desc.Description, int(desc.VendorId), int(desc.DeviceId), driver))
                if memory is not None:
                    memory[(int(desc.VendorId), int(desc.DeviceId))] = (int(desc.DedicatedVideoMemory),
                                                                        int(desc.SharedSystemMemory))
            finally:
                _release(adapter)
    finally:
        _release(factory)
    return tuple(found)


# --------------------------------------------------------------------------------------- the cache
def cache_path():
    """%LOCALAPPDATA%\\LuxAcris\\gpu-fit.json (LUXACRIS_GPU_FIT_CACHE moves it: tests)."""
    moved = os.environ.get(CACHE_ENV)
    if moved:
        return Path(moved)
    return app_ids.local_data() / 'gpu-fit.json'


def key(parts):
    """The cache key of a chain: a digest of its parts (cache_parts in the player)."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def stepped_key(parts, steps, running):
    """The cache key of a chain as it runs with Fit to this GPU's steps: the whole chain's parts (cache_parts, the
    chain without steps), the steps in effect in order, and the shaders its stepped stages run now, by file name
    (Double Stream's file in Double Movie's place, Restore's variant beside it): a new Double Stream is another
    chain. Another key than the whole chain's (key), so neither is ever read as the other."""
    return key({**parts, 'stepped': list(ordered(steps)), 'running': sorted(running)})


def up_key(parts):
    """The cache key of a chain as it runs with Fit to this GPU's step up (Double Max in Double Movie's place): the
    whole chain's parts (cache_parts, the chain with Double Movie) and the step. Another key than the whole
    chain's and than any stepped chain's, so none is ever read as another."""
    return key({**parts, 'up': 'max'})


def late_key(up, hz):
    """The cache key of a verdict no costs can hold: mpv showed too few refreshes at the display rate `hz` while
    the chain with the step up (`up`: its up_key) ran Motion, though its costs had room. The rate is the caller's
    whole number (FitMixin._tier_up_case: 59.94 and 60 are one case); the entry keeps the frames a second it was
    found at (Cache.put's `fps`, Cache.late_fps). An entry of its own (written with UP_STEPS, so it ages and goes
    as a stepped chain's), never read as a chain's costs."""
    return key({'late': up, 'hz': hz})


def _measured_s(entry):
    """When an entry was measured (time.time() seconds): its `epoch`; None where it cannot be read (the
    local-time stamp `measured` is for reading only: a clock or time-zone change would move it)."""
    epoch = entry.get('epoch')
    if isinstance(epoch, (int, float)) and not isinstance(epoch, bool):
        return float(epoch)
    return None


def _age_key(entry):
    """What orders entries by when they were measured (_measured_s; an entry without a readable time first)."""
    measured = _measured_s(entry)
    return float('-inf') if measured is None else measured


def _within(seconds, within, now=None):
    """A time (time.time() seconds, or None) no older than `within` and not later than now."""
    return seconds is not None and 0 <= (time.time() if now is None else now) - seconds <= within


def verdict_fps(value):
    """A verdict's frames a second as an entry keeps them (Cache.put's `fps`): a whole number above 0; None for
    any other value (a hand-edited or damaged file)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _held_fps(entry, now):
    """The frames a second a verdict entry (late_key) holds at `now`: its `fps` where it was measured within
    STEPPED_S; None for none, an older one or another entry."""
    return verdict_fps(entry.get('fps')) if entry and _within(_measured_s(entry), STEPPED_S, now) else None


def _fewer_fps(entry, other, now):
    """`entry`, the newer of a chain's two entries (the file's and this player's), with the fewer frames a second
    where both hold a verdict at `now` (_held_fps): a verdict bars its frames a second and more. Where only the
    older holds one (the newer holds none: a damaged entry), the older as it is, with its own week."""
    mine, theirs = _held_fps(entry, now), _held_fps(other, now)
    if theirs is None or (mine is not None and mine <= theirs):
        return entry
    return {**entry, 'fps': theirs} if mine is not None else other


def _plays(value):
    """An entry's count of plays over the budget (`over`), 0 where it is missing or not a number."""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _stale_stepped(entry, now):
    """A stepped chain's entry older than STEPPED_S (it no longer decides: dropped when the file is written)."""
    return bool(entry.get('stepped')) and not _within(_measured_s(entry), STEPPED_S, now)


class Cache:
    """Measured whole-chain costs by key, for one set of GPUs and drivers (identity, in any order).
    A file written for another set is emptied when read: a new GPU or driver measures afresh. With
    no identity (DXGI could not say) the cache is not used: nothing would say when it is stale."""

    def __init__(self, path=None, gpu=None):
        self.path = Path(path) if path is not None else cache_path()
        self.gpu = sorted(list(adapter) for adapter in (identity() if gpu is None else gpu))
        self.entries = None
        self.invalidated = False     # the file was for other GPUs or drivers (load; cleared by put)

    def _read(self):
        """The file's entries for this identity ({} when there are none), or None when the file is
        for another identity."""
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get('version') != VERSION:
            return {}
        if data.get('gpu') != self.gpu:
            return None
        entries = data.get('entries')
        if not isinstance(entries, dict):
            return {}
        return {k: v for k, v in entries.items() if isinstance(v, dict) and _costs(v) is not None}

    def load(self):
        if self.entries is not None:
            return self.entries
        if not self.gpu:
            self.entries = {}
            return self.entries
        entries = self._read()
        self.invalidated = entries is None
        self.entries = entries or {}
        return self.entries

    def get(self, chain, within=None, renders=None):
        """The chain's measured costs, or None. `within` (seconds): only an entry measured that recently (a
        stepped chain's, STEPPED_S); one without a readable stamp, or stamped later than now, is too old.
        `renders`: the output stages' renders a new frame pays now (player_fit._tier_renders): an entry charged
        another count (Costs.renders, beyond RENDERS_SAME) is not the chain's cost now; at 0 (their count not
        known) none is."""
        entry = self.load().get(chain)
        if entry is None:
            return None
        if within is not None and not _within(_measured_s(entry), within):
            return None
        cost = _costs(entry)
        if cost is not None and renders is not None and abs(cost.renders - renders) > RENDERS_SAME * renders:
            return None
        return cost

    def late_fps(self, chain, within):
        """The frames a second a verdict of too few refreshes was found at (put's `fps`), where its entry was
        measured within `within` seconds; None where there is none."""
        entry = self.load().get(chain)
        if entry is None or not _within(_measured_s(entry), within):
            return None
        return verdict_fps(entry.get('fps'))

    def confirmed(self, chain):
        """A stepped chain's entry was stored over the budget by CONFIRM_PLAYS separate plays with no play
        between them whose readings fitted (put's `over`)."""
        entry = self.load().get(chain) or {}
        return _plays(entry.get('over')) >= CONFIRM_PLAYS and entry.get('fit_play') is None

    def put(self, chain, cost, what='', steps=None, over=None, play=None, fps=None):
        """Record a chain's measured costs and write the file (best effort: a disk that cannot be
        written only means measuring again next time). The file is read again first, so what
        another player wrote meanwhile is kept (the newer entry of a chain wins; of two as new, the file's). `steps`: the
        steps in effect where the chain ran stepped (stepped_key), kept in the entry as `stepped`
        (an entry without it is a whole chain's). `over`: with
        steps, whether these readings were over the budget (the pair a step was taken on), in the
        play `play` (one id per file played): the entry counts the separate plays that stored it
        over (`over`, the last of them `over_play`) since the first of them (`over_since`), within
        STEPPED_S of it, at one count of the output stages' renders (Costs.renders within RENDERS_SAME:
        a play at another counts afresh, as Cache.get reads the entry only at its own). Readings that fit mark their play (`fit_play`): where a later play stores
        it over, the count starts again (the fit between showed the over readings were noise); in
        the same play, before its own step, they do not. Stepped entries older than STEPPED_S are
        dropped before MAX_ENTRIES is applied, so they never push whole chains out. `fps`: a verdict of too
        few refreshes (late_key) found at that many frames a second (a whole number above 0: verdict_fps; any
        other value but None, the default, which writes the chain's costs, is no verdict, and nothing is written: a
        verdict held stays as it was, with its own week);
        where this player's entry or the file's holds one found at fewer within STEPPED_S
        (another player's), that one is kept (a verdict bars its frames a second and more), with the newer
        stamp: one entry holds one week, from the later of the two. The fewer is kept in the merge of the file's
        other chains too (_fewer_fps), so where two players' writes cross, the one that found the fewer puts it
        back at its next write."""
        if not self.gpu or (fps is not None and verdict_fps(fps) is None):
            return False
        now = time.time()
        stamp = math.floor(now * 1000) / 1000       # never later than now (an age read at once is not negative)
        entries = self.load()
        disk = self._read() or {}
        prev = entries.get(chain)
        if chain in disk and (prev is None or _age_key(disk[chain]) >= _age_key(prev)):
            prev = disk[chain]
        entry = {**cost._asdict(), 'what': what, 'measured': time.strftime('%Y-%m-%d %H:%M:%S'),
                 'epoch': stamp}
        if fps is not None:
            entry['fps'] = min(f for f in (fps, _held_fps(entries.get(chain), now), _held_fps(disk.get(chain), now))
                               if f is not None)
        if steps:
            entry['stepped'] = list(steps)
            before = prev if prev and prev.get('stepped') else {}
            since = before.get('over_since')
            counted = (isinstance(since, (int, float)) and not isinstance(since, bool)
                       and _within(float(since), STEPPED_S, now) and _same_renders(before, cost.renders))
            plays = _plays(before.get('over')) if counted else 0
            last, fit = (before.get('over_play'), before.get('fit_play')) if counted else (None, None)
            if over:
                if fit is not None and fit != play:
                    plays, last = 0, None       # a play whose readings fitted came between: counted afresh
                if plays == 0 or last != play:
                    plays, last = plays + 1, play
                    since = since if plays > 1 else stamp
                fit = None
            elif over is not None and plays:
                fit = play
            if plays:
                entry.update({'over': plays, 'over_play': last, 'over_since': since})
                if fit is not None:
                    entry['fit_play'] = fit
        entries[chain] = entry
        for k, v in disk.items():
            if k == chain:
                continue
            mine = entries.get(k)
            entries[k] = (_fewer_fps(v, mine, now) if mine is None or _age_key(v) >= _age_key(mine)
                          else _fewer_fps(mine, v, now))
        for old in [k for k, v in entries.items() if k != chain and _stale_stepped(v, now)]:
            del entries[old]
        if len(entries) > MAX_ENTRIES:
            for old in sorted(entries, key=lambda k: _age_key(entries[k]))[:len(entries) - MAX_ENTRIES]:
                del entries[old]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_file.write_text(self.path, json.dumps({'version': VERSION, 'gpu': self.gpu, 'entries': entries},
                                                         indent=1))
        except OSError:
            return False
        self.invalidated = False
        return True


def _same_renders(entry, renders):
    """The entry was charged `renders` of the output stages' renders, within RENDERS_SAME (Cache.get's rule)."""
    cost = _costs(entry)
    return cost is not None and abs(cost.renders - renders) <= RENDERS_SAME * renders


def _costs(entry):
    try:
        return Costs(*(tuple(float(v) for v in entry.get(field) or ()) if field == 'passes' else
                       bool(entry.get(field)) if field == 'output_budgeted' else
                       float(entry[field] if field in entry or field not in Costs._field_defaults
                             else Costs._field_defaults[field]) for field in Costs._fields))
    except (KeyError, TypeError, ValueError):
        return None


_CACHES = {}


def cache():
    """The process's Cache for cache_path() (a moved path gets its own)."""
    path = cache_path()
    if path not in _CACHES:
        _CACHES[path] = Cache(path)
    return _CACHES[path]
