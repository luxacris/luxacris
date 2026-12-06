# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Your shaders in the desktop players (design 11.32): their placements in glsl-shaders, a doubler of the
user's own in Double's place, the check on this GPU and the crash marker (a fake check here; the real one
is tests/test_user_shaders_mpv.py), blame, Compare, the Playback info line, the menu row, the window and
the browser's page."""
import json
import math
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QApplication, QPushButton

from conftest import background_window, use_your_shaders
from luxacris import user_shaders as us
from luxacris.player_ui import ElideLabel
from isolation import require_isolated

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'user_shaders'
NOT_RUN_TEXT = ("its passes did not run at the check's sizes (1080p → 2160p or 2160p → 1080p), "
                "so they were not measured")


class FakeCheck(QObject):
    """ShaderCheck's interface: asked checks are kept; a test answers them through `done` (or `reset`).
    One runs at a time, as ShaderCheck's: `check_began` for the first asked, then for the next after each
    answer."""
    done = Signal(str, str, object)
    reset = Signal(str, str)
    check_began = Signal(str)

    def __init__(self):
        super().__init__()
        self.asked = []
        self.queue = []
        self.current = None
        self.stopped = False
        self.done.connect(lambda *_: self._next(True))
        self.reset.connect(lambda *_: self._next(True))

    def request(self, key, text, api):
        self.asked.append((key, api))
        self.queue.append(key)
        self._next()

    def _next(self, answered=False):
        if answered:
            self.current = None
        if self.current is None and self.queue:
            self.current = self.queue.pop(0)
            self.check_began.emit(self.current)

    def stop(self):
        self.stopped = True


def make(tmp_path, monkeypatch, name='player', local=False, context='winvk', **saved):
    require_isolated('test_user_shaders_player.make')
    from luxacris import app as player
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *args, **kwargs: None)
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    settings = QSettings(str(tmp_path / f'{name}.ini'), QSettings.Format.IniFormat)
    for key, value in saved.items():
        settings.setValue(key, value)
    if local:
        from luxacris.local_app import LocalPlayerWindow
        from luxacris.local_library import Library
        window = LocalPlayerWindow(settings=settings, library=Library(tmp_path / f'{name}-library.json'))
    else:
        window = player.PlayerWindow(settings=settings)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    window.props = props
    window.notes = []
    monkeypatch.setattr(window, '_player_note', lambda text, *a, **k: window.notes.append(text))
    window.your_shaders.folder = tmp_path / 'yours'
    window.your_shaders.checker = FakeCheck()
    window.gpu_context = context        # mpv said it renders with Vulkan ('' : not yet)
    return window


@pytest.fixture
def window(tmp_path, monkeypatch):
    w = make(tmp_path, monkeypatch)
    try:
        yield w
    finally:
        w.close()


def show(window, w=1920, h=1080, shown_w=3840, shown_h=2160):
    window.video_params = {'w': w, 'h': h, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    window._video_format_changed()
    window.osd_dimensions = {'w': shown_w, 'h': shown_h, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window._scaling_changed()


def chain(window):
    return [Path(p).name for p in window.props.get('glsl-shaders', [])]


def yours(window):
    """The names of your shaders in glsl-shaders, in order: mpv gets copies named by their text's hash
    (yours-<hash>.glsl), a doubler's gated (yours-<hash>-from-<gate>.glsl), shown here as 'yours-…' for it."""
    by_key = {e.key[:16]: e.name for e in window.your_shaders.entries if e.key}
    out = []
    for name in chain(window):
        if name.startswith('yours-'):
            parts = Path(name).stem.split('-')
            out.append(name if len(parts) > 2 else by_key.get(parts[1], name))
    return out


def marker(window):
    data = window.settings.value(us.TRIAL_KEY, '') or ''
    return [(Path(t['path']).name, t['phase']) for t in json.loads(data)['trials']] if data else []


def test_each_placement_runs_at_its_stage_and_a_doubler_takes_doubles_place(window):
    window.set_picture({'rescale': True})
    show(window)
    assert window._doubler_chosen() and 'double' in window.active_shaders
    use_your_shaders(window, *(FIXTURES / n for n in ('output_tint.glsl', 'scaled_tint.glsl', 'double.glsl',
                                                       'tint.glsl')))
    names = chain(window)
    mine = yours(window)
    assert mine[0] == 'tint.glsl' and mine[1].startswith('yours-') and mine[2:] == ['scaled_tint.glsl',
                                                                                     'output_tint.glsl']
    # the doubler runs as a copy gated where Double would run; Double stays off and says why
    gated = us.parse(Path(window.props['glsl-shaders'][names.index(mine[1])]).read_text(encoding='utf-8'))
    from luxacris.doubler.shader import runs_when
    assert [p.when for p in gated.passes] == [runs_when(window.rescale_policy.double_above)]
    assert 'double' not in window.active_shaders
    assert window.doubler_off == 'off · double.glsl, your doubler, runs in its place'
    stages = window.picture_stages()
    assert 'double.glsl (your doubler)' in stages['upscaling'].line
    # the I overlay's lines list them with their placements
    info = window.processing_lines()
    assert any(line.startswith('Your shaders: tint.glsl (source), double.glsl (doubler), scaled_tint.glsl '
                               '(after scaling), output_tint.glsl (output)') for line in info), info
    # Compare shows the original: none of them run, and Double is back in its row's state
    window.compare.setChecked(True)
    window.apply_picture()
    assert yours(window) == [] and window.your_shaders.states[0].why == us.COMPARE


def test_a_doubler_without_doubles_place_stays_off_and_says_why(window):
    window.set_picture({'rescale': False})
    show(window)
    use_your_shaders(window, FIXTURES / 'double.glsl')
    assert yours(window) == [] and window.your_shaders.states[0].why == us.NO_DOUBLE
    assert window.your_shaders.value() == '1 off'


def test_a_new_shader_is_checked_before_it_runs_and_held_in_the_marker(window, monkeypatch):
    model, check = window.your_shaders, window.your_shaders.checker
    refused = model.add([FIXTURES / 'tint.glsl', FIXTURES / 'tint.glsl'])
    assert refused == [('tint.glsl', 'already in the list')]
    key = model.entries[0].key
    assert check.asked == [(key, model.api())] and yours(window) == []
    assert model.states[0].why == us.CHECKING and marker(window) == [('tint.glsl', 'check')]
    assert 'Your shaders: checking tint.glsl on this GPU' in window.notes
    # asked once: applying again does not ask again
    window.apply_picture()
    assert len(check.asked) == 1
    check.done.emit(key, model.api(), us.Verdict(True, compile_s=0.3, frame_ms=0.05))
    assert yours(window) == ['tint.glsl'] and marker(window) == [('tint.glsl', 'first run')]
    assert any('tint.glsl checked on this GPU at 1080p → 2160p: passed (first frame 0.3 s, 0.05 ms a frame)' in n
               for n in window.notes)
    # frames have to play with it before it counts as tried
    window.loaded, window.paused = True, False
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda _: True))
    model._first_run_done()
    assert marker(window) == [] and key in model.played
    # saved: a new player has the list, the verdict and the first run
    again = QSettings(model.shared.fileName(), QSettings.Format.IniFormat)     # shared by both players
    assert us.load(again.value(us.SETTINGS_KEY))[0] == model.entries


def test_the_marker_names_only_the_check_under_way(window):
    model, check = window.your_shaders, window.your_shaders.checker
    model.add([FIXTURES / 'tint.glsl', FIXTURES / 'output_tint.glsl'])
    first, second = (e.key for e in model.entries)
    assert [k for k, _ in check.asked] == [first, second]
    # the second waits in the queue, never tried: a crash now is not its doing
    assert marker(window) == [('tint.glsl', 'check')]
    check.done.emit(first, model.api(), us.Verdict(True, compile_s=0.3, frame_ms=0.05))
    assert ('output_tint.glsl', 'check') in marker(window) and ('tint.glsl', 'check') not in marker(window)


def test_the_real_check_says_which_check_begins(tmp_path, monkeypatch):
    """ShaderCheck (FakeCheck's original) says each check as it begins, one at a time, and keeps saying it
    after a check ran (its signal is never shadowed by its own state)."""
    from luxacris.user_shader_check import ShaderCheck
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(ShaderCheck, '_start', lambda self: setattr(self, 'started', 1.0))
    checker = ShaderCheck(None, folder=tmp_path)
    began = []
    checker.check_began.connect(began.append)
    checker.request('a' * 64, '//!HOOK MAIN\n', 'vulkan')
    checker.request('b' * 64, '//!HOOK MAIN\n', 'vulkan')
    QApplication.processEvents()                    # checks start from the event loop
    assert began == ['a' * 64]
    checker._finish(us.Verdict(True))
    QApplication.processEvents()                    # the next check starts from the event loop
    assert began == ['a' * 64, 'b' * 64]


class _Process(QObject):
    started = Signal()


class FakeMpv(QObject):
    """MpvBackend as ShaderCheck uses it: the clips it is told to load are kept in `loads`; it quits at once."""
    ready = Signal()
    event = Signal(dict)
    diagnostic = Signal(str)
    error = Signal(str)
    renderer_lost = Signal(str)
    released = Signal()

    def __init__(self, parent, loads):
        super().__init__(parent)
        self.process = _Process()
        self.connected = False
        self.loads = loads

    def start(self, wid, web=False, extra=()):
        pass

    def set(self, name, value):
        pass

    def command(self, *args):
        if args[0] == 'loadfile':
            self.loads.append(Path(args[1]).name)
        return 0

    def quit_later(self):
        self.released.emit()

    def close(self):
        pass


