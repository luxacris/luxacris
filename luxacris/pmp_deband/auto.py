# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 The Lux Acris authors
"""Deband's Auto: which preset runs, or none, for the video playing.

    off          UHD Blu-ray with an enhancement layer, and 10/12-bit video at a
                 disc's bitrate
    quality      Blu-ray and high-bitrate encodes, 8-bit remuxes, and local video
                 whose bitrate is unknown
    compressed   streaming and web encodes, and streamed or Dolby Vision profile 5
                 video whose bitrate is unknown

What it chooses and when: docs/plugins/deband.md.
"""
from dataclasses import dataclass

# Auto's tables and thresholds (what it chooses with them: docs/plugins/deband.md).
CODEC_EFFICIENCY = {'hevc': 1.0, 'h265': 1.0, 'vp9': 1.0, 'av1': 1.3, 'vvc': 1.6, 'h266': 1.6,
                    'h264': 0.6, 'avc': 0.6, 'vc1': 0.5, 'wmv3': 0.5, 'mpeg4': 0.4, 'msmpeg4v3': 0.4,
                    'mpeg2video': 0.3, 'mpeg1video': 0.25}
UNKNOWN_CODEC = 0.6
# Codec names as the I overlay's Input line and Restore's reason say them.
CODEC_NAMES = {'h264': 'H.264', 'hevc': 'HEVC', 'h265': 'HEVC', 'vp9': 'VP9', 'av1': 'AV1', 'vvc': 'VVC',
               'h266': 'VVC', 'mpeg2video': 'MPEG-2', 'mpeg4': 'MPEG-4', 'vc1': 'VC-1'}
COMPRESSED_BELOW = 0.14
REFERENCE_FROM = 0.285
MAX_PLAUSIBLE = 250e6       # bits per second; above it the bitrate counts as unknown
_P1080 = 1920 * 1080


@dataclass(frozen=True)
class Source:
    codec: str = ''
    bitrate: float = 0.0            # video bits per second, 0 when unknown
    fps: float = 0.0
    dolby_vision_profile: int | None = None
    streamed: bool = False          # network source (streaming service, web video)


@dataclass(frozen=True)
class Choice:
    preset: str | None              # 'quality', 'compressed', or None for off
    reason: str

    def describe(self):
        return f"{self.preset or 'off'} · {self.reason}"


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    return value if value > 0 else 0.0


def _track_bitrate(track):
    metadata = track.get('metadata') or {}
    # Matroska statistics tags (mkvmerge), then what the demuxer or an HLS/DASH
    # manifest declares.
    for value in (metadata.get('BPS'), metadata.get('BPS-eng'), track.get('demux-bitrate'),
                  track.get('hls-bitrate')):
        if _number(value):
            return _number(value)
    return 0.0


def source(tracks,file_size=None, duration=None, fps=None, stream_bitrate=None, streamed=False):
    """Source from mpv's track-list, file-size, duration and container-fps, plus
    the bitrate of the selected stream format when an extractor reported it."""
    tracks = tracks or []
    video = next((t for t in tracks if t.get('type') == 'video' and t.get('selected') and not t.get('image')), None)
    if video is None:
        return Source(streamed=streamed)
    whole = _number(file_size) * 8 / _number(duration) if _number(file_size) and _number(duration) else 0.0
    bitrate = _track_bitrate(video)
    if whole and bitrate > whole * 1.05:
        # A statistics tag above the file's own average rate is not used.
        bitrate = 0.0
    bitrate = bitrate or _number(stream_bitrate)
    if not bitrate and whole:
        # the file holds every track of its own: the rates of its other tracks that say one, selected or not
        # (a track from another file, external, is not in it)
        others = sum(_track_bitrate(t) for t in tracks if t.get('type') in ('audio', 'sub') and not t.get('external'))
        bitrate = max(0.0, whole - others)
    if bitrate > MAX_PLAUSIBLE:
        bitrate = 0.0
    profile = video.get('dolby-vision-profile')
    return Source(codec=(video.get('codec') or '').lower(), bitrate=bitrate,
                  fps=_number(fps) or _number(video.get('demux-fps')),
                  dolby_vision_profile=int(profile) if profile is not None else None, streamed=streamed)


def quality(fmt, src):
    """Auto's reading of the source, or None while it is not known yet."""
    if not (src.bitrate and src.fps and fmt.width and fmt.height):
        return None
    pixels = fmt.width * fmt.height
    efficiency = CODEC_EFFICIENCY.get(src.codec, UNKNOWN_CODEC)
    return src.bitrate * efficiency / (src.fps * pixels ** 0.75 * _P1080 ** 0.25)


def choose(fmt, src):
    """Choice for a VideoFormat (from video_format) and a Source."""
    if not fmt.supported:
        return Choice(None, fmt.reason)
    if src.dolby_vision_profile == 7:
        return Choice(None, 'UHD Blu-ray, Dolby Vision profile 7')
    q = quality(fmt, src)
    if q is None:
        # named by the input that is missing (the bitrate first), and by the source where it decides
        missing = ('bitrate unknown' if not src.bitrate else 'frame rate unknown' if not src.fps else
                   'size unknown')
        if src.streamed:
            return Choice('compressed', f'streamed video, {missing}')
        if src.dolby_vision_profile == 5:
            return Choice('compressed', f'Dolby Vision profile 5, {missing}')
        return Choice('quality', missing)
    codec = CODEC_NAMES.get(src.codec or '', src.codec.upper() if src.codec else 'video')
    rate = f'{src.bitrate / 1e6:.3g} Mb/s {codec}, {q:.2f} bpp'   # Restore's format (rca.auto)
    if q < COMPRESSED_BELOW:
        return Choice('compressed', f'streaming-grade {rate}')
    if q >= REFERENCE_FROM and fmt.bits >= 10:
        return Choice(None, f'reference-grade {fmt.bits}-bit {rate}')
    return Choice('quality', rate)
