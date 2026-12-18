# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
from pathlib import Path
import math
import os
import re
import shutil
import sys
import threading
from typing import NamedTuple
from urllib.parse import urlsplit

from . import app_ids
from .presets import said_value  # noqa: F401 (a saved value as the user reads it)

ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent)
# Quality choices beyond a height: "premium" is YouTube's enhanced-bitrate
# stream (yt-dlp notes itags 616/235 as "Premium").
PREMIUM = "premium"
# mpv built-in deband strength -> (iterations, threshold, range, grain).
DEBAND_STRENGTHS = {"Mild": (2, 24, 16, 3), "Balanced": (2, 32, 16, 4), "Strong": (3, 48, 24, 6)}
# mpv's scalers and the Double models by value: their names (picture_status, the Rescale policy's
# Double model). No menu offers mpv's scalers as a choice.
SCALERS = {"ewa_lanczossharp": "Lanczos · sharp", "spline36": "Spline36 · neutral",
           "upscale": "Upscale · faithful", "double-movie": "Double · learned"}
# mpv's scale with Rescale off and in Compare: like a browser (bilinear), so B shows exactly the
# unprocessed picture; dscale stays Mitchell (picture_properties), as on Compare's side.
PLAIN_SCALER = "bilinear"
# Double (luxacris.doubler) doubles the luma plane where Rescale's policy says so.
DOUBLER = "double-movie"
# Double Max (doubler model 'max'; docs/plugins/double.md): the largest model, for 4K60 on matrix cores only. It is
# offered only in a build that ships its weights: a model that failed its ship gates has no
# weights file (doubler.shipped), and then no choice either (docs/plugins/double.md).
DOUBLER_MAX = "double-max"
# Double Stream (doubler model 'streamed'): opt-in only: faster, less faithful
# than Double Movie; Auto never takes it. Offered, like Double Max, only in a build that ships its weights.
DOUBLER_STREAM = "double-stream"
DOUBLERS = (DOUBLER, DOUBLER_STREAM, DOUBLER_MAX)
# The policy's Double model -> luxacris.doubler's model ('clean' is Double Movie, Auto's model)
DOUBLER_MODELS = {DOUBLER: "clean", DOUBLER_STREAM: "streamed", DOUBLER_MAX: "max"}
_WEIGHTS = Path(__file__).resolve().parent / "doubler" / "weights"
if (_WEIGHTS / "b.json").is_file():
    SCALERS[DOUBLER_STREAM] = "Double Stream · learned"
if (_WEIGHTS / "a60.json").is_file():
    SCALERS[DOUBLER_MAX] = "Double Max · learned"
UPSCALER = "upscale"
# Chroma upscaler choice -> mpv cscale (4:2:0/4:2:2 chroma to full size), with Rescale on (off, and in
# Compare, chroma is bilinear). The Rescale pipeline editor offers these (rescale_pipeline); the list
# stays open for later choices. Chroma (CHROMA_PLUGIN, luxacris/chroma.py) runs at the "chroma" place
# of PIPELINE; where it is off, mpv's cscale (CHROMA_CSCALE's) scales the chroma and the player says why
# (PlayerWindow._chroma_shader).
CHROMA_PLUGIN = "chroma"
CHROMA_SCALERS = {CHROMA_PLUGIN: "Chroma · detail", "spline36": "Spline36 · neutral", "bilinear": "Bilinear"}
CHROMA_CSCALE = {CHROMA_PLUGIN: "spline36"}
# The default: Chroma · detail wherever it can run, Spline36 (CHROMA_CSCALE) elsewhere, said. Saved data
# holds only what differs from the defaults (rescale_overrides): a policy without a chroma field runs Chroma,
# and Spline36 picked is saved.
DEFAULT_CHROMA = CHROMA_PLUGIN
# Rescale (docs/local-player-design.md 11.11): one switch, on
# by default, for every Lux Acris scaling plugin. The policy is data, which the Rescale pipeline editor
# (rescale_pipeline, design 11.18) reads and writes: per axis, the ratio of the shown picture to the source (after a
# crop) picks the first band that holds it, and that band's chain may run. A band ends at its bound,
# which it includes unless it is open there (Band.below: the bound starts the next band). At
# 1:1 (in Upscale's band), and at exactly 2x after Double, nothing more runs.
RESCALE_STEPS = ("double", "upscale", "downscale")


class Band(NamedTuple):
    """One band of Rescale's table: ratios up to `bound` (inclusive; below it only, when `below`)."""
    bound: float
    chain: tuple
    below: bool = False

    def holds(self, ratio):
        return ratio < self.bound or (ratio == self.bound and not self.below)


RESCALE_BANDS = (Band(1.0, ("downscale",), below=True), Band(1.6, ("upscale",)),
                 Band(2.0, ("double", "downscale")), Band(math.inf, ("double", "upscale")))
# mpv's scale while Rescale is on: what enlarges where Upscale cannot (a GPU failure or an unwritable
# shader; the row says why). mpv's dscale (Mitchell) shrinks where Downscale cannot.
RESCALE_SCALER = "ewa_lanczossharp"
# The Double model Rescale runs: Double (Auto's model) or, where the build ships it, Double Max.
DEFAULT_RESCALE_DOUBLE = DOUBLER


class RescalePolicy(NamedTuple):
    """What Rescale runs, as the pipeline editor reads and writes it: the band table, the chroma
    upscaler (a CHROMA_SCALERS key) and the Double model (DOUBLERS)."""
    bands: tuple = RESCALE_BANDS
    chroma: str = DEFAULT_CHROMA
    double: str = DEFAULT_RESCALE_DOUBLE

    @property
    def downscales(self):
        """Downscale is in the policy (else mpv's Mitchell shrinks)."""
        return any("downscale" in band.chain for band in self.bands)

    @property
    def upscales(self):
        """Upscale is in the policy (else mpv's Lanczos enlarges)."""
        return any("upscale" in band.chain for band in self.bands)

    @property
    def double_above(self):
        """The doubler's gate: it runs where both axes grow by more than this (inf: never)."""
        lower = 0.0
        for band in self.bands:
            if "double" in band.chain:
                return lower
            lower = band.bound
        return math.inf

    def chain(self, ratio):
        """The steps that may run at this enlargement (shown / source on an axis)."""
        return next(band.chain for band in self.bands if band.holds(ratio))


# Double's threshold (RescalePolicy.double_above) the editor and saved data may set: from 1.05x (one
# step above 1x: at 1x Upscale's band would hold 1:1 alone) to 4x, in steps of RESCALE_GATE_STEP, or
# never (math.inf: no Double band). Values are snapped to the step on input and on read (snap_gate).
RESCALE_GATE_RANGE = (1.05, 4.0)
RESCALE_GATE_STEP = 0.05
RESCALE_GATE_TOLERANCE = 1e-6       # a saved 1.6000001 is 1.6, said nowhere


def snap_gate(value):
    """Double's threshold on the RESCALE_GATE_STEP grid (two decimals); a half-step rounds up (1.625
    is 1.65, 1.675 is 1.7), never to the even step as round() would. The quotient is rounded to nine
    decimals first, so a typed 1.675 (just below it in binary) counts as the half-step it is."""
    return round(math.floor(round(value / RESCALE_GATE_STEP, 9) + 0.5) * RESCALE_GATE_STEP, 2)


