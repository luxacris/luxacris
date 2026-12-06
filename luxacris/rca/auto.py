# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The Lux Acris authors
"""Auto: choose no restoration, the detail preset or the compressed preset per video.

Policy: leave good sources alone (Blu-ray remuxes, 4K web video, good web releases),
use the detail preset for average compressed video (usual YouTube, poor encodes) and the
compressed preset only for really bad sources (camera recordings, very low-bitrate
encodes).

The player knows the stream's codec, coded bitrate, frame rate and size. Auto puts
the stream on one quality scale, H.264-equivalent bits per pixel at 1080p and 24 fps:

    quality = bitrate / (24 * (fps/24)^FPS_EXPONENT) / (w*h) * (w*h / 1080p)^(1 - ALPHA)
              * EFFICIENCY[codec]

* EFFICIENCY is each codec's BD-rate against x264 (equal distortion), ALPHA the
  resolution exponent, both measured on long-GOP encodes
  (docs/plugins/restore.md).
* FPS_EXPONENT: equal quality at twice the frame rate takes about 1.5x the bitrate
  (YouTube's recommended upload rates), i.e. fps^0.585.
* OFF_FROM and COMPRESSED_BELOW are the policy tiers, anchored on real sources. The
  compressed preset is also used only below the rate where it measurably restores
  more than the detail preset (CROSSING): AV1 and HEVC blur more than they block.
* Release tags in a local file's name, or a Blu-ray's folder layout, decide before the
  rate: a camera or telesync release is bad at any bitrate, a remux is good at any. The
  short tags (CAM, TS, TC, SCR) count only in a release name (source_hint).
* Lossless and intra mezzanine codecs carry no codec artifacts: off.
"""
from dataclasses import dataclass
import re
import statistics

REFERENCE_PIXELS = 1920 * 1080
REFERENCE_FPS = 24.0
ALPHA = 0.617          # bits per pixel for equal codec error scale as pixels^(ALPHA - 1)
FPS_EXPONENT = 0.585
# BD-rate against x264 (bits of H.264 per bit of the codec at equal distortion).
EFFICIENCY = {'h264': 1.0, 'hevc': 1.52, 'vp9': 1.64, 'av1': 2.25, 'mpeg2video': 0.40, 'mpeg4': 0.55}
# PQ/HLG: HDR BD-rate against HDR HEVC, times HEVC's SDR efficiency.
HDR_EFFICIENCY = {'hevc': 1.52, 'vp9': 1.39, 'av1': 2.21}
OFF_FROM = 0.10         # remuxes 0.5-0.8, 4K YouTube 0.13-0.15, 1440p60 YouTube 0.12, 1080p YouTube about 0.07
COMPRESSED_BELOW = 0.020
# Also the page's choice when the codec and bitrate cannot be read. The players wait for their reading.
TYPICAL_STREAM_PRESET = 'detail'
# The usual web stream of each size, the YouTube streams the tiers above are anchored on: frame, codec, bitrate,
# frame rate. A page, which cannot read the codec or the bitrate, assumes a video is the usual stream of the
# largest of these frames it holds and answers it as choose() does (edge-extension/processing/logic.js, AUTO_OFF).
USUAL_STREAMS = (((640, 360), 'h264', 0.5e6, 30), ((1920, 1080), 'vp9', 2.5e6, 30), ((2560, 1440), 'vp9', 9e6, 60),
                 ((3840, 2160), 'vp9', 16e6, 60))
# H.264-equivalent quality below which the compressed preset restores more than the
# detail one (minimum regret); where not measured, COMPRESSED_BELOW alone decides.
CROSSING = {'sdr': {'h264': 0.0247, 'hevc': 0.0109, 'vp9': 0.0234, 'av1': 0.0066, 'mpeg2video': 0.0308,
                    'mpeg4': 0.0233},
            'hdr': {'hevc': 0.0137, 'vp9': 0.0560, 'av1': 0.0}}
