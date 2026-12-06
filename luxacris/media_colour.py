# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The colours a local video file declares, read from its header before mpv decodes it.

mpv 0.41 reports a video's transfer only with its first decoded frame (video-params), and its
first frame is drawn before a client can react to that (measured). So the
players read the selected video track's declared colour from the file itself when they open
it, and send the display settings for that kind of video before mpv starts decoding
(DisplayIntegration.expect, design 11.13). What the frames then say always wins.

Read the way mpv (with its FFmpeg) reads them, measured on the bundled build:
- the bitstream's colour description first: the HEVC or H.264 sequence parameter set's VUI, the
  AV1 sequence header's color_config;
- else Matroska's Colour element (mpv's own Matroska demuxer passes it on);
- else, for VP9 in MP4, the vpcC box. An MP4 'colr' box is not used by mpv (an HEVC stream whose
  VUI has no colour, with colr PQ, plays as SDR), so it is ignored here;
- else mpv guesses BT.1886 (SDR).
Not read: HEVC's alternative transfer SEI, which FFmpeg applies (HLG broadcasts send VUI 14
with SEI 18); such a file is expected as SDR and its frames then correct it.
Dolby Vision: the configuration record (Matroska BlockAdditionMapping, MP4 dvcC/dvvC/dvwC,
MPEG-TS DOVI video stream descriptor) gives the profile, whether an RPU is present and the base
layer's signal compatibility; in HEVC the first frame is also searched for an RPU NAL unit (a
remux may drop the RPU and keep the record): Matroska's first block, MP4's first sample, a
transport stream's first access unit. Its RPU is read as far as the enhancement layer's residual
(rpu_residual: FEL or MEL). A Blu-ray disc's transport stream carries the enhancement layer and
its RPU on a stream of their own, whose descriptor names the base layer's PID (dependency_pid):
that record is the base layer's video's (DolbyVision.separate), and the RPU is searched there.
Whether the RPU actually reaches the renderer is known only from the frames (video-params
colormatrix=dolbyvision), except in that layout, where video-params never show it.

Containers: Matroska / WebM, MP4 / MOV, MPEG-TS and Blu-ray M2TS, raw HEVC / H.264 streams.
Anything else (or a file that cannot be read) gives None: the caller keeps the last known kind.
Only headers are read (a few small reads; at most READ_LIMIT bytes for a transport stream or a
first frame), sizes are capped (MAX_TRACKS, MAX_NAL, MAX_ELEMENTS) so a hostile file costs no
more than a normal one, and probe never raises. The players call probe_async: a network drive
may block for its timeout, so they wait only a short budget (PlayerWindow.open_source).
"""
from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, replace
import io
import os
import struct
import threading

__all__ = ['Colour', 'DolbyVision', 'probe', 'probe_async', 'HDR_TRANSFERS', 'RPU_CODECS']

READ_LIMIT = 4 << 20        # bytes of a transport stream, a raw stream or a first frame read
MAX_TRACKS = 1 << 20        # a Matroska Tracks element larger than this is not read
MAX_NAL = 64 << 10          # a parameter set larger than this is not parsed
MAX_ELEMENTS = 4096         # EBML elements in one master element
HDR_TRANSFERS = {16: 'pq', 18: 'hlg'}         # ITU-T H.273 TransferCharacteristics
# H.273 ColourPrimaries and MatrixCoefficients by mpv's names for them (video/csputils.c)
MPV_PRIMARIES = {1: 'bt.709', 4: 'bt.470m', 5: 'bt.601-625', 6: 'bt.601-525', 7: 'bt.601-525', 9: 'bt.2020',
                 11: 'dci-p3', 12: 'display-p3', 22: 'ebu3213'}
MPV_MATRICES = {0: 'rgb', 1: 'bt.709', 5: 'bt.601', 6: 'bt.601', 9: 'bt.2020-ncl', 10: 'bt.2020-cl'}
UNSPECIFIED = {0, 2, 3}                       # reserved / unspecified
MATRIX_UNSPECIFIED = {2, 3}                   # MatrixCoefficients' (0 is RGB there)
# Codecs that cannot carry HDR in practice: their kind is SDR without a colour description.
SDR_CODECS = {'mpeg1video', 'mpeg2video', 'vc1', 'wmv3', 'mpeg4', 'h263', 'mjpeg', 'theora', 'vp8', 'msmpeg4v3'}
# Codecs whose Dolby Vision RPU FFmpeg's decoder maps (hevc: RPU NAL units; av1: ITU-T T.35 metadata).
# H.264 (profile 9) has no RPU parser in FFmpeg, so a profile 9 stream renders as its base layer.
RPU_CODECS = {'hevc', 'av1'}


@dataclass(frozen=True)
class DolbyVision:
    profile: int
    level: int = 0
    rpu: bool = True
    el: bool = False
    bl: bool = True
    compatibility: int = 0      # dv_bl_signal_compatibility_id: 1 HDR10, 2 SDR, 4 HLG, 6 BD HDR10, 0 none
    # Whether the first video frame carries an RPU NAL unit (HEVC in Matroska, MP4 and transport
    # streams, where it is cheap to look); None: not looked at or not reached. A remux that dropped
    # the RPU keeps the record.
    in_stream: bool | None = None
    # Whether that RPU has the enhancement layer's residual added to the picture (rpu_residual):
    # True for a full enhancement layer (FEL), False for a minimal one (MEL) or a disabled
    # residual; None when not known (not looked at, or an RPU this reader does not follow).
    residual: bool | None = None
    # The enhancement layer and its RPU come on a transport stream of their own, which names the
    # base layer's as its dependency (a Blu-ray disc's layout). mpv joins the two (FFmpeg groups
    # them): track-list names no Dolby Vision profile and video-params never say dolbyvision,
    # while the RPU is applied and the layer composed (measured).
    separate: bool = False

    @property
    def base(self):
        """The base layer's kind from its signal compatibility ('sdr' for 8.2 and 9, 'hdr' for
        8.1, 8.4 and 8.6, None unknown)."""
        return {1: 'hdr', 2: 'sdr', 4: 'hdr', 6: 'hdr'}.get(self.compatibility)


@dataclass(frozen=True)
class Colour:
    codec: str                         # mpv's codec name ('hevc', 'h264', 'av1', 'vp9', ...)
    transfer: int | None = None        # H.273 TransferCharacteristics in force (None: unspecified)
    primaries: int | None = None
    source: str = ''                   # 'bitstream', 'container' or '' (unspecified: mpv guesses SDR)
    dolby_vision: DolbyVision | None = None
    known: bool = True                 # the codec's colour description was read (else only the container's)
    matrix: int | None = None          # H.273 MatrixCoefficients of the same description (None: unspecified)

    @property
    def kind(self):
        """'hdr' (PQ, HLG) / 'sdr' as mpv will decode the base layer, None when not known."""
        if self.transfer in HDR_TRANSFERS:
            return 'hdr'
        if self.transfer is not None or self.known or self.codec in SDR_CODECS:
            return 'sdr'
        return None


def probe(path) -> Colour | None:
    """The selected video track's declared colours of the local file `path`, or None. Never
    raises: anything unexpected in a file means it cannot be read. `path` may also be the
    file's first bytes (a clip read from inside a disc image: local_disc.first_clip)."""
    try:
        data = path if isinstance(path, (bytes, bytearray)) else None
        with (io.BytesIO(data) if data is not None else open(path, 'rb')) as f:
            head = f.read(16)
            f.seek(0)
            if head[:4] == b'\x1a\x45\xdf\xa3':
                return _matroska(f)
            if head[4:8] in (b'ftyp', b'moov', b'mdat', b'free', b'wide', b'skip'):
                return _mp4(f)
            if head[:1] == b'\x47' or head[4:5] == b'\x47':
                return _transport(f)
            ext = os.path.splitext(str(path))[1].lower() if data is None else ''
            if ext in ('.hevc', '.h265', '.265'):
                return _annexb(f.read(READ_LIMIT), 'hevc')
            if ext in ('.h264', '.264', '.avc'):
                return _annexb(f.read(READ_LIMIT), 'h264')
    except Exception:
        return None
    return None