def rescale_bands(double_above, downscale=True, upscale=True):
    """The band table today's shaders run with the doubler's gate at double_above (1 or more, or
    inf for no Double): Downscale below 1, Upscale from 1 up to the gate (inclusive), then Double,
    followed by Downscale up to 2x and by Upscale above it. `downscale` / `upscale` False leave
    mpv's own scaler (Mitchell to shrink, Lanczos to enlarge) in the band below 1 / from 1 up to the
    gate. Each plugin acts wherever the picture shrinks or grows, so that is possible only where it
    has no other band: Downscale also takes Double's picture down below 2x, Upscale up above 2x
    (ValueError with the reason otherwise)."""
    if not double_above >= 1.0:
        raise ValueError("the doubler's gate is an enlargement of at least 1")
    if not downscale and double_above < 2.0:
        raise ValueError("Downscale also takes the doubled picture down to the window below 2×")
    if not upscale and double_above < math.inf:
        raise ValueError("Upscale also takes the doubled picture up to the window above 2×")
    bands = [Band(1.0, ("downscale",) if downscale else (), below=True),
             Band(double_above, ("upscale",) if upscale else ())]
    if double_above < 2.0:
        bands.append(Band(2.0, ("double", "downscale")))
    if double_above < math.inf:
        bands.append(Band(math.inf, ("double", "upscale")))
    return tuple(bands)


def _bands(data):
    """Band tuple from saved band data (rescale_data's form, or Bands); ValueError for any other."""
    if not isinstance(data, (list, tuple)):
        raise ValueError("the saved bands could not be read")
    bands = []
    for band in data:
        if isinstance(band, Band):
            bands.append(band)
            continue
        if not isinstance(band, dict) or not isinstance(band.get("chain"), list) or (
                ("below" in band) == ("upto" in band)):
            raise ValueError("a saved band could not be read")
        bound = band.get("below", band.get("upto"))
        if bound is not None and (isinstance(bound, bool) or not isinstance(bound, (int, float))):
            raise ValueError("a saved band's bound is not a number")
        bound = math.inf if bound is None else float(bound)
        bands.append(Band(bound, tuple(band["chain"]), "below" in band))
    bands = tuple(bands)
    if any(not isinstance(step, str) or step not in RESCALE_STEPS for band in bands for step in band.chain):
        raise ValueError("a saved band names a step this version does not have")
    gate = RescalePolicy(bands).double_above if bands else math.nan
    try:
        runnable = bool(bands) and bands == rescale_bands(gate, "downscale" in bands[0].chain,
                                                          len(bands) < 2 or "upscale" in bands[1].chain)
    except ValueError:
        runnable = False
    if not runnable:
        raise ValueError("these bands cannot run: Downscale or Mitchell below 1x, Upscale or Lanczos from 1x "
                         "up to Double's threshold, then Double with Downscale up to 2x and Upscale above")
    low, high = RESCALE_GATE_RANGE
    if gate != math.inf and not low - RESCALE_GATE_TOLERANCE <= gate <= high + RESCALE_GATE_TOLERANCE:
        raise ValueError(f"Double's threshold {gate:g}x is outside {low:g}x to {high:g}x")
    return bands


def _snapped(bands):
    """(bands with Double's threshold on the step grid, the threshold as saved or None when it was on
    the grid within RESCALE_GATE_TOLERANCE). ValueError when the snapped threshold cannot run."""
    policy = RescalePolicy(bands)
    gate = policy.double_above
    if gate == math.inf or gate == snap_gate(gate):
        return bands, None
    snapped = rescale_bands(snap_gate(gate), policy.downscales, policy.upscales)
    return snapped, (None if abs(snap_gate(gate) - gate) <= RESCALE_GATE_TOLERANCE else gate)


def read_rescale_policy(data=None):
    """(RescalePolicy, problems) from saved data (rescale_overrides' or rescale_data's dict, or None
    for the defaults), field by field: a field today's shaders cannot run (the bands must be
    rescale_bands(gate) for some gate: the doubler's //!WHEN has one lower bound, Upscale and Downscale
    run wherever the picture grows or shrinks; the chroma a CHROMA_SCALERS key; the model one of
    DOUBLERS) is replaced by its default and named in `problems`, the other fields are kept. A
    model of DOUBLERS this build does not ship (Double Stream or Double Max without its weights) is
    kept, and named: Double then stays off and says why (PlayerWindow._doubler_shader), never
    replaced by another model."""
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return RescalePolicy(), ["the saved pipeline could not be read"]
    policy, problems = RescalePolicy(), []
    if "bands" in data:
        try:
            bands, off_grid = _snapped(_bands(data["bands"]))
            policy = policy._replace(bands=bands)
            if off_grid is not None:
                problems.append(f"bands: Double's threshold {off_grid:g}x is not a step of {RESCALE_GATE_STEP:g}x: "
                                f"{policy.double_above:g}x runs")
        except (TypeError, ValueError) as error:
            problems.append(f"bands: {error}")
    # isinstance first: a list or dict is unhashable, and `in` a dict would raise
    chroma = data.get("chroma", DEFAULT_CHROMA)
    if isinstance(chroma, str) and chroma in CHROMA_SCALERS:
        policy = policy._replace(chroma=chroma)
    else:
        # said in the Playback log and the editor (PlayerWindow._rescale_problem)
        problems.append(f"the chroma upscaler {said_value(chroma)} is not known: "
                        f"{CHROMA_SCALERS[DEFAULT_CHROMA].split(' · ')[0]} runs instead")
    double = data.get("double", DEFAULT_RESCALE_DOUBLE)
    if isinstance(double, str) and double in DOUBLERS:
        policy = policy._replace(double=double)
        if double not in SCALERS:
            problems.append(f"the Double model {said_value(double)} is not in this build: Double stays off")
    else:
        problems.append(f"the Double model {said_value(double)} is not known: "
                        f"{SCALERS[DEFAULT_RESCALE_DOUBLE].split(' · ')[0]} runs instead")
    return policy, problems


def rescale_policy(data=None):
    """RescalePolicy from saved data (read_rescale_policy), ValueError for anything this build
    cannot run as given (Double Max without its weights included)."""
    policy, problems = read_rescale_policy(data)
    if problems:
        raise ValueError("; ".join(problems))
    return policy


def rescale_data(policy):
    """The whole policy as JSON-safe data (an open band's bound is None)."""
    return {"bands": [{"below" if band.below else "upto": None if band.bound == math.inf else band.bound,
                       "chain": list(band.chain)} for band in policy.bands],
            "chroma": policy.chroma, "double": policy.double}


def rescale_overrides(policy):
    """What settings store: only the fields that differ from the defaults ({} for none), so a later
    build's defaults reach every field the user (or the editor) left alone."""
    data, default = rescale_data(policy), rescale_data(RescalePolicy())
    return {key: value for key, value in data.items() if value != default[key]}


