# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""H.264 hardware decoding after a seek (FFmpeg 0001, installer/mpv-patches): on a flush, the Direct3D 11
hwaccels make a new video decoder and the Vulkan hwaccel resets its video session, so the hardware keeps nothing
of the pictures before the seek. Without it, the AMD RX 9070 XT repeated pictures for up to 16 frames after
seeks to a keyframe that is not an IDR picture, with a gap in frame_num before it, in three films whose encoders
reorder 4 frames (docs/dev/third-party.md). Run with LUXACRIS_INTEGRATION=1 on Windows; on a GPU or driver
without Vulkan H.264 decoding the Vulkan case skips, saying so.

The test clip is x264's: an open GOP whose keyframes are recovery points with leading B pictures, so a seek
lands where the decoder fills the frame_num gap and the leading pictures reference it, as in the films. x264
reorders at most 2 frames, and none of its streams (even with their headers rewritten to the films' reorder,
POC step, MMCO and reference list modifications) made the hardware repeat a picture: the test checks the
patched decoder on such a stream (it resets after the seek, and every picture after it is the one software
decoding gives), not the films' freeze, which needs their streams.
mpv runs in its encoding mode (no window), with the copy-back hardware decoders, so its pictures can be hashed."""
import os
import re
import subprocess
from pathlib import Path

import pytest

from mpv_marks import carries

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.name != 'nt', reason='Requires Windows GPU desktop and mpv')]

# the log lines of FFmpeg 0001 (the first is its mark in the avcodec DLL, luxacris/mpv_build.py MARKS)
RESET = {'d3d11va-copy': 'A new D3D11VA video decoder after a flush',
         'vulkan-copy': 'Vulkan video session reset after a flush'}
X264 = 'open-gop=1:keyint=24:min-keyint=24:scenecut=0:bframes=3:b-pyramid=normal:b-adapt=0:ref=4'


def mpv():
    from luxacris.config import executable
    return executable('mpv')


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    """8 s of 720p at 23.976 frames a second, H.264 with a recovery-point keyframe every second."""
    path = tmp_path_factory.mktemp('hwseek') / 'open-gop.mkv'
    subprocess.run([mpv(), '--no-config', '--really-quiet',
                    'av://lavfi:testsrc2=size=1280x720:rate=24000/1001:duration=8', f'--o={path}',
                    '--ovc=libx264', f'--ovcopts=preset=fast,x264-params={X264}', '--of=matroska'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    return path


def decode(clip, folder, hwdec):
    """Plays the clip to 4 s and back to 2.1 s once (an A-B loop: a seek, so a flush, to the keyframe at 2 s),
    hashing every picture; ([MD5 of each picture], mpv's log)."""
    md5, log = folder / f'{hwdec}.framemd5', folder / f'{hwdec}.log'
    subprocess.run([mpv(), '--no-config', '--really-quiet', str(clip), f'--hwdec={hwdec}', '--ab-loop-a=2.1',
                    '--ab-loop-b=4', '--ab-loop-count=1', '--vf=format=fmt=yuv420p', '--no-audio',
                    f'--o={md5}', '--ovc=rawvideo', '--of=framemd5', f'--log-file={log}'],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=180,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    sums = re.findall(r'^\d+,\s*-?\d+,\s*-?\d+,\s*\d+,\s*\d+,\s*([0-9a-f]{32})', md5.read_text(), re.M)
    return sums, log.read_text(encoding='utf-8', errors='replace')


@pytest.fixture(scope='module')
def software(clip, tmp_path_factory):
    sums, _ = decode(clip, tmp_path_factory.mktemp('sw'), 'no')
    assert len(sums) > 120          # 0 to 4 s, then 2.1 to 4 s again
    return sums


@pytest.mark.parametrize('hwdec', ['d3d11va-copy', 'vulkan-copy'])
def test_after_a_seek_hardware_decoding_gives_software_decodings_pictures(clip, software, tmp_path, hwdec):
    sums, log = decode(clip, tmp_path, hwdec)
    if hwdec == 'vulkan-copy' and 'Using hardware decoding (vulkan-copy)' not in log:
        tried = [line for line in log.splitlines() if re.search(r'vulkan|hwdec', line, re.I)
                 and re.search(r'\]\[[ew]\]|not supported|fail|unsupported|could not', line, re.I)]
        pytest.skip('mpv did not decode with vulkan-copy here (a GPU or driver without Vulkan H.264 decoding): '
                    + (tried[-1].strip() if tried else 'no hwdec line in its log'))
    assert f'Using hardware decoding ({hwdec})' in log, log[-2000:]
    # the hardware is reset at a flush with a picture decoded since the last one: at the file's open (for every
    # H.264 file mpv decodes the first packet, for x264's build number, and flushes), at the loop's seek and at
    # the end; the loop's second flush (it follows the end of the stream) and the one after the end reset
    # nothing
    resets = log.count(RESET[hwdec])
    if carries('ffmpeg-0001-'):
        assert 1 <= resets <= 3, f'{resets} "{RESET[hwdec]}" in the log'
    else:
        assert resets == 0
    assert len(sums) == len(software)
    unlike = [k for k, (a, b) in enumerate(zip(sums, software)) if a != b]
    assert not unlike, f'{len(unlike)} pictures unlike software decoding, from picture {unlike[0]}'
    repeats = sum(1 for a, b in zip(sums, sums[1:]) if a == b)
    assert repeats == sum(1 for a, b in zip(software, software[1:]) if a == b)
