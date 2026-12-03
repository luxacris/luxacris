# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Synthetic Dolby Vision profile 7 remuxes of a Matroska file of your own (a profile 7 segment), for the
container tests of the enhancement layer (docs/local-player-design.md 11.18).

A profile 7 Matroska file holds the enhancement layer (EL) and the RPU in the base
layer's track, as remuxers write them. A Blu-ray disc keeps them apart: the base layer (BL) on PID
0x1011, the enhancement layer with its RPU on PID 0x1015, and the Dolby Vision descriptor on the
enhancement layer's stream. FFmpeg's MPEG-TS muxer writes no Dolby Vision descriptor at all, so this
adds one to the PMT afterwards. Made from a segment, written where the caller says (a test's tmp_path
or a data folder); its FFmpeg calls pass a site's check first, when there is one (LUXACRIS_TOOL_CHECK,
scripts/tool_check.py):

    single.ts    one HEVC stream, EL and RPU inside (as a remux to TS writes it), DOVI descriptor
    single.m2ts  the same as 192-byte M2TS packets
    dual.m2ts    the disc's layout: BL on 0x1011 (no descriptor), EL and RPU on 0x1015 (descriptor,
                 dependency on 0x1011)
    dual-dovi.m2ts  dual.m2ts with a Dolby Vision descriptor on the base layer's stream too (some
                 remuxers write one; the layer's stream still carries the layer and the RPU)
    single.mp4   FFmpeg's MP4 (dvcC and the enhancement layer's configuration kept)

Usage: python scripts/dv_remux.py <segment.mkv> <out dir> [names...]
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import tool_check  # noqa: E402  (check)
TOOLS = ROOT / '.tools'             # setup does not install ffmpeg: LUXACRIS_FFMPEG names one
FFMPEG = os.environ.get('LUXACRIS_FFMPEG') or str(TOOLS / 'ffmpeg' / 'bin' / 'ffmpeg.exe')
NAMES = ('single.ts', 'single.m2ts', 'dual.m2ts', 'dual-dovi.m2ts', 'single.mp4')
BL_PID, EL_PID = 0x1011, 0x1015
RPU, EL_WRAP = 62, 63