def check_at(tmp_path, monkeypatch, frame_ms, playing_at=(), at=None, unwritable=(), partial=()):
    """The real check against a fake mpv that runs the shader's pass at the check's sizes in `frame_ms`
    ({index in us.CHECK_SIZES: its time a frame}; a list of them: one shader each, checked in turn), a first
    frame 0.25 s after each load; `playing_at`: the sizes during which a video plays in the player; `at`:
    {(sizes, phase): what happens there instead, called with the check and the clock}; `unwritable`: clip
    sizes whose clip cannot be written (`partial`: of those, the ones written in part first). Returns
    [(sizes, phase) per load], the output size of each load's window, the clip each loaded, the clips
    written and the verdicts."""
    from luxacris import user_shader_check as usc
    QApplication.instance() or QApplication([])
    loads, outputs, written, verdicts, seen = [], [], [], [], []
    monkeypatch.setattr(usc.mpv_backend, 'MpvBackend', lambda parent: FakeMpv(parent, loads))
    monkeypatch.setattr(usc, 'device_size', lambda widget, w, h: outputs.append((w, h)))
    monkeypatch.setattr(usc.ShaderCheck, 'WRITE_IN_THREAD', False)      # the clip's writer, inline
    def write_clip(clip, path):
        if (clip.width, clip.height) in unwritable:
            if (clip.width, clip.height) in partial:
                path.write_bytes(b'YUV4MPEG2 W3840 H2160')
            raise OSError(28, 'There is not enough space on the disk')
        written.append((clip.width, clip.height))
        path.write_bytes(b'')
    monkeypatch.setattr(usc, 'write_clip', write_clip)
    now = [100.0]
    checker = usc.ShaderCheck(None, folder=tmp_path, clock=lambda: now[0],
                              playing=lambda: checker.size in playing_at)
    checker.done.connect(lambda key, api, verdict: verdicts.append(verdict))
    plans = frame_ms if isinstance(frame_ms, list) else [frame_ms]
    for n in range(len(plans)):
        checker.request('ab'[n] * 64, (FIXTURES / 'tint.glsl').read_text(encoding='utf-8'), 'vulkan')
    QApplication.processEvents()                    # the check starts from the event loop
    for _ in range(64):
        if checker.current is None:
            if not checker.queue:
                break
            QApplication.processEvents()            # the next check starts from the event loop
            continue
        frame_ms = plans['ab'.index(checker.current[0][0])]
        checker.backend.ready.emit()                # mpv is up: the clip loads
        checker._poll()
        seen.append((checker.size, checker.phase))
        if (checker.size, checker.phase) in (at or {}):
            at[checker.size, checker.phase](checker, now)
            continue
        now[0] += 0.25
        mine = ([{'desc': f'{usc.TAG} 1', 'samples': [1] * us.CHECK_SAMPLES, 'avg': frame_ms[checker.size] * 1e6}]
                if checker.size in frame_ms else [])
        players = [{'desc': 'scale', 'samples': [1] * us.CHECK_SAMPLES, 'avg': 1e4}]
        checker.requests[1] = 'vo-passes'
        checker._event({'request_id': 1, 'data': {'fresh': mine + players}})
    checker.stop()
    return seen, outputs, loads, written, verdicts


FIRST, SECOND = [(0, 'cold'), (0, 'cached')], [(1, 'cold'), (1, 'cached')]


@pytest.mark.parametrize('frame_ms, loads, verdict, times', [
    ({0: 2.0, 1: 4.0}, FIRST, (True, '', 2.0, '1080p → 2160p'), (0.25, 0.25)),
    ({1: 4.0}, FIRST + SECOND, (True, '', 4.0, '2160p → 1080p'), (0.25, 0.25)),
    ({}, FIRST + SECOND, (True, NOT_RUN_TEXT, None, ''), (None, None)),
])
def test_a_shader_that_does_not_run_at_the_first_sizes_is_judged_at_the_second(tmp_path, monkeypatch, frame_ms,
                                                                                 loads, verdict, times):
    """A shader whose passes do not run at 1080p shown at 2160p (its own //!WHEN) is checked at 2160p shown
    at 1080p, from a cold load again, and judged there; one that runs at neither passes, not measured (its
    loads' times, mpv's own, are not said)."""
    assert us.CHECK_SIZES == (((1920, 1080), (3840, 2160)), ((3840, 2160), (1920, 1080)))
    seen, outputs, clips, written, verdicts = check_at(tmp_path, monkeypatch, frame_ms)
    assert seen == loads
    assert outputs == [us.CHECK_SIZES[size][1] for size, _ in loads]
    assert clips == ['check-{}x{}.y4m'.format(*us.CHECK_SIZES[size][0]) for size, _ in loads]
    assert written == list(dict.fromkeys(us.CHECK_SIZES[size][0] for size, _ in loads))    # each written once
    [judged] = verdicts
    assert (judged.ok, judged.why, judged.frame_ms, judged.size) == verdict
    assert (judged.compile_s, judged.cold_s) == times       # the loads at the sizes judged


def test_each_shader_is_checked_from_the_first_sizes(tmp_path, monkeypatch):
    """After a shader that went on to the second sizes, the next one is checked from the first again."""
    seen, outputs, _, written, verdicts = check_at(tmp_path, monkeypatch, [{}, {0: 2.0}])
    assert seen == FIRST + SECOND + FIRST
    assert outputs == [us.CHECK_SIZES[size][1] for size, _ in seen]
    assert written == [(1920, 1080), (3840, 2160)]          # each clip written once
    assert [(v.ok, v.size, v.frame_ms) for v in verdicts] == [(True, '', None), (True, '1080p → 2160p', 2.0)]


def test_the_checks_clip_is_written_off_the_ui_thread(tmp_path, monkeypatch):
    """The check's clip (25 MB at 2160p) is written by a thread of its own, under a temporary name put in
    place whole; the check's mpv starts once the clip is there."""
    import threading
    import time
    from luxacris import user_shader_check as usc
    QApplication.instance() or QApplication([])
    threads, starts = [], []

    def write_clip(clip, path):
        threads.append(threading.current_thread())
        assert path.name.startswith('check-1920x1080.y4m.') and path.suffix == '.tmp'
        path.write_bytes(b'clip')
    monkeypatch.setattr(usc, 'write_clip', write_clip)
    monkeypatch.setattr(usc.ShaderCheck, '_start', lambda self: starts.append(
        (self.clip.read_bytes(), threading.current_thread() is threading.main_thread())))
    checker = usc.ShaderCheck(None, folder=tmp_path)
    checker.request('a' * 64, '//!HOOK MAIN\n', 'vulkan')
    deadline = time.monotonic() + 10
    while not starts and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    checker.stop()
    assert starts == [(b'clip', True)]          # its mpv starts on the UI thread
    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['check-1920x1080.y4m', 'check-aaaaaaaaaaaaaaaa.glsl']


def test_a_write_that_fails_after_another_check_put_the_clip_in_place_counts_as_written(tmp_path, monkeypatch):
    """The clip's write fails, but the other player's check put the same clip in place meanwhile: the check
    goes on with that clip."""
    from luxacris import user_shader_check as usc
    QApplication.instance() or QApplication([])
    starts, verdicts = [], []

    def write_clip(clip, path):
        (tmp_path / 'check-1920x1080.y4m').write_bytes(b'theirs')
        raise OSError(13, 'Access is denied')
    monkeypatch.setattr(usc, 'write_clip', write_clip)
    monkeypatch.setattr(usc.ShaderCheck, 'WRITE_IN_THREAD', False)
    monkeypatch.setattr(usc.ShaderCheck, '_start', lambda self: starts.append(self.clip.read_bytes()))
    checker = usc.ShaderCheck(None, folder=tmp_path)
    checker.done.connect(lambda key, api, verdict: verdicts.append(verdict))
    checker.request('a' * 64, '//!HOOK MAIN\n', 'vulkan')
    QApplication.processEvents()                # the check starts from the event loop
    checker.stop()
    assert starts == [b'theirs'] and verdicts == []


def test_a_check_stopped_while_its_mpv_quits_starts_nothing_more(tmp_path, monkeypatch):
    """A check stopped while its mpv quits on the way to the second sizes: once that mpv is gone, no clip
    is written and no mpv started."""
    later, defer = [], []
    monkeypatch.setattr(FakeMpv, 'quit_later',
                        lambda self: later.append(self.released.emit) if defer else self.released.emit())

    def stop_while_quitting(checker, now):
        now[0] += 0.25
        defer.append(True)
        checker.requests[1] = 'vo-passes'
        players = [{'desc': 'scale', 'samples': [1] * us.CHECK_SAMPLES, 'avg': 1e4}]
        checker._event({'request_id': 1, 'data': {'fresh': players}})   # its passes did not run: on to the second
        assert len(later) == 1                  # that mpv is quitting
        checker.stop()
        later[0]()                              # and now it is gone
    seen, _, clips, written, verdicts = check_at(tmp_path, monkeypatch, {}, at={(0, 'cached'): stop_while_quitting})
    assert seen == FIRST and clips == ['check-1920x1080.y4m'] * 2
    assert written == [(1920, 1080)] and verdicts == []


def test_a_check_stopped_while_its_clip_is_written_does_not_start_the_next(tmp_path, monkeypatch):
    """A check stopped while its clip is still being written: the next check's mpv starts once its own clip
    is written, never on the stopped check's."""
    import threading
    import time
    from luxacris import user_shader_check as usc
    QApplication.instance() or QApplication([])
    gates, writers, starts = [threading.Event(), threading.Event()], [], []

    def write_clip(clip, path):
        gate = gates[len(writers)]
        writers.append(threading.current_thread())
        gate.wait(10)
        path.write_bytes(b'clip')
    monkeypatch.setattr(usc, 'write_clip', write_clip)
    monkeypatch.setattr(usc.ShaderCheck, '_start', lambda self: starts.append(self.current[0]))
    checker = usc.ShaderCheck(None, folder=tmp_path)

    def until(done):
        deadline = time.monotonic() + 10
        while not done() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
    try:
        checker.request('a' * 64, '//!HOOK MAIN\n', 'vulkan')
        until(lambda: len(writers) == 1)
        checker.stop()
        checker.request('b' * 64, '//!HOOK MAIN\n', 'vulkan')
        until(lambda: len(writers) == 2)
        gates[0].set()
        writers[0].join(10)
        deadline = time.monotonic() + 0.3
        until(lambda: time.monotonic() > deadline)
        assert starts == []
        gates[1].set()
        until(lambda: starts)
        assert starts == ['b' * 64]
    finally:
        for gate in gates:
            gate.set()
        checker.stop()


