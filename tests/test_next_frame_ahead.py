# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The next frame rendered ahead under display sync (installer/mpv-patches/0015-*.patch): the player sets the option
on an mpv whose mpv.exe carries the patch's mark, never on another (config.with_next_frame_ahead)."""
import pytest

from luxacris import mpv_build
from luxacris.config import NEXT_FRAME_AHEAD, NEXT_FRAME_AHEAD_PATCH, with_next_frame_ahead

PATCH = '0015-vo_gpu_next-next-frame-rendered-ahead.patch'


def test_the_option_joins_the_picture_on_a_build_that_carries_the_patch():
    assert PATCH.startswith(NEXT_FRAME_AHEAD_PATCH) and any(m.patch == PATCH for m in mpv_build.MARKS)
    assert NEXT_FRAME_AHEAD == {'next-frame-ahead': 'yes'}
    props = {'deband': 'no'}
    assert with_next_frame_ahead(props, True) == {'deband': 'no', **NEXT_FRAME_AHEAD}
    assert with_next_frame_ahead(props, False) == props             # any other mpv: the option does not exist
    assert props == {'deband': 'no'}                                # not changed in place


def marked_build(folder, marked=True):
    """An mpv.exe that has the patch's mark, or not, with a libplacebo DLL beside it."""
    folder.mkdir(exist_ok=True)
    mark = next(m for m in mpv_build.MARKS if m.patch == PATCH)
    (folder / 'mpv.exe').write_bytes(b'MZ libplacebo-372.dll ' + (mark.text.encode('ascii') if marked else b''))
    (folder / 'libplacebo-372.dll').write_bytes(b'MZ')
    mpv_build._lacking_at.cache_clear()
    return folder / 'mpv.exe'


@pytest.fixture
def window(tmp_path, monkeypatch):
    """A player playing a 1080p video (no mpv)."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    window.props = props
    window._recorded_api_value = None
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    yield window
    window.close()


@pytest.mark.parametrize('marked', [True, False])
def test_the_picture_has_it_only_on_a_build_that_carries_the_patch(window, tmp_path, marked):
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv', marked))
    window.apply_picture()
    assert (window.props.get('next-frame-ahead') == 'yes') is marked, window.props