# Deinterlacing choice -> mpv deinterlace. Auto deinterlaces only frames marked
# interlaced (DVDs, 1080i Blu-rays); progressive video is left alone. Compare keeps
# it: a woven picture is not the original either.
DEINTERLACERS = {"Auto": "auto", "Off": "no"}
DEFAULT_DEINTERLACER = "Auto"
# Debander choice -> "auto" (luxacris.pmp_deband.choose picks off / quality / compressed
# per video), a Deband preset, or "builtin" for mpv's deband.
DEBANDERS = {"Auto": "auto", "Deband · compressed video": "compressed",
             "Deband · detail-preserving": "quality",
             "mpv built-in": "builtin"}
DEFAULT_DEBANDER = "Auto"
# Motion (luxacris.motion): new pictures between the film's frames on displays faster than the film,
# by mode (docs/plugins/motion.md). Remove judder is saved as "even".
MOTION_LEVELS = {"Off": "off", "Remove judder": "even", "Partial": "partial", "Smooth": "smooth"}
# Auto is the saved choice. The level it gives for this video and display is one of MOTION_LEVELS.
MOTION_AUTO = "Auto"
DEFAULT_MOTION = MOTION_AUTO
MOTION_CHOICES = {MOTION_AUTO: "auto", **MOTION_LEVELS}
# The menus' Motion is a switch with these modes behind it (player_ui.picture_rows): off, its page keeps the mode
# last in effect, saved as `motionMode` (its stored key), Remove judder until one is chosen.
MOTION_MODES = tuple(name for name, level in MOTION_LEVELS.items() if level != "off")
DEFAULT_MOTION_MODE = "Remove judder"
MOTION_MODE_SETTING = "motionMode"
# Partial's and Smooth's pictures per second (luxacris.motion_rate): the cap saved as `motionRate`, in
# pictures a second; none (the default) is the display's own rate.
MOTION_RATE_SETTING = "motionRate"
# Dithering choice -> luxacris.dither mode. Auto: Dither (error diffusion) on an 8-bit
# swapchain, libplacebo's temporal blue noise otherwise. Each choice is named by its
# method: "Dither" next to "Blue noise" would read as if blue noise were not dithering. Blue noise is
# libplacebo's with a new pattern every frame; its static form is only Compare's (luxacris.dither).
DITHERS = {"Auto": "auto", "Error diffusion": "ed", "Blue noise": "temporal"}
DEFAULT_DITHER = "Auto"
# Fit to this GPU (luxacris.quality_tiers, design 11.20): Auto steps down, in a measured order and
# visibly, when the frame would not fit on this GPU; Keep my choices never steps down (frames may
# drop, and the row says so).
GPU_FIT = {"Auto": "auto", "Keep my choices": "keep"}
DEFAULT_GPU_FIT = "Auto"
# Sharpening strength -> luxacris.sharpen mode. Auto: Medium for streams, off (left as
# mastered) for local files. With the Sharpening switch off no shader is loaded.
SHARPENERS = {"Auto": "auto", "Low": "low", "Medium": "medium", "High": "high"}
DEFAULT_SHARPENER = "Auto"
# Denoise level -> luxacris.denoise strength (docs/plugins/denoise.md): two levels named by what they do:
# one keeps film grain (the strength 'medium'), one removes
# most grain and softens fine texture. Temporal (a separate switch on the same page, off by default, for
# every level) makes the picture steadier, uses the next frame and adds no delay; each level and Temporal is its own
# luxacris.denoise strength (denoise_mode). With the Noise reduction switch off no shader is loaded.
DENOISERS = {"Denoise · keeps grain": "medium", "Denoise · removes grain": "strong"}
DEFAULT_DENOISER = "Denoise · keeps grain"
DEFAULT_DENOISE_TEMPORAL = False


def denoise_mode(label, temporal=False):
    """The luxacris.denoise strength of a DENOISERS label with Temporal on or off ('medium-temporal')."""
    return DENOISERS[label] + ("-temporal" if temporal else "")


# Artifact remover choice -> "auto" (luxacris.rca.auto picks off / detail / compressed
# per video from its codec, bitrate and release name) or a Restore preset.
RESTORERS = {"Auto": "auto", "Restore · compressed video": "compressed",
             "Restore · detail-preserving": "detail"}
DEFAULT_RESTORER = "Auto"
# Brightness, Contrast and Saturation (luxacris.levels, their definition and shader): set_picture key ->
# (lowest, highest, the sliders' step, neutral); whole numbers, as this extension's menu on other sites has them.
LEVELS = {"brightness": (-20, 20, 1, 0), "contrast": (50, 150, 5, 100), "saturation": (0, 200, 5, 100)}


def level_text(key, value):
    """A level as its row says it: Brightness '0', '+5', '−5'; Contrast and Saturation '100 %'."""
    if key == "brightness":
        return f"{value:+d}".replace("-", "\u2212") if value else "0"
    return f"{value} %"


# The text choices as they are saved (QSettings, the presets' data), by set_picture key: each label
# by its key (the right-hand side of its table), so a label's wording can change without resetting
# a saved choice. Everything else (switches, numbers) is saved as it is.
STORED_CHOICES = {'deinterlace': DEINTERLACERS, 'denoiser': DENOISERS, 'restorer': RESTORERS,
                  'debander': DEBANDERS, 'debandStrength': {name: name.lower() for name in DEBAND_STRENGTHS},
                  'motion': MOTION_CHOICES, 'sharpener': SHARPENERS, 'dither': DITHERS, 'gpuFit': GPU_FIT}
# Stored keys of choices folded into another, by set_picture key: read as that choice (a saved static blue noise
# is Blue noise, its family).
FOLDED_CHOICES = {'dither': {'static': 'temporal'}}


def stored_choice(key, value):
    """What is saved for the choice `value` of set_picture key `key`: a text choice's stored key, any
    other value unchanged."""
    table = STORED_CHOICES.get(key)
    return table.get(value, value) if table is not None and isinstance(value, str) else value


def shown_choice(key, value):
    """The label a saved text choice stands for (a folded one's: FOLDED_CHOICES); a value this build does not
    offer is returned as it is (its reader says it cannot run and runs the default)."""
    table = STORED_CHOICES.get(key)
    if table is None:
        return value
    value = next((new for old, new in FOLDED_CHOICES.get(key, {}).items() if old == value), value)
    return next((label for label, stored in table.items() if stored == value), value)


def stored_post(post):
    """A preset's post-processing choices as saved (stored_choice for each)."""
    return {key: stored_choice(key, value) for key, value in post.items()}


def shown_post(post):
    """Saved post-processing choices back to the labels the menus use (shown_choice for each)."""
    return {key: shown_choice(key, value) for key, value in post.items()}
# Store Python virtualizes LocalAppData writes, making that path unreadable to
# mpv. TEMP is shared by both processes; shaders regenerate in about 1 ms.
SHADER_CACHE = app_ids.temp_data() / "Shaders"
# Compiled GPU shaders, written and read by mpv itself.
GPU_SHADER_CACHE = SHADER_CACHE.parent / "GpuShaders"
# mpv log text of a shader that libplacebo could not compile or run.
SHADER_FAILURE = ('failed compiling', 'shader compilation failed', 'failed parsing user shader',
                  'failed to parse user shader',
                  'failed executing hook', 'failed creating shader')