def test_the_second_sizes_are_judged_by_their_own_time_a_frame(tmp_path, monkeypatch):
    """Over the limit at the second sizes: off, said at those sizes; a video that played only while the
    first sizes were checked is not said."""
    *_, verdicts = check_at(tmp_path, monkeypatch, {1: 52.04}, playing_at={0})
    [judged] = verdicts
    assert not judged.ok and judged.size == '2160p → 1080p'
    assert judged.why == 'it takes 52.0 ms a frame on this GPU at 2160p → 1080p (limit 41.7 ms)'
    *_, verdicts = check_at(tmp_path, monkeypatch, {1: 52.04}, playing_at={1})
    assert verdicts[0].why.endswith('(limit 41.7 ms, measured while a video played)')


def test_a_failure_at_the_second_sizes_is_said_at_them(tmp_path, monkeypatch):
    """A shader that fails at the second sizes (it does not compile there, shows no frame in time, mpv
    stops, its first frame from the cache is too slow, even just, or the check cannot write their clip) is
    off, judged at them, with the times of their loads only; a clip cut short is never loaded: written again
    by the next check. One whose first sizes' clip cannot be written is off at those."""
    def no_compile(checker, now):
        checker._diagnostic('[vo/gpu-next/libplacebo] input:3: error: x\n[vo/gpu-next] failed compiling shader')

    def no_frame(checker, now):
        now[0] += us.CHECK_TIMEOUT_S + 1
        checker._poll()

    def slow_first_frame(checker, now):
        now[0] += us.COMPILE_LIMIT_S['vulkan'] + 1
        checker._poll()

    def late_frame_not_run(checker, now):       # the first frame comes late, and the shader's passes did not run
        now[0] += us.COMPILE_LIMIT_S['vulkan'] + 1
        checker.requests[1] = 'vo-passes'
        players = [{'desc': 'scale', 'samples': [1] * us.CHECK_SAMPLES, 'avg': 1e4}]
        checker._event({'request_id': 1, 'data': {'fresh': players}})

    def just_over(checker, now):                # no first frame yet, 4 ms past the limit
        now[0] += us.COMPILE_LIMIT_S['vulkan'] + 0.004
        checker._poll()

    def at_the_limit(checker, now):             # no first frame yet: polled at the limit, float noise over it
        now[0] = checker.started + us.COMPILE_LIMIT_S['vulkan']
        while now[0] - checker.started <= us.COMPILE_LIMIT_S['vulkan']:
            now[0] = math.nextafter(now[0], math.inf)
        checker._poll()
        assert checker.current is not None      # not ended for its time
        now[0] += 0.004
        checker._poll()

    def just_over_not_run(checker, now):        # a first frame 4 ms past the limit, the shader's passes not run
        now[0] += us.COMPILE_LIMIT_S['vulkan'] + 0.004
        checker.requests[1] = 'vo-passes'
        players = [{'desc': 'scale', 'samples': [1] * us.CHECK_SAMPLES, 'avg': 1e4}]
        checker._event({'request_id': 1, 'data': {'fresh': players}})
    slow = 'its first frame takes 4.4 s on this GPU with its programs compiled, 0.2 s the first time (limit 3.4 s)'
    just = 'its first frame takes 3.41 s on this GPU with its programs compiled, 0.2 s the first time (limit 3.4 s)'
    for at, why, cold in (
            ({(1, 'cold'): no_compile}, 'it does not compile on this GPU: input:3: error: x', None),
            ({(1, 'cold'): no_frame}, f'it showed no measurable frame within {us.CHECK_TIMEOUT_S} s on this GPU', None),
            ({(1, 'cold'): lambda checker, now: checker._mpv_failed('x')}, 'mpv stopped while it was checked', None),
            ({(1, 'cached'): slow_first_frame}, slow, 0.25), ({(1, 'cached'): late_frame_not_run}, slow, 0.25),
            ({(1, 'cached'): just_over}, just, 0.25), ({(1, 'cached'): just_over_not_run}, just, 0.25),
            ({(1, 'cached'): at_the_limit}, just, 0.25)):
        *_, verdicts = check_at(tmp_path, monkeypatch, {}, at=at)
        assert [(v.ok, v.why, v.size, v.cold_s) for v in verdicts] == [(False, why, '2160p → 1080p', cold)]
    full = 'the check could not write its files (There is not enough space on the disk)'
    seen, _, _, written, verdicts = check_at(tmp_path / 'full', monkeypatch, {}, unwritable={(3840, 2160)})
    assert seen == FIRST and written == [(1920, 1080)]
    assert [(v.ok, v.why, v.size) for v in verdicts] == [(False, full, '2160p → 1080p')]
    cut = tmp_path / 'cut'
    *_, verdicts = check_at(cut, monkeypatch, {}, unwritable={(3840, 2160)}, partial={(3840, 2160)})
    assert [(v.ok, v.why) for v in verdicts] == [(False, full)]
    assert sorted(p.name for p in cut.iterdir()) == ['check-1920x1080.y4m', 'check-aaaaaaaaaaaaaaaa.glsl']
    seen, _, _, written, verdicts = check_at(cut, monkeypatch, {1: 4.0})
    assert seen == FIRST + SECOND and written == [(3840, 2160)] and verdicts[0].ok
    seen, _, _, written, verdicts = check_at(tmp_path / 'none', monkeypatch, {}, unwritable={(1920, 1080)})
    assert seen == written == [] and [(v.ok, v.why, v.size) for v in verdicts] == [(False, full, '1080p → 2160p')]


def test_spent_files_go_and_what_has_run_is_kept_for_the_listed_texts(window):
    import os
    import time
    from luxacris import user_shader_player as usp
    model = window.your_shaders
    model.add([FIXTURES / 'tint.glsl'])
    model.folder.mkdir(parents=True, exist_ok=True)
    old = time.time() - usp.SPENT_KEEP_S - 60
    spent = [model.folder / 'check-0123456789abcdef.glsl', model.folder / 'yours-x.glsl.1a2b.tmp']
    recent = model.folder / 'check-fedcba9876543210.glsl'
    for path in (*spent, recent):
        path.write_text('//', encoding='utf-8')
    for path in spent:
        os.utime(path, (old, old))
    model._clean_copies()
    assert not any(p.exists() for p in spent) and recent.exists()
    # a text that has run is kept only while a listed shader has it
    model.played |= {'gone' * 16}
    model.save()
    assert model.played <= {e.key for e in model.entries}


def test_a_shader_over_a_limit_is_off_with_the_reason(window):
    model, check = window.your_shaders, window.your_shaders.checker
    model.add([FIXTURES / 'slow.glsl'])
    verdict = us.judge(0.4, 52.0, model.api())
    check.done.emit(model.entries[0].key, model.api(), verdict)
    assert yours(window) == [] and marker(window) == []
    assert model.states[0].why == verdict.why and 'limit 41.7 ms' in verdict.why
    assert 'Your shaders: slow.glsl · Output · off: ' + verdict.why in window.notes


def test_the_player_stopping_during_a_trial_turns_it_off_at_the_next_start(tmp_path, monkeypatch):
    first = make(tmp_path, monkeypatch)
    try:
        first.your_shaders.add([FIXTURES / 'tint.glsl'])
        assert marker(first) == [('tint.glsl', 'check')]
        # the player dies here: its marker stays, with its pid; the next start finds that pid gone
        data = json.loads(first.settings.value(us.TRIAL_KEY))
        data['pid'], data['started'] = 2 ** 31 - 2, 1.0
        first.settings.setValue(us.TRIAL_KEY, json.dumps(data))
        first.settings.sync()
    finally:
        first.your_shaders.checker = None      # close, as a crash would, without the check's own clean-up
        first.close()
    first.settings.setValue(us.TRIAL_KEY, json.dumps(data))
    first.settings.sync()
    second = make(tmp_path, monkeypatch)
    try:
        second.your_shaders.restore()
        entry = second.your_shaders.entries[0]
        second.apply_picture()
        assert second.your_shaders.states[0].why == us.READING     # its file is read off the UI thread
        assert wait_for(lambda: second.your_shaders.states[0].why != us.READING)
        assert entry.off.startswith('the player stopped while it was checked on this GPU')
        assert second.settings.value(us.TRIAL_KEY, '') in ('', None)
        second.apply_picture()
        assert yours(second) == [] and second.your_shaders.states[0].why == entry.off
        # turned on again: tried once more (checked again, as its verdict is not there)
        second.your_shaders.set_on(0, True)
        assert entry.off == '' and second.your_shaders.states[0].why == us.CHECKING
    finally:
        second.close()


def test_mpv_crashing_during_a_first_run_turns_that_shader_off_before_the_restart(window):
    model = window.your_shaders
    use_your_shaders(window, FIXTURES / 'tint.glsl', apply=False, tried=False)
    window.apply_picture()
    assert marker(window) == [('tint.glsl', 'first run')]
    # a ready mpv exits by itself: the backend asks the player to recover (it restarts mpv)
    assert window.backend.recover('mpv stopped unexpectedly (exit code 3221225477)')
    assert model.entries[0].off == us.MPV_STOPPED and marker(window) == []
    assert window.restart_pending
    window.apply_picture()          # as the restart does
    assert yours(window) == []


def test_a_gpu_reset_during_a_first_run_is_not_the_shaders_doing_until_twice(window):
    model = window.your_shaders
    use_your_shaders(window, FIXTURES / 'tint.glsl', apply=False, tried=False)
    window.apply_picture()
    window.backend.renderer_lost.emit('[vo/gpu-next/libplacebo] VK_ERROR_DEVICE_LOST')
    assert model.entries[0].off == '' and marker(window) == [('tint.glsl', 'first run')]
    window.apply_picture()
    assert yours(window) == ['tint.glsl']
    window.backend.renderer_lost.emit('[vo/gpu-next/libplacebo] VK_ERROR_DEVICE_LOST')
    assert model.entries[0].off == us.RESETS_IN_RUN and marker(window) == []
    window.apply_picture()
    assert yours(window) == []


