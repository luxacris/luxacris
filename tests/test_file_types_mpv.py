# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The video file types the local player lists (local_media.VIDEO_EXTENSIONS)
against the bundled mpv: a short clip in each container the bundled mpv can write is made in
tmp_path and played in an off-screen player. Windows stay off-screen and never take focus
(conftest); nothing is registered with Windows."""
import subprocess

import pytest

from luxacris.config import executable
from luxacris.local_media import ASSOCIATED_EXTENSIONS, VIDEO_EXTENSIONS, is_video
from test_local_integration import Player, app  # noqa: F401
from test_local_view_integration import write_y4m

# extension -> (mpv's --of muxer, --ovc encoder, extra options, picture size). The containers
# the bundled mpv cannot write are in NOT_WRITTEN.
WRITTEN = {
    '.m2t': ('mpegts', 'mpeg2video', (), (320, 180)),
    '.tp': ('mpegts', 'mpeg2video', (), (320, 180)),
    '.trp': ('mpegts', 'mpeg2video', (), (320, 180)),
    '.m2p': ('vob', 'mpeg2video', (), (320, 180)),
    '.mpe': ('mpeg', 'mpeg1video', (), (320, 180)),
    '.evo': ('vob', 'mpeg2video', (), (320, 180)),
    '.asf': ('asf', 'wmv2', (), (320, 180)),
    '.rm': ('rm', 'rv20', (), (320, 176)),
    '.rmvb': ('rm', 'rv20', (), (320, 176)),
    '.3g2': ('3g2', 'mpeg4', (), (320, 180)),
    '.divx': ('avi', 'mpeg4', (), (320, 180)),
    '.qt': ('mov', 'mpeg4', (), (320, 180)),
    '.dv': ('dv', 'dvvideo', (), (720, 576)),
    '.wtv': ('wtv', 'mpeg2video', (), (320, 180)),
    '.f4v': ('f4v', 'libx264', (), (320, 180)),
    '.ogm': ('ogg', 'libvpx', (), (320, 180)),
}
# Listed, not played here: mpv's encoder leaves MXF's frame rate unset and FFmpeg's MXF muxer
# refuses it (measured); FFmpeg reads MXF (camera and broadcast files).
NOT_WRITTEN = ('.mxf',)


def write_clip(folder, extension):
    muxer, encoder, extra, (width, height) = WRITTEN[extension]
    source = write_y4m(folder / f'source-{width}x{height}.y4m', width, height, frames=24)
    clip = folder / f'clip{extension}'
    result = subprocess.run([executable('mpv'), '--no-config', '--msg-level=all=error', str(source), f'--o={clip}',
                             f'--of={muxer}', f'--ovc={encoder}', '--vf=fps=25', *extra],
                            capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return clip, result


def test_every_listed_type_is_a_video_and_offered():
    """The lists alone, no mpv: a routine test."""
    assert set(WRITTEN) <= VIDEO_EXTENSIONS and all(is_video(f'x{ext.upper()}') for ext in WRITTEN)
    assert set(WRITTEN) | set(NOT_WRITTEN) <= set(ASSOCIATED_EXTENSIONS)


@pytest.mark.integration
@pytest.mark.parametrize('extension', sorted(WRITTEN))
def test_the_bundled_mpv_plays_it(app, tmp_path, extension):  # noqa: F811
    clip, result = write_clip(tmp_path, extension)
    if result.returncode != 0 or not clip.exists() or clip.stat().st_size == 0:
        output = (result.stdout + result.stderr).decode(errors='replace')
        pytest.fail(f'the bundled mpv could not write {extension}: {output[-300:]}')
    player = Player(app, tmp_path)
    window = player.window
    try:
        window.open_path(clip)
        player.loaded(clip)
        player.wait(lambda: window.video_params, 15)
        assert any(t.get('type') == 'video' for t in window.media_tracks)
        assert not player.errors, player.errors
    finally:
        player.close()