# Skip translations of every manually supplied caption (which can create
# thousands of duplicate tracks). Original automatic captions and their
# language variants remain available.
YTDL_RAW_OPTIONS = "write-subs=,write-auto-subs=,sub-langs=all,extractor-args=youtube:skip=translated_subs"


def ytdl_raw_options(signin=None, started=None, copy=None, found=None, user_config=False) -> str:
    """yt-dlp options of the YouTube player's videos, with the sign-in their load decided (``signin``:
    player_source.OpenSignin, SourceMixin._signin_for) as the last word on yt-dlp's command line, after its own
    configuration: Browser sign-in's browser (local_ytdlp.SigninPage.cookie_source) and no cookie file, or the cookie
    file a page handed over and no browser, or for a page's video without one neither; only the window's own open
    without a sign-in leaves the configuration's. yt-dlp's own configuration files and plugins are not read
    (luxacris.ytdlp.CLEAN_OPTIONS) unless ``user_config``, the local player's Use my yt-dlp config and plugins, one
    setting for both players; yt-dlp never updates itself here (--no-update, as in the local player). mpv's
    %bytes% quoting keeps a path with commas intact. While LUXACRIS_DENO names no file, yt-dlp is
    told to use no JavaScript runtime (luxacris.ytdlp.runtime_options: no other Deno in its place); a Deno
    downloaded since mpv started with ``started`` is named to it (js-runtimes) when ``copy``, the yt-dlp the
    video runs, is the one the player downloaded (luxacris.ytdlp.names_runtime); ``found``: the Deno the video's
    attempt found (None: found now)."""
    from .ytdlp import CLEAN_OPTIONS, _quote, names_runtime, runtime_options
    pairs = {} if user_config else dict(CLEAN_OPTIONS)
    pairs['no-update'] = ''
    pairs.update(runtime_options(started if names_runtime(copy, user_config) else None, found))
    if signin is not None and signin.browser:
        pairs.update({'no-cookies': '', 'cookies-from-browser': signin.browser})
    elif signin is not None and signin.file:
        pairs.update({'no-cookies-from-browser': '', 'cookies': str(signin.file)})
    elif signin is not None and signin.origin == 'page':
        pairs.update({'no-cookies': '', 'no-cookies-from-browser': ''})
    return ','.join([YTDL_RAW_OPTIONS, *(f'{name}={_quote(value)}' for name, value in pairs.items())])


def format_selector(quality=0, limits=None, audio="bestaudio") -> str:
    """yt-dlp format for a Quality choice: 0 (Auto, the best stream, Premium
    included), a picture height label such as 1080, or PREMIUM. `limits` maps a
    label to the tallest coded height the source uses for it (a vertical
    1080p video is 1920 high). `audio`: the audio's part (the YouTube player's
    track: youtube_audio.selector)."""
    if quality == PREMIUM:
        return f"bestvideo[format_note*=Premium]+{audio}/bestvideo+{audio}/best"
    if isinstance(quality, bool) or not isinstance(quality, int) or quality < 0:
        raise ValueError("Resolution must be a nonnegative height")
    if not quality:
        return f"bestvideo+{audio}/best"
    limit = (limits or {}).get(quality, quality)
    # A plain height is the standard stream, never Premium's.
    video = f"[height<=?{limit}][format_note!*=?Premium]"
    selector = f"bestvideo{video}+{audio}/best[height<=?{limit}]"
    if limit == quality:
        # No source list yet (a saved preference on a fresh open): a vertical
        # video's label is its width, so try that first. Formats without a
        # width fail this filter, leaving landscape video to the height rule.
        selector = f"bestvideo[width<={quality}][height>{quality}][format_note!*=?Premium]+{audio}/" + selector
    return selector


def qualities(info) -> tuple[list, dict]:
    """Quality choices the source actually offers, best first, plus the
    label -> coded height limits for format_selector. Labels follow YouTube's
    format notes (1080p for a 1920x800 film), else the picture's short side."""
    labels, limits, premium = set(), {}, None
    formats = []
    for item in (info or {}).get("formats") or []:
        try:
            if item.get("vcodec") in (None, "none") or item.get("protocol") == "mhtml":
                continue
            width, height = int(item.get("width") or 0), int(item.get("height") or 0)
            note = str(item.get("format_note") or "")
            match = re.match(r"(\d{3,4})p", note)
        except (TypeError, ValueError):
            continue
        formats.append((width, height, note, int(match[1]) if match else None))
    # Streams without a resolution note (HLS, including Premium's) take the
    # label of a noted stream with the same picture size (1080p for 1920x800).
    noted = {(w, h): label for w, h, _, label in formats if label and (w or h)}
    for width, height, note, label in formats:
        if label is None:
            label = noted.get((width, height)) or (min(v for v in (width, height) if v) if (width or height) else 0)
        if not 100 <= label <= 4320:
            continue
        if "premium" in note.lower():
            premium = max(premium or 0, label)
            continue
        labels.add(label)
        limits[label] = max(limits.get(label, 0), height or label)
    choices = [{"value": 0, "label": "Auto"}]
    for label in sorted(labels, reverse=True):
        if premium == label:
            choices.append({"value": PREMIUM, "label": f"{label}p Premium"})
        choices.append({"value": label, "label": f"{label}p"})
    if premium and premium not in labels:
        choices.insert(1, {"value": PREMIUM, "label": f"{premium}p Premium"})
    return choices, limits


def renderer_arguments(environ=None):
    """mpv's renderer options: Vulkan by default (Direct3D 11 only if Vulkan
    cannot start, and then the player says so), LUXACRIS_GPU_API / LUXACRIS_HWDEC for
    an explicit choice (luxacris.gpu_api)."""
    from . import gpu_api
    return gpu_api.arguments(environ)


def media_source(text: str) -> str:
    """What mpv opens for the source box's text: an http(s) address as it is, or a local file's
    absolute path, as the user named it (a mapped drive stays its letter). A file on a network
    share or a disc drive is not looked at here (on the GUI thread a sleeping share holds the window
    for its timeout, and a disc spins up): mpv opens it, or says why not."""
    text = text.strip().strip('"')
    if not text:
        raise ValueError("Paste a video URL or open a local file.")
    url = urlsplit(text)
    if url.scheme in ("http", "https") and url.netloc:
        return text
    from .local_library import is_network
    path = os.path.abspath(os.path.expanduser(text))
    if is_network(path) or os.path.isfile(path):
        return path
    raise ValueError("Use an http(s) video URL or an existing local file.")


class MissingOverride(FileNotFoundError):
    """A LUXACRIS_<NAME> switch names a file that is not there. Off means off: no other copy is taken in
    its place (the checkout's .tools, the frozen build's, PATH); the message names the switch."""


def missing_override(variable: str, value: str, name: str, what: str = 'a file') -> str:
    """The reason a switch that names no file gives (MissingOverride's; luxacris.ytdlp's for
    LUXACRIS_YT_DLP and LUXACRIS_DENO): it names the switch, and that no other copy runs."""
    return (f"{variable} names {value}, which is not {what}. Correct {variable} or unset it; "
            f"no other {name} is used in its place.")