def test_closing_during_a_first_run_or_a_check_is_not_a_crash(tmp_path, monkeypatch):
    first = make(tmp_path, monkeypatch)
    try:
        use_your_shaders(first, FIXTURES / 'tint.glsl', apply=False, tried=False)
        first.paused = True             # paused: the first run is not over
        first.apply_picture()
        first.your_shaders.add([FIXTURES / 'output_tint.glsl'])
        assert marker(first) == [('tint.glsl', 'first run'), ('output_tint.glsl', 'check')]
    finally:
        first.close()
    assert marker(first) == []
    second = make(tmp_path, monkeypatch)
    try:
        assert [e.off for e in second.your_shaders.entries] == ['', '']
        second.your_shaders.add([FIXTURES / 'scaled_tint.glsl'])     # a check alone
        assert marker(second) == [('scaled_tint.glsl', 'check')]
    finally:
        second.close()
    assert marker(second) == []


def test_the_list_is_one_for_both_players(tmp_path, monkeypatch):
    youtube = make(tmp_path, monkeypatch, 'youtube')
    try:
        youtube.your_shaders.add([FIXTURES / 'tint.glsl'])
        key = youtube.your_shaders.entries[0].key
        youtube.your_shaders.checker.done.emit(key, 'vulkan', us.Verdict(True))
    finally:
        youtube.close()
    local = make(tmp_path, monkeypatch, 'local', local=True)
    try:
        model = local.your_shaders
        assert [e.name for e in model.entries] == ['tint.glsl']
        assert wait_for(lambda: model.states and model.states[0].why != us.READING)
        assert yours(local) == ['tint.glsl'] and model.checker.asked == []     # its verdict is shared too
        # the crash marker is each player's own
        assert local.settings.fileName() != youtube.settings.fileName()
        assert model.shared.fileName().endswith('your-shaders.ini')
    finally:
        local.close()


def test_two_open_players_never_undo_each_others_changes(tmp_path, monkeypatch):
    """Both players open on one shared list (the YouTube player stays open, hidden, for the browser)."""
    youtube = make(tmp_path, monkeypatch, 'youtube')
    local = make(tmp_path, monkeypatch, 'local', local=True)

    def saved():
        return [e.name for e in us.load(QSettings(local.your_shaders.shared.fileName(),
                                                  QSettings.Format.IniFormat).value(us.SETTINGS_KEY))[0]]
    try:
        yt, lp = youtube.your_shaders, local.your_shaders
        yt.add([FIXTURES / 'tint.glsl'])
        lp.add([FIXTURES / 'output_tint.glsl'])         # the local player had not seen tint.glsl
        assert saved() == ['tint.glsl', 'output_tint.glsl']
        yt.add([FIXTURES / 'scaled_tint.glsl'])
        assert saved() == ['tint.glsl', 'output_tint.glsl', 'scaled_tint.glsl']
        # the local player takes the others in when a video or its window opens, then removes one
        lp.refresh(background=False)
        assert [e.name for e in lp.entries] == saved()
        lp.remove(0)
        assert saved() == ['output_tint.glsl', 'scaled_tint.glsl']
        # the YouTube player, not synced since, saves a verdict: the removal holds, nothing is lost
        key = next(e.key for e in yt.entries if e.name == 'scaled_tint.glsl')
        yt.checker.done.emit(key, 'vulkan', us.Verdict(True))
        assert saved() == ['output_tint.glsl', 'scaled_tint.glsl']
        assert [e.name for e in yt.entries] == ['output_tint.glsl', 'scaled_tint.glsl']
        lp.refresh(background=False)
        assert us.verdict_key(key, lp.gpu(), 'vulkan') in lp.verdicts
        # a switch in one and a placement in the other, interleaved: both kept
        yt.set_on(0, False)
        lp.set_placement(1, 'output')
        assert [(e.name, e.on, e.placement) for e in us.load(QSettings(
            lp.shared.fileName(), QSettings.Format.IniFormat).value(us.SETTINGS_KEY))[0]] == [
            ('output_tint.glsl', False, 'output'), ('scaled_tint.glsl', True, 'output')]
        # values in one and the switch in the other: both kept
        yt.set_params(1, {'strength': '0.25'})
        lp.set_on(1, False)
        assert [(e.name, e.on, e.params) for e in us.load(QSettings(
            lp.shared.fileName(), QSettings.Format.IniFormat).value(us.SETTINGS_KEY))[0]] == [
            ('output_tint.glsl', False, {}), ('scaled_tint.glsl', False, {'strength': '0.25'})]
        # back to the defaults in one, then a placement in the other, which had the values: the defaults hold
        yt.refresh(background=False)
        yt.set_params(1, {})
        lp.set_placement(1, 'scaled')
        assert [(e.name, e.placement, e.params) for e in us.load(QSettings(
            lp.shared.fileName(), QSettings.Format.IniFormat).value(us.SETTINGS_KEY))[0]] == [
            ('output_tint.glsl', 'output', {}), ('scaled_tint.glsl', 'scaled', {})]
    finally:
        youtube.close()
        local.close()


def test_a_reason_kept_for_a_text_reaches_the_other_player(tmp_path, monkeypatch):
    youtube = make(tmp_path, monkeypatch, 'youtube')
    local = make(tmp_path, monkeypatch, 'local', local=True)
    try:
        yt, lp = youtube.your_shaders, local.your_shaders
        yt.add([FIXTURES / 'strength.glsl'])
        lp.refresh(background=False)                    # both have it
        yt.checker.done.emit(yt.entries[0].key, 'vulkan', us.Verdict(True))
        yt.fail('yours:' + yt.entries[0].path, '[vo/gpu] the shader failed')
        yt.set_params(0, {'strength': '0.8'})           # other values: the failure stays with the file's text
        assert yt.entries[0].off == '' and list(yt.entries[0].off_texts.values()) == [
            'failed on this GPU: the shader failed']
        lp.refresh(background=False)
        [entry] = lp.entries
        assert entry.off_texts == yt.entries[0].off_texts and entry.params == {'strength': '0.8'}
        lp.set_params(0, {})                            # the file's values again, in the other player
        assert entry.off == 'failed on this GPU: the shader failed'
    finally:
        youtube.close()
        local.close()


def test_mpv_runs_the_checked_text_never_the_file(window, tmp_path):
    path = tmp_path / 'mine.glsl'
    text = (FIXTURES / 'tint.glsl').read_text(encoding='utf-8')
    path.write_text(text, encoding='utf-8')
    use_your_shaders(window, path)
    [copy] = [p for p in window.props['glsl-shaders'] if Path(p).name.startswith('yours-')]
    assert Path(copy).parent == window.your_shaders.folder and Path(copy).read_text(encoding='utf-8') == text
    # edited: until it is read and checked again, mpv still gets the text that was checked
    path.write_text(text.replace('0.94', '0.5'), encoding='utf-8')
    import os
    later = os.stat(path).st_mtime_ns + 5_000_000_000
    os.utime(path, ns=(later, later))
    window.apply_picture()
    assert copy in window.props['glsl-shaders'] and Path(copy).read_text(encoding='utf-8') == text
    # read: checked again; the old copy goes once it is older than ten minutes (the other player's mpv
    # may have loaded a newer one), and a copy written in the last ten minutes stays
    import time
    fresh = window.your_shaders.folder / 'yours-0123456789abcdef.glsl'
    fresh.write_text(text, encoding='utf-8')
    hour_ago = time.time() - 3600
    os.utime(copy, (hour_ago, hour_ago))
    window.your_shaders.refresh(background=False)
    assert yours(window) == [] and not Path(copy).exists() and fresh.exists()
    fresh.unlink()


def test_a_size_that_divides_by_zero_never_breaks_the_picture(window, tmp_path):
    path = tmp_path / 'mine.glsl'
    path.write_text('//!HOOK MAIN\n//!BIND HOOKED\n//!WIDTH HOOKED.w 0 / 2 %\n'
                    'vec4 hook()\n{\n    return HOOKED_texOff(0);\n}\n', encoding='utf-8')
    window.your_shaders.add([path])
    window.apply_picture()
    [state] = window.your_shaders.states
    assert not state.runs and state.why.startswith('its size cannot be read'), state.why
    assert yours(window) == []


def test_a_file_that_cannot_be_read_says_why_and_never_waits_forever(window, monkeypatch):
    model = window.your_shaders
    model.entries = [us.Entry('C:\\shaders\\bad\0name.glsl', 'source', True, '')]   # a NUL in the path
    model._read_cache.clear()
    window.apply_picture()
    assert model.states[0].why == us.READING
    assert wait_for(lambda: model.states[0].why != us.READING)
    assert model.states[0].why.startswith('the file cannot be read') and not model.states[0].runs
    assert not model._reading

    def fails(path):
        raise MemoryError('too big')
    monkeypatch.setattr(us, 'read', fails)          # whatever a read raises, the shader says it
    model.entries = [us.Entry(str(FIXTURES / 'tint.glsl'), 'source', True, '')]
    model._read_cache.clear()
    window.apply_picture()
    assert wait_for(lambda: model.states[0].why != us.READING)
    assert model.states[0].why == 'the file cannot be read (too big)' and not model._reading


def test_a_slow_read_never_undoes_a_newer_one(window, tmp_path):
    path = tmp_path / 'mine.glsl'
    path.write_text((FIXTURES / 'tint.glsl').read_text(encoding='utf-8'), encoding='utf-8')
    use_your_shaders(window, path)
    model = window.your_shaders
    newer = model._read_cache[str(path)]
    # a read that started from an older cache entry and ends after this one: dropped
    old_text = (FIXTURES / 'output_tint.glsl').read_text(encoding='utf-8')
    model._apply_refresh(([str(path)], {str(path): ((1, 1), (2, 2), (old_text, us.parse(old_text)))}))
    assert model._read_cache[str(path)] is newer and str(path) not in model._reading