LOSSLESS = frozenset({'ffv1', 'prores', 'dnxhd', 'rawvideo', 'huffyuv', 'ffvhuff', 'utvideo', 'magicyuv', 'v210',
                      'v410', 'r210', 'png', 'qtrle', 'cfhd', 'hap', 'cllc', 'lagarith'})
NAMES = {'h264': 'H.264', 'hevc': 'HEVC', 'vp9': 'VP9', 'av1': 'AV1', 'mpeg2video': 'MPEG-2', 'mpeg4': 'MPEG-4',
         'vc1': 'VC-1',
         # the lossless and intra codecs (LOSSLESS) by their own names
         'ffv1': 'FFV1', 'prores': 'ProRes', 'dnxhd': 'DNxHD', 'rawvideo': 'uncompressed video',
         'huffyuv': 'HuffYUV', 'ffvhuff': 'FFvHuff', 'utvideo': 'Ut Video', 'magicyuv': 'MagicYUV', 'v210': 'v210',
         'v410': 'v410', 'r210': 'r210', 'png': 'PNG', 'qtrle': 'QuickTime Animation', 'cfhd': 'CineForm',
         'hap': 'Hap', 'cllc': 'CLLC', 'lagarith': 'Lagarith'}
# Scene release tags, as whole tokens of the file name (not the extension, not its folders)
CAM_TAGS = re.compile(r'(?<![a-z0-9])(camrip|hdcam|hdts|telesync|pdvd|hdtc|telecine|dvdscr|screener|bdscr|webscr)'
                      r'(?![a-z0-9])', re.I)
# The short tags are ordinary words too (a garden cam, a TS recording, a webcam at 1080p, a Zoom TS
# meeting): they count only in a release name (_release_context), where the name's words are cut at
# spaces, dots, underscores and brackets (H.264, an audio codec with its channels such as DD5.1, AC3.5.1
# or DTS-HD MA 5.1, and a size such as 1.4GB stay one word; other numbers are cut, so Heist.8.2024 keeps
# 2024). A -GROUP ending is no word of the name (Movie.2024.CAM-GROUP), unless the last word is release
# vocabulary whole (WEB-DL, DTS-HD, Dual-Audio); in a name with spaces only after a source or codec, a
# resolution or an audio codec (Movie 2024 CAM x264-GROUP, not Garden 2024 cam-front or cam new-year).
# * Every word after the tag is release vocabulary: a resolution, a source or codec, an audio codec, a
#   language (ENG, Hindi, MULTi, VOSTFR ...; only after the tag: multi cam, Hotel 2024 spa cam), a year,
#   a size, or one of the release's own words (HQ, NEW, SOURCE, LINE, AUDIO, PROPER, REPACK, V2, HC, SUBS,
#   DUBBED, 10bit, ATMOS, READNFO, INTERNAL, LIMITED ...); never a bare number (cam 2).
# * Before it (never as the name's first word), the nearest word that is not such a release word, a
#   resolution or a source or codec is the release's year (Movie 2024 TS, Movie (2024) [CAM], Movie.2024.HQ.CAM).
# * Or, in a name without spaces that ends in -GROUP, a source or codec word follows the tag
#   (Movie.CAM.x264-GROUP).
# A home video named "<place> <year> cam" (Garden 2024 cam) reads as a release: such a name has no other mark.
SHORT_TAGS = ('cam', 'ts', 'tc', 'scr')
SOURCE_TOKENS = re.compile(r'(?<![a-z0-9])(blu-?ray|bdrip|brrip|web-?dl|webrip|hdtv|dvdrip|hdrip|x26[45]|'
                           r'h\.?26[45]|hevc|avc|xvid|divx|aac|ac3|eac3|ddp?[257]\.[01]|mp3)(?![a-z0-9])', re.I)