def executable(name: str) -> str | None:
    """The program `name`: the file LUXACRIS_<NAME> names (MissingOverride when it names none), else the
    security update (mpv, frozen), the .tools copy, the one beside Python, PATH's (never for mpv in an
    installed player); or None. A source checkout's mpv is its own build only (checkout_mpv; MissingBuild,
    a MissingOverride, without a whole one: never the stock .tools/mpv or PATH's). For mpv, the Vulkan
    loader it will load is chosen too (luxacris.vulkan_loader.prepare: Windows' own, else the build's,
    put on the PATH mpv inherits)."""
    path = _executable(name)
    if name == 'mpv' and path:
        from .vulkan_loader import prepare
        prepare(path)
    return path


def mpv_path() -> str | None:
    """The mpv executable('mpv') starts, without choosing its Vulkan loader (for a process that starts none)."""
    return _executable('mpv')


class MissingBuild(MissingOverride):
    """A source checkout without the player's own mpv build, or with a broken one (checkout_mpv). Handled as a
    switch that names no file: no other mpv runs in its place, and the message says why and how to get it."""


# A source checkout's build of the player's own mpv (installer/mpv-patches/build-mpv.sh writes it), the one
# the installer ships as .tools/mpv (INSTALLER.md, "The player's mpv build"): the only mpv a checkout runs.
CHECKOUT_MPV = 'mpv-patched'
_CHECKED = {}                   # folder -> checkout_mpv's answer for a whole build: checked once per process
_CHECKING = threading.Lock()


def checkout_mpv(root=None):
    """A source checkout's mpv when LUXACRIS_MPV is unset: (its .tools/mpv-patched/mpv.exe, '') when that build
    is whole (luxacris.mpv_build.checked_build: every file its SHA256SUMS lists, with that SHA-256, and its
    luxacris-install.json for that SHA256SUMS), else (None, why not, with how to get it). A whole build is
    checked once per process (prefetch_mpv starts it on a worker thread at launch, and a caller meanwhile waits
    for it); a missing or broken one is looked at again at each lookup, so a build made meanwhile is found."""
    folder = (ROOT if root is None else Path(root)) / '.tools' / CHECKOUT_MPV
    with _CHECKING:
        answer = _CHECKED.get(str(folder)) or _checked_mpv(folder)
        if answer[0]:
            _CHECKED[str(folder)] = answer      # a whole build only: a missing or broken one is looked at again
        return answer


checkout_mpv.cache_clear = _CHECKED.clear


def _checked_mpv(folder):
    where = f'.tools\\{CHECKOUT_MPV}'
    get = (f'Get it with scripts/bootstrap.py (this version\'s release holds it), build it with '
           f'installer/mpv-patches/build-mpv.sh (INSTALLER.md, "The player\'s mpv build") or set LUXACRIS_MPV; no '
           f'other mpv is used in its place.')
    if not folder.is_dir():
        return None, f"The player's mpv build is not in this checkout: there is no {where}. {get}"
    from .mpv_build import checked_build
    try:
        release, problem = checked_build(folder)
    except OSError as error:
        return None, (f"The player's mpv build in {where} cannot be read "
                      f"({error.strerror or type(error).__name__}). {get}")
    if not release:
        return None, f"The player's mpv build in {where} is broken: {problem}. {get}"
    return str(folder / 'mpv.exe'), ''


def prefetch_mpv():
    """At a player's launch from a checkout: check its mpv build (checkout_mpv, about 0.2 s of hashing) on a worker
    thread while Qt starts, so the window's first executable('mpv') waits for little or none of it."""
    if not getattr(sys, 'frozen', False) and not os.environ.get('LUXACRIS_MPV'):
        threading.Thread(target=checkout_mpv, name='checkout-mpv', daemon=True).start()


def _executable(name: str) -> str | None:
    suffix = ".exe" if os.name == "nt" else ""
    variable = f"LUXACRIS_{name.upper().replace('-', '_')}"
    override = os.environ.get(variable)
    if override:
        if Path(override).is_file():
            return str(Path(override).resolve())
        raise MissingOverride(missing_override(variable, override, name))
    if name == 'yt-dlp':
        # The player ships none: Automatic's copy (luxacris.ytdlp.resolve: the one the player downloaded
        # at the user's request, one next to the player, the one on PATH), or None.
        from .ytdlp import resolve
        return resolve('auto').path or None
    if name == 'mpv' and getattr(sys, 'frozen', False):
        # A signed, smoke-tested security update, chosen once per process (luxacris.mpv_updates);
        # the installer's mpv when there is none or it failed to start this session.
        from .mpv_updates import updated_mpv
        updated = updated_mpv()
        if updated:
            return updated
    if name == 'mpv' and not getattr(sys, 'frozen', False):
        own, why = checkout_mpv()    # a checkout runs the player's own build only
        if not own:
            raise MissingBuild(why)
        return own
    for path in (ROOT / ".tools" / name / (name + suffix),
                 Path(sys.executable).parent / (name + suffix)):
        if path.is_file():
            return str(path)
    if name == 'mpv' and getattr(sys, 'frozen', False):
        # An installed player runs the mpv it was built and tested with (or its security update):
        # an mpv of the user's own on PATH is another build, so none is the answer (the player says so).
        return None
    return shutil.which(name)


# The post-processing stages in glsl-shaders order: the one place the order is defined (measured:
# docs/local-player-design.md, "Pipeline order"). libplacebo runs user shaders by the stage they
# hook and in glsl-shaders order within a stage, so this list is the order wherever two stages hook the same place:
#   denoise    Denoise: first, before Restore (measured: docs/plugins/denoise.md)
#   restore    Restore (RCA), LUMA + CHROMA: the decoded planes, before anything
#              smooths or enlarges them (measured: restoring first leaves less banding for
#              Deband, and the same PSNR)
#   deband     Deband, after Restore. mpv's built-in deband is not a shader: libplacebo always
#              runs it before every user shader, i.e. before Restore, and nothing can move it
#   custom     Your shaders placed at Source (luxacris.user_shaders): before the stages that change
#              the picture's size, so a source-size shader still sees the source size
#   chroma     Chroma (Rescale's chroma choice Chroma · detail): after every source-size stage and
#              before Double
#   double     Double, LUMA: enlarges the luma plane, so every source-size stage is
#              before it
#   custom_double  a doubler of your own (Doubler · in place of Double): Double is off while it
#              runs, and it is gated where Double would run, so Upscale and Downscale after it
#              take the doubled picture the rest of the way as they take Double's
#   upscale    Upscale: the picture to the output size wherever it is enlarged (after Double
#              where Double runs)
#   downscale  Downscale: the picture to the output size wherever it is made smaller
#   custom_scaled  Your shaders placed After scaling (POSTKERNEL, SCALED): the picture at the
#              output size
#   motion     Motion: the displayed picture at the output size, before Dither (and before Sharpen at OUTPUT)
#   sharpen    Sharpen, OUTPUT: the displayed signal after every scaler (measured:
#              fewer halos, less shimmer and noise gain than before scaling); at CONVERTED,
#              the same signal once per frame, before Motion, where the build has that stage and
#              Motion runs no form for frames faster than the refreshes
#   custom_output  Your shaders placed at Output (PREOUTPUT, OUTPUT): after Motion and Sharpen
#              on the displayed picture, before Dither, which must see the final values
#   room       Room (luxacris.room): no shader where it runs in the renderer's colour mapping (SURROUND_PATCH,
#              PlayerWindow._room_stage), before Sharpen and Motion; else its shader at OUTPUT, the last before
#              Dither: after your shaders at Output, and on a build without the mapping
#   dither     Dither (error diffusion), OUTPUT, always last
PIPELINE = ("denoise", "restore", "deband", "custom", "chroma", "double", "custom_double", "upscale", "downscale",
            "custom_scaled", "motion", "sharpen", "custom_output", "room", "dither")