def probe_async(path) -> Future:
    """probe(path) on a thread of its own: a Future whose result is the Colour or None (a
    file on a network drive that does not answer leaves only that thread waiting).
    Such a blocked read cannot be cancelled: its daemon thread stays until the OS gives
    up on the read (the SMB timeout), then ends; nothing waits for it. `path` may be a
    callable that finds the file (on that thread too: a disc's playlist), None for none."""
    future = Future()

    def run():
        try:
            found = path() if callable(path) else path
            colour = probe(found) if found is not None else None
        except BaseException:
            colour = None
        future.set_result(colour)
    threading.Thread(target=run, name='media-colour', daemon=True).start()
    return future


# -------------------------------------------------------------------------------- bit reading

class Bits:
    """An RBSP bit reader (emulation prevention removed by the caller)."""

    def __init__(self, data):
        self.data, self.pos = data, 0

    def u(self, n):
        value = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]       # IndexError past the end: the caller gives up
            value = (value << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return value

    def ue(self):
        zeros = 0
        while not self.u(1):
            zeros += 1
            if zeros > 31:
                raise ValueError('bad Exp-Golomb code')
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self):
        value = self.ue()
        return (value + 1) // 2 if value & 1 else -(value // 2)

    def skip(self, n):
        self.pos += n
        if self.pos > len(self.data) * 8:
            raise IndexError('past the end')

    def uvlc(self):
        zeros = 0
        while not self.u(1):
            zeros += 1
            if zeros >= 32:
                raise ValueError('bad uvlc')
        return (1 << zeros) - 1 + self.u(zeros)


def rbsp(nal):
    """The NAL unit's payload with emulation-prevention bytes (00 00 03) removed."""
    if len(nal) > MAX_NAL:
        raise ValueError('parameter set too large')
    out, zeros = bytearray(), 0
    for byte in nal:
        if zeros >= 2 and byte == 3:
            zeros = 0
            continue
        out.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return bytes(out)


def _vui_colour(r):
    """(primaries, transfer, matrix) from the VUI's start (HEVC and H.264 share it), None when absent."""
    if r.u(1):                     # aspect_ratio_info_present_flag
        if r.u(8) == 255:
            r.skip(32)
    if r.u(1):                     # overscan_info_present_flag
        r.skip(1)
    if not r.u(1):                 # video_signal_type_present_flag
        return None
    r.skip(4)                      # video_format, video_full_range_flag
    if not r.u(1):                 # colour_description_present_flag
        return None
    return r.u(8), r.u(8), r.u(8)


# -------------------------------------------------------------------------------- HEVC / H.264