def test_nothing_is_checked_before_mpv_says_its_renderer(tmp_path, monkeypatch):
    window = make(tmp_path, monkeypatch, context='')
    try:
        model = window.your_shaders
        model.add([FIXTURES / 'tint.glsl'])
        assert model.states[0].why == us.NOT_CHECKED and model.checker.asked == [] and marker(window) == []
        assert model.value() == '1 waiting'
        window._gpu_context_changed('d3d11')
        assert model.checker.asked == [(model.entries[0].key, 'd3d11')]
        assert model.states[0].why == us.CHECKING
        # the verdict is kept for the renderer the check rendered with, only
        model.checker.done.emit(model.entries[0].key, 'd3d11', us.Verdict(True))
        assert {k.rsplit('|', 1)[1] for k in model.verdicts} == {'d3d11'} and yours(window) == ['tint.glsl']
    finally:
        window.close()


def test_a_gpu_reset_during_a_check_asks_again_later_and_twice_is_off(window, monkeypatch):
    from PySide6.QtCore import QTimer
    model = window.your_shaders
    later = []
    schedule = QTimer.singleShot

    def capture(ms, *args):
        if args[0] is model:
            later.append((ms, args[-1]))
        else:
            schedule(ms, *args)

    monkeypatch.setattr(QTimer, 'singleShot', staticmethod(capture))
    model.add([FIXTURES / 'tint.glsl'])
    key = model.entries[0].key
    model.checker.reset.emit(key, 'vulkan')
    assert model.entries[0].off == '' and marker(window) == [] and model.states[0].why == us.CHECKING
    assert any('the GPU reset; it is checked again in 30 s' in n for n in window.notes)
    assert [ms for ms, _ in later] == [us.RESET_WAIT_S * 1000]
    window.apply_picture()
    assert len(model.checker.asked) == 1            # not before the wait
    later[0][1]()
    assert len(model.checker.asked) == 2
    model.checker.reset.emit(key, 'vulkan')
    assert model.entries[0].off == us.RESETS_IN_CHECK and yours(window) == []


def test_a_gpu_failure_names_your_shader_and_nothing_of_the_players(window):
    window.set_picture({'rescale': True, 'artifacts': True})
    show(window)
    use_your_shaders(window, FIXTURES / 'tint.glsl', FIXTURES / 'output_tint.glsl')
    before = chain(window)
    # libplacebo prints the failing pass's source: one of the user's own lines names it (mpv's own
    # macro lines name nobody), then a failure naming nothing
    source = ['#define HOOKED_tex(pos) (textureLod(HOOKED_raw, pos, 0.0))', 'vec4 hook()', '{',
              '    vec4 color = HOOKED_texOff(0);', '    color.rgb *= vec3(0.96, 0.98, 1.0);', '    return color;', '}']
    lines = ['shaderc output:', "input:86: error: 'x' : undeclared identifier", 'fragment shader source:'] + \
        [f'[{i + 1:3}] {s}' for i, s in enumerate(source)]
    window._diagnostic('\r\n'.join(f'[vo/gpu-next/libplacebo] {line}' for line in lines))
    window._diagnostic('[vo/gpu-next/libplacebo] Failed executing hook, disabling')
    model = window.your_shaders
    off = [e for e in model.entries if e.off]
    assert [e.name for e in off] == ['output_tint.glsl'] and off[0].off == "failed on this GPU: input:86: error: 'x' : undeclared identifier"
    assert yours(window) == ['tint.glsl']
    assert [n for n in chain(window) if not n.startswith('yours-')] == [n for n in before if not n.startswith('yours-')]
    # its //!DESC names it too
    window._fallback_at = 0
    window._diagnostic('[vo/gpu-next/libplacebo] Failed creating shader for test tint')
    assert model.entries[0].off.startswith('failed on this GPU') and yours(window) == []
    assert not window.rca_failed and not window.dither_failed


def test_blame_leaves_out_lines_a_players_shader_has_and_lines_naming_both(window, tmp_path, monkeypatch):
    use_your_shaders(window, FIXTURES / 'tint.glsl')
    model = window.your_shaders
    code = '[vo/gpu-next/libplacebo] [ 12]     color.rgb *= vec3(1.0, 0.97, 0.94);'
    assert model.named(code) == [f'yours:{FIXTURES / "tint.glsl"}']
    # a loaded shader of the player's has the same line (a stand-in file here): it names nobody
    theirs = tmp_path / 'rca-stand-in.glsl'
    theirs.write_text('//!HOOK LUMA\n//!DESC rca stand-in\nvec4 hook() {\n    color.rgb *= vec3(1.0, 0.97, 0.94);\n}\n')
    scale, cscale, chain, deband = window._sigmoid_inputs
    monkeypatch.setattr(window, '_sigmoid_inputs', (scale, cscale, (*chain, str(theirs)), deband))
    assert model.named(code) == [] and window._kinds_named(code) == []
    # a line naming one of yours and one of the player's says nothing of which failed
    both = '[vo/gpu-next/libplacebo] Failed creating shader for test tint, RCA Y L1'
    assert window._kinds_named(both) == []
    assert window._kinds_named('[vo/gpu-next/libplacebo] Failed creating shader for test tint') == \
        [f'yours:{FIXTURES / "tint.glsl"}']


def test_the_menu_row_opens_the_window_in_both_players(tmp_path, monkeypatch):
    for local in (False, True):
        w = make(tmp_path, monkeypatch, f'menu{local}', local=local)
        opened = []
        monkeypatch.setattr(w, 'show_shader_editor', lambda: opened.append(True))
        try:
            use_your_shaders(w, FIXTURES / 'tint.glsl', FIXTURES / 'unreadable.glsl')
            menu = w.settings_menu
            menu.open_page('post')
            buttons = {b.property('title'): b for b in menu.body.findChildren(QPushButton) if b.property('title')}
            labels = [label.full_text for label in buttons['Your shaders'].findChildren(ElideLabel)]
            assert labels == ['Your shaders', '1 on · 1 off']
            buttons['Your shaders'].click()
            assert opened == [True] and not menu.isVisible()
        finally:
            w.close()


def test_the_window_edits_the_list(window, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    editor = window.shader_editor
    background_window(editor)
    picked = [str(FIXTURES / 'tint.glsl'), str(FIXTURES / 'output_tint.glsl'), str(FIXTURES / 'tint.glsl')]
    monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *a, **k: (picked, ''))
    window.show_shader_editor()
    try:
        assert editor.empty.isVisible() and not editor.table.isVisible()
        editor.add_button.click()
        model = window.your_shaders
        assert [e.name for e in model.entries] == ['tint.glsl', 'output_tint.glsl']
        assert editor.refused.text() == 'Not added: tint.glsl: already in the list'
        assert editor.table.rowCount() == 2 and editor.table.item(0, 3).text() == 'Checking on this GPU…'
        assert [editor.table.cellWidget(r, 2).currentData() for r in range(2)] == ['source', 'output']
        for key, api in list(model.checker.asked):
            model.checker.done.emit(key, api, us.Verdict(True))
        assert [editor.table.item(r, 3).text() for r in range(2)] == ['On', 'On']
        # placement: Output for the MAIN shader is refused with where it fits, and nothing moves it
        editor.table.cellWidget(0, 2).setCurrentIndex(us.PLACEMENTS.index('output'))
        assert editor.table.item(0, 3).text() == 'Off · it hooks MAIN, which runs before scaling: it fits Source'
        editor.table.cellWidget(0, 2).setCurrentIndex(us.PLACEMENTS.index('source'))
        # order, the switch, removal
        editor.table.selectRow(1)
        editor.up_button.click()
        assert [e.name for e in model.entries] == ['output_tint.glsl', 'tint.glsl'] and editor.selected() == 0
        editor.table.cellWidget(1, 0).setChecked(False)
        assert not model.entries[1].on and editor.table.item(1, 3).text() == 'Off'
        assert yours(window) == ['output_tint.glsl']
        editor.table.selectRow(0)
        editor.remove_button.click()
        assert [e.name for e in model.entries] == ['tint.glsl'] and editor.table.rowCount() == 1
        # check again: its verdict is forgotten and it is asked again
        editor.table.cellWidget(0, 0).setChecked(True)
        editor.table.selectRow(0)
        asked = len(model.checker.asked)
        editor.check_button.click()
        assert len(model.checker.asked) == asked + 1 and editor.table.item(0, 3).text() == 'Checking on this GPU…'
    finally:
        editor.close()