class ShaderChain(list):
    """glsl-shaders that stay in PIPELINE order however they are added: each path is added
    with its stage (`add`), and lands after every path of its own and earlier stages. A plain
    list's paths count as "custom". It is a list, so it goes to mpv as one (JSON IPC sends it
    like any list).

    It cannot be changed in place: `+=`, `append`, `+` and the other list operations that
    would add a path without its stage raise TypeError, so the stages never drift from the
    paths. `add` returns a new chain."""

    def __init__(self, paths=(), stages=None):
        super().__init__(str(p) for p in paths)
        stages = tuple(stages) if stages is not None else ("custom",) * len(self)
        if len(stages) != len(self):
            raise ValueError("one stage per shader")
        unknown = set(stages) - set(PIPELINE)
        if unknown:
            raise ValueError(f"unknown stage {sorted(unknown)}")
        self._stages = stages

    @property
    def stages(self):
        return list(self._stages)

    def paths_of(self, stage):
        """The paths added at one stage, in order."""
        return [p for p, s in zip(self, self._stages) if s == stage]

    def add(self, stage, *paths):
        """A new chain with paths added at their stage's place (ValueError for an unknown stage)."""
        rank = PIPELINE.index(stage)
        at = max((i + 1 for i, s in enumerate(self._stages) if PIPELINE.index(s) <= rank), default=0)
        new = [str(p) for p in paths]
        return ShaderChain(list(self[:at]) + new + list(self[at:]),
                           self._stages[:at] + (stage,) * len(new) + self._stages[at:])

    def _refuse(self, *_args, **_kwargs):
        raise TypeError("a ShaderChain is not changed in place: use add(stage, ...) or config.with_stage")

    __iadd__ = __imul__ = __setitem__ = __delitem__ = _refuse
    append = extend = insert = remove = pop = clear = sort = reverse = _refuse
    __add__ = __radd__ = __mul__ = __rmul__ = _refuse

    def __reduce__(self):
        return (ShaderChain, (list(self), self._stages))


def with_stage(props: dict, stage: str, *paths) -> dict:
    """props with paths added to glsl-shaders at their PIPELINE stage."""
    chain = props["glsl-shaders"]
    if not isinstance(chain, ShaderChain):
        chain = ShaderChain(chain)
    return {**props, "glsl-shaders": chain.add(stage, *paths)}


def picture_properties(deband: bool = True, strength: str = "Balanced", scaler: str | None = RESCALE_SCALER,
                       bypass: bool = False, chroma: str = DEFAULT_CHROMA, deinterlace: str = "auto") -> dict:
    """mpv properties for the Post-processing settings. `scaler`: mpv's scale, RESCALE_SCALER with
    Rescale on (a key of SCALERS maps to mpv's scaler; the plugins' to RESCALE_SCALER), None with
    Rescale off; `bypass` (Compare) turns every effect off. `chroma`: a CHROMA_SCALERS key, used
    with Rescale on (off, chroma is scaled plainly too, as in Compare); `deinterlace`: a DEINTERLACERS
    value.
    Linear-light downscaling and sigmoid upscaling are mpv's defaults, sent so
    the I overlay's scaling lines rest on what is set (picture_status.scaling_light)."""
    iterations, threshold, radius, grain = DEBAND_STRENGTHS[strength]
    if bypass:
        deband, scaler = False, None
    scale = RESCALE_SCALER if scaler in (*DOUBLERS, UPSCALER) else scaler or PLAIN_SCALER
    cscale = scale if bypass or scaler is None else CHROMA_CSCALE.get(chroma, chroma)
    return {"deband": deband, "deband-iterations": iterations,
            "deband-threshold": threshold, "deband-range": radius,
            "deband-grain": grain, "scale": scale, "cscale": cscale,
            "dscale": "mitchell", "linear-downscaling": True, "sigmoid-upscaling": True,
            "deinterlace": deinterlace, "dither-depth": "auto",
            "glsl-shaders": ShaderChain()}


def with_debander(props: dict, debander) -> dict:
    """Apply the effective debander where debanding is on: "builtin" keeps mpv's
    deband, a PMP shader path replaces it (never both; the shader takes the "deband"
    place of PIPELINE), and None turns debanding off. Nothing is substituted:
    a PMP choice that cannot run is off, not mpv's deband."""
    if not props["deband"] or debander == "builtin":
        return props
    return {**with_stage(props, "deband", *([debander] if debander else [])), "deband": False}


def with_doubler(props: dict, shader) -> dict:
    """Add Double (luxacris.doubler) at the "double" place of PIPELINE: after the source-size
    stages (Restore, Deband, your shaders at Source), before Upscale, Downscale, Sharpen and
    Dither. None adds nothing (mpv's scale does all of the enlarging)."""
    if not shader:
        return props
    return with_stage(props, "double", shader)


def with_chroma(props: dict, shader) -> dict:
    """Add Chroma (luxacris/chroma.py) at the "chroma" place of PIPELINE: after the user's own
    shaders and every source-size stage. None adds nothing (mpv's cscale scales the chroma)."""
    if not shader:
        return props
    return with_stage(props, "chroma", shader)


def with_upscaler(props: dict, shader) -> dict:
    """Add Upscale (luxacris/upscale.py) at the "upscale" place of PIPELINE: after the source-size
    stages and Double, before Downscale. It runs only while the picture is enlarged (no axis
    shrinking). None adds nothing (mpv's scale enlarges)."""
    if not shader:
        return props
    return with_stage(props, "upscale", shader)


def with_downscaler(props: dict, shader) -> dict:
    """Add Downscale (luxacris/downscale.py) at the "downscale" place of PIPELINE: after the
    source-size stages, Double and Upscale. It runs only while the picture is made smaller;
    otherwise mpv's scalers run as before. None adds nothing."""
    if not shader:
        return props
    return with_stage(props, "downscale", shader)


def with_motion(props: dict, shader) -> dict:
    """Add Motion (luxacris/motion.py) at the "motion" place of PIPELINE: after every scaler,
    before Sharpen and Dither. None adds nothing: Motion off is mpv's picture, bit for bit."""
    if not shader:
        return props
    return with_stage(props, "motion", shader)