def hevc_sps_colour(nal):
    """(primaries, transfer, matrix) of an HEVC SPS NAL unit (with its 2-byte header), or None."""
    r = Bits(rbsp(nal[2:]))
    r.skip(4)
    max_sub_layers = r.u(3)
    r.skip(1)
    # profile_tier_level(1, max_sub_layers)
    r.skip(88)
    r.skip(8)                      # general_level_idc
    present = [(r.u(1), r.u(1)) for _ in range(max_sub_layers)]
    if max_sub_layers:
        r.skip(2 * (8 - max_sub_layers))
    for profile, level in present:
        r.skip(88 if profile else 0)
        r.skip(8 if level else 0)
    r.ue()                         # sps_seq_parameter_set_id
    if r.ue() == 3:                # chroma_format_idc
        r.skip(1)
    r.ue(), r.ue()                 # picture size
    if r.u(1):                     # conformance_window_flag
        for _ in range(4):
            r.ue()
    r.ue(), r.ue()                 # bit depths
    poc_bits = r.ue() + 4
    ordering = r.u(1)
    for _ in range(0 if ordering else max_sub_layers, max_sub_layers + 1):
        r.ue(), r.ue(), r.ue()
    for _ in range(6):             # coding / transform block sizes, hierarchy depths
        r.ue()
    if r.u(1) and r.u(1):          # scaling_list_enabled_flag, sps_scaling_list_data_present_flag
        for size in range(4):
            for _ in range(0, 6, 3 if size == 3 else 1):
                if not r.u(1):     # scaling_list_pred_mode_flag
                    r.ue()
                else:
                    if size > 1:
                        r.se()
                    for _ in range(min(64, 1 << (4 + (size << 1)))):
                        r.se()
    r.skip(2)                      # amp, sample_adaptive_offset
    if r.u(1):                     # pcm_enabled_flag
        r.skip(8)
        r.ue(), r.ue()
        r.skip(1)
    sets = r.ue()                  # num_short_term_ref_pic_sets
    if sets > 64:
        raise ValueError('bad SPS')
    deltas = []
    for index in range(sets):
        predicted = r.u(1) if index else 0
        if predicted:
            r.skip(1)
            r.ue()
            count = 0
            for _ in range(deltas[index - 1] + 1):
                used = r.u(1)
                use = used or r.u(1)
                count += bool(use)
            deltas.append(count)
        else:
            negative, positive = r.ue(), r.ue()
            if negative + positive > 32:
                raise ValueError('bad SPS')
            for _ in range(negative + positive):
                r.ue()
                r.skip(1)
            deltas.append(negative + positive)
    if r.u(1):                     # long_term_ref_pics_present_flag
        for _ in range(r.ue()):
            r.skip(poc_bits + 1)
    r.skip(2)                      # temporal mvp, strong intra smoothing
    if not r.u(1):                 # vui_parameters_present_flag
        return None
    return _vui_colour(r)


HIGH_PROFILES = {100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135}


def avc_sps_colour(nal):
    """(primaries, transfer, matrix) of an H.264 SPS NAL unit (with its 1-byte header), or None."""
    r = Bits(rbsp(nal[1:]))
    profile = r.u(8)
    r.skip(16)
    r.ue()
    if profile in HIGH_PROFILES:
        chroma = r.ue()
        if chroma == 3:
            r.skip(1)
        r.ue(), r.ue()
        r.skip(1)
        if r.u(1):                 # seq_scaling_matrix_present_flag
            for index in range(8 if chroma != 3 else 12):
                if r.u(1):
                    last = following = 8
                    for _ in range(16 if index < 6 else 64):
                        if following:
                            following = (last + r.se() + 256) % 256
                        last = following or last
    r.ue()                         # log2_max_frame_num_minus4
    poc = r.ue()
    if poc == 0:
        r.ue()
    elif poc == 1:
        r.skip(1)
        r.se(), r.se()
        for _ in range(r.ue()):
            r.se()
    r.ue()
    r.skip(1)
    r.ue(), r.ue()
    if not r.u(1):                 # frame_mbs_only_flag
        r.skip(1)
    r.skip(1)
    if r.u(1):                     # frame_cropping_flag
        for _ in range(4):
            r.ue()
    if not r.u(1):
        return None
    return _vui_colour(r)


def _hvcc(data):
    """The SPS NAL units of an hvcC record."""
    count, pos, found = data[22], 23, []
    for _ in range(count):
        kind = data[pos] & 0x3f
        units = struct.unpack_from('>H', data, pos + 1)[0]
        pos += 3
        for _ in range(units):
            size = struct.unpack_from('>H', data, pos)[0]
            if kind == 33:
                found.append(data[pos + 2:pos + 2 + size])
            pos += 2 + size
    return found


def _avcc(data):
    count, pos, found = data[5] & 0x1f, 6, []
    for _ in range(count):
        size = struct.unpack_from('>H', data, pos)[0]
        found.append(data[pos + 2:pos + 2 + size])
        pos += 2 + size
    return found


def _first(parse, units):
    for unit in units:
        try:
            colour = parse(unit)
        except (ValueError, IndexError):
            continue
        return True, colour
    return False, None


def _annexb_units(data):
    """NAL units of an Annex B byte stream (found one at a time)."""
    start = data.find(b'\x00\x00\x01')
    while start >= 0:
        start += 3
        end = data.find(b'\x00\x00\x01', start)
        yield data[start:end if end >= 0 else len(data)].rstrip(b'\x00')
        start = end


def _annexb_colour(data, codec):
    for unit in _annexb_units(data):
        if not unit:
            continue
        if codec == 'hevc' and (unit[0] >> 1) & 0x3f == 33:
            return _first(hevc_sps_colour, [unit])
        if codec == 'h264' and unit[0] & 0x1f == 7:
            return _first(avc_sps_colour, [unit])
    return False, None


def _annexb(data, codec):
    read, colour = _annexb_colour(data, codec)
    return _colour(codec, read, colour, None, None) if read else None


# -------------------------------------------------------------------------------- AV1

def _leb128(data, pos):
    value = 0
    for index in range(8):
        byte = data[pos + index]
        value |= (byte & 0x7f) << (7 * index)
        if not byte & 0x80:
            return value, pos + index + 1
    raise ValueError('bad leb128')


