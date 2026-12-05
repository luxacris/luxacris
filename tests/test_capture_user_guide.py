# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""scripts/capture_user_guide.py, the parts that run without a player: its stand-ins for the I overlay's
lines take every argument the player passes the functions they replace, and the clip loops only while Fit to
this GPU settles."""
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def guide(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts'))     # the script's own too
    import capture_user_guide
    return capture_user_guide


def test_the_captures_player_starts_with_the_display_switches_off(tmp_path):
    """contain() (in a process of its own: it replaces module state for good): no shot changes the display's
    mode or Windows HDR by the switches' defaults."""
    pytest.importorskip('PySide6')
    import os
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    script = tmp_path / 'child.py'
    script.write_text(f'''
import sys
from pathlib import Path
sys.path[:0] = [{str(root)!r}, {str(root / 'scripts')!r}]
import capture_user_guide
capture_user_guide.contain(Path({str(tmp_path / 'data')!r}))
from luxacris import config, local_hdr, local_refresh
print('DEFAULTS', local_refresh.MATCH_DEFAULT, local_hdr.DEFAULT, config.DEFAULT_MOTION)
''', encoding='utf-8')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTEST_')}
    result = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=120,
                            cwd=str(tmp_path), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 0, result.stderr[-2000:]
    assert 'DEFAULTS off off Off' in result.stdout.splitlines()


def test_the_overlay_stand_ins_take_the_players_arguments(guide, monkeypatch):
    from luxacris import display_integration, mpv_updates, picture_status
    replaced = {(display_integration, 'display_summary'): guide.GENERIC_DISPLAY,
                (picture_status, 'refresh_text'): guide.GENERIC_REFRESH,
                (mpv_updates, 'overlay_line'): guide.GENERIC_MPV}
    real = {}
    for module, name in replaced:
        real[module, name] = getattr(module, name)
        monkeypatch.setattr(module, name, real[module, name])      # put back after the test
    guide.generic_overlay()
    for (module, name), text in replaced.items():
        stand_in, parameters = getattr(module, name), inspect.signature(real[module, name]).parameters
        assert stand_in is not real[module, name], name
        assert stand_in(*[None] * len(parameters)) == text, name
        assert stand_in(**{key: None for key in parameters}) == text, name


def fit_capture(guide, monkeypatch, *readings):
    """A Capture of a fake window whose Fit to this GPU row reads ``readings`` in turn, one a check, then the
    last for good, on a clock that only the event loop's waits move: (the capture, the loop-file values set with
    the clock's time)."""
    readings = list(readings)

    def fit():
        return readings.pop(0) if len(readings) > 1 else readings[0]
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(guide, 'time', SimpleNamespace(monotonic=lambda: clock.now,
                                                       sleep=lambda seconds: setattr(clock, 'now', clock.now + seconds)))
    loops = []
    backend = SimpleNamespace(set=lambda name, value: loops.append((name, value, clock.now)), last_log='')
    window = SimpleNamespace(loaded=True, video_params={'w': 1920}, active_shaders=['deband'], tier_cost=1.0,
                             backend=backend, _gpu_fit_value=fit, _tier_tracked=lambda: True, gpu_fit_line=fit)
    capture = guide.Capture.__new__(guide.Capture)
    capture.app, capture.window = SimpleNamespace(processEvents=lambda: None), window
    return capture, loops


def test_the_clip_loops_until_fit_to_this_gpu_has_settled(guide, monkeypatch):
    capture, loops = fit_capture(guide, monkeypatch, 'Auto')
    capture.settle_fit()
    assert [(name, value) for name, value, _ in loops] == [('loop-file', 'inf'), ('loop-file', 'no')]
    assert loops[0][2] == 0 and loops[1][2] >= 2.0          # set before the 2 s of steady readings, reset after


def test_a_reading_measuring_again_starts_the_two_steady_seconds_anew(guide, monkeypatch):
    capture, loops = fit_capture(guide, monkeypatch, 'Auto', 'Auto', 'Auto', 'Auto · measuring', 'Auto')
    capture.settle_fit()
    assert loops[1][2] >= 4.0                               # 3 steady, 1 measuring, then 4 steady: 8 half seconds


def test_the_clip_stops_looping_whatever_stops_the_wait(guide, monkeypatch):
    capture, loops = fit_capture(guide, monkeypatch, 'Auto')

    def closed(seconds):
        raise RuntimeError('timed out; mpv log: ')
    capture.settle = closed
    with pytest.raises(RuntimeError, match='timed out'):
        capture.settle_fit()
    assert [(name, value) for name, value, _ in loops] == [('loop-file', 'inf'), ('loop-file', 'no')]


def test_a_fit_that_does_not_settle_stops_the_capture_with_the_clip_no_longer_looping(guide, monkeypatch):
    capture, loops = fit_capture(guide, monkeypatch, 'Auto · measuring')
    with pytest.raises(SystemExit, match='did not settle'):
        capture.settle_fit(timeout=1)
    assert [(name, value) for name, value, _ in loops] == [('loop-file', 'inf'), ('loop-file', 'no')]
    assert 1 <= loops[1][2] < 2                             # the timeout given, not the 60 s default
