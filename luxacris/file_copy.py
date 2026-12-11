# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy: what the mpv that writes the open video to a file is told, so the file holds the picture the
player makes of it. The one owner of what a file's picture is.

The copy is planned by a player of its own (file_copy_job): the viewer's settings, the video's own state as the
player keeps it (file_extras), the file as its display (file_setup), a window of the file's size, the video paused
at its start. What its mpv then holds (`window`: every picture option that differs from mpv's default,
picture_option) and the chain the player set (`chain`, each shader at its stage) become the file's set
(file_options):

- The file's form follows the source's kind: the player's own rule for a display
  (display_output.display_properties), asked for the file's display with the viewer's setup. An HDR source (Dolby
  Vision, HDR10, HLG, PQ) gets an HDR10 display at the peak asked (PEAK by default), of no known primaries, the
  viewer's tone choices kept. An SDR source gets an SDR display of no profile and no known primaries; the rule
  leaves its transfer and primaries to the display, and a file's display is BT.709 video (SDR_FORM). The choices
  for SDR video on an HDR output do not apply to an SDR output. Every value of the rule replaces the window's, but
  the tone curve, which the rule takes from the video (SOURCE_KEYS: the window's own).
- The picture is the chain's right before Dither: Dither's shader and Room's are not loaded (DROPPED), mpv's own
  dither is off and the picture is not quantized to a window's depth; the step to the encoder's bits is the
  output's conversion.
- No hint (there is no display to tell: the output writes the file's form), no display clock: a set rate times
  the pictures to its refreshes and leaves the sound's and the video's speed alone (SET). No subtitles in the
  picture but the track the viewer has it draw: the planning player shows that one, and its mpv's subtitle options
  (SUBTITLE: the viewer's size, position and text style as the player sets them for a display that is the file)
  and the track's id are the file's; a track of a subtitle file comes with the subtitle files in the order mpv
  numbered them (file_options' `drawn`, `subtitle_files`). Their delay is the file's own (`sub_delay` and
  Motion's lag in the file): the planning player's holds its own Motion's lag, for the monitor it is parked by.
- Motion is the player's Motion for a display at the file's rate (the set rate, else the video's): its own plan
  (FileMotion: the player's MotionMixin), then its shader for the rectangle the picture has in the file and its
  options for the level, the file's rate and the video's, under the viewer's Pictures per second cap. Nothing of
  Motion's is taken from the window. Where the plan has no picture of Motion's (at the video's own rate: the
  display is not faster than the video; under a cap below the rate's lowest step), the file has no Motion shader
  and the plan says why in the player's words. Motion's picture trails the clock by the player's motion_lag.
- The sound's delay is the film's own offset and Motion's lag where Motion runs, as the player delays the
  sound (DELAY, which file_tracks gives every track of the file); the screen's lag and the sound device's delay
  are not a file's. Which tracks the file holds and how: luxacris.file_tracks.
- The view (VIEW): what corrects the source stays (an aspect override); what fits the picture to the viewer's
  screen does not (Fill, Zoom, pan, alignment, a crop). A file holds the whole picture.

A file is not played in real time, so nothing in it is too slow: no step down applies (Fit to this GPU's steps,
Motion's too-slow rule); the planning player takes none (file_copy_job) and FileMotion knows none.

The video's own state (the choices the player keeps with a video: its library entry's extras) is the file's too,
but the view: a file holds the whole picture with the viewer's aspect correction, and no second subtitles
(file_extras).

Every field of the player's DisplaySetup (SETUP_FIELDS) and every view setting (VIEW) is decided here once; one
this module does not name stops the copy (Undecided), so a new setting of the player's is decided when it comes.
"""
import dataclasses
import types
from dataclasses import replace
from typing import NamedTuple

from . import config as C, display_output as D, display_probe as P, motion as M, player_motion as PM, view_math

PEAK = 1000                              # nits: an HDR10 file's peak where none is asked
PEAK_RANGE = D.PEAK_RANGE
# The file's displays: HDR10 (as with Windows HDR on) or SDR, of no profile and no known primaries
FILE_HDR = P.DisplayInfo(name='a file', hdr_enabled=True, hdr_supported=True, advanced_color=True)
FILE_SDR = P.DisplayInfo(name='a file', hdr_enabled=False, hdr_supported=False, advanced_color=False)
FORM = 'the form'                        # a field the file's form sets: mode, peak
KEEP = 'kept'
# Every field of the player's DisplaySetup, once: KEEP, a choice of the viewer's about the picture, which a file
# keeps; else the file's own value, where the field describes or serves the display in front of the viewer.
SETUP_FIELDS = {
    'input_range': KEEP, 'dolby_vision': KEEP, 'enhancement_layer': KEEP, 'tone_curve': KEEP,
    'tone_peak_detect': KEEP, 'tone_contrast': KEEP, 'scene_ahead': KEEP, 'dv_offsets': KEEP, 'dv_trims': KEEP,
    'dv_levels': KEEP,
    'mode': FORM, 'peak': FORM,               # the file's form: HDR10 at the peak asked, or SDR
    'tone_mapper': 'player',                  # the player maps to the file's display (a display's own mapping is not)
    'output_range': 'auto',                   # the link to a display
    'room': 'dark',                           # the viewer's room
    'icc_mode': 'off', 'icc_file': '',        # the display's colour profile
    'sdr_mode': 'as-sdr', 'sdr_white': D.DEFAULT_SDR_WHITE, 'sdr_peak': None, 'sdr_wide': False,   # SDR on HDR
    'sub_white': D.DEFAULT_SUB_WHITE,         # text subtitles' white on an HDR display: a file's, at its reference
}
SOURCE_KEYS = ('tone-mapping',)          # the rule's values that follow the video, not the display: the window's
DROPPED = ('room', 'dither')             # config.PIPELINE's stages a file's chain ends before
SET = {'dither': 'no',                   # mpv's own dither off
       'dither-depth': 'no',             # no quantizing to a window's depth: the output's conversion makes the bits
       'sid': 'no',                      # no subtitles in the picture
       'target-colorspace-hint': 'no',   # no display to hint: the output writes the file's form
       # a set rate times the pictures to its refreshes and leaves the sound's speed alone: a file has no display
       # clock to resample the sound to (without a set rate it changes nothing)
       'video-sync': 'display-desync',
       # the video at its own speed at every set rate, as the sound: mpv's display sync would play it up to 1 %
       # faster or slower to fit a display's rate (1.001 from 23.976 at 24 Hz)
       'video-sync-max-video-change': 0}
# An SDR file is BT.709 video: the display's primaries and transfer, and the exact conversion to them, as where
# the player converts SDR itself (a source of other primaries keeps its colours)
SDR_FORM = {'target-prim': 'bt.709', 'target-trc': 'bt.1886', 'gamut-mapping-mode': D.SDR_EXACT_GAMUT}
# The player's view (view_math.view_properties) and the rest of mpv's fit, once each: KEEP, what corrects the
# source, which a file keeps; else what the option does on the viewer's screen, which a file leaves out (mpv's
# default: the whole picture fit in the file).
VIEW = {
    'video-aspect-override': KEEP,       # the source's shape, as the viewer corrected it
    'video-crop': 'a crop for the shape of the screen', 'panscan': 'Fill', 'video-zoom': 'Zoom',
    'video-pan-x': 'the picture moved', 'video-pan-y': 'the picture moved',
    'video-align-x': 'the picture placed', 'video-align-y': 'the picture placed',
    'video-unscaled': 'the picture unscaled', 'keepaspect': 'the picture stretched',
}
# mpv's options that make the picture (the chain, its target and output), by how their names start: a window's
# other options (its window, input, sound, OSD, scripts, playback state) are not a file's.
PICTURE = ('glsl-', 'scale', 'cscale', 'dscale', 'tscale', 'sigmoid', 'deband', 'dither', 'target-', 'tone-mapping',
           'hdr-', 'gamut-', 'inverse-tone-mapping', 'video-output-levels', 'correct-downscaling', 'linear-',
           'interpolation', 'libplacebo-opts', 'icc-', 'brightness', 'contrast', 'saturation', 'gamma', 'hue',
           'deinterlace', 'treat-srgb', 'sdr-adjust-gamma', 'vf', 'video-sync', 'blend-subtitles', 'temporal-dither',
           'error-diffusion', 'scaler-', 'sub-hdr-peak', 'video-aspect-override', 'video-unscaled', 'keepaspect',
           'video-zoom', 'video-pan', 'video-align', 'video-crop', 'panscan', 'fbo-format', 'hwdec')
# mpv's options that style the subtitles drawn into the picture (the drawn track's: file_options), but those that
# say which subtitles are loaded or shown, which the file's set says itself
SUBTITLE = ('sub-', 'image-subs-')
NOT_SUBTITLE = ('sub-files', 'sub-file-paths', 'sub-auto', 'sub-visibility', 'sub-create-cc-track')
# Names our mpv keeps only to say that their option is deprecated or gone: asking for one writes that to the log
GONE = ('gamma-auto', 'gamut-warning', 'gamut-clipping', 'tone-mapping-desaturate',
        'tone-mapping-desaturate-exponent', 'sub-ass-line-spacing', 'sub-ass-vsfilter-aspect-compat',
        'sub-ass-vsfilter-blur-compat', 'sub-ass-hinting', 'sub-ass-shaper', 'sub-ass-force-style')
RATE = 'display-fps-override'            # the set rate: display sync at that rate, a picture a refresh
DELAY = 'audio-delay'


class Undecided(Exception):
    """A setting of the player's this module has not decided for a file: the copy is not made."""


class Video(NamedTuple):
    """What the file's set needs of the video: the rate of the frames mpv hands the renderer (the player's
    filtered_fps), its kind as the player reads it ('sdr', 'hdr': the file's form) and its turn (video-params)."""
    fps: float
    kind: str
    rotate: int = 0


class Plan(NamedTuple):
    """The file's set: mpv's options {name: value}; the seconds Motion's picture trails the clock (0 without
    Motion), which the output holds the last frame for at the video's end; and why Motion has no picture in this
    file ('' where it runs), in the player's words."""
    options: dict
    lag: float
    motion_off: str


def file_extras(extras):
    """A video's own state for its copy: `extras`, what the player's features keep with a video (a library
    entry's extras: this video's picture choices, its edition, its sound offset), with the view a file's (Fit,
    the viewer's aspect correction kept) and no second subtitle track."""
    extras = dict(extras or {})
    view = extras.pop('view', None)
    extras.pop('secondary_sid', None)
    aspect = view.get('aspect') if isinstance(view, dict) else None
    if aspect:
        extras['view'] = {'mode': 'fit', 'aspect': aspect}
    return extras


def picture_option(name):
    """Whether mpv's option `name` makes the picture (PICTURE) and is still an option (GONE)."""
    return name.startswith(PICTURE) and name not in GONE


def subtitle_option(name):
    """Whether mpv's option `name` styles the subtitles drawn into the picture (SUBTITLE, NOT_SUBTITLE)."""
    return name.startswith(SUBTITLE) and name not in NOT_SUBTITLE and name not in GONE


def same(a, b):
    """Whether two option values are one to mpv: equal as written, or numbers equal to float precision (mpv reads
    99.995 back as 99.995003)."""
    if value_argument(a) == value_argument(b):
        return True
    try:
        x, y = float(a), float(b)
    except (TypeError, ValueError):
        return False
    return abs(x - y) <= 1e-6 * max(1.0, abs(y))


def file_setup(setup, kind, peak=PEAK):
    """The player's setup for the file's display: the viewer's choices about the picture kept, every other field
    the file's own (SETUP_FIELDS); the form HDR10 at `peak` for an HDR source, SDR for an SDR one."""
    unknown = {f.name for f in dataclasses.fields(setup)} ^ set(SETUP_FIELDS)
    if unknown:
        raise Undecided(f"the display settings {sorted(unknown)} are not decided for a file")
    own = {k: v for k, v in SETUP_FIELDS.items() if v not in (KEEP, FORM)}
    return replace(setup, **own, mode='sdr' if kind == 'sdr' else 'hdr10', peak=None if kind == 'sdr' else int(peak))


def file_display(kind):
    """The file's display for a source of `kind`: SDR for SDR video, else HDR10."""
    return FILE_SDR if kind == 'sdr' else FILE_HDR


def rule(kind, setup, peak=PEAK, build=()):
    """{option: value}: the player's rule for the file's display with the viewer's setup (file_setup), the video's
    own values (SOURCE_KEYS) left out; `build`: the options of our build this mpv has (display_output.build_options).
    An SDR file's form on top (SDR_FORM)."""
    props = D.display_properties(file_setup(setup, kind, peak), file_display(kind), kind, options=tuple(build))
    return {**{k: v for k, v in props.items() if k not in SOURCE_KEYS}, **(SDR_FORM if kind == 'sdr' else {})}


class FileMotion(PM.MotionMixin):
    """The player's Motion (its MotionMixin's rules) for a file: a display at the file's rate, the video at the rate
    of the frames mpv hands the renderer, at 1x. A file is not played in real time, so nothing is too slow: no
    Motion step down, no Fit to this GPU cap (motion_slow, motion_fit none). The viewer's Pictures per second cap
    is their Motion choice and holds for the file's rate as for a display's (`cap`: fps, None for none). The
    video's parameters (its turn) and the chain before Motion answer the player's own refusals of its faster forms
    (faster_off, _motion_faster_blocked)."""
    motion_slow = motion_fit = None
    motion_running = True

    def __init__(self, level, hz, fps, video_params, chain, cap=None):
        self._level = level
        self._cap = cap
        self._rates = (hz, fps, 1.0)
        self._motion_forms = {}
        self.motion_runs = None
        self.speed = types.SimpleNamespace(value=lambda: 1.0)
        self.video_params = video_params
        self._motion_blocked = self._motion_faster_blocked({'glsl-shaders': chain})

    def _motion_level(self):
        return self._level

    def _motion_matched(self):
        return False

    def motion_cap(self):
        return self._cap

    def gpu_fit_auto(self):
        return False

    def _motion_next_frames(self):
        return True

    def _motion_rates(self):
        return self._rates

    def filtered_fps(self):
        return self._rates[1]


def file_motion(level, size, trc, hz, fps, shaders, rotate=0, chain=(), cap=None):
    """(shader path or None, Motion's glsl-shader-opts, the seconds its picture trails, why it has no picture or
    ''): the player's Motion at `level` ('off', or motion.LEVEL_IDS') for a picture of `size` (its rectangle in the
    file) and an output of `trc` ('sdr', 'pq') at `hz` (the file's rate), the video at `fps`, turned by `rotate`,
    behind `chain` (a ShaderChain: the stages before it), under the viewer's Pictures per second `cap`; the shader
    written to `shaders`."""
    if level == 'off':
        return None, {}, 0.0, 'Off'
    m = FileMotion(level, hz, fps, {'rotate': rotate},
                   chain if isinstance(chain, C.ShaderChain) else C.ShaderChain(chain), cap)
    plan = m.motion_plan(level, tuple(size), hz, fps, 1.0)
    if plan.off or plan.not_needed:
        return None, {}, 0.0, f'Off · {plan.off}' if plan.off else f'Not needed · {plan.not_needed}'
    m.motion_runs = plan
    stepped = plan.step is not None and plan.step.every > 1
    shader = M.shader_file(int(size[0]), int(size[1]), trc, shaders, stepped=stepped, faster=plan.faster)
    opts = M.shader_opts(plan.level, hz, fps, 1.0, epoch=1, pause=False,
                         step=plan.step.every if plan.step else 1, faster=bool(plan.faster))
    return shader, opts, m.motion_lag(), ''


def _stages(chain, wanted):
    """`chain` (a config.ShaderChain) with only the shaders at the stages `wanted` accepts."""
    pairs = [(path, stage) for path, stage in zip(chain, chain.stages) if wanted(stage)]
    return C.ShaderChain([path for path, _ in pairs], [stage for _, stage in pairs])


def file_options(window, chain, video, setup, level, picture, peak=PEAK, rate=None, audio_offset=0.0, build=(),
                 shaders=None, cap=None, drawn=None, subtitle_files=(), sub_delay=0.0):
    """The file's set (Plan) from the planning player's: `window`, its mpv's options that differ from mpv's default
    {name: value} (the picture's are taken, picture_option); `chain`, the config.ShaderChain it set (each shader at
    its stage); `video` (Video); `setup`, the viewer's DisplaySetup; `level`, the viewer's Motion choice ('off',
    'even', 'partial', 'smooth'); `picture`, (w, h) of the rectangle the picture has in the file (the planning
    window's own, at the file's size and view), which Motion is made for; `peak`, an HDR10 file's peak, nits;
    `rate`, the file's set rate, Hz (None: a picture a frame of the video); `audio_offset`, the film's own sound
    offset, s; `build` as in rule; `shaders`, the folder Motion's shader is written to (config.SHADER_CACHE);
    `cap`, the viewer's Pictures per second cap (player_motion's motion_cap: fps, None for none); `drawn`, mpv's
    id of the subtitle track drawn into the picture (None: none), with its style from `window` (SUBTITLE) and the
    subtitle files the planning player loaded (`subtitle_files`, in the order mpv numbered their tracks), moved
    by `sub_delay` (s: the viewer's subtitle delay) and Motion's lag."""
    unknown = set(view_math.view_properties()) - set(VIEW)
    if unknown:
        raise Undecided(f"the view settings {sorted(unknown)} are not decided for a file")
    out = {name: value for name, value in window.items()
           if (picture_option(name) or (drawn is not None and subtitle_option(name))) and VIEW.get(name, KEEP) is KEEP}
    shown = {} if drawn is None else {'sid': drawn, 'sub-auto': 'no',
                                      **({'sub-files': list(subtitle_files)} if subtitle_files else {})}
    for name, value in {**rule(video.kind, setup, peak, build), **SET, **shown}.items():
        default = D.MPV_DEFAULTS.get(name)
        if default is not None and same(value, default):
            out.pop(name, None)                  # mpv's default: the option left out
        else:
            out[name] = value
    if rate:
        out[RATE] = rate        # (the planning player's own, for its window, is no option of the picture)

    kept = _stages(chain, lambda stage: stage not in (*DROPPED, 'motion'))
    before = _stages(kept, lambda stage: C.PIPELINE.index(stage) < C.PIPELINE.index('motion'))
    shader, motion_opts, lag, why = file_motion(
        level, picture, 'sdr' if video.kind == 'sdr' else 'pq', rate or video.fps, video.fps,
        shaders if shaders is not None else C.SHADER_CACHE, rotate=video.rotate, chain=before, cap=cap)
    if shader:
        kept = kept.add('motion', str(shader))       # Motion at its stage, as the player places it
    out.pop('glsl-shaders', None)
    if kept:
        out['glsl-shaders'] = list(kept)
    opts = {**{k: v for k, v in (window.get('glsl-shader-opts') or {}).items() if not k.startswith('motion_')},
            **motion_opts}
    out.pop('glsl-shader-opts', None)
    if opts:
        out['glsl-shader-opts'] = opts
    delay = round(audio_offset + lag, 3)
    if delay:
        out[DELAY] = delay
    if drawn is not None:
        out['sub-delay'] = round(sub_delay + lag, 6)
    return Plan(out, lag, why)


# ------------------------------------------------------------------ the set as mpv's arguments
def value_argument(value):
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def filter_argument(entries):
    """mpv's `vf` property (a list of {name, label, enabled, params}) as one --vf value."""
    out = []
    for entry in entries or []:
        if entry.get('enabled') is False:
            continue
        head = (f"@{entry['label']}:" if entry.get('label') else '') + entry['name']
        params = ':'.join(f'{k}={v}' for k, v in (entry.get('params') or {}).items())
        out.append(head + ('=' + params if params else ''))
    return ','.join(out)


def arguments(options):
    """The file's set as mpv's arguments, sorted by name: a list as one -append argument an entry (a path list's
    separator differs by system), a key/value map joined."""
    out = []
    for name in sorted(options):
        value = options[name]
        if name == 'vf':
            out.append('--vf=' + filter_argument(value))
        elif isinstance(value, list):
            out.append(f'--{name}-clr')
            out += [f'--{name}-append={value_argument(v)}' for v in value]
        elif isinstance(value, dict):
            out.append(f'--{name}=' + ','.join(f'{k}={value_argument(v)}' for k, v in value.items()))
        else:
            out.append(f'--{name}={value_argument(value)}')
    return out


# ------------------------------------------------------------------ the file: its size, its encoder, the command
OUTPUT = 'gpu-next-lavc'                 # our build's output that renders for an encoder (mpv_build: PATCH)
PATCH = '0019-'                          # the patch of our mpv build that adds it
CONTAINER, EXTENSION = 'matroska', '.mkv'
SOUND = 'flac'                           # the sound written without loss
# The file's size: the video's own, or the largest of the video's shape inside a frame
SIZES = {'video': None, '1080p': (1920, 1080), '4k': (3840, 2160)}
RATES = (None, 50.0, 59.94, 60.0)        # a picture a frame of the video, or a set rate (Hz)
PEAKS = (400, 600, 800, 1000, 1500, 2000, 4000)


class Encoder(NamedTuple):
    """An HEVC encoder of our mpv build's FFmpeg: its name in the menu, FFmpeg's name, the form the output hands
    it (gpu-next-lavc-format) and its options (--ovcopts: 10 bits, a constant quality)."""
    label: str
    codec: str
    form: str
    options: str


# The GPU makers' encoders and x265 on the CPU. None is tried ahead: one that cannot write on this PC ends the
# copy with mpv's own reason (file_copy_job.write). Each GPU maker's at a constant quantizer, the one mode
# every GPU of the three has: 20 for P pictures, and for AMD's I pictures (set here); NVIDIA's and Intel's I
# and B pictures by FFmpeg's default factors (16 and 26). Intel's takes it with FFmpeg's qscale flag, the
# quantizer as
# global_quality in FFmpeg's lambda units (QP_UNITS a step; without the flag the same option asks for
# Intel's ICQ mode, which not every GPU has for HEVC)
QP_UNITS = 118      # FFmpeg's FF_QP2LAMBDA
ENCODERS = {
    'amf': Encoder('AMD GPU', 'hevc_amf', 'p010',
                   'usage=transcoding,quality=quality,profile=main10,rc=cqp,qp_i=20,qp_p=20'),
    'nvenc': Encoder('NVIDIA GPU', 'hevc_nvenc', 'p010', 'profile=main10,rc=constqp,qp=20'),
    'qsv': Encoder('Intel GPU', 'hevc_qsv', 'p010', f'profile=main10,flags=+qscale,global_quality={20 * QP_UNITS}'),
    'x265': Encoder('x265 · CPU, slower', 'libx265', 'yuv420p10', 'profile=main10,crf=18'),
}


def file_size(shape, size):
    """(w, h) of the file for a picture of `shape` (its displayed width and height, as mpv shows it) and a choice of
    SIZES: the picture's own size, or the largest of its shape inside the frame chosen, each an even number (an
    encoder's 4:2:0 picture)."""
    w, h = shape
    if w <= 0 or h <= 0:
        raise ValueError(f'no picture: {shape}')
    frame = SIZES[size]
    scale = 1.0 if frame is None else min(frame[0] / w, frame[1] / h)
    return tuple(max(2, 2 * round(side * scale / 2)) for side in (w, h))


def command(mpv, source, target, plan, size, encoder, track=None, edition=None, cache=()):
    """mpv's arguments that write `plan` (file_options' Plan) of `source` to `target`: the output at `size`, the
    encoder (ENCODERS' key), the sound track `track` (mpv's id; None: no sound) with every channel it has (mpv's
    own default for an output it does not know writes two), the edition `edition` of a video that has several
    (mpv's number; None: the video's own first), `cache` the renderer's own arguments for its compiled programs.
    The output holds the last frame for Motion's lag at the video's end (Motion lags only where the file has a
    set rate)."""
    chosen = ENCODERS[encoder]
    hold = [f'--{OUTPUT}-drain={plan.lag:.6f}'] if plan.lag else []
    sound = ['--audio=no'] if track is None else [f'--aid={track}', f'--oac={SOUND}', '--audio-channels=auto']
    played = [] if edition is None else [f'--edition={edition}']
    return [str(mpv), str(source), '--no-config', '--load-scripts=no', '--input-terminal=no', '--terminal=yes',
            *played, *cache, *arguments(plan.options), f'--vo={OUTPUT}', f'--{OUTPUT}-w={size[0]}', f'--{OUTPUT}-h={size[1]}',
            f'--{OUTPUT}-format={chosen.form}', *hold, '--untimed', f'--o={target}', f'--of={CONTAINER}',
            f'--ovc={chosen.codec}', f'--ovcopts={chosen.options}', *sound]


def motion_level(auto, level, video, rate):
    """Motion's level for the file ('off', 'even', 'partial', 'smooth'): the viewer's own (`level`), or, where
    Motion follows Auto (`auto`), what the player's Auto gives a display at the file's rate
    (player_motion.auto_answer)."""
    return PM.auto_answer(video.fps, rate or video.fps).level if auto else level