def av1_sequence_colour(header):
    """(primaries, transfer, matrix) of an AV1 sequence header OBU payload, None when not described."""
    if len(header) > MAX_NAL:
        raise ValueError('sequence header too large')
    r = Bits(header)
    profile = r.u(3)
    r.skip(1)
    reduced = r.u(1)
    if reduced:
        r.skip(5)
    else:
        decoder_model = False
        if r.u(1):                 # timing_info_present_flag
            r.skip(64)
            if r.u(1):             # equal_picture_interval
                r.uvlc()
            decoder_model = bool(r.u(1))
            if decoder_model:
                delay_bits = r.u(5) + 1
                r.skip(32 + 10)
        display_delay = r.u(1)
        for _ in range(r.u(5) + 1):
            r.skip(12)
            if r.u(5) > 7:
                r.skip(1)
            if decoder_model and r.u(1):
                r.skip(2 * delay_bits + 1)
            if display_delay and r.u(1):
                r.skip(4)
    width_bits, height_bits = r.u(4) + 1, r.u(4) + 1
    r.skip(width_bits + height_bits)
    if not reduced and r.u(1):     # frame_id_numbers_present_flag
        r.skip(7)
    r.skip(3)
    if not reduced:
        r.skip(4)
        order_hint = r.u(1)
        if order_hint:
            r.skip(2)
        force_screen = 2 if r.u(1) else r.u(1)
        if force_screen > 0 and not r.u(1):
            r.skip(1)
        if order_hint:
            r.skip(3)
    r.skip(3)                      # superres, cdef, restoration
    high = r.u(1)
    if profile == 2 and high:
        r.skip(1)
    if profile != 1:
        r.skip(1)                  # mono_chrome
    if not r.u(1):                 # color_description_present_flag
        return None
    return r.u(8), r.u(8), r.u(8)


def _av1_obus(data):
    """Sequence header colour from OBUs (an av1C's configOBUs or a CodecPrivate)."""
    pos = 0
    while pos < len(data):
        header = data[pos]
        kind, extension, has_size = (header >> 3) & 0xf, header & 4, header & 2
        pos += 1 + (1 if extension else 0)
        if has_size:
            size, pos = _leb128(data, pos)
        else:
            size = len(data) - pos
        if kind == 1:
            return _first(av1_sequence_colour, [data[pos:pos + size]])
        pos += size
    return False, None


def _av1c(data):
    return _av1_obus(data[4:]) if len(data) > 4 else (False, None)


# -------------------------------------------------------------------------------- Dolby Vision

def dovi_record(data) -> DolbyVision | None:
    """A Dolby Vision decoder configuration record (dvcC / dvvC / dvwC payload)."""
    if len(data) < 5:
        return None
    b2, b3, b4 = data[2], data[3], data[4]
    return DolbyVision(profile=b2 >> 1, level=((b2 & 1) << 5) | (b3 >> 3), rpu=bool(b3 & 4), el=bool(b3 & 2),
                       bl=bool(b3 & 1), compatibility=b4 >> 4)


def _colour(codec, read, bitstream, container, dolby_vision):
    """mpv's order: a specified bitstream description, then the container's, then its SDR guess."""
    for source, colour in (('bitstream', bitstream), ('container', container)):
        if colour is not None and colour[1] not in UNSPECIFIED:
            primaries = colour[0] if colour[0] not in UNSPECIFIED else None
            matrix = colour[2] if colour[2] not in MATRIX_UNSPECIFIED else None
            return Colour(codec, colour[1], primaries, source, dolby_vision, True, matrix)
    return Colour(codec, None, None, '', dolby_vision, bool(read))


# -------------------------------------------------------------------------------- Matroska

MKV_CODECS = {'V_MPEGH/ISO/HEVC': 'hevc', 'V_MPEG4/ISO/AVC': 'h264', 'V_AV1': 'av1', 'V_VP9': 'vp9', 'V_VP8': 'vp8',
              'V_MPEG2': 'mpeg2video', 'V_MPEG1': 'mpeg1video', 'V_MPEG4/ISO/ASP': 'mpeg4', 'V_THEORA': 'theora',
              'V_MS/VFW/FOURCC': 'vfw'}
SEGMENT, SEEKHEAD, SEEK, SEEK_ID, SEEK_POSITION, TRACKS, CLUSTER = (
    0x18538067, 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC, 0x1654AE6B, 0x1F43B675)
TRACK_ENTRY, TRACK_TYPE, FLAG_DEFAULT, FLAG_ENABLED, CODEC_ID, CODEC_PRIVATE, VIDEO = (
    0xAE, 0x83, 0x88, 0xB9, 0x86, 0x63A2, 0xE0)
TRACK_NUMBER, SIMPLE_BLOCK, BLOCK_GROUP, BLOCK = 0xD7, 0xA3, 0xA0, 0xA1
RPU_NAL = 62                     # HEVC nal_unit_type of a Dolby Vision RPU (UNSPEC62)
AUD_NAL = 35                     # HEVC access unit delimiter
COLOUR, COLOUR_TRANSFER, COLOUR_PRIMARIES, COLOUR_MATRIX = 0x55B0, 0x55BA, 0x55BB, 0x55B1
ADDITION_MAPPING, ADDITION_TYPE, ADDITION_DATA = 0x41E4, 0x41E7, 0x41ED
DOVI_TYPES = {b'dvcC', b'dvvC', b'dvwC'}


def _vint(data, pos, marker=False):
    first = data[pos]
    length, mask = 1, 0x80
    while length <= 8 and not first & mask:
        length, mask = length + 1, mask >> 1
    if length > 8:
        raise ValueError('bad EBML number')
    value = first if marker else first & (mask - 1)
    for byte in data[pos + 1:pos + length]:
        value = (value << 8) | byte
    unknown = not marker and value == (1 << (7 * length)) - 1
    return (None if unknown else value), pos + length


