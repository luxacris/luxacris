# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The video's picture rate: the pictures a second mpv renders at 1x, after deinterlacing.

One rate for everything that depends on it (PlayerWindow.picture_rate): Motion, Fit to this GPU's
budget, Dithering's rate rule and Match refresh rate. mpv's deinterlacer hands the renderer one
picture per field, twice the file's frame rate; a progressive picture mpv does not deinterlace
(Deinterlacing Off, frames not marked interlaced, or Auto's check found it progressive) renders at
the file's rate; film in 3:2 pulldown whose film frames are restored, at 4 of 5 frames (23.976 for
29.97). `settled` says the rate will not change by itself: the first frame has gone
through mpv's filters (so mpv's `deinterlace-active` is known) and Deinterlacing Auto's check of
the picture (luxacris.field_check) is done, or no check runs.
"""
from dataclasses import dataclass

from .display_mode import snap_fps


def fps_text(fps):
    """'23.976', '25', '59.94'; '?' when unknown."""
    if not isinstance(fps, (int, float)) or isinstance(fps, bool) or fps <= 0:
        return '?'
    nominal = snap_fps(fps)
    if nominal is None:
        return f'{fps:.3f}'.rstrip('0').rstrip('.')
    return f'{nominal:.3f}'.rstrip('0').rstrip('.')


@dataclass(frozen=True)
class PictureRate:
    fps: float | None = None          # pictures a second mpv renders (None: unknown)
    video_fps: float | None = None    # the file's frame rate (container, track, else mpv's estimate)
    deinterlaced: bool = False        # mpv deinterlaces: one picture per field
    settled: bool = False             # first frame seen and Auto's check done (or none runs)
    estimated: bool = False           # the file has no frame rate: mpv's estimate from frame timestamps
    kept_progressive: bool = False    # marked interlaced, left progressive by Deinterlacing Auto's check
    film: bool = False                # film in 3:2 pulldown, its film frames restored (4 of every 5 frames)

    def text(self):
        """'25 fps video', '50 fps video (deinterlaced)', '23.976 fps video (film restored)' for statuses and the
        Playback log."""
        if not self.fps:
            return 'frame rate unknown'
        return f'{fps_text(self.fps)} fps video' + (' (deinterlaced)' if self.deinterlaced else
                                                    ' (film restored)' if self.film else '')

    def log_line(self):
        """The Playback log's line, once the rate is settled."""
        if not self.fps:
            return 'picture rate unknown'
        if self.deinterlaced:
            how = f': {fps_text(self.video_fps)} fps video deinterlaced, one picture per field'
        elif self.film:
            how = f': {fps_text(self.video_fps)} fps video in 3:2 pulldown, its film frames restored'
        elif self.kept_progressive:
            how = ': a progressive picture marked interlaced, not deinterlaced'
        else:
            how = " (mpv's estimate from the frame times)" if self.estimated else ''
        return f'picture rate {fps_text(self.fps)} fps{how}; Motion, Dithering and Refresh rate use it'
