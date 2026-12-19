# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Small allowlisted browser protocol. Never accepts mpv commands or file paths."""
import math
import re
from urllib.parse import parse_qs, urlsplit

from . import local_pipes, signin, subtitle_size, subtitle_text
from .local_media import SUBTITLE_MODES
from .config import (CHROMA_SCALERS, DEBAND_STRENGTHS, DEBANDERS, DEINTERLACERS, DENOISERS, DITHERS,
                     DOUBLERS, GPU_FIT, LEVELS, MOTION_CHOICES, PREMIUM, RESCALE_GATE_RANGE, RESTORERS,
                     ROOT, SHARPENERS)
from .rescale_pipeline import ENLARGE, SHRINK
from .display_output import (CONTRAST_RECOVERY, OUTPUT_MODES, PEAK_RANGE, RANGES, SDR_MODES, SDR_WHITE_RANGE,
                             SUB_WHITE_RANGE, ROOMS, TONE_CURVES, TONE_MAPPERS)

HOST_NAME = "com.luxacris.player"
MAX_MESSAGE = 64 * 1024
SERVER_NAME = local_pipes.pipe_name("browser", ROOT)  # this user, this session, this install


def youtube_address(parts):
    """Whether a player-window address belongs to YouTube, even when it has no recognised video ID."""
    host = parts.hostname or ''
    return parts.scheme in ('http', 'https') and (host in ('youtu.be', 'youtube.com', 'youtube-nocookie.com')
                                                  or host.endswith(('.youtube.com', '.youtube-nocookie.com')))


def youtube_id(url, *, direct=False):
    """The video's case-sensitive ID. Direct player opens also accept YouTube's music and embed URLs."""
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("A YouTube video URL is required.")
    parts = urlsplit(url)
    if not direct and (parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443)):
        raise ValueError("Only HTTPS YouTube video URLs are accepted.")
    host = parts.hostname or ''
    youtube = youtube_address(parts) if direct else host in ("youtube.com", "www.youtube.com", "m.youtube.com")
    if parts.scheme not in ("http", "https"):
        raise ValueError("A YouTube video URL is required.")
    if host == "youtu.be":
        video = parts.path.strip("/")
    elif youtube:
        if parts.path == "/watch" or direct and parts.path == "/watch_popup":
            video = parse_qs(parts.query).get("v", [""])[0]
        elif parts.path.startswith(("/shorts/", "/live/")) or direct and parts.path.startswith(("/embed/", "/v/", "/e/")):
            video = parts.path.split("/")[2]
        else:
            video = ""
    else:
        video = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise ValueError("This is not a supported YouTube video URL.")
    return video


def number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Expected a finite number.")
    if not low <= value <= high:
        raise ValueError(f"Value must be between {low} and {high}.")
    return float(value)