def _ebml(data, start=0, end=None):
    """[(id, payload)] of the EBML elements in data[start:end]."""
    end, pos, found = len(data) if end is None else end, start, []
    while pos < end:
        if len(found) >= MAX_ELEMENTS:
            raise ValueError('too many elements')
        eid, pos = _vint(data, pos, True)
        size, pos = _vint(data, pos)
        if size is None:
            raise ValueError('unknown size inside a master element')
        found.append((eid, data[pos:pos + size]))
        pos += size
    return found


def _uint(data):
    return int.from_bytes(data, 'big') if data else 0


def _read_header(f):
    """(id, size, payload offset) of the element at the file's position; the file is left at
    its payload."""
    start = f.tell()
    head = f.read(12)
    if len(head) < 2:
        raise ValueError('end of file')
    eid, pos = _vint(head, 0, True)
    size, pos = _vint(head, pos)
    f.seek(start + pos)
    return eid, size, start + pos


def _matroska(f):
    eid, size, offset = _read_header(f)            # EBML header
    if size is None:
        raise ValueError('EBML header of unknown size')
    f.seek(offset + size)
    eid, size, segment = _read_header(f)
    if eid != SEGMENT:
        return None
    tracks_at, tracks, cluster, pos = None, None, None, segment
    end = segment + size if size is not None else os.fstat(f.fileno()).st_size
    for _ in range(64):                            # top-level elements up to the first cluster
        if pos >= end:
            break
        f.seek(pos)
        eid, size, offset = _read_header(f)
        if eid == TRACKS and size is not None and size <= MAX_TRACKS:
            tracks = f.read(size)
        if eid == SEEKHEAD and size is not None and size < 1 << 16:
            for seek_eid, seek in _ebml(f.read(size)):
                if seek_eid == SEEK:
                    fields = dict(_ebml(seek))
                    if _uint(fields.get(SEEK_ID, b'')) == TRACKS:
                        tracks_at = segment + _uint(fields.get(SEEK_POSITION, b''))
        if eid == CLUSTER or size is None:
            cluster = (offset, size)
            break
        pos = offset + size
    if tracks is None and tracks_at is not None:
        f.seek(tracks_at)
        eid, size, _ = _read_header(f)
        if eid == TRACKS and size is not None and size <= MAX_TRACKS:
            tracks = f.read(size)
    if tracks is None:
        return None
    found = _mkv_tracks(tracks)
    if found is None:
        return None
    colour, number, private = found
    dolby_vision = colour.dolby_vision
    if dolby_vision is not None and colour.codec == 'hevc' and cluster is not None and len(private) > 21:
        try:
            frame = _first_block(f, cluster, number)
            if frame is not None:
                nal = _rpu_nal(frame, (private[21] & 3) + 1)
                colour = replace(colour, dolby_vision=replace(
                    dolby_vision, in_stream=nal is not None, residual=rpu_residual(nal) if nal else None))
        except (ValueError, IndexError):
            pass
    return colour


def _first_block(f, cluster, number):
    """The first frame of track `number` in the cluster at `cluster` (offset, size), or None:
    the cluster's elements are read one at a time, and the first block of that track ends the
    search (also a laced one, not looked into; a frame over READ_LIMIT is not read)."""
    offset, size = cluster
    end = offset + size if size is not None else None
    pos = offset
    for _ in range(64):
        if end is not None and pos >= end:
            return None
        f.seek(pos)
        eid, length, payload = _read_header(f)
        if length is None or eid == CLUSTER:
            return None
        pos = payload + length
        if eid not in (SIMPLE_BLOCK, BLOCK_GROUP):
            continue
        if length > READ_LIMIT:
            return None
        block = f.read(length)
        if eid == BLOCK_GROUP:
            block = dict(_ebml(block)).get(BLOCK, b'')
        if len(block) < 4:
            continue
        track, at = _vint(block, 0)
        if track != number:
            continue
        if block[at + 2] & 0x06:                    # laced: several frames, not looked into
            return None
        return block[at + 3:]
    return None


def _rpu_nal(frame, length_size):
    """The RPU NAL unit (with its two-byte header) of a length-prefixed HEVC access unit, or None."""
    pos = 0
    while pos + length_size < len(frame):
        size = int.from_bytes(frame[pos:pos + length_size], 'big')
        pos += length_size
        if size == 0 or pos + size > len(frame):
            break
        if (frame[pos] >> 1) & 0x3f == RPU_NAL:
            return frame[pos:pos + size]
        pos += size
    return None


def rpu_residual(nal):
    """Whether a Dolby Vision RPU NAL unit (HEVC UNSPEC62, two-byte header first) has the
    enhancement layer's residual added to the picture. This is libplacebo's nlq_active, the rule
    mpv's renderer composes the enhancement layer by (utils/libav_internal.h,
    pl_map_dovi_metadata): the residual is not disabled, its dequantisation is linear with dead
    zone, and its parameters are not the identity (a minimal enhancement layer, MEL, has offset 0,
    a maximum of 1 and no slope or threshold in each component). False when it is not added; None
    when not known: an RPU that reuses an earlier one's mapping, or one FFmpeg's parser
    (dovi_rpudec.c, whose syntax this follows) does not take. Never raises."""
    try:
        return _residual(rbsp(nal[2:]))
    except (ValueError, IndexError, OverflowError):
        return None