def ffmpeg(*args):
    """FFmpeg with these arguments, after the site's check (tool_check: it may refuse the call)."""
    if not Path(FFMPEG).is_file() and not shutil.which(FFMPEG):
        raise SystemExit(f'no ffmpeg at {FFMPEG}: set LUXACRIS_FFMPEG to an ffmpeg.exe')
    command = tool_check.check([FFMPEG, '-v', 'error', '-y', *map(str, args)])
    run = subprocess.run(command, capture_output=True, text=True,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if run.returncode:
        raise RuntimeError(f'ffmpeg failed: {run.stderr[-500:]}')


def nal_units(data):
    """(start, end) of each NAL unit of an Annex B stream, start codes excluded."""
    found, pos = [], data.find(b'\x00\x00\x01')
    while pos >= 0:
        start = pos + 3
        pos = data.find(b'\x00\x00\x01', start)
        end = len(data) if pos < 0 else pos
        while end > start and data[end - 1] == 0:
            end -= 1
        found.append((start, end))
    return found


def el_access_unit(data):
    """One access unit of a single-track profile 7 stream (Annex B) as the disc's enhancement layer
    stream carries it: the wrapped EL NAL units (type 63) unwrapped, with the RPU (type 62); the base
    layer's units (and the parameter sets the muxer repeats from the base layer's configuration) left out."""
    out = bytearray()
    for start, end in nal_units(data):
        unit = data[start:end]
        kind = (unit[0] >> 1) & 0x3f
        if kind == EL_WRAP and len(unit) > 2:
            out += b'\x00\x00\x00\x01' + unit[2:]
        elif kind == RPU:
            out += b'\x00\x00\x00\x01' + unit
    return bytes(out)


def crc32_mpeg(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else crc << 1
            crc &= 0xFFFFFFFF
    return crc


def dovi_descriptor(profile=7, level=6, compatibility=6, dependency=None):
    """The DOVI registration descriptor and the Dolby Vision video stream descriptor (tag 0xB0):
    with `dependency` (the BL's PID) the stream carries no base layer of its own."""
    bl = dependency is None
    flags = ((level & 31) << 3) | 4 | 2 | int(bl)
    body = bytes([1, 0, (profile << 1) | (level >> 5), flags])
    if not bl:
        body += ((dependency << 3) | 7).to_bytes(2, 'big')
    body += bytes([compatibility << 4])
    return b'\x05\x04DOVI' + bytes([0xB0, len(body)]) + body


def add_descriptor(path, pid, descriptor):
    """Add `descriptor` to the PMT's entry for `pid`, in every PMT packet of the TS/M2TS at `path`."""
    data = bytearray(Path(path).read_bytes())
    step, first = (192, 4) if data[4:5] == b'\x47' and data[0:1] != b'\x47' else (188, 0)
    pmt_pid = None
    patched = 0
    for pos in range(first, len(data) - 187, step):
        packet = data[pos:pos + 188]
        this = ((packet[1] & 0x1f) << 8) | packet[2]
        if not packet[1] & 0x40 or packet[3] & 0x20:
            continue
        payload = packet[4:]
        section = payload[1 + payload[0]:]
        if this == 0 and pmt_pid is None:
            pmt_pid = ((section[10] & 0x1f) << 8) | section[11]
            continue
        if this != pmt_pid or section[0] != 0x02:
            continue
        length = ((section[1] & 0x0f) << 8) | section[2]
        body = bytearray(section[:3 + length - 4])
        at = 12 + (((body[10] & 0x0f) << 8) | body[11])
        while at + 5 <= len(body):
            es_pid = ((body[at + 1] & 0x1f) << 8) | body[at + 2]
            info = ((body[at + 3] & 0x0f) << 8) | body[at + 4]
            if es_pid == pid:
                info += len(descriptor)
                body[at + 3] = (body[at + 3] & 0xf0) | (info >> 8)
                body[at + 4] = info & 0xff
                body[at + 5:at + 5] = descriptor
                break
            at += 5 + info
        else:
            raise ValueError(f'PID {pid:#x} not in the PMT')
        length = len(body) - 3 + 4
        body[1] = (body[1] & 0xf0) | (length >> 8)
        body[2] = length & 0xff
        section = bytes(body) + crc32_mpeg(body).to_bytes(4, 'big')
        new = bytes(packet[:4]) + b'\x00' + section
        if len(new) > 188:
            raise ValueError('PMT does not fit one packet')
        data[pos:pos + 188] = new + b'\xff' * (188 - len(new))
        patched += 1
    if not patched:
        raise ValueError('no PMT found')
    Path(path).write_bytes(bytes(data))


def _packets(data):
    """(offset, PID, payload unit start, payload offset in the packet) of each packet."""
    step, first = (192, 4) if data[4:5] == b'\x47' and data[0:1] != b'\x47' else (188, 0)
    for pos in range(first, len(data) - 187, step):
        pid = ((data[pos + 1] & 0x1f) << 8) | data[pos + 2]
        at = 4 + (1 + data[pos + 4] if data[pos + 3] & 0x20 else 0)
        yield pos, pid, bool(data[pos + 1] & 0x40), at


def _packet(pid, payload, start, counter):
    """A 188-byte packet of `pid` carrying `payload` (at most 184 bytes), stuffed with an adaptation field."""
    head = bytes([0x47, (0x40 if start else 0) | (pid >> 8), pid & 0xff])
    if len(payload) == 184:
        return head + bytes([0x10 | counter]) + payload
    pad = 183 - len(payload)
    field = bytes([pad]) + (b'\x00' + b'\xff' * (pad - 1) if pad else b'')
    return head + bytes([0x30 | counter]) + field + payload


def unwrap_layer(path, pid):
    """Rewrite the PES packets of `pid` (each one access unit of the single-track stream, so the base
    layer's timestamps) as the disc's enhancement layer stream (el_access_unit), in the same packet
    slots: shorter PES leave their last slots as null packets."""
    data = bytearray(Path(path).read_bytes())
    pes, current = [], None
    for pos, this, start, at in _packets(data):
        if this != pid:
            continue
        if start:
            current = [[], bytearray()]
            pes.append(current)
        if current is not None:
            current[0].append(pos)
            current[1] += data[pos + at:pos + 188]
    counter = 0
    for slots, body in pes:
        length = 9 + body[8]
        unit = el_access_unit(bytes(body[length:]))
        head = bytearray(body[:length])
        if head[4] or head[5]:                          # PES_packet_length, when given
            size = len(head) - 6 + len(unit)
            head[4:6] = (size if size <= 0xffff else 0).to_bytes(2, 'big')
        new = bytes(head) + unit
        chunks = [new[i:i + 184] for i in range(0, len(new), 184)]
        if len(chunks) > len(slots):
            raise ValueError('an enhancement layer PES grew')
        for n, pos in enumerate(slots):
            if n < len(chunks):
                data[pos:pos + 188] = _packet(pid, chunks[n], n == 0, counter)
                counter = (counter + 1) & 15
            else:
                data[pos:pos + 188] = b'\x47\x1f\xff\x10' + b'\xff' * 184
    Path(path).write_bytes(bytes(data))
    return len(pes)


def make(segment, out, names=NAMES):
    """Write the remuxes `names` of `segment` (a Matroska profile 7 segment) into `out`; {name: path}."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    made = {}
    for name in names:
        target = out / name
        if name.startswith('single.') and name != 'single.mp4':
            extra = ['-mpegts_m2ts_mode', '1'] if name.endswith('.m2ts') else []
            ffmpeg('-i', segment, '-map', '0:v:0', '-c', 'copy', '-f', 'mpegts', *extra,
                   '-streamid', f'0:{BL_PID}', target)
            add_descriptor(target, BL_PID, dovi_descriptor())
        elif name == 'single.mp4':
            ffmpeg('-i', segment, '-map', '0:v:0', '-c', 'copy', '-strict', 'unofficial', target)
        elif name in ('dual.m2ts', 'dual-dovi.m2ts'):
            # Both layers keep the segment's timestamps, as a disc has them (FFmpeg joins the two
            # streams frame by frame): the base layer without the EL and RPU units, the EL's PID made
            # from the same access units (unwrap_layer).
            ffmpeg('-i', segment, '-map', '0:v:0', '-map', '0:v:0', '-c', 'copy',
                   '-bsf:v:0', 'filter_units=remove_types=62|63', '-bsf:v:1', 'filter_units=pass_types=62|63',
                   '-f', 'mpegts', '-mpegts_m2ts_mode', '1',
                   '-streamid', f'0:{BL_PID}', '-streamid', f'1:{EL_PID}', target)
            unwrap_layer(target, EL_PID)
            add_descriptor(target, EL_PID, dovi_descriptor(dependency=BL_PID))
            if name == 'dual-dovi.m2ts':
                add_descriptor(target, BL_PID, dovi_descriptor())
        else:
            raise ValueError(name)
        made[name] = target
    return made


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    for name, path in make(sys.argv[1], sys.argv[2], sys.argv[3:] or NAMES).items():
        print(name, path, path.stat().st_size)