def validate(message):
    if not isinstance(message, dict):
        raise ValueError("Expected a message object.")
    action = message.get("action")
    if action == "status":
        held = {"action": action, **revisions(message)}
        # What YouTube does after the video the player finished, as the page sees it (BrowserBridge.youtube_follows):
        # for one playback, true (a video next), false (nothing) or null (not known yet).
        if 'upNext' in message:
            said = message['upNext']
            if (not isinstance(said, dict) or not isinstance(said.get('playId'), str)
                    or not re.fullmatch(r'[0-9a-f]{32}', said['playId'])
                    or not (said.get('value') is None or type(said.get('value')) is bool)):
                raise ValueError('Expected what YouTube plays next.')
            held['upNext'] = {'playId': said['playId'], 'value': said['value']}
        if 'watchPlay' in message:      # the playback the page's worker holds (its open's playId)
            if not isinstance(message['watchPlay'], str) or not re.fullmatch(r'[0-9a-f]{32}', message['watchPlay']):
                raise ValueError('Expected a playback id.')
            held['watchPlay'] = message['watchPlay']
        return {**held, **identity(message, 'signer')}
    if action == "log":
        return {"action": action}      # the page's Show log: the Playback log, whatever plays now
    # The extension's own menu (never a page, background.js): the output devices by name, and a pick of one.
    if action == 'devices':
        return {'action': action}
    if action == 'device':
        return {'action': action, 'value': validate_sound({'device': message.get('value')})['device']}
    # New versions, which the host answers itself (native_host): the extension's menu, with its switch where it sets it;
    # Close on the page's notice, for the release it named (a stable version: release_check.STABLE).
    if action == 'versions':
        if 'value' in message and type(message['value']) is not bool:
            raise ValueError('Expected true or false.')
        return {'action': action, **({'value': message['value']} if 'value' in message else {})}
    # Windows' caption style, which the host reads itself (native_host, caption_style): for a site's subtitles drawn
    # over the processed picture.
    if action == 'captionStyle':
        return {'action': action}
    if action == 'dismiss':
        from .release_check import STABLE
        if not isinstance(message.get('value'), str) or not STABLE.fullmatch(message['value']):
            raise ValueError('Expected a release.')
        return {'action': action, 'value': message['value']}
    if action in ('watch', 'transport') or action == 'open' and 'follow' in message:
        token = message.get('follow' if action == 'open' else 'playId')
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('This playback is no longer connected.')
        if action == 'watch':
            pid = message.get('hostPid')
            return {'action': action, 'playId': token, **({'hostPid': pid} if type(pid) is int and 0 < pid < 2**32 else {})}
    if action == "open":
        video = youtube_id(message.get("url"))
        paused = message.get("paused", False)
        if not isinstance(paused, bool):
            raise ValueError("Paused must be true or false.")
        mode = message.get('mode', 'detached')
        if mode not in ('attached', 'detached'):
            raise ValueError('Unsupported playback location.')
        language = message.get('language', 'en')
        if not isinstance(language, str) or not LANGUAGE.fullmatch(language):
            raise ValueError('Expected a language code.')
        opened = {"action": action, "url": f"https://www.youtube.com/watch?v={video}", "mode": mode,
                  "video": video, "position": number(message.get("position", 0), 0, 604800),
                  "speed": number(message.get("speed", 1), 0.25, 4), "paused": paused, "language": language,
                  "cookies": signin.validate(message.get("cookies"))}
        # The audio track the page's player played (youtube_audio.KEY), at a handoff of the page's own video.
        if "audio" in message:
            opened["audio"] = audio_track(message["audio"], blank=False)
        # How YouTube's own player showed the captions as the viewer moved its video here (the switch): 'off', or
        # {language, generated: its automatic captions}, the same form after the check, so that the native host's
        # checked open passes the player's check again.
        if "captions" in message:
            opened["captions"] = captions_shown(message["captions"])
        # The caption size chosen in YouTube's caption options, where it changed in the browser profile (YouTube's
        # Reset as step 0): its step and when YouTube saved it (ms), both or neither; a step the player does not
        # know counts as none (subtitle_size.YOUTUBE_SIZES).
        step, written = message.get("captionSize"), message.get("captionWritten")
        if type(step) is int and step in subtitle_size.YOUTUBE_SIZES and type(written) is int and written > 0:
            opened["captionSize"], opened["captionWritten"] = step, written
        history = message.get('history', 'off')
        if history not in ('off', 'auto', 'page'):
            raise ValueError('Unsupported viewing history choice.')
        opened['history'] = history
        if 'follow' in message:
            opened['follow'] = token
        # A page that says, with its statuses, whether YouTube plays a video after the one the player finished.
        if message.get('upNext') is True:
            opened['upNext'] = True
        # The page this extension's menu shows (none yet): it takes the player's pages one at a time (revisions).
        if 'page' in message:
            opened['page'] = shown_page(message['page'])
        opened.update(page_sound(message))
        # Added by the native host (never the page): the browser process whose
        # exit ends a player that has nothing left to show.
        browser = message.get("browser")
        if browser is not None:
            if isinstance(browser, bool) or not isinstance(browser, int) or not 0 < browser < 2 ** 32:
                raise ValueError("Expected a browser process id.")
            opened["browser"] = browser
        return {**opened, **identity(message, 'signer'), **identity(message, 'playId')}
    if action not in ("pause", "seek", "seekBy", "speed", "picture", "preview", "quality", "signin", "subtitle", "audio",
                      "volume", "mute", "compare",
                      "fullscreen", "release", "mode", "overlay", "subtitleDelay", "subtitleStyle", "subtitleText",
                      "secondSubtitles", "subtitleMode", "info", "display",
                      "key", "preset",
                      "page", "followNote", "transport", "view"):
        raise ValueError("Unsupported browser action.")
    if action == "signin" and message.get("value") is None and "video" not in message and "signer" in message:
        # An Off the extension asks with no tab: it names the browser's sign-in (its signer), no video.
        return {"action": action, "video": None, "value": None, **identity(message, "signer")}
    video = message.get("video", "")
    if not isinstance(video, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise ValueError("A video identity is required for playback controls.")
    value = message.get("value")
    ids = {}
    if action == "release":
        return {"action": action, "video": video, **identity(message, "playId")}
    if action == 'transport':
        if value is not None and (not isinstance(value, list) or len(value) > 2
                                  or any(button not in ('previous', 'next') for button in value)):
            raise ValueError('Unknown media control.')
        return {'action': action, 'video': video, 'playId': token, 'value': value}
    if action == 'followNote':
        if value not in ('ad', 'unavailable', 'blocked', 'prompt'):
            raise ValueError('Unknown playback message.')
        return {'action': action, 'video': video, 'value': value}
    if action == 'overlay':
        value = validate_frame(value)
    elif action == 'mode':
        if value not in ('attached', 'detached'):
            raise ValueError('Unsupported playback location.')
    elif action in ("pause", "mute", "compare", "fullscreen", "info"):
        if not isinstance(value, bool):
            raise ValueError("Expected true or false.")
    elif action == "picture":
        value = validate_picture(value)
    elif action == "preview":       # a level slider's step while it is dragged; {} ends it (preview_picture)
        if value != {}:
            value = validate_picture(value)
            if value.keys() - LEVELS.keys():
                raise ValueError("Unsupported picture preview.")
    elif action == "display":
        value = validate_display(value)
    elif action == "view":
        value = validate_view(value)
    elif action == "preset":
        if not isinstance(value, dict) or set(value) - {"change", "page"}:
            raise ValueError("Expected a preset change.")
        value = {"change": validate_preset(value.get("change")), "page": validate_page(value.get("page"), True)}
    elif action == "page":
        value = validate_page(value)
    elif action == "key":
        if value not in PAGE_KEY_ACTIONS:
            raise ValueError("Unsupported key action.")
    elif action == "signin":
        value = signin.validate(value)
        if message.get("value") is not None and not signin.signed_in(value):
            raise ValueError("Expected YouTube sign-in cookies.")
        ids = {**identity(message, "signer"), **identity(message, "playId")}
    elif action == "quality":
        # The player checks the value against the source's own choices.
        if value != PREMIUM and (isinstance(value, bool) or not isinstance(value, int)
                                 or not (value == 0 or 100 <= value <= 4320)):
            raise ValueError("Unsupported quality.")
    elif action == "audio":
        value = audio_track(value) if isinstance(value, str) else validate_sound(value)
    elif action == "subtitleStyle":
        if value not in subtitle_size.CHANGES:
            raise ValueError("Unsupported subtitle size or position.")
    elif action == "subtitleText":
        if value not in subtitle_text.CHANGES:
            raise ValueError("Unsupported subtitle text style.")
    elif action == "subtitleMode":
        if value not in SUBTITLE_MODES:
            raise ValueError("Unsupported subtitle mode.")
    elif action in ("subtitle", "secondSubtitles"):
        if value != "no":
            value = number(value, 1, 10000)
            if not value.is_integer():
                raise ValueError("Expected a subtitle track ID.")
            value = int(value)
    else:
        # seekBy: a step, in seconds (signed), the player adds to where the viewer is going (seek_relative)
        bounds = {"seek": (0, 604800), "seekBy": (-604800, 604800), "speed": (0.25, 4), "volume": (0, 100),
                  "subtitleDelay": (-60, 60)}
        value = number(value, *bounds[action])
    # The volume, mute or speed a key left in the page, changed or not (YouTube's own Up, Down and M, the page's < and
    # >): the player says it on the picture as its own key's (BrowserBridge); one set with the mouse it does not.
    by_key = {}
    if action in ("volume", "mute", "speed") and "byKey" in message:
        if type(message["byKey"]) is not bool:
            raise ValueError("Expected true or false.")
        by_key = {"byKey": True} if message["byKey"] else {}
    # A control's reply is the status too: the revisions the extension holds keep it light.
    return {"action": action, "video": video, "value": value, **revisions(message), **ids, **by_key}


LANGUAGE = re.compile(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}')


def captions_shown(value):
    """A hand-over's captions as YouTube showed them, 'off' or {language, generated}, checked: the form it takes."""
    if value == 'off':
        return value
    if (not isinstance(value, dict) or set(value) != {'language', 'generated'} or not isinstance(value['language'], str)
            or not LANGUAGE.fullmatch(value['language']) or not isinstance(value['generated'], bool)):
        raise ValueError('Expected the captions YouTube showed.')
    return {'language': value['language'], 'generated': value['generated']}


def identity(message, key):
    """An id the extension adds, 32 hex digits, as {key: id} ({} where it sends none: an older extension): 'playId',
    the hand-over an open makes or a release or a sign-in names; 'signer', whose browser sign-in an open, a sign-in or
    a status means (BrowserBridge.signer)."""
    if key not in message:
        return {}
    if not isinstance(message[key], str) or not re.fullmatch(r'[0-9a-f]{32}', message[key]):
        raise ValueError('Expected a browser hand-over or sign-in id.')
    return {key: message[key]}


PRESET_ID = re.compile(r"defaults|p[1-9][0-9]{0,3}")


def page_sound(message):
    """The page's volume (0-100, on the player's scale: the extension's LuxAcris.playerVolume) and mute, carried by a
    handoff the switch started; a video that follows, and an older extension, send neither: the player keeps its
    own."""
    sound = {}
    if "volume" in message:
        sound["volume"] = number(message["volume"], 0, 100)
    if "muted" in message:
        if not isinstance(message["muted"], bool):
            raise ValueError("Muted must be true or false.")
        sound["muted"] = message["muted"]
    return sound


def audio_track(value, blank=True):
    """A YouTube audio track's key (youtube_audio.KEY); `blank`: '' too, a video's one unnamed track."""
    from .youtube_audio import KEY
    if not isinstance(value, str) or not (KEY.fullmatch(value) or blank and value == ""):
        raise ValueError("Expected an audio track.")
    return value


def validate_sound(change):
    """One sound choice of the YouTube player's Audio pages (audio_menu): a Night mode, a Maximum volume step, an
    output device ('auto' or mpv's WASAPI name; the player takes only one it offers) or an audio delay step or
    Reset."""
    from .audio_menu import DELAY_STEPS, VOLUME_MAX
    from .local_audio import NIGHT_MODES, is_wasapi_device
    checks = {"night": lambda v: v in NIGHT_MODES,
              "volumeMax": lambda v: v in VOLUME_MAX,
              "device": lambda v: v == "auto" or is_wasapi_device(v) and len(v) <= 512,
              "delay": lambda v: v == "reset" or v in DELAY_STEPS}
    if not isinstance(change, dict) or len(change) != 1:
        raise ValueError("Expected a sound choice.")
    key, value = next(iter(change.items()))
    try:
        valid = key in checks and not isinstance(value, float) and checks[key](value)     # 10.0 is no step
    except TypeError:       # an unhashable value
        valid = False
    if not valid:
        raise ValueError("Unsupported sound choice.")
    return {key: value}


def shown_page(page):
    """The page a request names (revisions): a page the player gives, else None, so that a page the
    player does not have (the extension's own, or a newer player's) gets nothing, never an error."""
    from .player_ui import MENU_PAGES
    return page if page in MENU_PAGES else None


def validate_page(page, optional=False):
    """A page the in-page menu gets from the player when it shows it (player_ui.MENU_PAGES)."""
    from .player_ui import MENU_PAGES
    if optional and page is None:
        return None
    if page not in MENU_PAGES:
        raise ValueError("Unsupported menu page.")
    return page


def validate_preset(change):
    """A command of the presets pages (preset_menu rows' `change`, preset_player.Presets.command): its op and
    fields, each of the type and in the set the pages offer. Rename and import are the desktop menus' own."""
    from . import presets as ps, quality_tiers
    if not isinstance(change, dict):
        raise ValueError("Expected a preset change.")
    op = change.get("op")
    fields = {"choose": {"id"}, "save": set(), "back": set(), "new": set(), "delete": {"id"},
              "lock": {"stage", "on"}, "rule": {"condition", "preset"}, "unrule": {"when", "preset"}, "mode": {"mode"},
              "nothing": {"nothing"}, "step": {"id", "on"}, "when": {"id", "condition"}, "move": {"id", "by"},
              "ladder_reset": set()}.get(op)
    if fields is None or set(change) != fields | {"op"}:
        raise ValueError("Unsupported preset change.")

    def preset_id(value, none=False):
        if none and value is None:
            return True
        return isinstance(value, str) and PRESET_ID.fullmatch(value) is not None
    checks = {"choose": lambda: preset_id(change["id"]), "delete": lambda: preset_id(change["id"]),
              "lock": lambda: change["stage"] in ps.STAGES and isinstance(change["on"], bool),
              "rule": lambda: change["condition"] in ps.CONDITIONS and preset_id(change["preset"], none=True),
              "unrule": lambda: (isinstance(change["when"], list) and 0 < len(change["when"]) <= 16
                                and all(ps.clause_valid(c) for c in change["when"])
                                and preset_id(change["preset"])),
              "mode": lambda: change["mode"] in ps.MODES, "nothing": lambda: change["nothing"] in ps.NOTHING,
              "step": lambda: change["id"] in quality_tiers.LADDER and isinstance(change["on"], bool),
              "when": lambda: (change["id"] in quality_tiers.LADDER
                               and (change["condition"] == "" or change["condition"] in ps.CONDITIONS)),
              "move": lambda: change["id"] in quality_tiers.LADDER and change["by"] in (-1, 1)
              and type(change["by"]) is int}
    try:
        valid = checks.get(op, lambda: True)()
    except TypeError:       # an unhashable value
        valid = False
    if not valid:
        raise ValueError("Unsupported preset change.")
    return dict(change)


def revisions(message):
    """The optional revisions of what the extension already holds: metaRevision (the heavy
    storyboard, subtitle and chapter fields), menuRevision (an older extension's status keys
    'menu' and 'keys') and pageRevision (of the page it names); a current one leaves those fields
    out of the reply. And the player's page the extension's menu shows, or shows after this
    request ('page', None for none: shown_page), which the reply carries while the revision held
    is not its own; an extension that sends no 'page' gets every page but the presets' ('menu')."""
    held = {}
    for key in ("metaRevision", "menuRevision", "pageRevision"):
        revision = message.get(key)
        if revision is None:
            continue
        if isinstance(revision, bool) or not isinstance(revision, int) or not 0 <= revision < 2 ** 31:
            raise ValueError("Expected a metadata revision.")
        held[key] = revision
    if "page" in message:
        held["page"] = shown_page(message["page"])
    return held


# The rescale* keys are the Rescale pipeline editor's (rescale_pipeline.PICTURE_KEYS): "rescaleDoubleFrom"
# is a threshold in RESCALE_GATE_RANGE or None (never), "rescaleReset" only True, "rescaleDouble" a Double model (the
# player refuses one not in this build, rescale_pipeline.change). "motionRate" is Motion's cap of pictures a
# second (luxacris.motion_rate; 0: none). A "level" is one of its sliders' steps (config.LEVELS).
PICTURE = {"denoise": bool, "denoiser": tuple(DENOISERS), "denoiseTemporal": bool, "deband": bool, "artifacts": bool, "rescale": bool,
           "sharpen": bool,
           "debander": tuple(DEBANDERS), "restorer": tuple(RESTORERS), "debandStrength": tuple(DEBAND_STRENGTHS),
           "brightness": "level", "contrast": "level", "saturation": "level",
           "dither": tuple(DITHERS), "sharpener": tuple(SHARPENERS),
           "chroma": tuple(CHROMA_SCALERS), "deinterlace": tuple(DEINTERLACERS), "motion": tuple(MOTION_CHOICES),
           "gpuFit": tuple(GPU_FIT), "motionRate": "rate",
           "rescaleDoubleFrom": "gate", "rescaleShrink": tuple(SHRINK), "rescaleEnlarge": tuple(ENLARGE),
           "rescaleDouble": tuple(DOUBLERS), "rescaleReset": (True,)}


def _gate(value):
    """A Rescale threshold from the browser: None (never) or a number in RESCALE_GATE_RANGE."""
    if value is None:
        return True
    low, high = RESCALE_GATE_RANGE
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and low <= value <= high)