def _residual(data):
    if not data or data[0] != 25:                   # rpu_nal_prefix
        return None
    r = Bits(data[1:])
    if r.u(6) != 2:                                 # rpu_type
        return None
    rpu_format = r.u(11)
    r.skip(8)                                       # vdr_rpu_profile, vdr_rpu_level
    if not r.u(1) or rpu_format & 0x700:            # vdr_seq_info_present_flag; the format FFmpeg reads
        return None
    r.skip(1)                                       # chroma_resampling_explicit_filter_flag
    coef_type = r.u(2)
    if coef_type == 0:
        denom = r.ue()                              # coefficient_log2_denom
        if not 13 <= denom <= 32:
            return None
    elif coef_type == 1:
        denom = 32                                  # 32-bit float coefficients, at FFmpeg's scale
    else:
        return None
    r.skip(3)                                       # vdr_rpu_normalized_idc, bl_video_full_range_flag
    bl, el = r.ue() + 8, (r.ue() & 0xff) + 8        # el_bit_depth_minus8 carries ext_mapping_idc above
    r.ue()                                          # vdr_bit_depth_minus8
    if bl > 16 or el > 16:
        return None
    r.skip(5)                                       # spatial_resampling_filter_flag, 3 bits, el_spatial_...
    disable_residual = r.u(1)
    r.skip(1)                                       # vdr_dm_metadata_present_flag
    if r.u(1):                                      # use_prev_vdr_rpu_flag: an earlier RPU's mapping
        return None
    if disable_residual:
        return False
    r.ue()                                          # vdr_rpu_id
    r.ue()                                          # mapping_color_space
    r.ue()                                          # mapping_chroma_format_idc
    pieces = []
    for _ in range(3):
        pivots = r.ue() + 2
        if pivots > 9:
            return None
        r.skip(pivots * bl)
        pieces.append(pivots - 1)
    if r.u(3) != 0:                                 # nlq_method_idc: only linear with dead zone is known
        return None
    r.skip(2 * bl)                                  # the NLQ pivots
    r.ue()                                          # num_x_partitions_minus1
    r.ue()                                          # num_y_partitions_minus1

    def signed():
        if coef_type == 1:
            r.skip(32)
        else:
            r.se()
            r.skip(denom)

    def unsigned():
        if coef_type == 1:
            return int(struct.unpack('>f', r.u(32).to_bytes(4, 'big'))[0] * (1 << denom))
        whole = r.ue()
        return (whole << denom) | r.u(denom)

    for count in pieces:
        for _ in range(count):
            mapping = r.ue()
            if mapping == 0:                        # polynomial
                order = r.ue() + 1
                if order > 2 or (order == 1 and r.u(1)):    # linear interpolation: FFmpeg stops
                    return None
                for _ in range(order + 1):
                    signed()
            elif mapping == 1:                      # MMR
                order = r.u(2) + 1
                if order > 3:
                    return None
                for _ in range(1 + 7 * order):
                    signed()
            else:
                return None
    one, identity = 1 << denom, True
    for _ in range(3):
        offset, top = r.u(el), unsigned()
        slope, threshold = unsigned(), unsigned()
        identity = identity and offset == 0 and top == one and slope == 0 and threshold == 0
    return not identity


def _mkv_tracks(data):
    """(Colour, track number, CodecPrivate) of the track mpv selects, or None."""
    videos = []
    for eid, entry in _ebml(data):
        if eid != TRACK_ENTRY:
            continue
        fields = _ebml(entry)
        values = dict(fields)
        if _uint(values.get(TRACK_TYPE, b'')) != 1 or not _uint(values.get(FLAG_ENABLED, b'\x01')):
            continue
        videos.append((not _uint(values.get(FLAG_DEFAULT, b'\x01')), len(videos), fields))
    if not videos:
        return None
    # mpv's pick without a vid choice: a default-flagged track before the others, else the first.
    fields = min(videos, key=lambda item: item[:2])[2]
    values = dict(fields)
    codec_id = values.get(CODEC_ID, b'').decode('ascii', 'replace').rstrip('\x00')
    codec = MKV_CODECS.get(codec_id, codec_id.lower())
    private = values.get(CODEC_PRIVATE, b'')
    container = None
    for eid, payload in fields:
        if eid == VIDEO:
            for video_eid, video in _ebml(payload):
                if video_eid == COLOUR:
                    colour = dict(_ebml(video))
                    if COLOUR_TRANSFER in colour:
                        container = (_uint(colour.get(COLOUR_PRIMARIES, b'\x02')), _uint(colour[COLOUR_TRANSFER]),
                                     _uint(colour.get(COLOUR_MATRIX, b'\x02')))
    dolby_vision = None
    for eid, payload in fields:
        if eid == ADDITION_MAPPING:
            mapping = dict(_ebml(payload))
            if _uint(mapping.get(ADDITION_TYPE, b'')).to_bytes(4, 'big') in DOVI_TYPES:
                dolby_vision = dovi_record(mapping.get(ADDITION_DATA, b''))
    read, bitstream = _codec_config(codec, private)
    return _colour(codec, read, bitstream, container, dolby_vision), _uint(values.get(TRACK_NUMBER, b'')), private


def _codec_config(codec, private):
    """(read, (primaries, transfer, matrix) or None) from a codec configuration record. VP9 has no
    colour description of its own (the container's is the only one): read by definition."""
    if codec == 'vp9':
        return True, None
    try:
        if codec == 'hevc' and len(private) > 23:
            return _first(hevc_sps_colour, _hvcc(private))
        if codec == 'h264' and len(private) > 6:
            return _first(avc_sps_colour, _avcc(private))
        if codec == 'av1' and len(private) > 4:
            return _av1c(private)
    except (ValueError, IndexError, struct.error):
        return False, None
    return False, None


# -------------------------------------------------------------------------------- MP4 / MOV

