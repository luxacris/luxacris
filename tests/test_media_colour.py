# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""media_colour: a file's declared colours read from its header (routine; bytes built here).

Parameter sets are written bit by bit (with emulation prevention) from the syntax tables of
H.265 7.3.2.2, H.264 7.3.2.1 and AV1 5.5, then wrapped in Matroska, MP4, MPEG-TS and Annex B
the way muxers do. tests/test_hdr_first_frames_mpv.py checks the same reader against real
encoded files and mpv's own video-params.
"""
import struct

import pytest

from disc_fixtures import element, string, uint
from luxacris import media_colour as mc
from luxacris.media_colour import Colour, DolbyVision


class Writer:
    def __init__(self):
        self.bits = []

    def u(self, value, n):
        self.bits += [(value >> (n - 1 - i)) & 1 for i in range(n)]

    def ue(self, value):
        value += 1
        n = value.bit_length()
        self.u(0, n - 1)
        self.u(value, n)

    def se(self, value):
        self.ue(2 * value - 1 if value > 0 else -2 * value)

    def uvlc(self, value):
        zeros = (value + 1).bit_length() - 1
        self.u(0, zeros)
        self.u(1, 1)
        self.u(value + 1 - (1 << zeros), zeros)

    def raw(self, trailing=True):
        bits = self.bits + ([1] if trailing else [])
        bits += [0] * (-len(bits) % 8)
        return bytes(int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def escape(payload):
    """Emulation prevention: 00 00 0x (x <= 3) becomes 00 00 03 0x."""
    out, zeros = bytearray(), 0
    for byte in payload:
        if zeros >= 2 and byte <= 3:
            out.append(3)
            zeros = 0
        out.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return bytes(out)


def vui(w, colour):
    w.u(1, 1)                      # aspect ratio: extended SAR
    w.u(255, 8)
    w.u(1, 16)
    w.u(1, 16)
    w.u(1, 1)                      # overscan info
    w.u(0, 1)
    w.u(1, 1)                      # video signal type
    w.u(5, 3)
    w.u(0, 1)
    w.u(colour is not None, 1)
    if colour is not None:
        w.u(colour[0], 8)
        w.u(colour[1], 8)
        w.u(9, 8)
    w.u(0, 8)                      # the rest of the VUI is never read


def hevc_sps(colour=(9, 16), sub_layers=0, scaling=False, inter=False, pcm=False, long_term=False, has_vui=True):
    w = Writer()
    w.u(0, 4)
    w.u(sub_layers, 3)
    w.u(1, 1)
    w.u(0, 2), w.u(0, 1), w.u(2, 5), w.u(0x20000000, 32), w.u(0b1001, 4), w.u(0, 43), w.u(0, 1), w.u(153, 8)
    for _ in range(sub_layers):
        w.u(1, 1), w.u(1, 1)
    if sub_layers:
        for _ in range(sub_layers, 8):
            w.u(0, 2)
    for _ in range(sub_layers):
        w.u(0xABCDEF, 24), w.u(0, 64), w.u(120, 8)
    w.ue(0), w.ue(1), w.ue(3840), w.ue(2160)
    w.u(1, 1)
    for value in (0, 0, 0, 4):
        w.ue(value)
    w.ue(2), w.ue(2), w.ue(4)      # 10-bit, 8 POC LSB bits
    w.u(1, 1)
    for _ in range(sub_layers + 1):
        w.ue(4), w.ue(0), w.ue(0)
    for value in (0, 3, 0, 3, 1, 1):
        w.ue(value)
    w.u(scaling, 1)
    if scaling:
        w.u(1, 1)
        for size in range(4):
            for matrix in range(0, 6, 3 if size == 3 else 1):
                if (size + matrix) % 2:
                    w.u(0, 1)
                    w.ue(0)
                else:
                    w.u(1, 1)
                    if size > 1:
                        w.se(8)
                    for i in range(min(64, 1 << (4 + (size << 1)))):
                        w.se(1 if i % 3 else -2)
    w.u(1, 1), w.u(1, 1)
    w.u(pcm, 1)
    if pcm:
        w.u(7, 4), w.u(7, 4), w.ue(0), w.ue(1), w.u(0, 1)
    w.ue(2 if inter else 1)
    w.ue(2), w.ue(1)               # set 0: two negative pictures, one positive
    for _ in range(3):
        w.ue(0), w.u(1, 1)
    if inter:                      # set 1 predicted from set 0: 3 + 1 flags
        w.u(1, 1), w.u(0, 1), w.ue(0)
        for used, use in ((1, None), (0, 1), (1, None), (0, 0)):
            w.u(used, 1)
            if not used:
                w.u(use, 1)
    w.u(long_term, 1)
    if long_term:
        w.ue(2)
        for _ in range(2):
            w.u(5, 8), w.u(1, 1)
    w.u(1, 1), w.u(1, 1)
    w.u(has_vui, 1)
    if has_vui:
        vui(w, colour)
    return bytes([33 << 1, 1]) + escape(w.raw())


def avc_sps(colour=(9, 18), profile=100, scaling=False, poc=0):
    w = Writer()
    w.u(profile, 8), w.u(0, 8), w.u(51, 8)
    w.ue(0)
    if profile >= 100:
        w.ue(1), w.ue(2), w.ue(2), w.u(0, 1)
        w.u(scaling, 1)
        if scaling:
            for index in range(8):
                w.u(index % 2, 1)
                if index % 2:
                    for i in range(16 if index < 6 else 64):
                        w.se(-8 if i == 3 else 1)       # one delta lands on 0: the rest repeat
    w.ue(4), w.ue(poc)
    if poc == 0:
        w.ue(4)
    elif poc == 1:
        w.u(0, 1), w.se(-1), w.se(2), w.ue(2), w.se(1), w.se(-3)
    w.ue(4), w.u(0, 1), w.ue(119), w.ue(67), w.u(1, 1), w.u(1, 1)
    w.u(1, 1)
    for value in (0, 0, 0, 4):
        w.ue(value)
    w.u(1, 1)
    vui(w, colour)
    return bytes([0x67]) + escape(w.raw())


def av1_sequence(colour=(9, 16), reduced=False, profile=0):
    w = Writer()
    w.u(profile, 3), w.u(0, 1), w.u(reduced, 1)
    if reduced:
        w.u(8, 5)
    else:
        w.u(1, 1)                  # timing info
        w.u(1001, 32), w.u(24000, 32), w.u(1, 1), w.uvlc(0)
        w.u(1, 1)                  # decoder model info
        w.u(9, 5), w.u(1000, 32), w.u(4, 5), w.u(4, 5)
        w.u(1, 1)                  # initial display delay present
        w.u(1, 5)                  # two operating points
        for level in (8, 4):
            w.u(0x101, 12), w.u(level, 5)
            if level > 7:
                w.u(1, 1)
            w.u(1, 1), w.u(5, 10), w.u(6, 10), w.u(0, 1)
            w.u(1, 1), w.u(3, 4)
    w.u(11, 4), w.u(11, 4), w.u(3839, 12), w.u(2159, 12)
    if not reduced:
        w.u(1, 1), w.u(3, 4), w.u(2, 3)
    w.u(0, 1), w.u(1, 1), w.u(1, 1)
    if not reduced:
        w.u(1, 1), w.u(1, 1), w.u(0, 1), w.u(1, 1)
        w.u(1, 1)                  # order hint
        w.u(1, 1), w.u(1, 1)
        w.u(1, 1)                  # seq_choose_screen_content_tools: SELECT
        w.u(0, 1), w.u(1, 1)       # seq_choose_integer_mv 0, seq_force_integer_mv
        w.u(6, 3)
    w.u(0, 1), w.u(1, 1), w.u(1, 1)
    w.u(1, 1)                      # high_bitdepth
    if profile == 2:
        w.u(0, 1)
    if profile != 1:
        w.u(0, 1)
    w.u(colour is not None, 1)
    if colour is not None:
        w.u(colour[0], 8), w.u(colour[1], 8), w.u(9, 8)
    w.u(0, 1), w.u(0, 2)
    return w.raw()


def obu(kind, payload):
    return bytes([(kind << 3) | 2]) + bytes([len(payload)]) + payload


def av1c(sequence):
    return bytes([0x81, 0x0c, 0x4c, 0]) + obu(1, sequence)


def hvcc(sps):
    head = bytes([1, 2, 0x20, 0, 0, 0, 0x90, 0, 0, 0, 0, 0, 153, 0xf0, 0, 0xfc, 0xfd, 0xfa, 0xfa, 0, 0, 0x0f])
    vps = bytes([32 << 1, 1, 0x0c, 0x01])
    arrays = [(32, vps), (33, sps)]
    body = bytes([len(arrays)]) + b''.join(bytes([0x80 | kind]) + struct.pack('>HH', 1, len(unit)) + unit
                                           for kind, unit in arrays)
    return head + body


def avcc(sps):
    return bytes([1, sps[1], sps[2], sps[3], 0xff, 0xe1]) + struct.pack('>H', len(sps)) + sps + b'\x01\x00\x01\x68'


def dovi(profile=8, level=6, rpu=True, el=False, bl=True, compatibility=1):
    return bytes([1, 0, (profile << 1) | (level >> 5), ((level & 31) << 3) | (rpu << 2) | (el << 1) | bl,
                  compatibility << 4]) + bytes(19)


# ---------------------------------------------------------------- parameter sets


@pytest.mark.parametrize('options', [{}, {'sub_layers': 2}, {'scaling': True}, {'inter': True}, {'pcm': True},
                                     {'long_term': True},
                                     {'sub_layers': 1, 'scaling': True, 'inter': True, 'pcm': True, 'long_term': True}])
def test_hevc_sps_colour(options):
    assert mc.hevc_sps_colour(hevc_sps((9, 16), **options)) == (9, 16, 9)
    assert mc.hevc_sps_colour(hevc_sps((1, 1), **options)) == (1, 1, 9)
    assert mc.hevc_sps_colour(hevc_sps(None, **options)) is None
    assert mc.hevc_sps_colour(hevc_sps((9, 16), has_vui=False, **options)) is None


def test_emulation_prevention_is_removed():
    nal = hevc_sps((9, 18))
    assert b'\x00\x00\x03' in nal          # the SPS has runs of zero bytes (the 43 reserved bits)
    assert mc.hevc_sps_colour(nal) == (9, 18, 9)


@pytest.mark.parametrize('options', [{}, {'profile': 66}, {'scaling': True}, {'poc': 1}, {'poc': 2}])
def test_avc_sps_colour(options):
    assert mc.avc_sps_colour(avc_sps((9, 18), **options)) == (9, 18, 9)
    assert mc.avc_sps_colour(avc_sps(None, **options)) is None


@pytest.mark.parametrize('options', [{}, {'reduced': True}, {'profile': 2}, {'profile': 1}])
def test_av1_sequence_colour(options):
    assert mc.av1_sequence_colour(av1_sequence((9, 16), **options)) == (9, 16, 9)
    assert mc.av1_sequence_colour(av1_sequence(None, **options)) is None


def test_dolby_vision_record():
    assert mc.dovi_record(dovi(8, 6, compatibility=2)) == DolbyVision(8, 6, True, False, True, 2)
    record = mc.dovi_record(dovi(7, 6, el=True, compatibility=6))
    assert (record.profile, record.el, record.base) == (7, True, 'hdr')
    assert mc.dovi_record(dovi(9, 5, compatibility=2)).base == 'sdr'
    assert mc.dovi_record(dovi(5, 6, compatibility=0)).base is None
    assert mc.dovi_record(b'\x01\x00') is None


def test_kinds():
    assert Colour('hevc', 16).kind == 'hdr' and Colour('av1', 18).kind == 'hdr'
    assert Colour('hevc', 1).kind == 'sdr' and Colour('h264', 14).kind == 'sdr'
    assert Colour('hevc').kind == 'sdr'                     # read, unspecified: mpv guesses BT.1886
    assert Colour('hevc', known=False).kind is None          # nothing could be read
    assert Colour('mpeg2video', known=False).kind == 'sdr'


def test_the_matrix_comes_with_the_description_mpv_follows():
    """MatrixCoefficients of the description whose transfer counts (the bitstream's, else the container's): 0 is
    RGB there, 2 unspecified (mpv then guesses by the size)."""
    assert mc._colour('hevc', True, (1, 1, 1), (9, 16, 9), None).matrix == 1
    assert mc._colour('hevc', True, (1, 2, 1), (9, 16, 9), None).matrix == 9
    assert mc._colour('hevc', True, (1, 1, 0), None, None).matrix == 0
    assert mc._colour('hevc', True, (1, 1, 2), None, None).matrix is None


# ---------------------------------------------------------------- Matroska

def access_unit(*types):
    """A 4-byte length-prefixed HEVC frame of NAL units of these types."""
    return b''.join(struct.pack('>I', 3) + bytes([kind << 1, 1, 0xaf]) for kind in types)


RPU_FRAME = access_unit(35, 1, 62)        # AUD, a slice, the RPU
BASE_FRAME = access_unit(35, 1)


def mkv(tracks, colour=None, extra=b'', tracks_after_cluster=False, frame=b'\x00' * 32, group=False, laced=False):
    header = element(0x1A45DFA3, string(0x4282, 'matroska'))
    entries = []
    for number, (codec, private, kind, default, dv, track_colour) in enumerate(tracks, 1):
        video = [uint(0xB0, 3840), uint(0xBA, 2160)]
        if track_colour is not None:
            video.append(element(0x55B0, uint(0x55B1, 9), uint(0x55BA, track_colour[1]), uint(0x55BB, track_colour[0])))
        parts = [uint(0xD7, number), uint(0x83, kind), uint(0x88, default), string(0x86, codec),
                 element(0x63A2, private), element(0xE0, *video)]
        if dv is not None:
            parts.append(element(0x41E4, uint(0x41E7, int.from_bytes(b'dvvC', 'big')), element(0x41ED, dv)))
        entries.append(element(0xAE, *parts))
    tracks_element = element(0x1654AE6B, *entries)
    block = bytes([0x81, 0, 0, 0x82 if laced else 0x80]) + frame
    blocks = element(0xA0, element(0xA1, block)) if group else element(0xA3, block)
    other = element(0xA3, bytes([0x82, 0, 0, 0x80]) + bytes(8))      # track 2's block comes first
    cluster = element(0x1F43B675, uint(0xE7, 0), other, blocks)
    info = element(0x1549A966, uint(0x2AD7B1, 1000000))
    if not tracks_after_cluster:
        return header + element(0x18538067, info, tracks_element, extra, cluster)
    # A SeekHead names where Tracks is (after the first cluster): positions are relative to the segment's data.
    def seekhead(position):
        return element(0x114D9B74, element(0x4DBB, element(0x53AB, bytes.fromhex('1654AE6B')),
                                           element(0x53AC, position.to_bytes(8, 'big'))))
    size = len(seekhead(0))
    position = size + len(info) + len(cluster)
    return header + element(0x18538067, seekhead(position), info, cluster, tracks_element)


def write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_matroska_bitstream_colour_wins_then_the_container(tmp_path):
    pq = write(tmp_path, 'pq.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((9, 16))), 1, 1, None, None)]))
    assert mc.probe(pq) == Colour('hevc', 16, 9, 'bitstream', matrix=9)
    # The VUI says SDR, the Colour element PQ: mpv follows the VUI (measured).
    conflict = write(tmp_path, 'c.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((1, 1))), 1, 1, None, (9, 16))]))
    assert mc.probe(conflict).kind == 'sdr'
    # No colour in the VUI: the Colour element counts (measured).
    container = write(tmp_path, 'k.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps(None)), 1, 1, None, (9, 18))]))
    assert mc.probe(container) == Colour('hevc', 18, 9, 'container', matrix=9)
    nothing = write(tmp_path, 'n.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps(None)), 1, 1, None, None)]))
    assert mc.probe(nothing) == Colour('hevc', None, None, '') and mc.probe(nothing).kind == 'sdr'


def test_matroska_codecs_tracks_and_dolby_vision(tmp_path):
    avc = write(tmp_path, 'a.mkv', mkv([('V_MPEG4/ISO/AVC', avcc(avc_sps((9, 18))), 1, 1, None, None)]))
    assert mc.probe(avc) == Colour('h264', 18, 9, 'bitstream', matrix=9)
    av1 = write(tmp_path, 'b.mkv', mkv([('V_AV1', av1c(av1_sequence((9, 16))), 1, 1, None, None)]))
    assert mc.probe(av1) == Colour('av1', 16, 9, 'bitstream', matrix=9)
    vp9 = write(tmp_path, 'v.webm', mkv([('V_VP9', b'', 1, 1, None, (9, 16))]))
    assert mc.probe(vp9) == Colour('vp9', 16, 9, 'container', matrix=9)
    assert mc.probe(write(tmp_path, 'v2.webm', mkv([('V_VP9', b'', 1, 1, None, None)]))).kind == 'sdr'
    # The default video track is the one mpv selects; an audio track first changes nothing.
    two = write(tmp_path, 't.mkv', mkv([('A_AAC', b'', 2, 1, None, None),
                                        ('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((1, 1))), 1, 0, None, None),
                                        ('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((9, 16))), 1, 1, None, None)]))
    assert mc.probe(two).kind == 'hdr'
    dv82 = write(tmp_path, 'd.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((1, 1))), 1, 1,
                                          dovi(8, 6, compatibility=2), None)]))
    found = mc.probe(dv82)
    assert found.kind == 'sdr' and found.dolby_vision == DolbyVision(8, 6, True, False, True, 2, in_stream=False)
    later = write(tmp_path, 'l.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((9, 16))), 1, 1, None, None)],
                                         tracks_after_cluster=True))
    assert mc.probe(later).kind == 'hdr'
    mpeg2 = write(tmp_path, 'm.mkv', mkv([('V_MPEG2', b'', 1, 1, None, None)]))
    assert mc.probe(mpeg2).kind == 'sdr'


# ---------------------------------------------------------------- MP4

def box(kind, *children):
    payload = b''.join(children)
    return struct.pack('>I4s', 8 + len(payload), kind) + payload


def full(kind, *children):
    return box(kind, b'\x00\x00\x00\x00', *children)


def mp4(entry, config, extra=(), moov_last=False, handler=b'vide', frame=None, wide=False):
    """An MP4 of one video track; with `frame`, the track's one sample, in mdat after the moov
    (moov_last) and found through stsz and stco (or co64 when `wide`)."""
    sample = box(entry, bytes(6) + b'\x00\x01' + bytes(16) + struct.pack('>HH', 3840, 2160) + bytes(50),
                 *config, *extra)
    stsd = full(b'stsd', struct.pack('>I', 1), sample)
    tables = ()
    if frame is not None:
        at = len(box(b'ftyp', b'isom\x00\x00\x02\x00isomiso2')) + 8
        chunk = full(b'co64', struct.pack('>IQ', 1, at)) if wide else full(b'stco', struct.pack('>II', 1, at))
        tables = (full(b'stsz', struct.pack('>III', 0, 1, len(frame))), chunk)
    trak = box(b'trak', full(b'tkhd', bytes(80)),
               box(b'mdia', full(b'mdhd', bytes(20)), full(b'hdlr', b'\x00' * 4 + handler + bytes(12) + b'\x00'),
                   box(b'minf', box(b'stbl', stsd, *tables))))
    sound = box(b'trak', box(b'mdia', full(b'hdlr', b'\x00' * 4 + b'soun' + bytes(13))))
    moov = box(b'moov', full(b'mvhd', bytes(96)), sound, trak)
    head = box(b'ftyp', b'isom\x00\x00\x02\x00isomiso2')
    mdat = box(b'mdat', frame if frame is not None else bytes(4096))
    return head + (mdat + moov if moov_last or frame is not None else moov + mdat)


def test_mp4_sample_entries(tmp_path):
    hevc = write(tmp_path, 'h.mp4', mp4(b'hvc1', [box(b'hvcC', hvcc(hevc_sps((9, 16))))]))
    assert mc.probe(hevc) == Colour('hevc', 16, 9, 'bitstream', matrix=9)
    # mpv does not use an MP4 colr box (measured): an HEVC stream without VUI colour is SDR.
    colr = box(b'colr', b'nclx' + struct.pack('>HHHB', 9, 16, 9, 0))
    untagged = write(tmp_path, 'u.mp4', mp4(b'hvc1', [box(b'hvcC', hvcc(hevc_sps(None)))], [colr], moov_last=True))
    assert mc.probe(untagged).kind == 'sdr'
    vpcc = box(b'vpcC', b'\x01\x00\x00\x00' + bytes([2, 31, 0xa0, 9, 18, 9, 0, 0]))   # version 1
    vp9 = write(tmp_path, 'v.mp4', mp4(b'vp09', [vpcc]))
    assert mc.probe(vp9) == Colour('vp9', 18, 9, 'container', matrix=9)
    dv = write(tmp_path, 'd.mp4', mp4(b'dvh1', [box(b'hvcC', hvcc(hevc_sps((9, 16)))),
                                                 box(b'dvvC', dovi(8, 6, compatibility=4))]))
    assert mc.probe(dv).dolby_vision.compatibility == 4 and mc.probe(dv).codec == 'hevc'
    avc = write(tmp_path, 'a.mov', mp4(b'avc1', [box(b'avcC', avcc(avc_sps((1, 1))))]))
    assert mc.probe(avc).kind == 'sdr'
    av1 = write(tmp_path, 'b.mp4', mp4(b'av01', [box(b'av1C', av1c(av1_sequence((9, 18))))]))
    assert mc.probe(av1).kind == 'hdr'
    no_video = write(tmp_path, 's.m4a', mp4(b'mp4a', [], handler=b'soun'))
    assert mc.probe(no_video) is None


# ---------------------------------------------------------------- MPEG-TS, Annex B

def ts_packet(pid, payload, start, counter):
    head = bytes([0x47, (0x40 if start else 0) | (pid >> 8), pid & 0xff, 0x10 | (counter & 15)])
    payload = payload[:184]
    if len(payload) < 184:     # an adaptation field pads the packet
        pad = 184 - len(payload) - 1
        head = head[:3] + bytes([0x30 | (counter & 15)]) + bytes([pad]) + (b'\x00' + b'\xff' * (pad - 1) if pad else b'')
    return head + payload


def section(table_id, body):
    length = len(body) + 4 + 5
    return b'\x00' + bytes([table_id, 0xb0 | (length >> 8), length & 0xff]) + b'\x00\x01\xc1\x00\x00' + body + bytes(4)


def transport(stream_type, units, descriptor=b'', step=188, others=()):
    """A TS of a video stream on PID 0x101 and `others`: (stream type, PID, descriptor, units)."""
    pat = section(0, b'\x00\x01\xe1\x00')
    streams = [(stream_type, 0x101, descriptor, units), *others]
    info = b''.join(bytes([kind, 0xe0 | (pid >> 8), pid & 0xff, 0xf0, len(desc)]) + desc
                    for kind, pid, desc, _ in streams)
    pmt = section(2, b'\xe1\x01\xf0\x00' + info)
    packets = [ts_packet(0, pat, True, 0), ts_packet(0x100, pmt, True, 0)]
    for _, pid, _, stream in streams:
        es = b''.join(b'\x00\x00\x00\x01' + unit for unit in stream)
        pes = b'\x00\x00\x01\xe0\x00\x00\x80\x80\x05\x21\x00\x01\x00\x01' + es
        for index in range(0, len(pes), 184):
            packets.append(ts_packet(pid, pes[index:index + 184], index == 0, index // 184))
    if step == 192:
        return b''.join(b'\x00\x00\x00\x00' + p for p in packets)
    return b''.join(packets)


def test_transport_streams(tmp_path):
    aud = bytes([35 << 1, 1, 0x50])
    hevc = write(tmp_path, 'h.ts', transport(0x24, [aud, bytes([32 << 1, 1, 0x0c]), hevc_sps((9, 16))]))
    assert mc.probe(hevc) == Colour('hevc', 16, 9, 'bitstream', matrix=9)
    record = bytes([0xb0, 5]) + dovi(8, 6, compatibility=2)[:5]
    m2ts = write(tmp_path, 'h.m2ts', transport(0x24, [hevc_sps((1, 1))], record, step=192))
    found = mc.probe(m2ts)
    assert found.kind == 'sdr' and found.dolby_vision.compatibility == 2
    avc = write(tmp_path, 'a.ts', transport(0x1b, [bytes([9, 0xf0]), avc_sps((9, 18))]))
    assert mc.probe(avc).kind == 'hdr'


def test_raw_streams(tmp_path):
    stream = b'\x00\x00\x00\x01' + bytes([32 << 1, 1, 0x0c]) + b'\x00\x00\x01' + hevc_sps((9, 18)) + b'\x00\x00\x01\x26\x01'
    assert mc.probe(write(tmp_path, 'x.hevc', stream)).kind == 'hdr'
    assert mc.probe(write(tmp_path, 'x.h264', b'\x00\x00\x00\x01' + avc_sps((1, 1)))).kind == 'sdr'


def test_anything_unreadable_is_none(tmp_path):
    assert mc.probe(tmp_path / 'missing.mkv') is None
    assert mc.probe(write(tmp_path, 'x.mkv', b'x' * 100)) is None
    assert mc.probe(write(tmp_path, 'y.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((9, 16))), 1, 1, None,
                                                   None)])[:60])) is None
    assert mc.probe(write(tmp_path, 'z.mp4', b'\x00\x00\x00\x18ftypisom' + b'\xff' * 40)) is None
    assert mc.probe(write(tmp_path, 'e.ts', b'')) is None
    assert mc.probe(tmp_path) is None
    # A broken SPS is not a colour: the codec was not read, so the kind is not known.
    broken = write(tmp_path, 'b.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((9, 16))[:12]), 1, 1, None, None)]))
    assert mc.probe(broken).kind is None


def test_matroska_hevc_frames_are_searched_for_an_rpu(tmp_path):
    """A remux may drop the RPU NAL units and keep the record (measured: mpv still reports the
    profile, and decodes the base layer). The first frame of the track says which."""
    def dv(name, **options):
        data = mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((1, 1))), 1, 1, dovi(8, 6, compatibility=2), None)], **options)
        return mc.probe(write(tmp_path, name, data)).dolby_vision.in_stream
    assert dv('a.mkv', frame=RPU_FRAME) is True
    assert dv('b.mkv', frame=BASE_FRAME) is False
    assert dv('c.mkv', frame=RPU_FRAME, group=True) is True
    assert dv('d.mkv', frame=RPU_FRAME, laced=True) is None
    assert dv('e.mkv', frame=RPU_FRAME, tracks_after_cluster=True) is True
    # Not looked for outside Matroska HEVC.
    plain = mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((9, 16))), 1, 1, None, None)], frame=RPU_FRAME)
    assert mc.probe(write(tmp_path, 'f.mkv', plain)).dolby_vision is None


def test_hostile_and_odd_files_are_unreadable_not_errors(tmp_path, monkeypatch):
    """An unknown-size EBML header, oversized elements, many elements and
    huge parameter sets give None quickly; any exception inside the reader gives None."""
    import time
    assert mc.probe(write(tmp_path, 'u.mkv', b'\x1a\x45\xdf\xa3\xff' + bytes(20))) is None
    # A Tracks element over MAX_TRACKS is not read.
    big = element(0x1654AE6B, bytes(mc.MAX_TRACKS + 1))
    data = element(0x1A45DFA3, string(0x4282, 'matroska')) + element(0x18538067, big)
    assert mc.probe(write(tmp_path, 'big.mkv', data)) is None
    # Many tiny elements inside Tracks: stopped at MAX_ELEMENTS, fast.
    many = element(0x1654AE6B, b'\xec\x80' * 200000)
    data = element(0x1A45DFA3, string(0x4282, 'matroska')) + element(0x18538067, many)
    start = time.perf_counter()
    assert mc.probe(write(tmp_path, 'many.mkv', data)) is None
    assert time.perf_counter() - start < 1.0
    # A parameter set over MAX_NAL is not parsed.
    sps = hevc_sps((9, 16))
    huge = sps + bytes([0xaa]) * mc.MAX_NAL
    assert mc.hevc_sps_colour(sps) == (9, 16, 9)
    with pytest.raises(ValueError):
        mc.hevc_sps_colour(huge)
    # Any exception at all.
    monkeypatch.setattr(mc, '_matroska', lambda f: None + 1)
    assert mc.probe(write(tmp_path, 'n.mkv', b'\x1a\x45\xdf\xa3' + bytes(20))) is None


def test_probe_async_answers_on_its_own_thread(tmp_path, monkeypatch):
    path = write(tmp_path, 'pq.mkv', mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((9, 16))), 1, 1, None, None)]))
    assert mc.probe_async(path).result(timeout=5).kind == 'hdr'
    monkeypatch.setattr(mc, 'probe', lambda p: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert mc.probe_async(path).result(timeout=5) is None


# ---------------------------------------------------- Dolby Vision RPU: the enhancement layer's residual

FEL_NLQ = [(512, (0, 1 << 20), (0, 2048), (0, 0))] * 3     # offset, maximum, slope, threshold (fixed point)
MEL_NLQ = [(0, (1, 0), (0, 0), (0, 0))] * 3                # the identity: nothing added


def rpu_nal(nlq=FEL_NLQ, coef_type=0, denom=23, disable=False, prev=False, method=0, rpu_type=2, rpu_format=18,
            interp=False, el_depth=10, ext_mapping=0, truncate=None):
    """An RPU NAL unit (HEVC UNSPEC62) written from the syntax FFmpeg's dovi_rpudec.c reads: header,
    mapping (8 polynomial pieces on the luma, one MMR piece of order 3 on each chroma component),
    then the NLQ parameters per component and some display-management bits."""
    w = Writer()

    def coef(whole, frac, signed):
        if coef_type == 1:
            w.u(struct.unpack('>I', struct.pack('>f', whole + frac / (1 << denom)))[0], 32)
            return
        if signed:
            w.se(whole)
        else:
            w.ue(whole)
        w.u(frac, denom)

    w.u(rpu_type, 6)
    w.u(rpu_format, 11)
    w.u(1, 4), w.u(0, 4)                   # vdr_rpu_profile, vdr_rpu_level
    w.u(1, 1)                              # vdr_seq_info_present_flag
    w.u(0, 1)                              # chroma_resampling_explicit_filter_flag
    w.u(coef_type, 2)
    if coef_type == 0:
        w.ue(denom)
    w.u(1, 2), w.u(0, 1)                   # vdr_rpu_normalized_idc, bl_video_full_range_flag
    w.ue(2), w.ue((el_depth - 8) | (ext_mapping << 8)), w.ue(4)    # BL 10, EL, VDR 12 bits
    w.u(0, 1), w.u(0, 3), w.u(1, 1)        # spatial resampling, reserved, EL spatial resampling
    w.u(disable, 1)
    w.u(1, 1)                              # vdr_dm_metadata_present_flag
    w.u(prev, 1)
    if prev:
        w.ue(0)
    else:
        w.ue(0), w.ue(0), w.ue(0)          # vdr_rpu_id, mapping_color_space, mapping_chroma_format_idc
        pivots = [9, 2, 2]
        for n in pivots:
            w.ue(n - 2)
            for i in range(n):
                w.u(0 if i == 0 else 1023 // (n - 1), 10)
        if not disable:
            w.u(method, 3)
            w.u(0, 10), w.u(1023, 10)
        w.ue(0), w.ue(0)                   # partitions
        for piece in range(8):             # luma: polynomials, one of them linear
            w.ue(0)
            order = 1 if piece == 3 else 2
            w.ue(order - 1)
            if order == 1:
                w.u(interp, 1)
            for k in range(order + 1):
                coef(-1 if k == 2 else 0, 12345 * (k + 1), True)
        for _ in range(2):                 # chroma: MMR of order 3
            w.ue(1)
            w.u(2, 2)
            coef(0, 777, True)
            for k in range(21):
                coef(k % 3 - 1, 4096 * k, True)
        if not disable:
            for offset, top, slope, threshold in nlq:
                w.u(offset, el_depth)
                coef(*top, False), coef(*slope, False), coef(*threshold, False)
    w.u(0x2a, 8)                           # display management follows (not read)
    payload = bytes([25]) + w.raw()
    if truncate:
        payload = payload[:truncate]
    return bytes([62 << 1, 1]) + escape(payload)


@pytest.mark.parametrize('options, residual', [
    ({}, True),                                          # FEL: a residual that is not the identity
    ({'nlq': MEL_NLQ}, False),                           # MEL: offset 0, maximum 1, no slope or threshold
    ({'nlq': [MEL_NLQ[0], MEL_NLQ[1], (1, (1, 0), (0, 0), (0, 0))]}, True),     # one component not the identity
    ({'nlq': [(0, (1, 0), (0, 0), (0, 1))] * 3}, True),
    ({'nlq': [(0, (1, 1), (0, 0), (0, 0))] * 3}, True),
    ({'disable': True}, False),                          # disable_residual_flag (profile 8's RPUs)
    ({'denom': 14}, True), ({'denom': 14, 'nlq': MEL_NLQ}, False),
    ({'coef_type': 1}, True), ({'coef_type': 1, 'nlq': MEL_NLQ}, False),         # float coefficients
    ({'el_depth': 12, 'ext_mapping': 3, 'nlq': [(2048, (0, 1 << 20), (0, 2048), (0, 0))] * 3}, True),
    ({'el_depth': 12, 'ext_mapping': 3, 'nlq': MEL_NLQ}, False),
    ({'prev': True}, None),                              # an earlier RPU's mapping: not known here
    ({'method': 1}, None),                               # a dequantisation FFmpeg does not take
    ({'interp': True}, None),                            # linear interpolation: FFmpeg does not take it
    ({'rpu_type': 1}, None), ({'rpu_format': 0x718}, None), ({'denom': 12}, None),
    ({'truncate': 40}, None),
])
def test_the_rpu_says_whether_the_enhancement_layer_residual_is_added(options, residual):
    """libplacebo's nlq_active (utils/libav_internal.h): not disabled, linear with dead zone, and not
    the identity."""
    assert mc.rpu_residual(rpu_nal(**options)) is residual


def test_an_odd_rpu_is_not_known_not_an_error():
    for nal in (b'', b'\x7c\x01', b'\x7c\x01\x19', b'\x7c\x01\x18' + b'\xff' * 40, b'\x7c\x01\x19' + b'\xff' * 400):
        assert mc.rpu_residual(nal) is None


def test_matroska_reads_the_first_frames_rpu_for_the_enhancement_layer(tmp_path):
    def dv(name, nal, record=dovi(7, 6, el=True, compatibility=6)):
        frame = access_unit(35, 1) + struct.pack('>I', len(nal)) + nal
        data = mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((16, 9))), 1, 1, record, None)], frame=frame)
        return mc.probe(write(tmp_path, name, data)).dolby_vision
    fel, mel = dv('fel.mkv', rpu_nal()), dv('mel.mkv', rpu_nal(nlq=MEL_NLQ))
    assert (fel.profile, fel.el, fel.in_stream, fel.residual) == (7, True, True, True)
    assert (mel.in_stream, mel.residual) == (True, False)
    assert dv('p8.mkv', rpu_nal(disable=True), dovi(8, 6, compatibility=1)).residual is False
    assert dv('odd.mkv', bytes([62 << 1, 1, 0xaf])).residual is None
    data = mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps((16, 9))), 1, 1, dovi(7, 6, el=True), None)], frame=BASE_FRAME)
    assert mc.probe(write(tmp_path, 'none.mkv', data)).dolby_vision.residual is None


def test_mp4_reads_the_first_samples_rpu_for_the_enhancement_layer(tmp_path):
    def dv(name, frame, record=dovi(7, 6, el=True, compatibility=6), **options):
        config = [box(b'hvcC', hvcc(hevc_sps((9, 16)))), box(b'dvcC', record)]
        return mc.probe(write(tmp_path, name, mp4(b'hvc1', config, frame=frame, **options))).dolby_vision

    def frame(nal):
        return access_unit(35, 1) + struct.pack('>I', len(nal)) + nal
    fel, mel = dv('fel.mp4', frame(rpu_nal())), dv('mel.mp4', frame(rpu_nal(nlq=MEL_NLQ)), wide=True)
    assert (fel.profile, fel.el, fel.in_stream, fel.residual, fel.separate) == (7, True, True, True, False)
    assert (mel.in_stream, mel.residual) == (True, False)
    assert dv('p8.mp4', frame(rpu_nal(disable=True)), dovi(8, 6, compatibility=1)).residual is False
    assert (dv('none.mp4', BASE_FRAME).in_stream, dv('none.mp4', BASE_FRAME).residual) == (False, None)
    # No sample table (a fragmented file): not looked at.
    record = dovi(7, 6, el=True)
    unread = mc.probe(write(tmp_path, 'f.mp4', mp4(b'hvc1', [box(b'hvcC', hvcc(hevc_sps((9, 16)))),
                                                             box(b'dvcC', record)]))).dolby_vision
    assert (unread.in_stream, unread.residual) == (None, None)


def ts_descriptor(profile=7, level=6, compatibility=6, dependency=None):
    """The Dolby Vision video stream descriptor (0xB0); with `dependency`, a stream without a base layer
    that names the base layer's PID (a Blu-ray disc's enhancement layer)."""
    bl = dependency is None
    body = bytes([1, 0, (profile << 1) | (level >> 5), ((level & 31) << 3) | 4 | 2 | int(bl)])
    if not bl:
        body += ((dependency << 3) | 7).to_bytes(2, 'big')
    return bytes([0xB0, len(body) + 1]) + body + bytes([compatibility << 4])


def test_transport_streams_read_the_first_access_units_rpu(tmp_path):
    aud, slice_ = bytes([35 << 1, 1, 0x50]), bytes([1 << 1, 1, 0xaf])

    def dv(name, units, descriptor=ts_descriptor(), **options):
        return mc.probe(write(tmp_path, name, transport(0x24, units, descriptor, **options))).dolby_vision
    fel = dv('fel.ts', [aud, hevc_sps((9, 16)), slice_, rpu_nal(), aud, slice_])
    assert (fel.profile, fel.in_stream, fel.residual, fel.separate) == (7, True, True, False)
    mel = dv('mel.m2ts', [aud, hevc_sps((9, 16)), slice_, rpu_nal(nlq=MEL_NLQ)], step=192)
    assert (mel.in_stream, mel.residual) == (True, False)
    gone = dv('gone.ts', [aud, hevc_sps((9, 16)), slice_, aud, slice_, rpu_nal()])
    assert (gone.in_stream, gone.residual) == (False, None)        # the first access unit has none
    short = dv('short.ts', [aud, hevc_sps((9, 16)), slice_])
    assert (short.in_stream, short.residual) == (None, None)       # ran out first: not known


def test_a_discs_enhancement_layer_stream_gives_the_base_layers_record(tmp_path):
    """A UHD Blu-ray's layout: the base layer (0x1011) with no descriptor, the enhancement layer and its
    RPU on 0x1015, whose descriptor names 0x1011 (dependency_pid). mpv joins them and composes the layer
    while track-list names no profile (measured)."""
    aud, slice_ = bytes([35 << 1, 1, 0x50]), bytes([1 << 1, 1, 0xaf])
    base = [aud, hevc_sps((9, 16)), slice_]
    layer = [rpu_nal(), bytes([63 << 1, 1, 0xaf]), bytes([63 << 1, 1, 0xaf])]
    el = (0x24, 0x115, ts_descriptor(dependency=0x101), layer)
    found = mc.probe(write(tmp_path, 'disc.m2ts', transport(0x24, base, step=192, others=[el])))
    record = found.dolby_vision
    assert found.kind == 'hdr' and found.codec == 'hevc'
    assert (record.profile, record.bl, record.el, record.compatibility) == (7, True, True, 6)
    assert (record.separate, record.in_stream, record.residual) == (True, True, True)
    # The base layer's own descriptor does not hide the layer's stream.
    own = ts_descriptor(profile=7, compatibility=6)
    found = mc.probe(write(tmp_path, 'both.m2ts', transport(0x24, base, own, step=192, others=[el]))).dolby_vision
    assert (found.profile, found.separate, found.in_stream, found.residual, found.compatibility) == (7, True, True,
                                                                                                    True, 6)
    mel = (0x24, 0x115, ts_descriptor(dependency=0x101), [rpu_nal(nlq=MEL_NLQ)] + layer[1:])
    found = mc.probe(write(tmp_path, 'mel.m2ts', transport(0x24, base, own, step=192, others=[mel]))).dolby_vision
    assert (found.separate, found.residual) == (True, False)
    # An enhancement layer that names another stream, or comes alone, is no video and gives nothing.
    other = (0x24, 0x115, ts_descriptor(dependency=0x102), layer)
    assert mc.probe(write(tmp_path, 'o.m2ts', transport(0x24, base, step=192, others=[other]))).dolby_vision is None
    assert mc.ts_dovi(ts_descriptor(dependency=0x1011)[2:]) == (
        DolbyVision(7, 6, True, True, False, 6), 0x1011)
    assert mc.ts_dovi(b'\x01\x00') == (None, None)
