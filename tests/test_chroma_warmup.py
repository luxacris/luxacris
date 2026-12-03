# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Chroma's programs are prepared for this GPU in the background (luxacris.shader_warmup) only while
it is the chosen chroma upscaler (the default). Nothing waits for them. mpv is faked (routine tier)."""
from pathlib import Path
import types

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
import pytest

from luxacris import chroma as B
from luxacris import shader_warmup as SW
from test_shader_warmup import FakeMpv, warmup  # noqa: F401

SRC = (('fmt', 'yuv420p'),) + SW.SDR


def test_chroma_jobs_and_the_launch_jobs():
    assert SW.chroma_class('left', 1920, 1080, 8) == SW.ChromaClass('left', 1920, 1080, 8, False)
    assert SW.chroma_class('top-left', 3840, 2160, 10, True).run() == B.Double(3840, 2160, 0)
    assert SW.chroma_class('left', 1920, 1080, 8).run() is None
    assert SW.chroma_class(None, 1920, 1080, 8) is None and SW.chroma_class('left', 0, 0, 8) is None
    assert SW.chroma_prewarm() == (
        (SW.ChromaClass('left', 1920, 1080, 8), (('fmt', 'nv12'),) + SW.SDR),
        (SW.ChromaClass('left', 1920, 1080, 10), (('fmt', 'p010'),) + SW.SDR))


@pytest.mark.parametrize('double', [False, True])
def test_the_warm_up_waits_for_the_passes_that_run(warmup, tmp_path, double):  # noqa: F811
    w = warmup()
    job = (SW.ChromaClass('centre', 1280, 720, 8, double), SRC)
    w.request(job, prewarm=())
    mpv = FakeMpv.instances[0]
    mpv.ready.emit()
    shader = Path(mpv.props['glsl-shaders'][-1])
    assert shader == B.shader_path('centre', tmp_path / 'shaders', B.Double(1280, 720, 0) if double else None)
    assert Path(mpv.commands[0][1]).read_bytes().startswith(b'YUV4MPEG2 W1280 H720 ')
    assert w.expected == set(B.passes(double))
    for missing in B.passes(double):                 # every pass that runs is waited for: one missing, not warm
        w._poll()
        mpv.rendered([name for name in B.passes(double) if name != missing] + ['scale'])
        assert w.results == [] and not w.is_warm(job), missing
    w._poll()
    mpv.rendered(list(B.passes(double)) + ['scale'])
    assert w.results == [(job, True)] and w.is_warm(job)


class Recorder:
    def __init__(self):
        self.prewarm = []
        self.done = types.SimpleNamespace(connect=lambda slot: None)

    def ready(self, job):
        return False

    def request(self, job=None, prewarm=None, behind=False):
        self.prewarm += list(prewarm or ())

    def stop(self):
        pass


@pytest.fixture
def player(tmp_path, monkeypatch):
    from luxacris import app
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_, **__: None)
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    monkeypatch.setattr(window.backend, 'set', lambda k, v: None)
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    monkeypatch.setattr(window, '_doubler_shader', lambda bypass=False: None)
    window.rca_warmup = Recorder()
    yield window
    window.close()


def _chroma(recorder):
    return [job for job in recorder.prewarm if isinstance(job[0], SW.ChromaClass)]


def test_only_a_chosen_chroma_is_prepared(player, tmp_path, monkeypatch):
    """Chroma is the default: with Spline36 chosen instead nothing of it is prepared."""
    player.change_rescale('chroma', 'spline36')
    player.video_params = {'w': 1280, 'h': 720, 'pixelformat': 'yuv420p10', 'gamma': 'bt.1886',
                           'chroma-location': 'uhd'}
    player._video_format_changed(force=True)
    assert _chroma(player.rca_warmup) == []
    player.change_rescale('chroma', 'chroma')
    assert [job[0] for job in _chroma(player.rca_warmup)] == [SW.ChromaClass('top-left', 1280, 720, 10)]
    # with the doubler loaded: its variant's passes too (the window's size decides which run)
    dbl = tmp_path / 'dbl.glsl'
    dbl.write_text('//!HOOK LUMA\n', encoding='utf-8')
    monkeypatch.setattr(player, '_doubler_shader', lambda bypass=False: None if bypass else str(dbl))
    player.apply_picture()
    assert [job[0] for job in _chroma(player.rca_warmup)][-2:] == [SW.ChromaClass('top-left', 1280, 720, 10),
                                                                   SW.ChromaClass('top-left', 1280, 720, 10, True)]
    # a finished job changes nothing: nothing waits for it
    before = player._picture_signature
    player._rca_warmed(_chroma(player.rca_warmup)[-1], True)
    assert player._picture_signature == before
    count = len(_chroma(player.rca_warmup))
    player.change_rescale('chroma', 'spline36')
    player.apply_picture()
    assert len(_chroma(player.rca_warmup)) == count