def with_denoiser(props: dict, shader) -> dict:
    """Add Denoise (luxacris/denoise.py) at the "denoise" place of PIPELINE: first. None adds
    nothing: noise reduction off is mpv's picture, bit for bit."""
    if not shader:
        return props
    return with_stage(props, "denoise", shader)


def with_sharpener(props: dict, shader) -> dict:
    """Add the sharpener (luxacris/sharpen.py). It hooks OUTPUT, the displayed signal
    after every scaler (or CONVERTED, the same signal before it: CONVERTED_PATCH),
    so it goes after the source-size shaders and the downscaler; the error-diffusion
    dither (with_dither, also OUTPUT) must come after it. None adds nothing: sharpening
    off is mpv's picture, bit for bit."""
    if not shader:
        return props
    return with_stage(props, "sharpen", shader)


def with_room(props: dict, shader=None) -> dict:
    """Room's shader (luxacris.room) at its stage, the last before Dither; None adds nothing."""
    return with_stage(props, "room", shader) if shader else props


def with_surround(props: dict, power, peak=None) -> dict:
    """Room's part of libplacebo-opts on a build with SURROUND_PATCH (with_libplacebo): its power (room.exponent) and
    the output peak in nits where it runs in the colour mapping; power 0 where it does not (off, or a pass of its own),
    sent: libplacebo keeps a value left out. None: a build without the options, which gets none."""
    if power is None:
        return with_libplacebo(props, surround_power=None, surround_peak=None)
    if not power:
        return with_libplacebo(props, surround_power="0", surround_peak=None)
    return with_libplacebo(props, surround_power=repr(power), surround_peak=str(peak))


def with_dither(props: dict, method: str, bits=None, shader=None, depth=None) -> dict:
    """Output dithering for a method planned by luxacris.dither.plan. The
    error-diffusion shader hooks the final picture, so it goes last. Error
    diffusion without its shader is the caller's error: the plan decides (and
    says) what runs instead, never this function. `depth`: libplacebo's dither's
    (luxacris.dither.properties)."""
    from .dither import placebo_options, properties
    if method == "ed" and not shader:
        raise ValueError("error diffusion planned without its shader")
    props = with_libplacebo({**props, **properties(method, bits, depth)}, **placebo_options(method))
    if method == "ed":
        props = with_stage(props, "dither", shader)
    return props


# The player's mpv build's libplacebo patch with the CONVERTED hook stage: the displayed signal before frame
# mixing, kept with the frame, so Sharpen there runs once per frame (sharpen.STAGES), not at every refresh.
CONVERTED_PATCH = "libplacebo-0017-"

# The player's mpv build's libplacebo patch that applies Room's correction (luxacris.room) in the renderer's own
# colour mapping, after the tone and gamut mapping and before the output's encoding, with no pass of its own
# (libplacebo-opts' surround_power and surround_peak: with_surround).
SURROUND_PATCH = "libplacebo-0028-"

# The player's mpv build's libplacebo patch that runs Brightness, Contrast and Saturation (luxacris.levels) in the
# renderer's own conversion to the output, with no pass of their own: on an SDR output on the signal the CONVERTED
# stage gets, on a PQ output in the colour mapping before Room's part (libplacebo-opts' `levels` and its values:
# levels.placebo_options, PlayerWindow._with_levels); the one place they run: without it they are off, saying why.
LEVELS_PATCH = "libplacebo-0029-"

# The player's mpv build's patch with set-options: the renderer's options of a picture change set in one command, all
# or none of them, and taken by the renderer in one update (MpvBackend.picture). Room runs in the colour mapping only
# with it (PlayerWindow._room_stage: its part of libplacebo-opts and the shader chain change in the same update).
TOGETHER_PATCH = "0020-"

# The player's mpv build's patch with a screenshot's own options of the renderer (screenshot's `options`): a shot
# that renders to another target than the window, or another picture, says so in its command, rendered from a
# render state of its own, and nothing of the window changes; without it such a shot is not taken, saying why
# (local_view.Screenshots._shoot).
SHOT_OPTIONS_PATCH = "0023-"

# The player's mpv build's libplacebo patch with the plane stages before the film grain (LUMA_PREGRAIN,
# CHROMA_PREGRAIN): where the build has them, Denoise, Restore and Deband hook them (shader_forms.before_grain),
# so the grain a stream asks for (AV1, H.274) is added after them rather than taken for noise or smoothed.
GRAIN_AFTER_PATCH = "libplacebo-0018-"

# The player's mpv build's libplacebo patch with the stage after a Dolby Vision full enhancement layer
# (DOVI_COMPOSED): where the build has it and renders with Vulkan, Restore and Deband run there in their form
# after the layer (shader_forms.after_layer) rather than stay off for the layer.
DOVI_COMPOSED_PATCH = "libplacebo-0019-"

# The player's mpv build's libplacebo patch that makes hook outputs the size their shader declares
# (//!COMPONENTS) instead of four channels, and the libplacebo option that turns it on.
COMPACT_HOOKS_PATCH = "libplacebo-0007-"
COMPACT_HOOKS_OPTION = "compact_hook_fbos=yes"
USER_STAGES = ("custom", "custom_double", "custom_scaled", "custom_output")


def hook_formats_on(carried: bool, yours=False) -> bool:
    """Whether hook outputs are at the components their shaders declare (COMPACT_HOOKS_OPTION): on a build that
    carries COMPACT_HOOKS_PATCH, with either API, without a shader of the user's (`yours`), which then runs as
    upstream mpv runs it; never on another mpv, which has no such option (local-player design 11.9)."""
    return bool(carried) and not yours


def libplacebo_value(value: str, options: dict) -> str:
    """libplacebo-opts' value `value` with `options` ({name: value, or None to leave it out}) in it: each in its place,
    a new one after the rest, every other option as it is (libplacebo_value's callers: with_libplacebo and
    with_libplacebo_option_arguments)."""
    pending = dict(options)
    out = []
    for option in (value or "").split(","):
        name = option.partition("=")[0]
        if name in pending:
            if pending[name] is not None:
                out.append(f"{name}={pending[name]}")
            pending[name] = None
        elif option:
            out.append(option)
    return ",".join(out + [f"{name}={v}" for name, v in pending.items() if v is not None])


def with_libplacebo(props: dict, **options) -> dict:
    """props with libplacebo-opts, the one value mpv keeps of it, made from what its owners set: each owner sets its
    own options here (`options`: libplacebo's name, a value or None to leave it out) and every other owner's stay,
    so no owner's step depends on another's coming before or after it. An option left out keeps libplacebo's last
    value until the output is made anew (but those mpv's own options set again): an owner that must turn one off
    sends it off."""
    original = props.get("libplacebo-opts") or ""
    updated = libplacebo_value(original, options)
    return props if updated == original else {**props, "libplacebo-opts": updated}


def _with_libplacebo_switch(props, enabled, on):
    """Set a supported switch explicitly in either direction (with_libplacebo). None means this build does not
    have the option."""
    name, _, value = enabled.partition("=")
    return with_libplacebo(props, **{name: None if on is None else (value if on else "no")})