MP4_CODECS = {b'hvc1': 'hevc', b'hev1': 'hevc', b'dvh1': 'hevc', b'dvhe': 'hevc', b'avc1': 'h264', b'avc3': 'h264',
              b'dva1': 'h264', b'dvav': 'h264', b'av01': 'av1', b'dav1': 'av1', b'vp09': 'vp9', b'vp08': 'vp8',
              b'mp4v': 'mpeg4'}
CONFIG_BOXES = {b'hvcC', b'avcC', b'av1C', b'vpcC', b'dvcC', b'dvvC', b'dvwC'}


def _boxes(f, start, end):
    """(type, payload offset, payload size) of the boxes in [start, end) of the file."""
    pos, found = start, []
    while pos + 8 <= end and len(found) < 512:
        f.seek(pos)
        head = f.read(16)
        if len(head) < 8:
            break
        size, kind = struct.unpack_from('>I4s', head)
        header = 8
        if size == 1:
            size, header = struct.unpack_from('>Q', head, 8)[0], 16
        elif size == 0:
            size = end - pos
        if size < header:
            break
        found.append((kind, pos + header, size - header))
        pos += size
    return found


def _child(f, parent, kind):
    return next(((offset, size) for box, offset, size in _boxes(f, *parent) if box == kind), None)


def _mp4(f):
    end = os.fstat(f.fileno()).st_size
    moov = next(((offset, offset + size) for kind, offset, size in _boxes(f, 0, end) if kind == b'moov'), None)
    if moov is None:
        return None
    for kind, offset, size in _boxes(f, *moov):
        if kind != b'trak':
            continue
        trak = (offset, offset + size)
        mdia = _child(f, trak, b'mdia')
        if mdia is None:
            continue
        mdia = (mdia[0], mdia[0] + mdia[1])
        hdlr = _child(f, mdia, b'hdlr')
        if hdlr is None:
            continue
        f.seek(hdlr[0] + 8)
        if f.read(4) != b'vide':
            continue
        box, stbl = mdia, None
        for name in (b'minf', b'stbl', b'stsd'):
            found = _child(f, box, name)
            if found is None:
                break
            if name == b'stsd':
                stbl = box
            box = (found[0], found[0] + found[1])
        else:
            return _mp4_sample_entry(f, box, stbl)
    return None


def _mp4_sample_entry(f, stsd, stbl=None):
    f.seek(stsd[0])
    head = f.read(16)
    size, kind = struct.unpack_from('>I4s', head, 8)       # the first sample entry
    if size < 86 or size > 1 << 20:
        return None
    codec = MP4_CODECS.get(kind, kind.decode('ascii', 'replace').strip().lower())
    entry = stsd[0] + 8
    configs = {}
    for box, offset, length in _boxes(f, entry + 86, entry + size):    # VisualSampleEntry: 78 + 8 bytes
        if box in CONFIG_BOXES and length < 1 << 16:
            f.seek(offset)
            configs[box] = f.read(length)
    dolby_vision = next((dovi_record(configs[box]) for box in (b'dvcC', b'dvvC', b'dvwC') if box in configs), None)
    container = None
    if codec == 'vp9' and len(configs.get(b'vpcC', b'')) >= 12 and configs[b'vpcC'][0] == 1:
        vpcc = configs[b'vpcC']
        container = (vpcc[7], vpcc[8], vpcc[9])     # FullBox header, profile, level, depth/chroma/range, then these
    private = configs.get({'hevc': b'hvcC', 'h264': b'avcC', 'av1': b'av1C'}.get(codec, b''), b'')
    read, bitstream = _codec_config(codec, private)
    if dolby_vision is not None and codec == 'hevc' and len(private) > 21 and stbl is not None:
        try:
            frame = _mp4_first_sample(f, stbl)
            if frame is not None:
                nal = _rpu_nal(frame, (private[21] & 3) + 1)
                dolby_vision = replace(dolby_vision, in_stream=nal is not None,
                                       residual=rpu_residual(nal) if nal else None)
        except (ValueError, IndexError, struct.error):
            pass
    return _colour(codec, read, bitstream, container, dolby_vision)


def _mp4_first_sample(f, stbl):
    """The video track's first sample (a whole access unit) from its sample table: at the first
    chunk's offset (stco / co64), of the first size in stsz; None when the table has no sample (a
    fragmented file, not looked into) or the sample is over READ_LIMIT."""
    tables = {kind: (offset, size) for kind, offset, size in _boxes(f, *stbl)
              if kind in (b'stsz', b'stco', b'co64')}
    if b'stsz' not in tables or not ({b'stco', b'co64'} & set(tables)):
        return None
    f.seek(tables[b'stsz'][0])
    uniform, count = struct.unpack('>4xII', f.read(12))
    if not count:
        return None
    size = uniform or struct.unpack('>I', f.read(4))[0]
    wide = b'stco' not in tables
    f.seek(tables[b'co64' if wide else b'stco'][0])
    if not struct.unpack('>4xI', f.read(8))[0]:
        return None
    offset = struct.unpack('>Q' if wide else '>I', f.read(8 if wide else 4))[0]
    if not 0 < size <= READ_LIMIT:
        return None
    f.seek(offset)
    frame = f.read(size)
    return frame if len(frame) == size else None


# -------------------------------------------------------------------------------- MPEG-TS / M2TS

TS_CODECS = {0x1B: 'h264', 0x24: 'hevc', 0x02: 'mpeg2video', 0x01: 'mpeg1video', 0xEA: 'vc1', 0x10: 'mpeg4'}


def _ts_packets(data):
    """Packets of a 188-byte TS or 192-byte M2TS stream."""
    for step, first in ((188, 0), (192, 4)):
        if len(data) > first + step * 2 and all(data[first + i * step] == 0x47 for i in range(3)):
            return [data[pos:pos + 188] for pos in range(first, len(data) - 187, step)]
    return []