AUDIO = r'(?:ddp?|aac|e?ac3|dts(?:-hd(?:[ .]?ma)?|-?x)?|truehd)(?:[ .]?[257]\.[01])?'
# A release's audio or subtitle languages (full names, and the short forms release names use).
LANGUAGES = (r'eng|english|hin|hindi|tamil|telugu|malayalam|kannada|bengali|punjabi|marathi|urdu|rus|russian|ukr|'
             r'ukrainian|fre|french|truefrench|vff|vfq|vostfr|ger|german|ita|italian|spanish|esp|castellano|'
             r'latino|portuguese|kor|korean|jpn|japanese|chi|chinese|mandarin|cantonese|tur|turkish|arabic|pol|'
             r'polish|dutch|swedish|danish|norwegian|finnish|nordic|multi|dual|(?:dual|multi)-audio')
LANGUAGE_WORDS = re.compile(LANGUAGES, re.I)
SIZE = r'\d+(?:\.\d+)?[gm]b'
# A name's words: the dotted forms first, then runs between separators.
WORDS = re.compile(rf'(?:h\.26[45]|{AUDIO}|{SIZE})(?![a-z0-9])|[^ ._\[\]()]+', re.I)
RESOLUTION = re.compile(r'\d{3,4}p', re.I)
YEAR = re.compile(r'(19|20)\d\d')
RELEASE_WORDS = re.compile(rf'hq|new|source|line|audio|proper|repack|v\d|hd|uhd|4k|-|hc|\w*subs?|subbed|dubbed|'
                           rf'10bit|atmos|readnfo|internal|limited|{AUDIO}|{SIZE}', re.I)
GROUP = re.compile(r'-([a-z0-9]*[a-z][a-z0-9]*)$', re.I)
# A date (2024-05-01, 01.05.2024) is a recording's, not a release's year: it is no year token.
DATE = re.compile(r'(?<!\d)(\d{4}[-._]\d{1,2}[-._]\d{1,2}|\d{1,2}[-._]\d{1,2}[-._]\d{4})(?!\d)')
REMUX_TAGS = re.compile(r'(?<![a-z0-9])(remux|bdremux|uhdremux)(?![a-z0-9])', re.I)
# A Blu-ray's folder layout: its streams (a 3D one's in SSIF), or its index.
BDMV_LAYOUT = re.compile(r'[\\/]bdmv[\\/](stream[\\/]([^\\/]+\.m2ts|ssif[\\/][^\\/]+\.ssif)|index\.bdmv)$', re.I)


def _release_context(name):
    """Whether a short tag stands in the file name `name` (without its extension) as a release's tag."""
    name = DATE.sub(' ', name)
    spaced = ' ' in name
    words = WORDS.findall(name)

    def release_word(w):
        return RESOLUTION.fullmatch(w) or RELEASE_WORDS.fullmatch(w) or SOURCE_TOKENS.fullmatch(w)

    def technical(w):
        return RESOLUTION.fullmatch(w) or SOURCE_TOKENS.fullmatch(w) or re.fullmatch(AUDIO, w, re.I)
    group = GROUP.search(name)
    head = WORDS.findall(name[:group.start()]) if group else []
    if (group and not (release_word(words[-1]) or LANGUAGE_WORDS.fullmatch(words[-1]))
            and (not spaced or head and technical(head[-1]))):
        words = head
    else:
        group = None
    for i, word in enumerate(words):
        if i == 0 or word.lower() not in SHORT_TAGS:
            continue
        after = words[i + 1:]
        if not all(release_word(w) or LANGUAGE_WORDS.fullmatch(w) or YEAR.fullmatch(w) for w in after):
            continue
        before = [w for w in words[:i] if not release_word(w)]
        if before and YEAR.fullmatch(before[-1]):
            return True
        if group and not spaced and any(SOURCE_TOKENS.fullmatch(w) for w in after):
            return True
    return False


@dataclass(frozen=True)
class Choice:
    preset: str | None    # 'detail', 'compressed' or None (no restoration)
    reason: str