def validate_picture(changes):
    """Post-processing changes: known keys with allowlisted values only."""
    if not isinstance(changes, dict) or not changes or len(changes) > len(PICTURE):
        raise ValueError("Expected post-processing changes.")
    for key, value in changes.items():
        rule = PICTURE.get(key)
        if rule is None:
            raise ValueError("Unsupported picture setting.")
        if rule == "gate":
            valid = _gate(value)
        elif rule == "rate":       # Motion's pictures a second: 0 (the display's rate) or a cap
            valid = (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
                     and (value == 0 or 1 <= value <= 1000))
        elif rule == "level":
            low, high, step, _ = LEVELS[key]
            valid = type(value) is int and value in range(low, high + 1, step)
        elif rule == (True,):
            valid = value is True
        else:
            valid = isinstance(value, bool) if rule is bool else (not isinstance(value, bool) and value in rule)
        if not valid:
            raise ValueError("Unsupported picture setting.")
    return dict(changes)


# The display settings the browser's in-page menu may change (display_menu rows' `change`):
# The Sync switch, Turn on Windows HDR for HDR video (local_hdr) and DisplaySetup fields with their allowed values.
# A tuple lists the values; a range is (low, high) whole nits, with the values that stand for the field's Auto.
DISPLAY = {"sync": bool, "hdr_switch": bool, "mode": tuple(key for key in OUTPUT_MODES if key != "dolby-vision"),   # no app can output Dolby Vision
           "tone_mapper": tuple(TONE_MAPPERS), "input_range": tuple(RANGES), "output_range": tuple(RANGES),
           "tone_curve": tuple(TONE_CURVES), "tone_contrast": tuple(CONTRAST_RECOVERY),
           "sdr_mode": tuple(SDR_MODES), "room": tuple(ROOMS),
           "dolby_vision": bool, "enhancement_layer": bool, "tone_peak_detect": bool, "sdr_wide": bool,
           "scene_ahead": bool, "dv_offsets": bool, "dv_trims": bool, "dv_levels": bool,
           "peak": ("nits", PEAK_RANGE, (None,)), "sdr_white": ("nits", SDR_WHITE_RANGE, ()),
           "sdr_peak": ("nits", PEAK_RANGE, (None,)), "sub_white": ("nits", SUB_WHITE_RANGE, (0,))}