def test_the_window_says_at_which_sizes_each_shader_was_checked(window, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from luxacris.user_shader_check import NOT_RUN
    editor = window.shader_editor
    background_window(editor)
    picked = [str(FIXTURES / name) for name in ('tint.glsl', 'output_tint.glsl', 'scaled_tint.glsl',
                                                 'smaller_tint.glsl')]
    monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *a, **k: (picked, ''))
    window.show_shader_editor()
    try:
        editor.add_button.click()
        model = window.your_shaders
        assert NOT_RUN == NOT_RUN_TEXT
        (tint, api), (output, _), (scaled, _), (smaller, _) = model.checker.asked
        model.checker.done.emit(tint, api, us.Verdict(True, '', 0.2, 0.05, 1.0, 0.38, '2160p → 1080p'))
        model.checker.done.emit(output, api, us.Verdict(True, NOT_RUN, at=2.0, size=''))
        model.checker.done.emit(scaled, api, us.judge(0.2, 52.0, api, size='2160p → 1080p'))
        model.checker.done.emit(smaller, api, us.Verdict(False, 'mpv stopped while it was checked', at=3.0,
                                                         size='2160p → 1080p'))
        assert [editor.table.item(r, 3).text() for r in range(4)] == [
            'On', 'On · not measured',
            'Off · it takes 52.0 ms a frame on this GPU at 2160p → 1080p (limit 41.7 ms)',
            'Off · mpv stopped while it was checked']
        lines = []
        for row in range(4):
            editor.table.selectRow(row)
            lines.append(editor.detail.text().split('\n')[1:])
        assert lines == [
            ['On', 'Checked on this GPU at 2160p → 1080p: first frame 0.2 s, 0.38 s the first time, 0.05 ms a frame'],
            ['On · not measured', 'Checked on this GPU: ' + NOT_RUN_TEXT],
            ['Off · it takes 52.0 ms a frame on this GPU at 2160p → 1080p (limit 41.7 ms)',
             'Checked on this GPU at 2160p → 1080p: first frame 0.2 s, 52 ms a frame'],
            ['Off · mpv stopped while it was checked',
             'Checked on this GPU at 2160p → 1080p: mpv stopped while it was checked']]
        notes = [n for n in window.notes if 'checked on this GPU at ' in n or 'checked on this GPU: ' in n]
        assert notes == [
            'Your shaders: tint.glsl checked on this GPU at 2160p → 1080p: passed '
            '(first frame 0.2 s, 0.38 s the first time, 0.05 ms a frame)',
            'Your shaders: output_tint.glsl checked on this GPU: passed; ' + NOT_RUN_TEXT,
            'Your shaders: scaled_tint.glsl checked on this GPU at 2160p → 1080p: off (first frame 0.2 s, 52 ms a '
            'frame); it takes 52.0 ms a frame on this GPU at 2160p → 1080p (limit 41.7 ms)',
            'Your shaders: smaller_tint.glsl checked on this GPU at 2160p → 1080p: off; mpv stopped while it was '
            'checked']
        editor.table.cellWidget(0, 0).setChecked(False)
        editor.table.selectRow(0)
        assert editor.detail.text().split('\n')[1:] == ['Off']          # no verdict looked up for one turned off
    finally:
        editor.close()


def test_the_window_sets_a_shaders_parameters(window):
    editor = window.shader_editor
    background_window(editor)
    use_your_shaders(window, FIXTURES / 'strength.glsl', FIXTURES / 'tint.glsl')
    model = window.your_shaders
    file_key = model.entries[0].key
    window.show_shader_editor()
    try:
        editor.table.selectRow(1)                          # tint.glsl has none
        assert not editor.params.isVisible()
        editor.table.selectRow(0)
        assert editor.params.isVisible()
        [(param, kind, box, shown)] = editor._fields       # the list of names keeps its first, said
        assert (param.name, kind, box.value(), box.minimum(), box.maximum()) == ('strength', 'float', 0.5, 0.0, 1.0)
        assert shown == 0.5 and box.accessibleName() == 'Tint strength'
        assert editor.defaults_button.text() == 'Reset to defaults'
        from PySide6.QtWidgets import QLabel
        texts = [w.text() for w in (editor.params_grid.itemAt(i).widget() for i in range(editor.params_grid.count()))
                 if isinstance(w, QLabel)]
        assert texts == ['Tint strength', 'default 0.5 · 0.0 to 1.0', 'tone', 'WARM · a list of names: the first runs']
        [name] = [w for w in (editor.params_grid.itemAt(i).widget() for i in range(editor.params_grid.count()))
                  if isinstance(w, QLabel) and w.text() == 'Tint strength']
        assert name.buddy() is box and box.singleStep() == pytest.approx(0.01)
        assert editor.params_note.text() == 'Changed values run once checked on this GPU.'
        assert not editor.apply_values_button.isEnabled() and not editor.defaults_button.isEnabled()
        box.setValue(0.8)
        assert editor.apply_values_button.isEnabled()
        model.changed.emit()                               # the list redrawn meanwhile: the value set stays
        box = editor._fields[0][2]
        assert box.value() == 0.8 and editor.apply_values_button.isEnabled()
        editor.apply_values_button.click()
        # another text: checked on this GPU before it runs, the file's text no longer in glsl-shaders
        entry = model.entries[0]
        assert entry.params == {'strength': '0.8'} and entry.key != file_key
        assert any(k == entry.key for k, _ in model.checker.asked)
        assert editor.table.item(0, 3).text() == 'Checking on this GPU…' and yours(window) == ['tint.glsl']
        for key, api in list(model.checker.asked):
            model.checker.done.emit(key, api, us.Verdict(True))
        assert yours(window) == ['strength.glsl', 'tint.glsl']
        copy = Path(next(p for p in window.props['glsl-shaders'] if Path(p).name == f'yours-{entry.key[:16]}.glsl'))
        assert '\n0.8\n' in copy.read_text(encoding='utf-8')
        assert editor._fields[0][2].value() == 0.8 and not editor.apply_values_button.isEnabled()
        assert editor.defaults_button.isEnabled()
        assert any(line.startswith('Your shaders: strength.glsl (source, strength 0.8), tint.glsl (source)')
                   for line in window.processing_lines())
        assert model.page_rows()[0]['text'] == 'strength.glsl · Source · strength 0.8'
        # saved with the list
        assert us.load(model.shared.value(us.SETTINGS_KEY))[0][0].params == {'strength': '0.8'}
        # Reset to defaults: the file's text again, its verdict kept, so it runs at once
        asked = len(model.checker.asked)
        editor.defaults_button.click()
        assert entry.params == {} and entry.key == file_key and len(model.checker.asked) == asked
        assert yours(window) == ['strength.glsl', 'tint.glsl'] and editor._fields[0][2].value() == 0.5
        assert not editor.defaults_button.isEnabled()
        # a value saved that cannot run (another player, an edited file) is said and its default runs
        model.set_params(0, {'strength': '3'})
        assert entry.key == file_key and editor._fields[0][2].value() == 0.5
        assert editor.params_note.text().splitlines()[1:] == ['Not run: strength: 3.0 is outside 0.0 to 1.0']
    finally:
        editor.close()


EXACT = ('//!PARAM fine\n//!TYPE float\n1e-5\n\n//!PARAM long\n//!TYPE float\n0.123456789\n\n'
         '//!PARAM low\n//!TYPE float\n//!MINIMUM 1e-12\n0.5\n\n'
         '//!PARAM tiny\n//!TYPE float\n1e-12\n\n//!PARAM huge\n//!TYPE float\n2e10\n\n'
         '//!PARAM seed\n//!TYPE uint\n4000000000\n\n//!PARAM top\n//!TYPE uint\n7\n\n'
         '//!HOOK MAIN\n//!BIND HOOKED\nvec4 hook() { return HOOKED_texOff(0) * (fine + long + low + tiny + huge); }\n')


def test_a_parameters_box_holds_the_files_value_exactly(window, tmp_path):
    from PySide6.QtCore import QLocale
    from PySide6.QtGui import QFont
    from luxacris import user_shader_editor as ed
    path = tmp_path / 'exact.glsl'
    path.write_text(EXACT, encoding='utf-8')
    editor = window.shader_editor
    background_window(editor)
    use_your_shaders(window, path)
    model = window.your_shaders
    file_key = model.entries[0].key
    system = QLocale()
    QLocale.setDefault(QLocale(QLocale.Language.German, QLocale.Country.Germany))     # a decimal comma
    window.show_shader_editor()
    try:
        editor.table.selectRow(0)
        boxes = {param.name: box for param, _, box, _ in editor._fields}
        assert all(box.font().featureValue(QFont.Tag('tnum')) == 1 for box in boxes.values())   # steady digits
        # each shown exactly, with the decimals it needs; untouched, nothing to apply
        assert (boxes['fine'].value(), boxes['fine'].decimals()) == (1e-5, 5)
        assert (boxes['long'].value(), boxes['long'].decimals()) == (0.123456789, 9)
        assert boxes['fine'].text() == '0.00001' and boxes['long'].text() == '0.123456789'   # the file's notation
        # a bound with more decimals than the box shows: rounded inwards
        assert (boxes['low'].minimum(), boxes['low'].decimals()) == (1e-10, 10)
        # an unsigned top beyond the box's: the box stops at its own
        assert boxes['top'].maximum() == ed.INT_LIMITS[1]
        assert not editor.apply_values_button.isEnabled() and editor._values() == {}
        # those the box cannot hold are set in the file, said in place of a box
        from PySide6.QtWidgets import QLabel
        texts = [w.text() for w in (editor.params_grid.itemAt(i).widget() for i in range(editor.params_grid.count()))
                 if isinstance(w, QLabel)]
        assert '1e-12 · too fine to set here: edit the file' in texts
        assert '2e10 · too large to set here: edit the file' in texts
        assert '4000000000 · too large to set here: edit the file' in texts
        assert set(boxes) == {'fine', 'long', 'low', 'top'}
        # a value set finer than its box shows stays as set while its box is left as shown
        model.set_params(0, {'fine': '0.0000123'})
        boxes = {param.name: box for param, _, box, _ in editor._fields}
        assert boxes['fine'].value() == 1e-5 and editor._values() == {'fine': '0.0000123'}
        assert not editor.apply_values_button.isEnabled()
        # a value typed and not yet read (Enter, leaving the box) can be applied; the others stay the file's
        box = boxes['top']
        from PySide6.QtTest import QTest
        box.clear()
        QTest.keyClicks(box, '9')
        assert box.value() == 7 and editor.apply_values_button.isEnabled()
        editor.apply_values_button.click()
        entry = model.entries[0]
        assert entry.params == {'fine': '0.0000123', 'top': '9'} and entry.key != file_key
        assert '\n1.23e-05\n' in model.states[0].text and '\n0.123456789\n' in model.states[0].text
    finally:
        QLocale.setDefault(system)
        editor.close()


def test_turning_a_shader_on_again_or_checking_it_again_forgets_its_texts_failures(window):
    use_your_shaders(window, FIXTURES / 'strength.glsl')
    model = window.your_shaders
    entry = model.entries[0]
    entry.off, entry.off_texts = 'failed on this GPU: x', {'k': 'failed on this GPU: y'}
    model.set_on(0, True)
    assert (entry.off, entry.off_texts) == ('', {})
    entry.off, entry.off_texts = 'failed on this GPU: x', {'k': 'failed on this GPU: y'}
    model.check_again(0)
    assert (entry.off, entry.off_texts) == ('', {})