def source_hint(source):
    """'cam', 'remux' or None from a local file's path (URLs give no hint, except a
    Blu-ray played from its folder or image, which is the full-bitrate source)."""
    if source and re.match(r'^(?:bd|br|bluray)://', source, re.I):
        return 'remux'
    if not source or re.match(r'^[a-z][a-z0-9+.-]*://', source, re.I):
        return None
    stem = re.sub(r'\.[A-Za-z0-9]{1,5}$', '', source)
    name = re.split(r'[\\/]', stem)[-1]
    if CAM_TAGS.search(name) or _release_context(name):
        return 'cam'
    if REMUX_TAGS.search(name) or BDMV_LAYOUT.search(source):
        return 'remux'
    return None


def quality(codec, bitrate, width, height, fps, hdr=False):
    """H.264-equivalent bits per pixel at 1080p and 24 fps, or None if unknown."""
    if not bitrate or not fps or not width or not height:
        return None
    pixels = width * height
    frame_rate = REFERENCE_FPS * (fps / REFERENCE_FPS) ** FPS_EXPONENT
    eff = (HDR_EFFICIENCY if hdr else EFFICIENCY).get(codec) or EFFICIENCY.get(codec, 1.0)
    return bitrate / frame_rate / pixels * (pixels / REFERENCE_PIXELS) ** (1 - ALPHA) * eff


def compressed_below(codec, hdr):
    return min(COMPRESSED_BELOW, CROSSING['hdr' if hdr else 'sdr'].get(codec, COMPRESSED_BELOW))


def choose(codec, bitrate, width, height, fps, hdr=False, hint=None):
    """Choice for a stream; preset None with an empty reason means not decided yet."""
    name = NAMES.get(codec or '', (codec or 'video').upper())
    if codec in LOSSLESS:
        return Choice(None, f'{name} is lossless or intra mezzanine')
    if hint == 'remux':
        return Choice(None, 'Blu-ray remux')
    if hint == 'cam':
        return Choice('compressed', 'camera or telesync release')
    q = quality(codec, bitrate, width, height, fps, hdr)
    if q is None:
        return Choice(None, '')
    rate = f'{bitrate / 1e6:.3g} Mb/s {name}'
    if q >= OFF_FROM:
        return Choice(None, f'{rate}: high quality source')
    return Choice('compressed' if q < compressed_below(codec, hdr) else TYPICAL_STREAM_PRESET, rate)


def declared_video_bitrate(info):
    """Video bitrate (bit/s) yt-dlp reports for the format it picked, or None."""
    if not isinstance(info, dict):
        return None
    formats = info.get('requested_formats') or [info]
    for f in formats:
        if isinstance(f, dict) and f.get('vcodec') not in (None, 'none'):
            kbps = f.get('vbr') or (f.get('tbr') if len(formats) == 1 or f.get('acodec') in (None, 'none') else None)
            if kbps:
                return float(kbps) * 1000
    return None


class BitrateEstimate:
    """Video bitrate for Auto. A whole-stream figure decides when there is one:
    the declared video bitrate (a statistics tag, the manifest or yt-dlp), else
    the file's average rate. mpv measures the rate per key-frame interval
    (video-bitrate); the median of the first few intervals decides only where no
    whole-stream figure is known. Either way the choice is final once those
    intervals are in. The first intervals are where playback starts, and in a
    constant-quality encode their rate follows the scene, not the source: a quiet
    intro would make a remux "detail", a busy opening would turn a web video off."""
    SAMPLES = 3

    def __init__(self):
        self.declared = None
        self.average = None
        self.samples = []

    def add_sample(self, bitrate):
        if isinstance(bitrate, (int, float)) and bitrate > 0:
            self.samples.append(float(bitrate))

    @property
    def measured(self):
        return len(self.samples) >= self.SAMPLES

    @property
    def value(self):
        prior = self.declared or self.average
        if prior or not self.measured:
            return prior
        return statistics.median(self.samples)