# Keys the in-page menu forwards to the player (status 'keys'; the window's own callback runs, with its
# OSD text); captions, also its captions button, where the player has the Subtitle mode row. The page runs the
# others itself (play/pause, seeks, info, full screen, YouTube's < > speed steps) or leaves them to YouTube (Up, Down,
# M, theater); the volume, mute or speed Up, Down, M, < and > leave goes with byKey (validate).
PAGE_KEY_ACTIONS = ("start_over", "previous_chapter", "next_chapter", "previous_frame", "next_frame", "speed_down",
                    "speed_up", "speed_reset", "mute", "next_audio", "captions", "next_subtitles", "second_subtitles",
                    "subtitles_earlier", "subtitles_later", "subtitles_larger", "subtitles_smaller", "subtitles_higher",
                    "subtitles_lower", "compare", "screenshot", "screenshot_plain", "screenshot_pair", "picture_size")


def validate_view(change):
    """A pick on Picture size or Aspect ratio (local_view.PictureSize.change_view): one picture size, zoom step or
    aspect ratio the pages offer."""
    from .view_math import ASPECTS, MODES
    offered = {'mode': (str, MODES), 'zoom': (int, (-1, 0, 1)), 'aspect': (str, ASPECTS)}
    if not isinstance(change, dict) or len(change) != 1:
        raise ValueError("Expected a picture size change.")
    (key, value), = change.items()
    if key not in offered or type(value) is not offered[key][0] or value not in offered[key][1]:
        raise ValueError("Unsupported picture size change.")
    return {key: value}