def test_box_range_takes_the_decimals_a_value_needs():
    from luxacris import user_shader_editor as ed
    inf = float('inf')
    assert ed.box_range('float', 0.5, 0.0, 1.0) == ((2, 0.0, 1.0), '')
    assert ed.box_range('float', 1.5e-3, -inf, inf) == ((4, -ed.SPIN_LIMIT, ed.SPIN_LIMIT), '')
    assert ed.box_range('float', 0.0001234, 0.0, 1.0) == ((7, 0.0, 1.0), '')
    assert ed.box_range('float', 0.5, 0.001, 2.5e9) == ((3, 0.001, ed.SPIN_LIMIT), '')
    assert ed.box_range('float', 0.5, 1 / 3, 2 / 3) == ((10, 0.3333333334, 0.6666666666), '')
    assert ed.box_range('float', 1e-11, 0.0, 1.0) == (None, ed.TOO_FINE)
    assert ed.box_range('float', -2e9, -inf, inf) == (None, ed.TOO_LARGE)
    assert ed.box_range('int', 4, -2 ** 31, 2 ** 31 - 1) == ((0, -2 ** 31, 2 ** 31 - 1), '')
    assert ed.box_range('uint', 2 ** 31 - 1, 0, 2 ** 32 - 1) == ((0, 0, 2 ** 31 - 1), '')
    assert ed.box_range('uint', 2 ** 31, 0, 2 ** 32 - 1) == (None, ed.TOO_LARGE)
    # the arrows' step: a twentieth of the range's order, never finer than the box shows; without both
    # bounds a tenth of the default's order
    assert ed.box_step(0.5, 0.0, 1.0, 2) == pytest.approx(0.01)
    assert ed.box_step(0.0005, 0.0, 0.001, 4) == pytest.approx(1e-4)
    assert ed.box_step(250.0, -inf, inf, 2) == pytest.approx(10.0)
    assert ed.box_step(1.5e-3, 0.0, inf, 5) == pytest.approx(1e-4)
    assert ed.box_step(0.0, -inf, inf, 2) == pytest.approx(0.1)


def test_the_marker_names_a_text_the_saved_list_has_after_values_change(window, monkeypatch):
    model, check = window.your_shaders, window.your_shaders.checker

    def saved_finds_the_marker():
        data = json.loads(window.settings.value(us.TRIAL_KEY) or '{"trials": []}')
        saved = us.load(QSettings(model.shared.fileName(), QSettings.Format.IniFormat).value(us.SETTINGS_KEY))[0]
        return bool(data['trials']) and all(us.entry_for(saved, t) is not None for t in data['trials'])
    model.add([FIXTURES / 'strength.glsl'])
    file_key = model.entries[0].key
    check.done.emit(file_key, model.api(), us.Verdict(True))
    window.loaded, window.paused = True, False
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda _: True))
    model._first_run_done()
    # a value set: its text is checked, and a crash meanwhile is blamed on it at the next start
    model.set_params(0, {'strength': '0.8'})
    assert marker(window) == [('strength.glsl', 'check')] and saved_finds_the_marker()
    check.done.emit(model.entries[0].key, model.api(), us.Verdict(True))
    assert marker(window) == [('strength.glsl', 'first run')] and saved_finds_the_marker()
    # back to the file's own values before that first run ended: the file's text runs, named in both
    model.set_params(0, {})
    assert model.entries[0].key == file_key and marker(window) == [('strength.glsl', 'first run')]
    assert saved_finds_the_marker()
    # applying the picture again during that first run leaves the marker as written
    writes = []
    monkeypatch.setattr(model, '_write_marker', lambda: writes.append(1))
    window.apply_picture()
    window.apply_picture()
    assert writes == []


def test_a_check_running_when_the_values_go_back_is_named_and_blamed_for_its_values(tmp_path, monkeypatch):
    first = make(tmp_path, monkeypatch)
    try:
        model, check = first.your_shaders, first.your_shaders.checker
        model.add([FIXTURES / 'strength.glsl'])
        file_key = model.entries[0].key
        check.done.emit(file_key, model.api(), us.Verdict(True))
        assert marker(first) == [('strength.glsl', 'first run')]
        # a value set: its text is checked; back to the file's values while that check runs
        model.set_params(0, {'strength': '0.8'})
        valued = check.current
        assert valued not in (None, file_key) and marker(first) == [('strength.glsl', 'check')]
        model.set_params(0, {})
        data = json.loads(first.settings.value(us.TRIAL_KEY))
        assert [(t['key'], t['phase']) for t in data['trials']] == [(valued, 'check'), (file_key, 'first run')]
        # the player dies here (a marker's key that is not a text is passed over; a file's other texts are
        # kept to the newest few)
        data['pid'], data['started'] = 2 ** 31 - 2, 1.0
        keys = [dict(data['trials'][0], key=f'k{i}') for i in range(10)]
        data['trials'] = (keys[:4] + data['trials'][:1] + keys[4:] + data['trials']     # the valued one twice:
                          + [dict(data['trials'][0], key=7)])                             # kept as the newest
    finally:
        first.your_shaders.checker = None      # close, as a crash would, without the check's own clean-up
        first.close()
    first.settings.setValue(us.TRIAL_KEY, json.dumps(data))
    first.settings.sync()
    second = make(tmp_path, monkeypatch)
    try:
        model = second.your_shaders
        model.restore()
        entry = model.entries[0]
        assert entry.key == file_key and entry.off.startswith('the player stopped while it was first tried')
        assert len(entry.off_texts) == us.OFF_TEXTS and list(entry.off_texts)[-2:] == ['k9', valued]
        assert entry.off_texts[valued].startswith('the player stopped while it was checked on this GPU')
        # those values set again: off with the check's reason
        assert wait_for(lambda: not model._reading)
        model.set_params(0, {'strength': '0.8'})
        assert entry.key == valued and entry.off.startswith('the player stopped while it was checked on this GPU')
    finally:
        second.close()


def test_a_check_asked_before_the_values_went_back_is_named_when_it_begins(window):
    model, check = window.your_shaders, window.your_shaders.checker
    model.add([FIXTURES / 'strength.glsl'])
    file_key = model.entries[0].key
    model.set_params(0, {'strength': '0.8'})        # asked while the file's own check runs: it waits
    valued = model.entries[0].key
    model.set_params(0, {})
    assert check.current == file_key and check.queue == [valued]
    check.done.emit(file_key, model.api(), us.Verdict(True))
    assert check.current == valued
    data = json.loads(window.settings.value(us.TRIAL_KEY))
    assert [(t['key'], t['phase']) for t in data['trials']] == [(valued, 'check'), (file_key, 'first run')]
    check.done.emit(valued, model.api(), us.Verdict(True))
    assert marker(window) == [('strength.glsl', 'first run')]


def test_an_edited_files_new_text_is_saved_before_the_marker_names_it(window, tmp_path, monkeypatch):
    import os
    path = tmp_path / 'mine.glsl'
    path.write_text((FIXTURES / 'tint.glsl').read_text(encoding='utf-8'), encoding='utf-8')
    use_your_shaders(window, path)
    model = window.your_shaders
    old = model.entries[0].key
    path.write_text(path.read_text(encoding='utf-8') + '\n// edited\n', encoding='utf-8')
    later = os.stat(path).st_mtime_ns + 5_000_000_000
    os.utime(path, ns=(later, later))
    # each time the marker is written, the saved list already has the text it names
    saved_at_writes, write = [], model._write_marker

    def written():
        saved_at_writes.append(us.load(model.shared.value(us.SETTINGS_KEY))[0][0].key)
        write()
    monkeypatch.setattr(model, '_write_marker', written)
    model.refresh(background=False)
    new = model.entries[0].key
    assert new != old and marker(window) == [('mine.glsl', 'check')]
    assert saved_at_writes and set(saved_at_writes) == {new}
    saved = us.load(QSettings(model.shared.fileName(), QSettings.Format.IniFormat).value(us.SETTINGS_KEY))[0]
    assert saved[0].key == new and [t['key'] for t in json.loads(window.settings.value(us.TRIAL_KEY))['trials']] == [new]


def test_an_edited_shader_is_checked_again(window, tmp_path, monkeypatch):
    path = tmp_path / 'mine.glsl'
    path.write_text((FIXTURES / 'tint.glsl').read_text(encoding='utf-8'), encoding='utf-8')
    use_your_shaders(window, path)
    assert yours(window) == ['mine.glsl']
    import os
    path.write_text(path.read_text(encoding='utf-8') + '\n// edited\n', encoding='utf-8')
    later = os.stat(path).st_mtime_ns + 5_000_000_000
    os.utime(path, ns=(later, later))
    # applying the picture does not look at the files (no os.stat on the UI thread)
    import luxacris.user_shader_player as player_module
    looked = []
    with monkeypatch.context() as m:
        m.setattr(player_module, '_stamp', lambda p: looked.append(p))
        window.apply_picture()
    assert looked == [] and yours(window) == ['mine.glsl']
    # a new file opening reads them again, off the UI thread
    model = window.your_shaders
    model.file_changed()
    assert wait_for(lambda: yours(window) == [])
    assert model.states[0].why == us.CHECKING and len(model.checker.asked) == 1
    # the window opening does too (here at once)
    path.write_text((FIXTURES / 'tint.glsl').read_text(encoding='utf-8'), encoding='utf-8')
    os.utime(path, ns=(later + 10_000_000_000, later + 10_000_000_000))
    model.refresh(background=False)
    assert yours(window) == ['mine.glsl']


def wait_for(condition, seconds=5.0):
    import time
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return condition()


