# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Image subtitles enlarged with a libplacebo scaler (installer/mpv-patches/0010-*.patch): the player sets the
options on an mpv whose mpv.exe carries the patch's mark, never on another (config.with_image_subs_scale)."""
import pytest

from luxacris import mpv_build
from luxacris.config import IMAGE_SUBS_SCALE, IMAGE_SUBS_SCALE_PATCH, with_image_subs_scale

PATCH = '0010-vo_gpu_next-image-subs-scale.patch'


def test_the_options_join_the_picture_on_a_build_that_carries_the_patch():
    assert PATCH.startswith(IMAGE_SUBS_SCALE_PATCH) and any(m.patch == PATCH for m in mpv_build.MARKS)
    assert IMAGE_SUBS_SCALE == {'image-subs-scale': 'ewa_lanczossharp', 'image-subs-scale-antiring': '1'}
    props = {'deband': 'no'}
    assert with_image_subs_scale(props, True) == {'deband': 'no', **IMAGE_SUBS_SCALE}
    assert with_image_subs_scale(props, False) == props             # any other mpv: the options do not exist
    assert props == {'deband': 'no'}                                # not changed in place


def marked_build(folder, marked=True):
    """An mpv.exe that has the patch's mark, or not, with a libplacebo DLL beside it."""
    folder.mkdir(exist_ok=True)
    mark = next(m for m in mpv_build.MARKS if m.patch == PATCH)
    (folder / 'mpv.exe').write_bytes(b'MZ libplacebo-372.dll ' + (mark.text.encode('ascii') if marked else b''))
    (folder / 'libplacebo-372.dll').write_bytes(b'MZ')
    mpv_build._lacking_at.cache_clear()
    return folder / 'mpv.exe'


def test_the_mark_is_read_in_mpv_exe(tmp_path):
    assert mpv_build.carries(str(marked_build(tmp_path / 'new')), IMAGE_SUBS_SCALE_PATCH)
    assert not mpv_build.carries(str(marked_build(tmp_path / 'old', marked=False)), IMAGE_SUBS_SCALE_PATCH)
    assert not mpv_build.carries(str(tmp_path / 'none' / 'mpv.exe'), IMAGE_SUBS_SCALE_PATCH)      # no file
    assert not mpv_build.carries(None, IMAGE_SUBS_SCALE_PATCH)
    # a static mpv (no libplacebo DLL beside it) is a stock one: its mpv.exe, about 100 MB, is not read
    static = marked_build(tmp_path / 'static')
    (tmp_path / 'static' / 'libplacebo-372.dll').unlink()
    assert not mpv_build.carries(str(static), IMAGE_SUBS_SCALE_PATCH)
    # a libplacebo patch's mark is still read in its DLL, not in mpv.exe
    assert not mpv_build.carries(str(marked_build(tmp_path / 'new')), 'libplacebo-0010-')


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
def test_the_picture_has_them_only_on_a_build_that_carries_the_patch(window, tmp_path, marked):
    window.backend.mpv_path = str(marked_build(tmp_path / 'mpv', marked))
    window.apply_picture()
    for key, value in IMAGE_SUBS_SCALE.items():
        assert (window.props.get(key) == value) is marked, window.props