def _payload(packet):
    if packet[0] != 0x47:
        return None, None, b''
    pid = ((packet[1] & 0x1f) << 8) | packet[2]
    start = bool(packet[1] & 0x40)
    control = (packet[3] >> 4) & 3
    pos = 4
    if control in (2, 3):
        pos += 1 + packet[4]
    if control == 2 or pos >= 188:
        return pid, start, b''
    return pid, start, packet[pos:]


def _section(payload):
    pointer = payload[0]
    return payload[1 + pointer:]


def _transport(f):
    packets = _ts_packets(f.read(READ_LIMIT))
    pmt_pid = video = None
    for packet in packets:
        pid, start, payload = _payload(packet)
        if pid == 0 and start and payload:
            table = _section(payload)
            length = ((table[1] & 0x0f) << 8) | table[2]
            for pos in range(8, 3 + length - 4, 4):
                if (table[pos] << 8) | table[pos + 1]:
                    pmt_pid = ((table[pos + 2] & 0x1f) << 8) | table[pos + 3]
                    break
            break
    if pmt_pid is None:
        return None
    for packet in packets:
        pid, start, payload = _payload(packet)
        if pid == pmt_pid and start and payload:
            video = _pmt_video(_section(payload))
            break
    if not video:
        return None
    video_pid, codec, dolby_vision, rpu_pid = video
    # The video's elementary stream (its parameter sets: the first MiB) and, for Dolby Vision HEVC,
    # the stream that carries the RPU (the same one, or a disc's enhancement layer) as far as read.
    wanted = {video_pid: 1 << 20}
    if dolby_vision is not None and codec == 'hevc':
        wanted[rpu_pid] = READ_LIMIT
    streams, begun = {pid: bytearray() for pid in wanted}, set()
    for packet in packets:
        pid, start, payload = _payload(packet)
        if pid not in streams or not payload:
            continue
        if start:
            if payload[:3] != b'\x00\x00\x01':
                continue
            begun.add(pid)
            payload = payload[9 + payload[8]:]      # PES header
        elif pid not in begun:
            continue                                # before the stream's first PES header
        if len(streams[pid]) <= wanted[pid]:
            streams[pid] += payload
    read, bitstream = (_annexb_colour(bytes(streams[video_pid]), codec) if codec in ('hevc', 'h264')
                       else (False, None))
    if dolby_vision is not None and codec == 'hevc':
        found = _annexb_rpu(bytes(streams[rpu_pid]))
        if found is not None:
            dolby_vision = replace(dolby_vision, in_stream=bool(found),
                                   residual=rpu_residual(found) if found else None)
    return _colour(codec, read, bitstream, None, dolby_vision)


def _annexb_rpu(data):
    """The first access unit's RPU NAL unit in an Annex B HEVC stream; b'' when that access unit
    ended (the next one's delimiter) without one; None when the data ran out first (not known)."""
    delimiters = 0
    for unit in _annexb_units(data):
        if not unit:
            continue
        kind = (unit[0] >> 1) & 0x3f
        if kind == RPU_NAL:
            return unit
        if kind == AUD_NAL:
            delimiters += 1
            if delimiters > 1:
                return b''
    return None


def ts_dovi(data):
    """(DolbyVision or None, dependency PID or None) of an MPEG-TS DOVI video stream descriptor's
    payload (tag 0xB0): a configuration record's fields, but a stream without a base layer of its
    own names the base layer's PID (dependency_pid) before the signal compatibility."""
    if len(data) < 4:
        return None, None
    record = dovi_record(data[:4] + b'\x00')
    rest, dependency = data[4:], None
    if not record.bl and len(rest) >= 2:
        dependency, rest = ((rest[0] << 8) | rest[1]) >> 3, rest[2:]
    return replace(record, compatibility=rest[0] >> 4 if rest else 0), dependency


def _pmt_video(table):
    """(PID, codec, DolbyVision or None, the PID of the stream that carries the RPU) of the first
    video stream with a base layer. A stream whose Dolby Vision descriptor names that PID as its
    dependency (a disc's enhancement layer) gives the record (separate) and the RPU's PID, also
    where the base layer has a descriptor of its own."""
    length = ((table[1] & 0x0f) << 8) | table[2]
    end = 3 + length - 4
    pos = 12 + (((table[10] & 0x0f) << 8) | table[11])
    video, dependents = None, {}
    while pos + 5 <= end:
        kind, pid = table[pos], ((table[pos + 1] & 0x1f) << 8) | table[pos + 2]
        info = ((table[pos + 3] & 0x0f) << 8) | table[pos + 4]
        descriptors = table[pos + 5:pos + 5 + info]
        pos += 5 + info
        if kind not in TS_CODECS:
            continue
        dolby_vision, dependency, at = None, None, 0
        while at + 2 <= len(descriptors):
            tag, size = descriptors[at], descriptors[at + 1]
            if tag == 0xB0:                         # DOVI video stream descriptor
                dolby_vision, dependency = ts_dovi(descriptors[at + 2:at + 2 + size])
            at += 2 + size
        if dolby_vision is not None and not dolby_vision.bl:
            if dependency is not None:              # an enhancement layer alone is no picture
                dependents.setdefault(dependency, (pid, dolby_vision))
            continue
        if video is None:
            video = [pid, TS_CODECS[kind], dolby_vision, pid]
    if video is None:
        return None
    if video[0] in dependents:
        # whatever the base layer's own descriptor says: its layer and RPU are on that stream
        pid, record = dependents[video[0]]
        base = video[2]
        video[2] = replace(record, bl=True, separate=True,
                           compatibility=record.compatibility or (base.compatibility if base is not None else 0))
        video[3] = pid
    return tuple(video)