def test_your_shaders_time_counts_their_passes_in_the_output_stages_renders(window, monkeypatch):
    """Under display sync an Output shader runs in the output stages' renders (vo-passes' redraw list), not in the
    new frame's: its passes there, at the renders a new frame pays (`renders`), are in their time; the redraw
    list is not read without them (the audio clock); a timer there that has not answered is no reading."""
    window.set_picture({'rescale': True})
    show(window)
    use_your_shaders(window, FIXTURES / 'output_tint.glsl')
    model = window.your_shaders
    passes = {'fresh': [{'desc': 'something else', 'avg': 5_000_000}],
              'redraw': [{'desc': 'frame mixing (1 frame), color encoding', 'avg': 300_000},
                         {'desc': 'test output tint', 'avg': 100_000}]}
    assert model.reading(passes) is None                            # the audio clock: the redraw list not read
    assert model.reading(passes, renders=2.5) == pytest.approx(0.25)
    assert model.info_line().endswith('· 0.25 ms a frame')
    lost = {**passes, 'redraw': [{'desc': 'test output tint', 'avg': 2.0 ** 56}]}
    assert model.reading(lost, renders=2.5) is None
    # by the samples Fit to this GPU reads (`newest`), not mpv's average of old and new
    changed = {'fresh': [{'desc': 'test output tint', 'avg': 3_000_000, 'samples': [5_000_000] * 30 + [1_000_000] * 10}],
               'redraw': [{'desc': 'test output tint', 'avg': 300_000, 'samples': [500_000] * 30 + [100_000] * 10}]}
    assert model.reading(changed, newest=10, renders=2.5) == pytest.approx(1.0 + 2.5 * 0.1)
    assert model.reading(changed, renders=2.5) == pytest.approx(3.0 + 2.5 * 0.3)
    assert model.reading(changed, newest=0, renders=2.5) == pytest.approx(3.0 + 2.5 * 0.3)    # nothing renders


def test_fit_to_this_gpu_says_their_share_and_a_doubler_too_slow_alone_is_off_for_the_file(window, monkeypatch):
    window.set_picture({'rescale': True})
    show(window)
    use_your_shaders(window, FIXTURES / 'double.glsl', FIXTURES / 'output_tint.glsl')
    model = window.your_shaders
    passes = {'fresh': [{'desc': 'test doubler', 'avg': 30_000_000}, {'desc': 'test output tint', 'avg': 100_000},
                        {'desc': 'something else', 'avg': 5_000_000}]}
    assert model.reading(passes, budget=41.7) == pytest.approx(30.1)
    assert model.info_line().endswith('· 30.10 ms a frame')
    from luxacris import quality_tiers
    with monkeypatch.context() as m:        # Fit's own line as it would read: their share is added
        m.setattr(quality_tiers, 'line', lambda *a, **k: 'Auto · 31.0 of 41.7 ms per frame at 24 fps')
        assert window.gpu_fit_line() == 'Auto · 31.0 of 41.7 ms per frame at 24 fps · your shaders 30.1 ms of it'
    slow = {'fresh': [{'desc': 'test doubler', 'avg': 50_000_000}]}
    model.reading(slow, budget=41.7)
    assert model.entries[0].off == ''                  # once is not yet: two readings in a row
    model.reading(slow, budget=41.7)
    assert model.entries[0].off.startswith('too slow on this GPU for this video (50.0 ms a frame alone')
    assert yours(window) == ['output_tint.glsl'] and 'double' in window.active_shaders
    model.file_changed()                               # the next file tries it again
    window.apply_picture()
    assert model.entries[0].off == '' and yours(window)[0].startswith('yours-')
    # one kept for another of its texts (values set meanwhile) goes with the next file too; a failure stays
    model.entries[0].off_texts = {'a': 'too slow on this GPU for this video (50.0 ms a frame alone, …)',
                                  'b': 'failed on this GPU: y'}
    model.file_changed()
    assert model.entries[0].off_texts == {'b': 'failed on this GPU: y'}


def test_a_user_doubler_alone_starts_the_frame_readings(window):
    window.set_picture({'rescale': True, 'chroma': 'bilinear', 'artifacts': False, 'deband': False,
                        'sharpen': False, 'dither': 'Blue noise · static'})
    show(window)
    use_your_shaders(window, FIXTURES / 'double.glsl')
    assert 'double' not in window.active_shaders and window._user_doubling()
    assert window._cost_timer.isActive()


def test_a_doubler_too_slow_is_judged_from_new_frames_only(window):
    """From Fit's window (`newest`): each pass's last samples; too few leave the count, and two
    slow readings of new samples turn it off."""
    window.set_picture({'rescale': True})
    show(window)
    use_your_shaders(window, FIXTURES / 'double.glsl')
    model = window.your_shaders
    slow = {'fresh': [{'desc': 'test doubler', 'avg': 20_000_000, 'samples': [20_000_000] * 200 + [50_000_000] * 40}]}
    model.reading(slow, budget=41.7, newest=7, asked=10.0)              # too few samples: nothing counts
    assert model.counted_at == 0.0 and model._slow == {}
    model.reading(slow, budget=41.7, newest=40, asked=14.0)             # the last 40 are slow (the average is not)
    assert model.counted_at == 14.0 and model.entries[0].off == ''
    model.reading(slow, budget=41.7, newest=40, asked=18.0)
    assert model.entries[0].off.startswith('too slow on this GPU for this video (50.0 ms a frame alone')


def test_fit_gives_your_shaders_only_frames_since_their_last_reading_and_none_while_paused(window, monkeypatch):
    """A pause renders nothing: the replies meanwhile carry the same samples, so they never count. Under display
    sync they get the output stages' renders a new frame pays and whether those render directly; none while those
    renders are due and it is not known yet whether mpv renews the redraw list (their times stay)."""
    window.set_picture({'rescale': True})
    show(window)
    use_your_shaders(window, FIXTURES / 'double.glsl')
    seen = []
    monkeypatch.setattr(window.your_shaders, 'reading',
                        lambda passes, budget=None, newest=None, asked=None, renders=None, direct=False:
                        seen.append((newest, renders, direct)))
    monkeypatch.setattr(window, '_tier_newest', lambda asked=None, counted=0.0: (asked, counted))
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    window.your_shaders.counted_at = 3.0
    window._cost_from({'fresh': []}, asked=7.0)
    assert seen == [((7.0, 3.0), None, False)]                      # the audio clock: no output renders read
    monkeypatch.setattr(window, '_tier_measurable', lambda: False)
    window._cost_from({'fresh': []}, asked=11.0)
    assert seen == [((7.0, 3.0), None, False), (0, None, False)]
    monkeypatch.setattr(window, '_tier_measurable', lambda: True)
    monkeypatch.setattr(window, '_output_renders_per_frame', lambda: 2.5)      # display sync, the redraw list live
    monkeypatch.setattr(window, '_output_direct', lambda: True)
    window._cost_from({'fresh': []}, asked=13.0)
    assert seen[-1] == ((13.0, 3.0), 2.5, True)
    monkeypatch.setattr(window, '_redraw_unknown', lambda: True)
    window._cost_from({'fresh': []}, asked=17.0)
    assert len(seen) == 3


def test_a_video_opening_writes_the_shared_list_only_when_it_changed(window, monkeypatch):
    """Every video opened takes the other player's changes in (sync, which saves). With none, and none of this
    window's own, nothing is written on the UI thread: QSettings writes its whole file again for any setValue,
    about 20 ms a video. A change is written at once, and the file holds what the window holds."""
    model = window.your_shaders
    path = Path(model.shared.fileName())

    def opened():
        window._event({'event': 'start-file'})
        assert wait_for(lambda: not model._reading)

    def stamp():
        return path.stat().st_mtime_ns, path.read_bytes()

    def saved():
        return {key: QSettings(str(path), QSettings.Format.IniFormat).value(key)
                for key in (us.SETTINGS_KEY, us.VERDICTS_KEY, us.PLAYED_KEY)}

    def held():
        return {us.SETTINGS_KEY: us.dump(model.entries), us.VERDICTS_KEY: us.dump_verdicts(model.verdicts),
                us.PLAYED_KEY: ','.join(sorted(model.played))}

    opened()                                    # the keys are written the first time
    assert saved() == held()
    before = stamp()
    for _ in range(3):
        opened()
    assert stamp() == before
    model.add([FIXTURES / 'tint.glsl'])         # a change: written at once
    added = stamp()
    assert added != before and saved() == held() and [e.name for e in model.entries] == ['tint.glsl']
    for _ in range(3):
        opened()
    assert stamp() == added and saved() == held()
    key = model.entries[0].key
    model.checker.done.emit(key, 'vulkan', us.Verdict(True))    # a verdict: written
    assert stamp() != added and saved() == held() and json.loads(saved()[us.VERDICTS_KEY])
    checked, before_run = stamp(), saved()
    for _ in range(3):
        opened()
    assert stamp() == checked
    # only the texts that have run change (its first run): written, the list and the verdicts as they were
    window.loaded, window.paused = True, False
    monkeypatch.setattr(type(window.backend), 'connected', property(lambda _: True))
    assert key not in model.played and model._first_tried()
    model._first_run_done()
    after_run = saved()
    assert key in model.played and stamp() != checked and after_run == held()
    assert after_run[us.PLAYED_KEY] == key and before_run[us.PLAYED_KEY] != key
    unplayed = lambda values: {k: v for k, v in values.items() if k != us.PLAYED_KEY}  # noqa: E731
    assert unplayed(after_run) == unplayed(before_run)


def test_the_browsers_page_lists_them_read_only(window):
    use_your_shaders(window, FIXTURES / 'tint.glsl', FIXTURES / 'unreadable.glsl')
    assert window.picture_values()['shaders'] == '1 on · 1 off'
    texts = [row['text'] for row in window.picture_state()['shaders']]
    assert texts[0] == 'tint.glsl · Source'
    assert texts[1].startswith('unreadable.glsl · Source · off: not an mpv shader')
    assert texts[-1] == 'Add, order and place them in the desktop player: Post-processing ▸ Your shaders.'


def test_your_doubler_does_not_show_doubles_drop_warning(window):
    window.set_picture({'rescale': True})
    show(window)
    use_your_shaders(window, FIXTURES / 'double.glsl')
    window.tier_drops = True
    line = window.picture_stages()['upscaling'].line
    assert 'double.glsl (your doubler)' in line and 'frames drop' not in line