def with_hook_formats(props: dict, carried: bool) -> dict:
    """Use the declared hook formats unless a shader of the user's runs."""
    chain = props.get("glsl-shaders")
    yours = any(stage in USER_STAGES for stage in getattr(chain, "stages", ()))
    return _with_libplacebo_switch(props, COMPACT_HOOKS_OPTION, not yours if carried else None)


def with_hook_formats_arguments(args, carried: bool, yours=False) -> list:
    """A warm-up or preparation mpv's options (shader_warmup) with the same option, so the programs it compiles
    are the ones the player's mpv loads: the hook formats are part of each program. It joins the options'
    libplacebo-opts (the last one, which mpv keeps whole) rather than adding a second, which would replace it."""
    if not hook_formats_on(carried, yours):
        return list(args)
    return with_libplacebo_option_arguments(args, COMPACT_HOOKS_OPTION)


def with_libplacebo_option_arguments(args, option: str) -> list:
    """mpv options `args` with `option` joined to their libplacebo-opts (the last one, which mpv keeps whole),
    or a libplacebo-opts of its own where there is none."""
    args = list(args)
    prefix = "--libplacebo-opts="
    name, _, value = option.partition("=")
    last = max((i for i, arg in enumerate(args) if arg.startswith(prefix)), default=None)
    if last is None:
        return args + [prefix + option]
    args[last] = prefix + libplacebo_value(args[last][len(prefix):], {name: value})
    return args


# The player's mpv build's libplacebo patch that keeps HDR peak detection's results on the GPU (no frame waits
# for the measurement to be read back), and the libplacebo option that turns it on.
PEAK_ON_GPU_PATCH = "libplacebo-0010-"
PEAK_ON_GPU_OPTION = "peak_gpu_smoothing=yes"


def with_peak_on_gpu(props: dict, carried: bool) -> dict:
    """The player's picture properties with PEAK_ON_GPU_OPTION in libplacebo-opts on a build that carries
    PEAK_ON_GPU_PATCH: the same picture (within rounding), and on Direct3D 11 no frame dropped for the
    measurement's read-back at 4K 120 Hz (local-player design 8). Another mpv has no such option."""
    return _with_libplacebo_switch(props, PEAK_ON_GPU_OPTION, True) if carried else props


def with_peak_on_gpu_arguments(args, carried: bool) -> list:
    """A warm-up or preparation mpv's options with the same option (its programs are other ones)."""
    return with_libplacebo_option_arguments(args, PEAK_ON_GPU_OPTION) if carried else list(args)


# The player's mpv build's libplacebo patch that keeps the output stages (the PRE_OUTPUT and OUTPUT hooks' picture and
# outputs, the frame mixer's cached frames) in 32-bit float, its libplacebo option, and the warning libplacebo gives
# where no 32-bit float format has the capabilities of the 16-bit one it replaces (the stages then stay in 16 bits).
OUTPUT_FLOAT32_PATCH = "libplacebo-0008-"
OUTPUT_FLOAT32_OPTION = "output_fbos_float32=yes"
OUTPUT_FLOAT32_REFUSED = "Found no 32-bit float format with the capabilities of"


def with_output_float32(props: dict, on: bool | None) -> dict:
    """The output stages Dither needs for this picture. None on builds without the option."""
    return _with_libplacebo_switch(props, OUTPUT_FLOAT32_OPTION, on)


def with_output_float32_arguments(args, on: bool) -> list:
    """A warm-up's, a preparation's or a test's mpv options with the same option where `on`."""
    return with_libplacebo_option_arguments(args, OUTPUT_FLOAT32_OPTION) if on else list(args)


# The player's mpv build's libplacebo patch that blends subtitles on a PQ output as an SDR output would, the
# patch that lets it copy a Vulkan output (without it Direct3D 11 only), its libplacebo option, and the switch
# that turns it off: on unless SUBTITLES_AS_ON_SDR=0 (local-player design 8).
SUBTITLES_AS_ON_SDR_PATCH = "libplacebo-0014-"
SUBTITLES_AS_ON_SDR_VULKAN_PATCH = "libplacebo-0020-"
SUBTITLES_AS_ON_SDR_OPTION = "overlays_sdr_blend=yes"
SUBTITLES_AS_ON_SDR = "LUXACRIS_SUBTITLES_AS_ON_SDR"


def subtitles_as_on_sdr_asked(environ=None) -> bool:
    """Whether subtitles as on SDR are wanted: unless the switch SUBTITLES_AS_ON_SDR is 0."""
    environ = os.environ if environ is None else environ
    return environ.get(SUBTITLES_AS_ON_SDR, "").strip() != "0"


def with_subtitles_as_on_sdr(props: dict, on: bool | None) -> dict:
    """Blend subtitles on a PQ output in gamma 2.2 where enabled. None on builds without the option."""
    return _with_libplacebo_switch(props, SUBTITLES_AS_ON_SDR_OPTION, on)


# The player's mpv build's patch that enlarges image subtitles (Blu-ray, DVD) with a libplacebo scaler instead of
# one bilinear tap at drawing, and the options the player gives it: Lanczos with full anti-ringing, edges as sharp
# as the video's, no halo (local-player design 11.12). Another mpv has no such options.
IMAGE_SUBS_SCALE_PATCH = "0010-"
# The player's mpv build's patch whose libplacebo log follows mpv's level: where it carries it, the player asks for
# mpv's verbose log messages, in which libplacebo says each compile over 10 ms (Motion's stall guard). Another mpv
# fixes libplacebo's level when the video output starts, before the player's IPC connects.
LOG_LEVEL_PATCH = "0014-"
IMAGE_SUBS_SCALE = {"image-subs-scale": "ewa_lanczossharp", "image-subs-scale-antiring": "1"}


def with_image_subs_scale(props: dict, carried: bool) -> dict:
    """The player's picture properties with IMAGE_SUBS_SCALE on a build that carries IMAGE_SUBS_SCALE_PATCH."""
    return {**props, **IMAGE_SUBS_SCALE} if carried else props


# The player's mpv build's patch that renders each new frame's once-per-frame stages in the refreshes before it is
# shown, where the frames are synced to the display (Motion, Sync to the display): the same picture, with more of
# the frame's time for that render (local-player design 11.20). mpv decides it per frame and leaves it off where it cannot
# run (libplacebo says why in its log for its own reasons). Another mpv has no such option.
NEXT_FRAME_AHEAD_PATCH = "0015-"
NEXT_FRAME_AHEAD = {"next-frame-ahead": "yes"}


def with_next_frame_ahead(props: dict, carried: bool) -> dict:
    """The player's picture properties with NEXT_FRAME_AHEAD on a build that carries NEXT_FRAME_AHEAD_PATCH."""
    return {**props, **NEXT_FRAME_AHEAD} if carried else props


def with_restorer(props: dict, shader) -> dict:
    """Add the artifact-removal shader (Restore) at the "restore" place of PIPELINE:
    first, so debanding (PMP) and everything else see the restored planes. mpv's built-in
    deband still runs before it (libplacebo applies it to the decoded planes)."""
    if not shader:
        return props
    return with_stage(props, "restore", shader)


def clock_text(seconds: float | None) -> str:
    value = max(0, int(seconds or 0))
    hours, rest = divmod(value, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"
