# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Generated media for editions and discs (design 9.2, Editions and discs): a Matroska file with editions, and Blu-ray playlist bytes.

``editions_mkv`` encodes a y4m clip with the bundled mpv, then rewrites the
Matroska segment with a small EBML writer: Info, Tracks, a Chapters element
with several ``EditionEntry`` elements, Tags (edition titles) and the
clusters. SeekHead and Cues are dropped (their offsets would be stale; mpv
indexes such a short file itself), so nothing binary is checked in.

``mpls_bytes`` builds a ``.mpls`` playlist in the layout of the Blu-ray spec
(header, AppInfoPlayList, PlayList with PlayItems at 45 kHz and an STN table),
``clpi_bytes`` a minimal clip information file. With an mpv-encoded MPEG-2
transport stream on PID 0x1011 as 192-byte BDAV packets, ``synthetic_bluray``
is a small unencrypted Blu-ray folder that libbluray opens and mpv plays
(``bd://mpls/<n>``); ``bluray_iso`` packs it into a UDF 2.50 image with
Windows' own IMAPI2 file-system imager (no disc drive involved).
"""
from pathlib import Path
import struct
import subprocess

import pytest

from luxacris.config import executable

from local_fixtures import write_y4m

SEGMENT, SEEK_HEAD, VOID, INFO, TRACKS, CHAPTERS, CLUSTER, CUES, TAGS = (
    0x18538067, 0x114D9B74, 0xEC, 0x1549A966, 0x1654AE6B, 0x1043A770, 0x1F43B675, 0x1C53BB6B, 0x1254C367)
EDITION, EDITION_UID, EDITION_HIDDEN, EDITION_DEFAULT, EDITION_ORDERED = 0x45B9, 0x45BC, 0x45BD, 0x45DB, 0x45DD
ATOM, CHAPTER_UID, TIME_START, TIME_END, SEGMENT_UID = 0xB6, 0x73C4, 0x91, 0x92, 0x6E67
DISPLAY, CHAP_STRING = 0x80, 0x85
TAG, TARGETS, TARGET_TYPE, TAG_EDITION_UID, SIMPLE_TAG, TAG_NAME, TAG_STRING = (
    0x7373, 0x63C0, 0x68CA, 0x63C9, 0x67C8, 0x45A3, 0x4487)
SECOND = 1_000_000_000  # Matroska chapter times are nanoseconds
TICKS = 45000           # Blu-ray playlist and clip times
VIDEO_PID = 0x1011      # a Blu-ray primary video PID (mpv plays only presentation PIDs)


# ---------------------------------------------------------------- EBML

def _id(value):
    return value.to_bytes((value.bit_length() + 7) // 8, 'big')


def _size(value):
    return (value | (1 << 56)).to_bytes(8, 'big')   # always the 8-byte form


def element(eid, *children):
    payload = b''.join(children)
    return _id(eid) + _size(len(payload)) + payload


def uint(eid, value):
    return element(eid, value.to_bytes(max(1, (value.bit_length() + 7) // 8), 'big'))


def string(eid, text):
    return element(eid, text.encode('utf-8'))


def _vint(data, pos, keep_marker=False):
    first = data[pos]
    length, mask = 1, 0x80
    while not first & mask:
        length, mask = length + 1, mask >> 1
    value = first if keep_marker else first & (mask - 1)
    for byte in data[pos + 1:pos + length]:
        value = (value << 8) | byte
    return value, pos + length


def children(data, start, end):
    """[(id, raw element bytes)] of the elements in data[start:end]."""
    found, pos = [], start
    while pos < end:
        begin = pos
        eid, pos = _vint(data, pos, True)
        size, pos = _vint(data, pos)
        found.append((eid, data[begin:pos + size], data[pos:pos + size]))
        pos += size
    return found


# ---------------------------------------------------------------- editions

def chapter(uid, start, end, title=None, segment_uid=None):
    parts = [uint(CHAPTER_UID, uid), uint(TIME_START, int(start * SECOND)), uint(TIME_END, int(end * SECOND))]
    if segment_uid is not None:
        parts.append(element(SEGMENT_UID, segment_uid))
    if title:
        parts.append(element(DISPLAY, string(CHAP_STRING, title)))
    return element(ATOM, *parts)


def edition(uid, chapters, ordered=False, default=False):
    return element(EDITION, uint(EDITION_UID, uid), uint(EDITION_HIDDEN, 0), uint(EDITION_DEFAULT, int(default)),
                   uint(EDITION_ORDERED, int(ordered)), *chapters)


def edition_title(uid, title):
    return element(TAG, element(TARGETS, uint(TARGET_TYPE, 50), uint(TAG_EDITION_UID, uid)),
                   element(SIMPLE_TAG, string(TAG_NAME, 'TITLE'), string(TAG_STRING, title)))


# Edition 0: the whole clip with two chapters. Edition 1: an ordered cut of
# 2-5 s (3 s long). Edition 2: ordered, its second part linked to a segment
# that does not exist (ordered chapters with a missing file).
MISSING_SEGMENT = bytes(range(16))
EDITIONS = (
    (101, 'Theatrical', False, [chapter(11, 0, 4, 'Opening'), chapter(12, 4, 8, 'Ending')]),
    (102, "Director's Cut", True, [chapter(21, 2, 5, 'Cut')]),
    (103, 'Extended', True, [chapter(31, 0, 2, 'Local part'), chapter(32, 0, 3, 'Linked part', MISSING_SEGMENT)]),
)


def with_editions(source, destination, editions=EDITIONS):
    """Rewrite a Matroska file (from mpv/lavf) with ``editions``."""
    data = Path(source).read_bytes()
    top = children(data, 0, len(data))
    header = next(raw for eid, raw, _ in top if eid != SEGMENT)
    segment = next(payload for eid, _, payload in top if eid == SEGMENT)
    parts = children(segment, 0, len(segment))
    keep = {eid: raw for eid, raw, _ in parts if eid in (INFO, TRACKS)}
    tags = b''.join(payload for eid, _, payload in parts if eid == TAGS)
    clusters = b''.join(raw for eid, raw, _ in parts if eid == CLUSTER)
    chapters = element(CHAPTERS, *(edition(uid, atoms, ordered, default=index == 0)
                                   for index, (uid, _, ordered, atoms) in enumerate(editions)))
    tags = element(TAGS, tags, *(edition_title(uid, title) for uid, title, _, _ in editions))
    body = keep[INFO] + keep[TRACKS] + chapters + tags + clusters
    Path(destination).write_bytes(header + element(SEGMENT, body))
    return Path(destination)


def editions_mkv(folder, seconds=8, timeout=120):
    """An mpeg4 Matroska clip with EDITIONS (see above); returns its path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    mpv = executable('mpv')
    if not mpv:
        raise RuntimeError('mpv is not installed (run setup.ps1)')
    clip = write_y4m(folder / 'editions.y4m', seconds)
    plain = folder / 'plain.mkv'
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    result = subprocess.run([mpv, '--no-config', '--msg-level=all=error', str(clip), f'--o={plain}', '--ovc=mpeg4',
                             '--of=matroska'], capture_output=True, encoding='utf-8', errors='replace',
                            timeout=timeout, creationflags=flags, stdin=subprocess.DEVNULL)
    if result.returncode != 0 or not plain.is_file():
        raise RuntimeError(f'mpv could not encode {plain.name}: {result.stderr or result.stdout}')
    return with_editions(plain, folder / 'editions.mkv')


# ---------------------------------------------------------------- Blu-ray playlists

def play_item(clip, in_time, out_time, angles=()):
    """A PlayItem: clip name (5 digits + 'M2TS'), IN/OUT times in seconds (45 kHz ticks)."""
    body = clip.encode('ascii') + b'M2TS'
    body += struct.pack('>H', (0x0010 if angles else 0) | 0x1)  # 11 reserved, is_multi_angle, connection condition 1
    body += bytes([0])                                         # ref_to_STC_id
    body += struct.pack('>II', int(in_time * 45000), int(out_time * 45000))
    body += bytes(8) + bytes([0, 0]) + bytes(2)                # UO mask, random access flag, still mode/time
    if angles:
        body += bytes([len(angles) + 1, 0])
        for angle in angles:
            body += angle.encode('ascii') + b'M2TS' + bytes([0])
    # STN table: the primary video (mpv plays only the PIDs listed here).
    entry = bytes([9, 1]) + struct.pack('>H', VIDEO_PID) + bytes(6)            # stream in this clip
    attributes = bytes([5, 0x02, 0x41]) + bytes(3)                            # MPEG-2 video, 1080i
    stn = bytes(2) + bytes([1, 0, 0, 0, 0, 0, 0]) + bytes(5) + entry + attributes
    body += struct.pack('>H', len(stn)) + stn
    return struct.pack('>H', len(body)) + body


def mpls_bytes(items, version=b'0200', marks=0):
    """A .mpls file with PlayItems ``items`` [(clip, in s, out s)], optionally ``marks`` PlayListMarks."""
    app_info = struct.pack('>I', 14) + bytes(14)
    playlist_body = bytes(2) + struct.pack('>HH', len(items), 0)
    playlist_body += b''.join(play_item(*item) for item in items)
    playlist = struct.pack('>I', len(playlist_body)) + playlist_body
    mark_body = struct.pack('>H', marks) + (bytes([0, 1]) + bytes(12)) * marks  # entry marks
    mark = struct.pack('>I', len(mark_body)) + mark_body
    start = 40
    playlist_start = start + len(app_info)
    mark_start = playlist_start + len(playlist)
    header = b'MPLS' + version + struct.pack('>III', playlist_start, mark_start, 0) + bytes(20)
    return header + app_info + playlist + mark


def clpi_bytes(packets, seconds, video_pid=VIDEO_PID, pmt_pid=0x1000):
    """A minimal clip information file: ClipInfo, one ATC/STC sequence, one
    program with an MPEG-2 video stream, no EP map (libbluray then reads the
    whole clip)."""
    clip_info = bytes(2) + bytes([1, 1]) + bytes(4) + struct.pack('>II', 6_000_000, packets) + bytes(128) + bytes(2)
    sequence = (bytes([0, 1]) + struct.pack('>I', 0) + bytes([1, 0]) + struct.pack('>HIII', video_pid, 0, 0,
                                                                                    int(seconds * TICKS)))
    program = (bytes([0, 1]) + struct.pack('>IHBB', 0, pmt_pid, 1, 0) + struct.pack('>H', video_pid)
               + bytes([5, 0x02, 0x41, 0x30, 0, 0]))   # MPEG-2 video; 0x41: 1080i (4), 23.976 (1); 16:9
    blocks = [struct.pack('>I', len(body)) + body for body in (clip_info, sequence, program, b'', b'')]
    starts, pos = [], 40
    for block in blocks:
        starts.append(pos)
        pos += len(block)
    header = b'HDMV0200' + struct.pack('>IIIII', starts[1], starts[2], starts[3], starts[4], 0)
    return header + bytes(40 - len(header)) + b''.join(blocks)


def m2ts_from_ts(data):
    """MPEG-TS (188-byte packets) as BDAV (192: a zero TP_extra_header each)."""
    if len(data) % 188:
        raise ValueError('not a transport stream')
    return b''.join(b'\0\0\0\0' + data[i:i + 188] for i in range(0, len(data), 188))


def write_bdmv(root, playlists, name=None, marks=None, streams=None):
    """A Blu-ray folder: index.bdmv stub, PLAYLIST/*.mpls, CLIPINF/*.clpi, STREAM/*.m2ts
    (``streams``: clip -> (m2ts bytes, seconds); else a one-packet stub) and a bdmt name.
    libbluray opens it; it plays when the clips are real streams."""
    root = Path(root)
    bdmv = root / 'BDMV'
    for sub in ('PLAYLIST', 'STREAM', 'CLIPINF'):
        (bdmv / sub).mkdir(parents=True, exist_ok=True)
    (bdmv / 'index.bdmv').write_bytes(b'INDX0200' + bytes(32))
    (bdmv / 'MovieObject.bdmv').write_bytes(b'MOBJ0200' + bytes(32))
    clips = set()
    for number, items in playlists.items():
        (bdmv / 'PLAYLIST' / f'{number:05d}.mpls').write_bytes(mpls_bytes(items, marks=(marks or {}).get(number, 0)))
        clips.update(item[0] for item in items)
    for clip in sorted(clips):
        data, seconds = (streams or {}).get(clip, (b'\x47' * 192, 1))
        (bdmv / 'STREAM' / f'{clip}.m2ts').write_bytes(data)
        (bdmv / 'CLIPINF' / f'{clip}.clpi').write_bytes(clpi_bytes(len(data) // 192, seconds))
    if name:
        meta = bdmv / 'META' / 'DL'
        meta.mkdir(parents=True, exist_ok=True)
        (meta / 'bdmt_eng.xml').write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n<disclib xmlns="urn:BDA:bdmv;disclib" '
            'xmlns:di="urn:BDA:bdmv;discinfo"><di:discinfo><di:title>'
            f'<di:name>{name}</di:name></di:title></di:discinfo></disclib>\n', encoding='utf-8')
    return root


SYNTHETIC_PLAYLISTS = {800: [('00001', 0, 6)], 801: [('00001', 0, 6)], 1: [('00002', 0, 3)]}


def synthetic_bluray(folder, name='Synthetic Disc', seconds=6, timeout=120):
    """A playable, unencrypted Blu-ray folder: main title 00800.mpls (6 s), a
    duplicate 00801.mpls and 00001.mpls (3 s) on a second clip; returns its root."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    mpv = executable('mpv')
    if not mpv:
        raise RuntimeError('mpv is not installed (run setup.ps1)')
    clip = write_y4m(folder / 'bluray.y4m', seconds)
    ts = folder / 'bluray.ts'
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    result = subprocess.run([mpv, '--no-config', '--msg-level=all=error', str(clip), f'--o={ts}',
                             '--ovc=mpeg2video', '--of=mpegts', f'--ofopts=mpegts_start_pid={VIDEO_PID:#x}'],
                            capture_output=True, encoding='utf-8', errors='replace', timeout=timeout,
                            creationflags=flags, stdin=subprocess.DEVNULL)
    if result.returncode != 0 or not ts.is_file():
        raise RuntimeError(f'mpv could not encode {ts.name}: {result.stderr or result.stdout}')
    stream = m2ts_from_ts(ts.read_bytes())
    return write_bdmv(folder / name, SYNTHETIC_PLAYLISTS, name='Synthetic',
                      streams={'00001': (stream, seconds), '00002': (stream, seconds)})


ISO_SCRIPT = r'''
param([string]$Source, [string]$Output)
$ErrorActionPreference = 'Stop'
try {
Add-Type -TypeDefinition @"
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
public static class LuxAcrisIsoWriter {
    public static void Save(object stream, string path) {
        IStream source = (IStream)stream;
        byte[] buffer = new byte[1 << 20];
        IntPtr read = Marshal.AllocHGlobal(4);
        try {
            using (FileStream output = File.Create(path)) {
                while (true) {
                    source.Read(buffer, buffer.Length, read);
                    int count = Marshal.ReadInt32(read);
                    if (count <= 0) break;
                    output.Write(buffer, 0, count);
                }
            }
        } finally { Marshal.FreeHGlobal(read); }
    }
}
"@
    $image = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
} catch {
    # No compiler for Add-Type (constrained language) or no IMAPI2FS.
    Write-Output "UNAVAILABLE: $_"
    exit 3
}
$result = $null
$stream = $null
try {
    $image.WorkingDirectory = Split-Path -Parent $Output   # stage nothing in %TEMP%
    $image.FileSystemsToCreate = 4
    $image.UDFRevision = 0x250
    $image.VolumeName = 'LUXACRIS_TEST'
    $image.FreeMediaBlocks = 0
    $image.Root.AddTree($Source, $false)
    $result = $image.CreateResultImage()
    $stream = $result.ImageStream
    [LuxAcrisIsoWriter]::Save($stream, $Output)
} finally {
    foreach ($com in @($stream, $result, $image)) {
        if ($com -ne $null) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($com) }
    }
}
'''
ISO_UNAVAILABLE = 3   # the script's exit code without IMAPI2FS (or Add-Type)


def bluray_iso(root, output, timeout=120):
    """``root``'s BDMV as a UDF 2.50 image (like a Blu-ray), made by IMAPI2FS.
    Skips the test when PowerShell, Add-Type or IMAPI2FS is not available."""
    output = Path(output)
    script = output.with_suffix('.ps1')
    script.write_text(ISO_SCRIPT, encoding='utf-8')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                 '-File', str(script), '-Source', str(root), '-Output', str(output)],
                                capture_output=True, encoding='utf-8', errors='replace', timeout=timeout,
                                creationflags=flags, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        pytest.skip('PowerShell is not available to make a UDF image')
    if result.returncode == ISO_UNAVAILABLE:
        pytest.skip(f'IMAPI2FS is not available: {result.stdout.strip()[:200]}')
    if result.returncode != 0 or not output.is_file():
        raise RuntimeError(f'could not make {output.name}: {result.stderr or result.stdout}')
    return output