def validate_display(changes):
    """Display changes from the menu, with allowlisted values only."""
    if not isinstance(changes, dict) or not changes or len(changes) > len(DISPLAY):
        raise ValueError("Expected HDR output changes.")
    valid = {}
    for key, value in changes.items():
        rule = DISPLAY.get(key)
        if rule is None:
            raise ValueError("Unsupported HDR output setting.")
        if rule is bool:
            if not isinstance(value, bool):
                raise ValueError("Unsupported HDR output setting.")
        elif rule[0] == "nits":
            _, (low, high), auto = rule
            if value in auto and not isinstance(value, bool):
                pass
            else:
                value = number(value, low, high)
                if not value.is_integer():
                    raise ValueError("Expected whole nits.")
                value = int(value)
        elif isinstance(value, bool) or value not in rule:
            raise ValueError("Unsupported HDR output setting.")
        elif key == "tone_contrast":
            value = float(value)
        valid[key] = value
    return valid


def validate_frame(frame):
    if not isinstance(frame, dict) or not isinstance(frame.get('visible'), bool):
        raise ValueError('Expected an overlay visibility state.')
    if not frame['visible']:
        return {'visible': False}
    title = frame.get('title')
    if not isinstance(title, str) or not 1 <= len(title) <= 512:
        raise ValueError('Expected a browser page title.')
    def rect(value):
        if not isinstance(value, dict):
            raise ValueError('Expected a viewport rectangle.')
        return {key: number(value.get(key), -32768 if key in ('x', 'y') else 0, 32768)
                for key in ('x', 'y', 'width', 'height')}
    holes = frame.get('holes', [])
    if not isinstance(holes, list) or len(holes) > 32:
        raise ValueError('Too many overlay cutouts.')
    token = frame.get('windowToken', 'legacy')
    focused = frame.get('focused', True)
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,80}', token) or not isinstance(focused, bool):
        raise ValueError('Expected a browser window identity and focus state.')
    # Firefox's page gives its viewport's place on the screen, in CSS pixels (attached_overlay.page_place): up to the
    # screen's extent in physical pixels at the smallest scale.
    screen = frame.get('screen')
    if screen is not None and not isinstance(screen, dict):
        raise ValueError('Expected the page\'s place on the screen.')
    # The page's scroll outside full screen (attached_overlay.same_page); none from an earlier page.
    scroll = frame.get('scroll')
    if scroll is not None and (not isinstance(scroll, list) or len(scroll) != 2):
        raise ValueError('Expected the page\'s scroll.')
    return {'visible': True, 'title': title, 'windowToken': token, 'focused': focused,
            'dpr': number(frame.get('dpr'), .25, 8),
            'width': number(frame.get('width'), 1, 32768), 'height': number(frame.get('height'), 1, 32768),
            'rect': rect(frame.get('rect')), 'holes': [rect(hole) for hole in holes],
            **({'screen': {key: number(screen.get(key), -131072, 131072) for key in ('x', 'y')}} if screen is not None else {}),
            **({'scroll': [number(value, -16777216, 16777216) for value in scroll]} if scroll is not None else {})}
