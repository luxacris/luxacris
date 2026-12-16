# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Background compile of the RCA artifact remover (luxacris.shader_warmup): which
videos share compiled programs, the warm-up queue and its record, and Auto
artifact removal waiting for it in the player. mpv is faked here; the real
warm-up runs in test_rca_warmup_serves_the_player (LUXACRIS_INTEGRATION=1)."""
import json
import os
from pathlib import Path
import time
import types

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from luxacris import pmp_deband, rca, shader_warmup
from luxacris.shader_forms import BEFORE_GRAIN_SUFFIX
from luxacris.shader_write import passes
from luxacris.rca import VideoFormat

from conftest import STRICT_TIMING


def limit(tight, loose):
    """A GUI-thread time limit: as measured where the test was written with LUXACRIS_STRICT_TIMING=1, else with
    room for a slower or busier machine."""
    return tight if STRICT_TIMING else loose


def compiled_text(fmt, preset, tmp_path):
    """The shader without what does not reach the compiler: the header comments (licence, title, interface),
    the //!WHEN size test, the pass sizes and the strength and picture-size defaults
    (uniforms)."""
    lines = passes(rca.shader_file(fmt, preset, tmp_path).read_text(encoding='utf-8')).splitlines()
    lines[lines.index('//!MAXIMUM 8.0') + 1] = ''
    for i, line in enumerate(list(lines)):
        if line == '//!MAXIMUM 16384':      # rca_w, rca_h
            lines[i + 1] = ''
    return [line for line in lines if not line.startswith(('//!WHEN', '//!WIDTH', '//!HEIGHT'))]


def test_formats_in_one_compile_class_compile_the_same_programs(tmp_path):
    hd = VideoFormat(1920, 1080, 8)
    assert rca.compile_class(VideoFormat(1280, 720, 8)) == hd
    assert rca.compile_class(VideoFormat(1920, 1090, 10)) == VideoFormat(3840, 2160, 10)
    assert rca.compile_class(VideoFormat(7680, 4320, 8)) == VideoFormat(7680, 4320, 8)
    assert rca.compile_class(VideoFormat(1280, 720, 8, (2, 1))) == VideoFormat(1920, 1080, 8, (2, 1))
    assert rca.compile_class(VideoFormat(1280, 720, reason='Pixel format p012')) is None   # nothing to warm
    assert compiled_text(VideoFormat(1280, 720, 8), 'compressed', tmp_path) == compiled_text(hd, 'detail', tmp_path)
    assert compiled_text(VideoFormat(640, 360, 8), 'detail', tmp_path) == compiled_text(hd, 'detail', tmp_path)
    assert compiled_text(VideoFormat(1280, 720, 10), 'detail', tmp_path) != compiled_text(hd, 'detail', tmp_path)
    assert compiled_text(VideoFormat(1920, 1090, 8), 'detail', tmp_path) != compiled_text(hd, 'detail', tmp_path)


def test_the_clip_matches_the_class(tmp_path):
    for fmt, header, size in ((VideoFormat(64, 32, 8), b'C420 ', 64 * 32 * 3 // 2),
                              (VideoFormat(64, 32, 10), b'C420p10 XYSCSS=420P10', 64 * 32 * 3),
                              (VideoFormat(64, 32, 8, (2, 1)), b'C422 ', 64 * 32 * 2)):
        clip = tmp_path / 'clip.y4m'
        shader_warmup.write_clip(fmt, clip)
        head, _, body = clip.read_bytes().partition(b'\n')
        assert head.startswith(b'YUV4MPEG2 W64 H32 ') and header in head + b' '
        assert len(body) == 2 * (len(b'FRAME\n') + size)


def test_the_clip_is_written_in_pieces(tmp_path, monkeypatch):
    """Written piecewise (the writer thread lets the GUI thread run between
    pieces), the clip is still two whole gray frames."""
    monkeypatch.setattr(shader_warmup, 'CLIP_CHUNK', 1000)
    for fmt, sample, size in ((VideoFormat(64, 32, 8), b'\x80', 64 * 32 * 3 // 2),
                              (VideoFormat(64, 32, 10), (512).to_bytes(2, 'little'), 64 * 32 * 3 // 2)):
        clip = tmp_path / 'clip.y4m'
        shader_warmup.write_clip(fmt, clip)
        _, _, body = clip.read_bytes().partition(b'\n')
        assert body == (b'FRAME\n' + sample * size) * 2


def test_the_above_peak_clip_is_at_the_top_of_the_video_range(tmp_path):
    """libplacebo's own passes above a PQ display's peak (gpu_prepare.ABOVE_PEAK_SOURCE): luma at 235 << 2 (PQ
    10 000 nits), chroma neutral; every other job's clip stays grey."""
    above = shader_warmup.PluginClass('', shader_warmup.ABOVE_PEAK, 64, 32, 10)
    for cls, luma in ((above, 940), (shader_warmup.PluginClass('', (), 64, 32, 10), 512),
                      (shader_warmup.PluginClass('dither', (8,), 64, 32, 10), 512)):
        clip = tmp_path / 'clip.y4m'
        shader_warmup.write_clip(cls, clip)
        _, _, body = clip.read_bytes().partition(b'\n')
        frame = luma.to_bytes(2, 'little') * (64 * 32) + (512).to_bytes(2, 'little') * (64 * 32 // 2)
        assert body == (b'FRAME\n' + frame) * 2
    assert above.stem(tmp_path) == 'picture-above-peak@64x32x10@16x16'


SD = VideoFormat(1920, 1080, 8, (2, 1))
JOB = (SD, (('fmt', 'yuv422p'),) + shader_warmup.SDR)
SDR_TARGET = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'light': 'display', 'min-luma': 0.203, 'max-luma': 203.0,
              'pixelformat': 'rgb10_a2'}


def test_jobs_name_what_is_compiled_into_the_hooks():
    hw = {'pixelformat': 'd3d11', 'hw-pixelformat': 'p010', 'gamma': 'pq', 'colormatrix': 'bt.2020-ncl',
          'chroma-location': 'unknown', 'max-luma': 1000.0, 'max-cll': 0.0, 'w': 3840}
    assert shader_warmup.source(hw) == (('fmt', 'p010'), ('colormatrix', 'bt.2020-ncl'), ('gamma', 'pq'),
                                        ('max-luma', 1000.0), ('max-cll', 0.0))
    # SDR luminance comes from the display, not the video
    assert shader_warmup.source({'pixelformat': 'yuv420p', 'gamma': 'bt.1886', 'max-luma': 203.0}) == (
        ('fmt', 'yuv420p'), ('gamma', 'bt.1886'))
    assert shader_warmup.source({}) is None and shader_warmup.target({}) is None
    assert shader_warmup.target(SDR_TARGET, 'vulkan') == (
        ('gamma', 'bt.1886'), ('primaries', 'bt.709'), ('light', 'display'), ('min-luma', 0.203), ('max-luma', 203.0),
        ('api', 'vulkan'))
    # Programs are per GPU API: Vulkan's are not Direct3D 11's, and an unknown API matches neither.
    assert shader_warmup.target(SDR_TARGET, 'vulkan') != shader_warmup.target(SDR_TARGET, 'd3d11')
    assert shader_warmup.target(SDR_TARGET)[-1] == ('api', 'unknown')
    hw_vulkan = {**hw, 'pixelformat': 'vulkan'}     # Vulkan Video frames: the same planes as d3d11va's
    assert shader_warmup.source(hw_vulkan) == shader_warmup.source(hw)
    # Dolby Vision is warmed as its base layer: mpv crashes on a clip tagged dolbyvision (no RPU)
    assert shader_warmup.source({**hw, 'colormatrix': 'dolbyvision'}) == shader_warmup.source(hw)
    assert all(len(job) == 2 and job[1][0][0] == 'fmt' for job in shader_warmup.PREWARM)


class FakeProcess(QObject):
    started = Signal()

    def processId(self):
        return 0


class FakeMpv(QObject):
    ready = Signal()
    event = Signal(dict)
    error = Signal(str)
    diagnostic = Signal(str)
    released = Signal()
    instances = []

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process, self.props, self.commands, self.args = FakeProcess(self), {}, [], None
        self.connected, self.closed = False, False
        FakeMpv.instances.append(self)

    def start(self, window_id, extra=(), web=True):
        self.window_id, self.args, self.web, self.connected = window_id, extra, web, True

    def set(self, key, value):
        self.props[key] = value

    def command(self, *args):
        self.commands.append(args)
        return len(self.commands)

    def close(self):
        """The blocking quit, which only stop() may use (the player closes)."""
        self.closed = self.waited = True
        self.released.emit()

    def quit_later(self):
        """Asked to quit; exits at once unless the test holds it (exit())."""
        self.closed = True
        if not getattr(self, 'hold', False):
            self.released.emit()

    def exit(self):
        self.released.emit()

    def answer(self, prop, data):
        """Answer the last query of prop as mpv would."""
        request = next(i + 1 for i in reversed(range(len(self.commands))) if self.commands[i] == ('get_property', prop))
        self.event.emit({'request_id': request, 'data': data})

    def rendered(self, descs, target=SDR_TARGET, context='winvk'):
        self.answer('current-gpu-context', context)
        self.answer('video-target-params', target)
        self.answer('vo-passes', {'fresh': [{'desc': d} for d in descs]})


@pytest.fixture
def warmup(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    FakeMpv.instances = []
    monkeypatch.setattr(shader_warmup.mpv_backend, 'MpvBackend', FakeMpv)
    monkeypatch.setattr(shader_warmup.RcaWarmup, '_identity', staticmethod(lambda: 'mpv-1'))
    monkeypatch.setattr(shader_warmup.RcaWarmup, 'WRITE_IN_THREAD', False)    # launches at once
    monkeypatch.setattr(shader_warmup.RcaWarmup, '_grain_after', staticmethod(lambda: False))
    made = []

    def make(host=None, **options):
        w = shader_warmup.RcaWarmup(host, cache=tmp_path / 'gpu', shaders=tmp_path / 'shaders', **options)
        w.results = []
        w.done.connect(lambda job, ok: w.results.append((job, ok)))
        made.append(w)
        return w
    yield make
    for w in made:
        w.stop()


def descs(fmt, tmp_path):
    text = rca.shader_file(fmt, 'detail', tmp_path / 'shaders').read_text(encoding='utf-8')
    return [line[len('//!DESC '):] for line in text.splitlines() if line.startswith('//!DESC RCA')]


def run_job(w, tmp_path):
    """Connect the current job's mpv and render all its RCA passes."""
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    w._poll()
    mpv.rendered(descs(w.current[0], tmp_path))
    QApplication.processEvents()
    return mpv


def test_a_job_warmed_for_one_film_serves_another_with_other_mastering_metadata(warmup, tmp_path):
    """The programs follow the format and the transfer, not the mastering metadata nor the chroma siting
    (gpu_prepare.SOURCES): the record leaves those out, so an HDR10 job prepared once counts as warm for
    every HDR10 film; the warm-up's clip still carries them."""
    hdr = lambda **meta: (SD, shader_warmup.source({'pixelformat': 'p010', 'colormatrix': 'bt.2020-ncl',  # noqa: E731
                                                    'colorlevels': 'limited', 'primaries': 'bt.2020', 'gamma': 'pq',
                                                    'light': 'display', **meta}))
    prepared = hdr(**{'chroma-location': 'uhd', 'min-luma': 0.005, 'max-luma': 1000.0, 'max-cll': 1000,
                      'max-fall': 400})
    film = hdr(**{'chroma-location': 'mpeg2/4/h264', 'max-luma': 4000.0, 'max-cll': 1200, 'max-fall': 250})
    assert prepared != film
    w = warmup()
    w.request(prepared, prewarm=())
    assert any('max_cll=1000' in arg and 'chroma-location=uhd' in arg for arg in FakeMpv.instances[0].args)
    run_job(w, tmp_path)
    assert w.results == [(prepared, True)]
    again = warmup()
    assert again.is_warm(film) and again.ready(film)
    assert not again.is_warm(hdr(gamma='hlg'))               # another transfer: other programs
    assert not again.is_warm(hdr(pixelformat='yuv420p10'))   # another format


def test_the_warm_up_compiles_the_wanted_job_first_and_remembers_it(warmup, tmp_path):
    w = warmup()
    w.request(JOB)
    assert w.busy and w.current == JOB and w.queue == list(shader_warmup.PREWARM)
    mpv = FakeMpv.instances[0]
    # Never shown, muted, no network; the clip becomes the video's upload format and colours
    assert not w.widget.isVisible() and '--force-render=yes' in mpv.args and mpv.web is False
    assert ('--vf=format=fmt=yuv422p:colormatrix=bt.709:colorlevels=limited:primaries=bt.709:gamma=bt.1886:'
            'light=display:chroma-location=mpeg2/4/h264') in mpv.args and '--hwdec=no' in mpv.args
    mpv.ready.emit()
    assert mpv.props['glsl-shaders'][0].endswith('.glsl') and mpv.commands[0][0] == 'loadfile'
    clip = Path(mpv.commands[0][1])
    assert clip.is_file()
    w._poll()
    mpv.rendered(descs(SD, tmp_path)[:3])           # some passes still compiling
    assert w.current == JOB and not w.results
    w._poll()
    mpv.rendered(descs(SD, tmp_path) + ['scale'])
    assert w.results == [(JOB, True)] and mpv.closed and not clip.exists() and w.ready(JOB)
    QApplication.processEvents()
    # The next job gets an mpv of its own
    assert w.current == shader_warmup.PREWARM[0] and len(FakeMpv.instances) == 2
    for _ in shader_warmup.PREWARM:
        run_job(w, tmp_path)
    assert [ok for _, ok in w.results] == [True] * 5 and not w.busy
    # Recorded for the target it was rendered for, which is all a new session knows at first
    again = warmup()
    assert again.is_warm(JOB)
    again.target = shader_warmup.target(SDR_TARGET, 'vulkan')
    assert again.is_warm(JOB)
    again.target = shader_warmup.target(SDR_TARGET, 'd3d11')
    assert not again.is_warm(JOB)                                  # another GPU API: compiled again
    again.target = shader_warmup.target({**SDR_TARGET, 'gamma': 'pq', 'max-luma': 1000.0}, 'vulkan')
    assert not again.is_warm(JOB) and not again.ready(JOB)      # another display: compiled again
    # Another mpv build starts over
    state = json.loads(w.state_file.read_text(encoding='utf-8'))
    w.state_file.write_text(json.dumps({**state, 'mpv': 'mpv-2'}), encoding='utf-8')
    assert not warmup().is_warm(JOB)


def test_the_warm_records_identity_names_the_mpv_and_the_players_program_options(tmp_path, monkeypatch):
    """A player whose programs compile with other options for the same mpv (shader_warmup.PROGRAMS) starts over:
    the record of an older player does not count its jobs as warm."""
    mpv = tmp_path / 'mpv.exe'
    mpv.write_bytes(b'MZ')
    monkeypatch.setattr(shader_warmup, 'executable', lambda name: str(mpv))
    identity = shader_warmup.RcaWarmup._identity()
    stat = mpv.stat()
    assert identity == f'{stat.st_size}-{stat.st_mtime_ns}-p{shader_warmup.PROGRAMS}'
    monkeypatch.setattr(shader_warmup, 'PROGRAMS', shader_warmup.PROGRAMS + 1)
    assert shader_warmup.RcaWarmup._identity() != identity


def test_a_direct3d_11_job_is_warm_only_for_the_shader_compiler_that_compiled_it(warmup, tmp_path, monkeypatch):
    """libplacebo keys each Direct3D 11 program by the shader compiler's version (gpu_api.shader_compiler): after
    a Windows update that replaces it, a job warmed on Direct3D 11 is warmed again; on Vulkan it stays warm. A
    record written before the compiler was named never counts on Direct3D 11 (compiled_for)."""
    d3d11, vulkan = shader_warmup.target(SDR_TARGET, 'd3d11'), shader_warmup.target(SDR_TARGET, 'vulkan')
    assert shader_warmup.compiled_for(d3d11, '10.0.1.1') == d3d11 + (('compiler', '10.0.1.1'),)
    assert shader_warmup.compiled_for(d3d11, '') == d3d11 + (('compiler', 'unknown'),)
    assert shader_warmup.compiled_for(vulkan, '10.0.1.1') == vulkan
    assert shader_warmup.compiled_for(None, '10.0.1.1') is None
    monkeypatch.setattr(shader_warmup.gpu_api, 'shader_compiler', lambda path=None: '10.0.1.1')
    for target, context in ((d3d11, 'd3d11'), (vulkan, 'winvk')):
        w = warmup()
        w.target = target
        w.request(JOB)
        mpv = FakeMpv.instances[-1]
        mpv.ready.emit()
        w._poll()
        mpv.rendered(descs(SD, tmp_path), context=context)
        QApplication.processEvents()
        w.stop()
        assert w.is_warm(JOB), context
    again = warmup()
    for target in (d3d11, vulkan):
        again.target = target
        assert again.is_warm(JOB)
    monkeypatch.setattr(shader_warmup.gpu_api, 'shader_compiler', lambda path=None: '10.0.1.2')
    updated = warmup()
    updated.target = vulkan
    assert updated.is_warm(JOB)
    updated.target = d3d11
    assert not updated.is_warm(JOB) and not updated.ready(JOB)
    # a record written before the compiler was named: the same compiler, never warm on Direct3D 11
    monkeypatch.setattr(shader_warmup.gpu_api, 'shader_compiler', lambda path=None: '10.0.1.1')
    state = json.loads(again.state_file.read_text(encoding='utf-8'))
    assert sum(',compiler=10.0.1.1' in job for job in state['jobs']) == 1
    state['jobs'] = [job.replace(',compiler=10.0.1.1', '') for job in state['jobs']]
    again.state_file.write_text(json.dumps(state), encoding='utf-8')
    old = warmup()
    old.target = d3d11
    assert not old.is_warm(JOB)
    old.target = vulkan
    assert old.is_warm(JOB)


def test_the_warm_up_renders_beneath_the_players_picture(warmup):
    from conftest import background_window
    host = QWidget()
    background_window(host)
    host.resize(320, 180)
    host.show()
    try:
        w = warmup(host)
        w.request(JOB)
        assert w.widget.parentWidget() is host and not w.widget.isWindow() and w.widget.width() == 16
        w.stop()
        assert w.widget is None
    finally:
        host.close()


def test_a_job_that_cannot_be_warmed_stops_the_wait(warmup, tmp_path):
    w = warmup()
    first, second = shader_warmup.PREWARM[:2]
    w.request()
    assert w.current == first
    FakeMpv.instances[-1].ready.emit()
    w._diagnostic('[vo/gpu-next/libplacebo] Failed compiling shader')
    assert w.results == [(first, False)] and w.ready(first) and not w.is_warm(first)
    QApplication.processEvents()
    assert w.current == second
    # A timeout gives up on the job too
    FakeMpv.instances[-1].ready.emit()
    w.started -= shader_warmup.TIMEOUT + 1
    w._poll()
    assert w.results[-1] == (second, False)
    QApplication.processEvents()
    # mpv failing to run gives up on everything left
    FakeMpv.instances[-1].error.emit('mpv exited')
    assert [ok for _, ok in w.results] == [False] * 4 and not w.busy and w.queue == []
    assert all(w.ready(job) for job in shader_warmup.PREWARM)
    w.request()
    assert not w.busy


def test_each_process_plays_a_clip_of_its_own(warmup, tmp_path):
    """The same job in two processes (a second window, tests on parallel workers) does not share a clip: one's
    end removed the clip the other's mpv was opening, and that job waited for its timeout."""
    w = warmup()
    w.request(JOB)
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    clip = Path(mpv.commands[0][1])
    assert clip.name.endswith(f'.p{os.getpid()}.y4m') and clip.is_file(), clip.name
    assert shader_warmup.PROCESS_TAG == f'.p{os.getpid()}'


@pytest.mark.parametrize('error,why', [
    ('loading failed', shader_warmup.NO_FILE),                      # the clip is gone (mpv 0.41's event)
    ('unrecognized file format', shader_warmup.NO_FILE),            # the clip cannot be read
    ('video output initialization failed', shader_warmup.NO_OUTPUT),
    ('no audio or video data played', shader_warmup.NOT_PLAYED),    # a decoder or filter failed
    (None, shader_warmup.NOT_PLAYED)])
def test_a_clip_mpv_cannot_play_ends_the_job_at_once(warmup, tmp_path, error, why):
    """mpv ended the clip with an error: the job ends now, not after TIMEOUT, not warmed, with the reason mpv's
    error gives (the player compiles it); the next job goes on."""
    w = warmup()
    reasons = []
    w.done.connect(lambda job, ok, reason: reasons.append((reason, w.failure)))
    w.request(JOB)
    mpv = FakeMpv.instances[-1]
    mpv.ready.emit()
    clip = Path(mpv.commands[0][1])
    mpv.event.emit({'event': 'end-file', 'reason': 'error', **({'file_error': error} if error else {})})
    assert w.results == [(JOB, False)] and not w.is_warm(JOB) and mpv.closed
    assert reasons == [(why, f'mpv could not play {clip.name}: {error or "error"}')]
    QApplication.processEvents()
    assert w.current == shader_warmup.PREWARM[0]
    # an end of another kind is no failure of the job
    FakeMpv.instances[-1].ready.emit()
    FakeMpv.instances[-1].event.emit({'event': 'end-file', 'reason': 'stop'})
    assert w.current == shader_warmup.PREWARM[0] and len(w.results) == 1


def test_every_reason_a_job_ends_with_has_its_words_in_the_picture():
    """Each reason a job ends not warmed has its text after "background preparation failed:" (player_picture);
    OTHER_TARGET is only an ahead job's, which no picture waits for."""
    from luxacris.player_picture import WARM_FAILURES
    reasons = {shader_warmup.SHADER, shader_warmup.TIMED_OUT, shader_warmup.NO_MPV, shader_warmup.NO_FILE,
               shader_warmup.NO_PASSES, shader_warmup.NO_OUTPUT, shader_warmup.NOT_PLAYED}
    assert set(WARM_FAILURES) == reasons and set(shader_warmup.END_FILE_ERRORS.values()) <= reasons
    assert WARM_FAILURES[shader_warmup.NO_OUTPUT] == 'its video output could not start'
    assert WARM_FAILURES[shader_warmup.NOT_PLAYED] == 'its mpv played nothing'


def test_stale_clips_are_removed_once_per_process(tmp_path, monkeypatch):
    """A clip older than STALE_CLIP_S belongs to no running job (a crashed process left it): the first job of a
    process removes such clips from its folder; newer ones stay (another process's job may be playing them)."""
    folder = tmp_path / 'warmup'
    folder.mkdir()
    old, new = folder / 'rca-a.p1.y4m', folder / 'rca-b.p2.y4m'
    for clip in (old, new):
        clip.write_bytes(b'YUV4MPEG2')
    stale = time.time() - shader_warmup.STALE_CLIP_S - 60
    os.utime(old, (stale, stale))
    monkeypatch.setattr(shader_warmup, '_SWEPT', set())
    shader_warmup.drop_stale_clips(folder)
    assert not old.exists() and new.exists()
    os.utime(new, (stale, stale))
    shader_warmup.drop_stale_clips(folder)          # once per process and folder
    assert new.exists()


def test_an_mpv_that_crashes_on_a_job_fails_only_that_job(warmup, tmp_path):
    """A warm-up mpv that played its clip and then exited crashed on that job (as mpv did for a
    Dolby Vision source): the queue goes on. CRASHES in a row stop the session's warm-up."""
    w = warmup()
    first, second, third, fourth = shader_warmup.PREWARM
    w.request(prewarm=shader_warmup.PREWARM + (JOB,))
    FakeMpv.instances[-1].ready.emit()
    FakeMpv.instances[-1].error.emit('mpv exited (-1073741819). Restart the player.')
    assert w.results == [(first, False)] and w.ready(first) and not w.is_warm(first)
    QApplication.processEvents()
    assert w.current == second
    run_job(w, tmp_path)                    # a job that works resets the count
    QApplication.processEvents()
    assert w.results[-1] == (second, True) and w.current == third
    FakeMpv.instances[-1].ready.emit()
    FakeMpv.instances[-1].error.emit('mpv exited (-1073741819). Restart the player.')
    QApplication.processEvents()
    assert w.results[-1] == (third, False) and w.current == fourth
    FakeMpv.instances[-1].ready.emit()
    FakeMpv.instances[-1].error.emit('mpv exited (-1073741819). Restart the player.')
    # the second crash in a row gives up on what is left too
    assert w.results == [(first, False), (second, True), (third, False), (fourth, False), (JOB, False)]
    assert not w.busy and w.queue == []
    assert shader_warmup.CRASHES == 2


def test_a_warm_job_is_not_warmed_again(warmup, tmp_path):
    w = warmup()
    w.request(shader_warmup.PREWARM[0])
    run_job(w, tmp_path)
    w.stop()
    again = warmup()
    again.request(shader_warmup.PREWARM[0])
    assert again.current == shader_warmup.PREWARM[1]


def test_the_warm_up_gets_the_players_output_options(warmup):
    """The player's HDR mode, peak and gamut shape the target compiled into the
    programs; the clip conversion stays last."""
    w = warmup(arguments=lambda: ['--target-trc=pq', '--target-prim=bt.2020'])
    w.request(JOB)
    args = list(FakeMpv.instances[-1].args)
    assert args.index('--target-trc=pq') < args.index('--target-prim=bt.2020') < len(args) - 1
    assert args[-1].startswith('--vf=format=fmt=yuv422p:')


def test_a_job_is_tried_again_for_another_target(warmup, tmp_path):
    """A new HDR mode or monitor is another target: what was cached, or failed,
    for the old one does not end the player's wait for the new one."""
    w = warmup()
    hdr = shader_warmup.target({**SDR_TARGET, 'gamma': 'pq', 'max-luma': 1000.0}, 'vulkan')
    w.target = shader_warmup.target(SDR_TARGET, 'vulkan')
    w.request(JOB)
    run_job(w, tmp_path)                    # rendered for SDR_TARGET on Vulkan
    w.stop()
    assert w.ready(JOB) and w.is_warm(JOB)
    w.target = shader_warmup.target(SDR_TARGET, 'd3d11')    # the Direct3D 11 fallback: compiled again
    assert not w.ready(JOB) and not w.is_warm(JOB)
    w.target = hdr
    assert not w.ready(JOB)
    w.request(JOB)
    assert w.current == JOB
    FakeMpv.instances[-1].ready.emit()
    w._diagnostic('[vo/gpu-next/libplacebo] Failed compiling shader')
    assert w.results[-1] == (JOB, False) and w.ready(JOB) and not w.is_warm(JOB)
    w.target = shader_warmup.target(SDR_TARGET, 'vulkan')
    assert w.is_warm(JOB)


def test_the_warm_up_waits_while_the_picture_is_hidden(warmup):
    """A hidden window may get no monitor, hence another target: the warm-up
    only runs while the player's surface shows (the Local Player hides it on its
    home page) and picks the job up again when it shows."""
    from conftest import background_window
    host = QWidget()
    background_window(host)
    host.resize(320, 180)
    try:
        w = warmup(host)
        w.request(JOB)
        assert not w.busy and w.queue[0] == JOB and not FakeMpv.instances
        host.show()
        QApplication.processEvents()
        assert w.current == JOB and w.widget.parentWidget() is host
        mpv = FakeMpv.instances[-1]
        mpv.hold = True                         # still quitting when the surface shows again
        host.hide()
        assert not w.busy and mpv.closed and w.widget is None and w.queue[0] == JOB and not w.results
        host.show()
        QApplication.processEvents()
        assert w.current == JOB and len(FakeMpv.instances) == 2
        mpv.exit()                              # its exit leaves the relaunched job's clip alone
        assert w.clip.is_file()
    finally:
        host.close()


def test_a_finished_jobs_mpv_quits_without_blocking_the_player(warmup, tmp_path):
    """Ending a job never waits on the GUI thread for mpv to exit (its renderer's
    teardown took 0.1-0.2 s per job, a stall the player's keys and controls
    felt): the mpv quits in the background, its window and clip go once it has
    exited, and what it still sends never reaches the next job. Only stop()
    (the player closing) waits."""
    from conftest import background_window
    host = QWidget()
    background_window(host)
    host.resize(320, 180)
    host.show()
    try:
        w = warmup(host)
        first, second = shader_warmup.PREWARM[:2]
        w.request(first)
        old, widget = FakeMpv.instances[-1], w.widget
        old.hold = True                                     # still tearing down
        run_job(w, tmp_path)
        clip = Path(old.commands[0][1])
        assert w.results == [(first, True)] and old.closed and not getattr(old, 'waited', False)
        assert clip.is_file() and not widget.isHidden()     # mpv still has them
        QApplication.processEvents()
        assert w.current == second and FakeMpv.instances[-1] is not old
        # A late reply of the old mpv (same request ids, same pass names) is not the new job's
        new = FakeMpv.instances[-1]
        new.ready.emit()
        w._poll()
        old.event.emit({'request_id': 2, 'data': {'fresh': [{'desc': d} for d in descs(second[0], tmp_path)]}})
        old.diagnostic.emit('[vo/gpu-next/libplacebo] Failed compiling shader')
        assert w.current == second and len(w.results) == 1
        old.exit()
        assert not clip.exists() and widget.isHidden() and not w.retiring
        # Closing the player waits for every warm-up mpv, also one still quitting
        new.hold = True
        new.rendered(descs(second[0], tmp_path))
        assert w.retiring
        w.stop()
        assert new.waited and not w.retiring
    finally:
        host.close()


def test_the_clip_is_written_beside_the_gui_thread(warmup, tmp_path, monkeypatch):
    """The clip (50 MB for a 4K 10-bit class) is written on a worker thread;
    mpv starts once it is there. A job dropped meanwhile (the surface hid)
    starts nothing and leaves no clip."""
    from conftest import background_window
    import threading
    monkeypatch.setattr(shader_warmup.RcaWarmup, 'WRITE_IN_THREAD', True)
    gate, written, write = threading.Event(), threading.Event(), shader_warmup.write_clip

    def gated(fmt, path):
        if fmt != SD:
            gate.wait(10)
        write(fmt, path)
        if fmt != SD:
            written.set()
    monkeypatch.setattr(shader_warmup, 'write_clip', gated)
    host = QWidget()
    background_window(host)
    host.resize(320, 180)
    host.show()
    try:
        w = warmup(host)
        w.request(JOB)
        clip = w.clip
        assert w.current == JOB and not FakeMpv.instances        # nothing waits for the write
        deadline = time.monotonic() + 10
        while not FakeMpv.instances and time.monotonic() < deadline:
            QApplication.processEvents()
        assert FakeMpv.instances and w.backend is FakeMpv.instances[-1]
        assert clip.stat().st_size > 2 * SD.width * SD.height * 2    # two whole 4:2:2 frames
        run_job(w, tmp_path)
        assert w.results == [(JOB, True)] and w.current == shader_warmup.PREWARM[0]
        # The next job is dropped while its clip is written
        dropped, count = w.clip, len(FakeMpv.instances)
        assert count == 1
        host.hide()
        gate.set()                                                   # its write ends now
        assert written.wait(10) and dropped.exists()
        deadline = time.monotonic() + 10
        while dropped.exists() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        assert not dropped.exists() and len(FakeMpv.instances) == count and not w.busy
    finally:
        host.close()


def test_a_helper_mpv_quits_in_the_background(monkeypatch):
    """MpvBackend.quit_later returns at once; released follows the exit, and an
    mpv that does not quit is killed."""
    import sys
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    quiet = Path(sys.executable).with_name('pythonw.exe')      # no console window
    program = str(quiet if quiet.is_file() else sys.executable)
    backend = MpvBackend()
    released = []
    backend.released.connect(lambda: released.append(time.monotonic()))
    backend.process.start(program, ['-c', 'import time; time.sleep(30)'])
    assert backend.process.waitForStarted(5000)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    sent = []
    monkeypatch.setattr(backend, 'command', lambda *args: sent.append(args))
    start = time.monotonic()
    backend.quit_later(kill_ms=300)
    assert time.monotonic() - start < limit(0.1, 0.2) and sent == [('quit',)] and not released   # before the kill
    assert backend.process.state() != backend.process.ProcessState.NotRunning
    while not released and time.monotonic() - start < 5:     # it ignores quit: killed
        app.processEvents()
        time.sleep(0.01)
    assert released and 0.25 < released[0] - start < 3
    assert backend.process.state() == backend.process.ProcessState.NotRunning
    backend.quit_later()                        # already gone: released again, nothing blocks
    while len(released) < 2 and time.monotonic() - start < 5:
        app.processEvents()
    assert len(released) == 2


def test_both_apps_keep_each_others_record(warmup, tmp_path, monkeypatch):
    """The YouTube player and the Local Player share the cache and its record:
    one's write keeps what the other recorded, through a temp file of its own,
    and a write the other blocks is skipped."""
    youtube, local = warmup(), warmup()         # both read the record before either wrote
    first, second, third = shader_warmup.PREWARM[:3]
    youtube.request(first)
    run_job(youtube, tmp_path)
    youtube.stop()
    local.request(second)
    run_job(local, tmp_path)
    local.stop()
    again = warmup()
    assert again.is_warm(first) and again.is_warm(second)
    assert [f.name for f in (tmp_path / 'gpu').iterdir()] == ['luxacris-rca-warm.json']

    def busy(*_):
        raise PermissionError('used by another process')
    monkeypatch.setattr(shader_warmup.os, 'replace', busy)
    again.request(third)
    run_job(again, tmp_path)
    assert again.results[0] == (third, True) and again.is_warm(third)
    assert [f.name for f in (tmp_path / 'gpu').iterdir()] == ['luxacris-rca-warm.json']


class FakeWarmup:
    def __init__(self):
        self.warm, self.requested, self.target = False, [], None
        self.done = types.SimpleNamespace(connect=lambda slot: None)

    def ready(self, job):
        return self.warm

    def request(self, job=None, prewarm=None, behind=False):
        self.requested.append(job)

    def yield_to_playback(self):
        return []

    def retarget_renderer(self, api):
        pass

    def drop_ahead(self):
        self.dropped = getattr(self, 'dropped', 0) + 1

    def stop(self):
        pass


@pytest.fixture
def player(tmp_path, monkeypatch):
    """A player whose mpv is faked, with a fake warm-up; props are what it sets."""
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_, **__: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    window.props, window.sets = {}, []
    monkeypatch.setattr(window.backend, 'set', lambda k, v: (window.props.__setitem__(k, v), window.sets.append(k)))
    window.rca_warmup = FakeWarmup()
    window.DEBAND_REQUEST_MS = 0        # tests settle it with processEvents
    yield window
    window.close()


def test_auto_artifact_removal_waits_for_the_warm_up(player):
    from test_auto_choices import H264, change, playing, rca_shaders
    window, warm = player, player.rca_warmup
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    assert window.rca_choice.preset == 'detail' and rca_shaders(window) == []
    assert window.artifact_status.startswith(
        'Artifact removal off · auto · Restore detail-preserving once it is prepared for this GPU (one time)')
    job = (VideoFormat(1920, 1080, 8), (('fmt', 'yuv420p'), ('gamma', 'pq')))
    assert warm.requested[-1] == job
    # Another job finishing changes nothing; this one applies RCA
    window.sets.clear()
    window._rca_warmed((VideoFormat(3840, 2160, 8), job[1]), True)
    assert window.sets == []
    warm.warm = True
    window._rca_warmed(job, True)
    assert rca_shaders(window)[0].startswith('rca-1280x720-8bit-')
    assert window.artifact_status.startswith('Restore detail-preserving · auto · ')
    # A preset the user chose applies at once, compiling in the player if need be
    warm.warm = False
    window.restorer.setCurrentText('Restore · compressed video')
    assert 'compressed' in rca_shaders(window)[0]


def test_the_output_target_can_end_the_wait(player):
    """The programs may already be cached for the player's display, which mpv
    reports once the first frame is rendered."""
    from test_auto_choices import H264, change, playing, rca_shaders
    window, warm = player, player.rca_warmup
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    assert rca_shaders(window) == []
    change(window, 'video-target-params', SDR_TARGET)
    assert warm.target == shader_warmup.target(SDR_TARGET) and rca_shaders(window) == []
    warm.warm = True
    change(window, 'video-target-params', {**SDR_TARGET, 'max-luma': 250.0})
    assert rca_shaders(window)[0].startswith('rca-1280x720-8bit-')


def rca_running(window):
    """Auto artifact removal applied, its programs cached for the first target."""
    from test_auto_choices import H264, change, playing, rca_shaders
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    window.rca_warmup.warm = True
    change(window, 'video-target-params', SDR_TARGET)
    assert rca_shaders(window)


def test_auto_artifact_removal_steps_aside_for_an_output_switch(player):
    """mpv compiles a new target's programs at its next frame and reports the
    target only after rendering it. So a switch the player makes (HDR mode,
    monitor) is announced first: Auto RCA steps aside until mpv reports another
    target, then waits for the warm-up of that target."""
    from test_auto_choices import change, rca_shaders
    window, warm = player, player.rca_warmup
    rca_running(window)
    # A target mpv changed by itself was rendered with RCA already: it stays.
    warm.warm = False
    change(window, 'video-target-params', {**SDR_TARGET, 'max-luma': 250.0})
    assert rca_shaders(window)
    window.rca_job_changing()
    assert rca_shaders(window) == [] and 'prepared for this GPU' in window.artifact_status
    change(window, 'video-target-params', {**SDR_TARGET, 'max-luma': 250.0, 'pixelformat': 'rgba16f'})
    assert rca_shaders(window) == [] and window._rca_hold is not None      # still the old target
    hdr = {**SDR_TARGET, 'gamma': 'pq', 'max-luma': 1000.0}
    warm.requested.clear()
    change(window, 'video-target-params', hdr)
    job = window._rca_job()
    assert window._rca_hold is None and rca_shaders(window) == [] and warm.requested[-1] == job
    assert warm.target == shader_warmup.target(hdr)
    warm.warm = True
    window._rca_warmed(job, True)
    assert rca_shaders(window)


def test_a_switch_that_keeps_the_target_brings_rca_back(player, monkeypatch):
    from luxacris.app import PlayerWindow
    from test_auto_choices import rca_shaders
    window, warm = player, player.rca_warmup
    monkeypatch.setattr(PlayerWindow, 'RCA_HOLD_MS', 20)
    rca_running(window)
    window.rca_job_changing()
    assert rca_shaders(window) == []
    end = time.monotonic() + 10           # a 20 ms hold; the deadline only matters on a loaded machine
    while not rca_shaders(window) and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert rca_shaders(window) and window._rca_hold is None
    # A changed job (the hooked planes' colours) waits only when it is not warm
    window.rca_job_changing(target=False)
    assert rca_shaders(window)
    warm.warm = False
    window.rca_job_changing(target=False)
    assert rca_shaders(window) == []
    # A preset the user chose applies at once
    window.restorer.setCurrentText('Restore · compressed video')
    window.rca_job_changing()
    assert 'compressed' in rca_shaders(window)[0] and window._rca_hold is None


def test_the_player_hands_its_output_options_to_the_warm_up(player, monkeypatch):
    made = []
    monkeypatch.setattr(shader_warmup, 'RcaWarmup', lambda host, **options: made.append((host, options)) or FakeWarmup())
    player.enable_rca_warmup(delay_ms=10 ** 6)
    (host, options), = made
    assert host is player.video and options['arguments']() == ['--hdr-peak-percentile=99.995']


@pytest.mark.integration
def test_a_dolby_vision_source_warms_without_crashing_mpv(tmp_path, monkeypatch):
    """The real warm-up of a Dolby Vision video's job (video-params of a profile 8.1 UHD on
    Vulkan Video). Tagged dolbyvision, the clip crashed mpv every time."""
    from conftest import background_window
    import luxacris.backend
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    params = {'pixelformat': 'vulkan', 'hw-pixelformat': 'p010', 'colormatrix': 'dolbyvision',
              'colorlevels': 'limited', 'primaries': 'bt.2020', 'gamma': 'pq', 'light': 'display',
              'chroma-location': 'uhd', 'max-luma': 4000.0, 'min-luma': 0.005, 'max-cll': 1000.0,
              'max-fall': 400.0}
    job = (rca.compile_class(VideoFormat(1920, 1080, 10)), shader_warmup.source(params))
    host = QWidget()
    background_window(host)
    host.resize(64, 64)
    host.show()
    w = shader_warmup.RcaWarmup(host, cache=tmp_path / 'gpu', shaders=tmp_path / 'shaders')
    results = []
    w.done.connect(lambda done, ok, why: results.append((done, ok, why)))
    try:
        w.request(job, prewarm=())
        end = time.monotonic() + shader_warmup.TIMEOUT
        while not results and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert results == [(job, True, '')]
    finally:
        w.stop()
        host.close()


@pytest.mark.integration
@pytest.mark.serial                     # times the first frame after the warm-up
def test_rca_warmup_serves_the_player(tmp_path, monkeypatch):
    """The real warm-up, in a private shader cache: Auto artifact removal plays
    without RCA while it compiles beneath the picture, then RCA runs at once; a
    later player of the same kind of video finds it cached and does not wait."""
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    import luxacris.backend
    from test_rca_player import encode_h264, make_clip
    app = QApplication.instance() or QApplication([])
    cache = tmp_path / 'gpu'
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', cache)
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    raw, clip = tmp_path / 'blocks.y4m', tmp_path / 'clip.mkv'
    make_clip(raw, 1280, 720, 8, frames=96)
    encode_h264(raw, clip, 40)          # a starved stream: Auto picks the compressed preset

    def wait(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        return condition()

    def play():
        settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
        settings.setValue('deband', False)      # Restore alone (Deband's own test below)
        settings.setValue('rescale', False)     # no Double jobs beside it (test_doubler_player.py)
        window = PlayerWindow(str(clip), settings=settings)
        window.responses = {}
        window.backend.event.connect(
            lambda m: window.responses.update({m['request_id']: m}) if 'request_id' in m else None)
        window.show()
        window.enable_rca_warmup(delay_ms=0)
        window.results = []
        window.rca_warmup.done.connect(lambda job, ok: window.results.append((job, ok)))
        assert wait(lambda: window.backend.connected, 20)
        window.backend.set('loop-file', 'inf')
        return window

    def rca_passes(window):
        r = window.backend.command('get_property', 'vo-passes')
        wait(lambda: r in window.responses, 5)
        fresh = (window.responses.get(r, {}).get('data') or {}).get('fresh', [])
        return {p['desc'] for p in fresh if p['desc'].startswith('RCA')}

    window = play()
    try:
        assert wait(lambda: window.rca_choice.preset is not None and window.rca_warmup.busy, 30), window.artifact_status
        warm = window.rca_warmup
        job = window._rca_job()
        # GPU decoding (d3d11va, or d3d11va-copy on Vulkan) of plain HD H.264: what the launch warm-up prepares
        assert warm.current == job and job[1] == (('fmt', 'nv12'),) + shader_warmup.SDR, job
        assert 'prepared for this GPU' in window.artifact_status
        assert wait(lambda: warm.widget is not None, 30)     # once its clip is written
        assert warm.widget.parentWidget() is window.video and not warm.widget.isWindow()
        assert wait(lambda: window.results, shader_warmup.TIMEOUT), 'warm-up did not finish'
        assert window.results == [(job, True)] and warm.is_warm(job)
        start = time.monotonic()
        assert wait(lambda: len(rca_passes(window)) == 11, 30), window.artifact_status
        assert time.monotonic() - start < 5, 'RCA compiled in the player despite the warm-up'
        assert window.artifact_status.startswith('Restore ')
    finally:
        window.close()
        app.processEvents()
    window = play()
    try:
        start = time.monotonic()
        assert wait(lambda: len(rca_passes(window)) == 11, 30), window.artifact_status
        assert time.monotonic() - start < 8 and window.results == [] and not window.rca_warmup.busy
    finally:
        window.close()
        app.processEvents()


# ---------------------------------------------------------------- Deband
DEBAND = (shader_warmup.DebandClass(1280, 720, 8, (2, 2), 'quality'), (('fmt', 'yuv420p'),) + shader_warmup.SDR)


def deband_descs(cls, tmp_path):
    text = pmp_deband.shader_file(cls.format, cls.preset, tmp_path / 'shaders').read_text(encoding='utf-8')
    return [line[len('//!DESC '):] for line in text.splitlines() if line.startswith('//!DESC ' + pmp_deband.PASS_PREFIX)]


def debander_label(value):
    from luxacris.config import DEBANDERS
    return next(label for label, v in DEBANDERS.items() if v == value)


def test_deband_jobs_are_one_per_compile_class(tmp_path, monkeypatch):
    """Deband's passes read the picture's size at run time, so a job is a compile class (every size up to
    4096x2304 is 1920x1080's), a bit depth, a chroma layout and a preset; its shader is the player's file
    for the class's size, named before it is written."""
    fmt = pmp_deband.video_format({'w': 1280, 'h': 720, 'pixelformat': 'nv12'})
    cls = shader_warmup.deband_class(fmt, 'compressed')
    assert cls == shader_warmup.DebandClass(1920, 1080, 8, (2, 2), 'compressed')
    assert cls.format == pmp_deband.compile_class(fmt) == pmp_deband.VideoFormat(1920, 1080, 8, (2, 2))
    for size in ((1920, 1080), (3840, 2160), (3840, 1600), (4096, 2304), (641, 359)):
        assert shader_warmup.deband_class(pmp_deband.VideoFormat(*size, 8, (2, 2)), 'compressed') == cls, size
    others = [shader_warmup.deband_class(pmp_deband.VideoFormat(1280, 720, bits, sub), preset)
              for bits, sub, preset in ((10, (2, 2), 'compressed'), (8, (2, 1), 'compressed'), (8, (2, 2), 'quality'))]
    assert len({cls, *others}) == 4
    large = shader_warmup.deband_class(pmp_deband.VideoFormat(7680, 4320, 8, (2, 2)), 'compressed')
    assert large == shader_warmup.DebandClass(7680, 4320, 8, (2, 2), 'compressed')
    assert shader_warmup.deband_class(fmt, None) is None
    unsupported = pmp_deband.video_format({'w': 64, 'h': 64, 'pixelformat': 'gbrp'})
    assert shader_warmup.deband_class(unsupported, 'quality') is None
    path = pmp_deband.shader_path(fmt, 'compressed', tmp_path)
    assert not path.exists()
    assert pmp_deband.shader_file(fmt, 'compressed', tmp_path) == path and path.is_file()
    assert pmp_deband.shader_path(fmt, 'quality', tmp_path) != path
    # After launch: SDR 8 and 10 bit (every size of the class), the presets asked for, Deband alone
    jobs = shader_warmup.deband_prewarm()
    assert len(jobs) == 4 and jobs[0] == (shader_warmup.DebandClass(1920, 1080, 8, (2, 2), 'quality'),
                                          (('fmt', 'nv12'),) + shader_warmup.SDR)
    assert {cls.preset for cls, _ in jobs} == set(pmp_deband.PRESETS) and all(cls.restore is None for cls, _ in jobs)
    assert [cls.preset for cls, _ in shader_warmup.deband_prewarm(('compressed',))] == ['compressed'] * 2
    assert [(cls.width, cls.height, cls.bits) for cls, _ in jobs] == [(1920, 1080, 8)] * 2 + [(1920, 1080, 10)] * 2
    # With Restore on: the same jobs, each after Restore's compile class (the matrix-core one if asked)
    for mma in (False, True):
        paired = shader_warmup.deband_prewarm(restore_mma=mma)
        assert [(c.width, c.height, c.bits, c.preset, src) for c, src in paired] == \
            [(c.width, c.height, c.bits, c.preset, src) for c, src in jobs]
        assert all(c.restore == rca.compile_class(VideoFormat(c.width, c.height, c.bits), mma=mma) for c, _ in paired)
    # Sizes of one class are one job, alone and after Restore; a size beyond the class is its own
    monkeypatch.setattr(shader_warmup, 'DEBAND_SIZES', ((1920, 1080, 8), (3840, 2160, 8), (1280, 720, 8), (7680, 4320, 8)))
    for mma in (None, False):
        assert [(c.width, c.height) for c, _ in shader_warmup.deband_prewarm(('quality',), mma)] == [(1920, 1080),
                                                                                                    (7680, 4320)]


def test_the_warm_up_compiles_a_deband_job(warmup, tmp_path):
    w = warmup()
    cls = DEBAND[0]
    w.request(DEBAND, prewarm=())
    mpv = FakeMpv.instances[0]
    assert ('--vf=format=fmt=yuv420p:colormatrix=bt.709:colorlevels=limited:primaries=bt.709:gamma=bt.1886:'
            'light=display:chroma-location=mpeg2/4/h264') in mpv.args
    mpv.ready.emit()
    shader = Path(mpv.props['glsl-shaders'][0])
    assert shader == pmp_deband.shader_path(cls.format, cls.preset, tmp_path / 'shaders') and shader.is_file()
    clip = Path(mpv.commands[0][1])
    assert clip.read_bytes().startswith(b'YUV4MPEG2 W1280 H720 ')   # the shader's own size
    names = deband_descs(cls, tmp_path)
    assert len(names) > 1 and w.expected == set(names)
    w._poll()
    mpv.rendered(names[:-1])                         # only part of its passes so far
    assert w.current == DEBAND and not w.results
    w._poll()
    mpv.rendered(names + ['scale'])
    assert w.results == [(DEBAND, True)] and w.is_warm(DEBAND)
    assert warmup().is_warm(DEBAND)                 # recorded for the next session
    # Another preset or size is another job
    assert not w.is_warm((shader_warmup.DebandClass(1280, 720, 8, (2, 2), 'compressed'), DEBAND[1]))
    assert not w.is_warm((shader_warmup.DebandClass(1280, 718, 8, (2, 2), 'quality'), DEBAND[1]))


def test_a_deband_shader_is_written_beside_the_gui_thread(warmup, tmp_path):
    """A Deband shader that is not on disk yet (a launch job) is generated and written on the
    player's shader worker; the job starts once it is there."""
    class Worker:
        def __init__(self):
            self.jobs = []

        def submit(self, fn):
            self.jobs.append(fn)
    worker = Worker()
    w = warmup(executor=worker)
    cls = shader_warmup.DebandClass(1920, 1080, 10, (2, 2), 'compressed')
    job = (cls, (('fmt', 'p010'),) + shader_warmup.SDR)
    path = pmp_deband.shader_path(cls.format, cls.preset, tmp_path / 'shaders')
    w.request(job, prewarm=())
    assert w.current == job and len(worker.jobs) == 1 and not path.exists() and not FakeMpv.instances
    worker.jobs.pop()()
    QApplication.processEvents()
    assert path.is_file() and FakeMpv.instances and w.shader == path
    # Written already: no worker round trip
    w.stop()
    again = warmup(executor=worker)
    again.request(job, prewarm=())
    assert not worker.jobs and FakeMpv.instances[-1] is again.backend


def test_the_common_jobs_are_named_beside_the_gui_thread(warmup, tmp_path, monkeypatch):
    """With the player's shader worker, a common job's shader is named on the worker, not when the
    job is queued: naming needs the shader's text, 15-40 ms of Python per class and 1-1.4 s for the
    launch's common jobs on the GUI thread before (measured). A job found
    warm is dropped in its turn; the others run in the order they run without the worker."""
    class Worker:
        def __init__(self):
            self.jobs, self.running = [], False

        def submit(self, fn):
            self.jobs.append(fn)

        def run(self):
            self.running = True
            try:
                self.jobs.pop(0)()
            finally:
                self.running = False
            QApplication.processEvents()
    worker = Worker()
    where, real = [], rca.generate

    def generate(*args, **kwargs):
        where.append('worker' if worker.running else 'gui')
        return real(*args, **kwargs)
    monkeypatch.setattr(rca, 'generate', generate)
    common = list(shader_warmup.PREWARM)
    target = shader_warmup.target(SDR_TARGET, 'vulkan')
    helper = warmup()
    record = helper._record(common[1], target)      # common[1] was cached in an earlier session
    helper.stop()

    def ran(w, step):
        jobs = []
        while w.current is not None or w.queue:
            if w.current is None:
                step()
                continue
            jobs.append(w.current)
            run_job(w, tmp_path)
        return jobs
    w = warmup(executor=worker)
    w.target, w.warm = target, {record}
    where.clear()
    w.request(prewarm=common)
    assert not where and w.queue == common and w.current is None and len(worker.jobs) == 1
    jobs = ran(w, worker.run)
    assert where and 'gui' not in where
    w.stop()
    w.state_file.unlink()           # the same jobs again, without the worker
    plain = warmup()
    plain.target, plain.warm = target, {record}
    plain.request(prewarm=common)
    assert jobs == ran(plain, lambda: pytest.fail('nothing to wait for without a worker')) == [common[0], *common[2:]]


def gui_cycles():
    """The CPU cycles this thread has run (QueryThreadCycleTime): its own work, whatever the load."""
    import ctypes
    k32 = ctypes.WinDLL('kernel32')
    k32.GetCurrentThread.restype = ctypes.c_void_p
    k32.QueryThreadCycleTime.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
    cycles = ctypes.c_uint64()
    assert k32.QueryThreadCycleTime(k32.GetCurrentThread(), ctypes.byref(cycles))
    return cycles.value


def cycles_per_second():
    """This thread's cycles per second of running, from three 20 ms spins: the fastest, since a spin the
    thread is taken off counts fewer."""
    best = 0.0
    for _ in range(3):
        c0, t0 = gui_cycles(), time.perf_counter()
        while time.perf_counter() - t0 < 0.02:
            pass
        best = max(best, (gui_cycles() - c0) / (time.perf_counter() - t0))
    return best


# The GUI thread's longest own work between two heartbeats in the test below: 8 ms, above the most measured
# (about 3.3 ms, loaded) and below the least with the naming on the GUI thread (23 ms).
WORK_LIMIT = 0.008
NAMING_WAIT = 0.06       # each naming's wait on the worker in that test: about 12 beats of 5 ms


@pytest.mark.skipif(os.name != 'nt', reason='QueryThreadCycleTime is Windows')
def test_queueing_the_launchs_common_jobs_does_not_stall_the_player(warmup, monkeypatch):
    """Queueing the launch's common jobs (Restore's, and Deband's after Restore) with the player's
    shader worker: the GUI thread goes on while the worker names their shaders. The names found so
    far in the process are forgotten first, so other tests that named these shaders do not hide a
    stall. Every name is found off the GUI thread; each naming here first waits 60 ms on the worker,
    so a free GUI thread meets about a dozen beats of a 5 ms heartbeat while the worker names, and at
    least 3 are required (a GUI thread that waits for the worker has none); and the GUI thread's own
    work between two beats is counted in its CPU cycles, which load does not stretch. Measured
    alone and with every core busy: 0.6-0.7 ms alone and up to
    about 3.3 ms loaded; with the naming back on the GUI thread 23-25 ms and 38-51 ms. The clock's
    longest gap grows with the load whatever the GUI thread does (12-21 ms alone and up to 92 ms
    loaded; 23-103 ms with the naming on the GUI thread), so it is checked only with
    LUXACRIS_STRICT_TIMING=1."""
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from PySide6.QtCore import Qt, QTimer
    from luxacris import downscale
    monkeypatch.setattr(rca, '_DIGESTS', {})
    monkeypatch.setattr(pmp_deband, '_DIGESTS', {})
    monkeypatch.setattr(downscale, '_d0', {})
    app = QApplication.instance()
    pool = ThreadPoolExecutor(1, thread_name_prefix='luxacris-shaders')
    # A new pool starts its thread at the first submit, and the GUI thread waits until Windows runs it:
    # 136 ms at 32 busy processes, a thread start, not naming. It runs before the window.
    pool.submit(lambda: None).result()
    w = warmup(executor=pool)
    named_on, naming = [], []          # the threads that named, and when each name was being found
    name = w._name

    def timed_name(cls):
        named_on.append(threading.current_thread())
        start = time.perf_counter()
        try:
            time.sleep(NAMING_WAIT)     # a naming of a known length, whatever this machine's speed
            return name(cls)
        finally:
            naming.append((start, time.perf_counter()))
    monkeypatch.setattr(w, '_name', timed_name)
    w.target = shader_warmup.target(SDR_TARGET, 'vulkan')
    common = [*shader_warmup.rca_prewarm(), *shader_warmup.deband_prewarm(restore_mma=False)]
    ticks = [(time.perf_counter(), gui_cycles())]       # the clock, and the GUI thread's own CPU cycles
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.setInterval(5)
    timer.timeout.connect(lambda: ticks.append((time.perf_counter(), gui_cycles())))
    # The window ends where the first job starts (_prepare): what follows is the job itself, and the
    # fixture writes its clip on the GUI thread (WRITE_IN_THREAD off), which the player never does. Under
    # load that write and the launch were most of the gap (37-68 ms of it at 32 busy processes).
    prepare, prepared = w._prepare, []
    monkeypatch.setattr(w, '_prepare', lambda: (prepared.append((time.perf_counter(), gui_cycles())), prepare()))
    app.processEvents()         # what earlier tests left posted (their settings' writes, deletions) is theirs
    ticks[:] = [(time.perf_counter(), gui_cycles())]      # after the timer's set-up (PySide's first use of it: 15-24 ms)
    timer.start()
    try:
        app.processEvents()
        w.request(prewarm=common)
        end = time.perf_counter() + 30
        while w.current is None and time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.001)
        ticks.append(prepared[0] if prepared else (time.perf_counter(), gui_cycles()))
        ticks = [t for t in ticks if t[0] <= ticks[-1][0]]
        started = w.current
    finally:
        timer.stop()
        w.stop()
        pool.shutdown()
    assert started == common[0], 'the first job never started'
    assert named_on and threading.main_thread() not in named_on, 'a name was found on the GUI thread'
    beats = [clock for clock, _ in ticks[1:-1]]
    while_naming = sum(any(start < beat < end for start, end in naming) for beat in beats)
    assert while_naming >= 3, f'{while_naming} beats while the worker named: the GUI thread waited for it'
    gap = max(b[0] - a[0] for a, b in zip(ticks, ticks[1:]))
    work = max(b[1] - a[1] for a, b in zip(ticks, ticks[1:])) / cycles_per_second()
    assert work < WORK_LIMIT, f'the GUI thread worked {work * 1000:.1f} ms between two beats'
    if STRICT_TIMING:
        assert gap < 0.1, f'the GUI thread stalled {gap * 1000:.0f} ms'


def test_a_jobs_shaders_are_read_beside_the_gui_thread(warmup, tmp_path, monkeypatch):
    """A job's start (_prepare) reads its shaders for the passes it waits for, and writes its clip, on
    the clip writer's thread: reading a 4K 10-bit Restore shader (548 KB) took 8 ms on the GUI thread,
    measured with scripts/stallprobe.py. Checked by thread, and the GUI thread's part
    timed: 0.04-0.07 ms on a fast PC (the thread's start 0.2 ms), the limit is for a loaded machine. The writer thread's
    start is left out of the time: Thread.start waits until Windows runs the thread (up to 136 ms
    under load, measured)."""
    import threading
    monkeypatch.setattr(shader_warmup.RcaWarmup, 'WRITE_IN_THREAD', True)
    starts, start_thread = [], threading.Thread.start

    def timed_start(thread):
        t = time.perf_counter()
        start_thread(thread)
        starts.append(time.perf_counter() - t)
    monkeypatch.setattr(threading.Thread, 'start', timed_start)
    read_on, real = [], Path.read_text

    def read_text(self, *args, **kwargs):
        if self.suffix == '.glsl':
            read_on.append(threading.current_thread())
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read_text)
    w = warmup()
    job = (rca.compile_class(VideoFormat(3840, 2160, 10)), (('fmt', 'p010'),) + shader_warmup.SDR)
    w.stem(job[0])          # named before (a job a player waits for: the next test)
    start = time.perf_counter()
    w.request(job, prewarm=())
    spent = time.perf_counter() - start - sum(starts)
    assert w.current == job and not FakeMpv.instances and len(starts) == 1
    end = time.perf_counter() + 20
    while not FakeMpv.instances and time.perf_counter() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    assert FakeMpv.instances, 'the job never launched'
    assert read_on and threading.main_thread() not in read_on, 'a shader was read on the GUI thread'
    assert w.expected and all(name.startswith('RCA') for name in w.expected)
    assert w.clip.is_file() and w.shader.name.startswith('rca-3840x2160-10bit')
    assert spent < limit(0.02, 0.05), f'starting the job held the GUI thread {spent * 1000:.1f} ms'
    w.stop()


@pytest.mark.parametrize('where', ['shader', 'clip'])
def test_a_generator_failure_on_the_clip_thread_ends_the_job_and_says_why(warmup, monkeypatch, where):
    """Whatever a job's shader or clip raises on the writer thread is returned: the job ends not
    warmed (NO_FILE), the queue goes on, and the warm-up keeps what failed for the Playback log
    (before, only OSError and ValueError were; another exception ended the thread silently and left
    the job current)."""
    monkeypatch.setattr(shader_warmup.RcaWarmup, 'WRITE_IN_THREAD', True)

    def broken(*args):
        raise RuntimeError('generator broke')
    if where == 'shader':       # the pass names read from the shaders the job waits for
        monkeypatch.setattr(shader_warmup.RcaWarmup, '_expected', staticmethod(broken))
    else:
        monkeypatch.setattr(shader_warmup, 'write_clip', broken)
    w = warmup()
    why = []
    w.done.connect(lambda job, ok, reason: why.append(reason))
    job = (rca.compile_class(VideoFormat(1920, 1080, 10)), (('fmt', 'p010'),) + shader_warmup.SDR)
    w.stem(job[0])
    w.request(job, prewarm=())
    end = time.perf_counter() + 20
    while not why and time.perf_counter() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    assert why == [shader_warmup.NO_FILE] and w.results == [(job, False)]
    assert w.current is None and not FakeMpv.instances
    assert w.failure == 'RuntimeError: generator broke'
    w.stop()


def test_each_job_says_only_its_own_failure(warmup, monkeypatch):
    """A job whose clip cannot even be named (an OSError or ValueError finding its shader's name)
    ends NO_FILE with that failure; the next job starts with none, so it never says the earlier
    job's."""
    w = warmup()
    why = []
    w.done.connect(lambda job, ok, reason: why.append((reason, w.failure)))
    first = (rca.compile_class(VideoFormat(1920, 1080, 10)), (('fmt', 'p010'),) + shader_warmup.SDR)
    second = (rca.compile_class(VideoFormat(3840, 2160, 10)), (('fmt', 'p010'),) + shader_warmup.SDR)
    w.stem(first[0])
    w.stem(second[0])
    w.failure = 'RuntimeError: an earlier job'
    real = shader_warmup.RcaWarmup._stem

    def stem(self, cls):
        if cls == first[0] and self.current == first:
            raise OSError('no name')
        return real(self, cls)
    monkeypatch.setattr(shader_warmup.RcaWarmup, '_stem', stem)
    w.request(first, prewarm=())
    assert why == [(shader_warmup.NO_FILE, 'OSError: no name')]
    w.request(second, prewarm=())
    assert w.current == second and w.failure == ''
    w.stop()


def test_a_job_the_player_waits_for_is_named_without_its_text_after_a_launch(warmup, tmp_path, monkeypatch):
    """With the players' kept names (luxacris.shader_names), a job a player waits for is named without
    generating Restore's text on the GUI thread once any launch of this build has: 35 ms alone and up
    to about 200 ms at load for a 4K 10-bit class (measured with scripts/stallprobe.py)."""
    from test_shader_names import counting, kept, relaunch
    kept(monkeypatch)
    job = (rca.compile_class(VideoFormat(3840, 2160, 10)), (('fmt', 'p010'),) + shader_warmup.SDR)
    first = warmup()
    first.stem(job[0])          # an earlier launch named it
    first.stop()
    relaunch(monkeypatch)
    calls = counting(monkeypatch, rca)
    w = warmup()
    # Only the naming is timed (the job's launch and clip are not this test's): 1.2-1.3 ms on a fast
    # PC, the weights digest included; the limit leaves room for a loaded or slower machine
    start = time.perf_counter()
    w.stem(job[0])
    spent = time.perf_counter() - start
    w.request(job, prewarm=())
    assert w.current == job and job[0] in w._stems and not calls, 'Restore generated its text to name the job'
    # 100 ms strict (30 ms failed 1 of 24 runs with 24 pytest processes at once), else 200 ms
    assert spent < limit(0.1, 0.2), f'naming the job held the GUI thread {spent * 1000:.1f} ms'
    w.stop()


def test_a_job_waited_for_starts_while_the_worker_names_a_common_one(warmup, tmp_path):
    """A job a player waits for does not queue behind the worker naming a common job's shader
    (20-60 ms): it starts at once, and the common job runs after it, named."""
    class Worker:
        def __init__(self):
            self.jobs = []

        def submit(self, fn):
            self.jobs.append(fn)
    worker = Worker()
    w = warmup(executor=worker)
    common = list(shader_warmup.PREWARM)
    w.request(prewarm=common)
    assert w.naming == common[0][0] and w.current is None and len(worker.jobs) == 1
    w.request(JOB, prewarm=())
    assert w.current == JOB and w.queue[0] == common[0]
    worker.jobs.pop()()
    QApplication.processEvents()
    assert w.naming is None and w.current == JOB and common[0][0] in w._stems and not worker.jobs
    run_job(w, tmp_path)
    assert w.results == [(JOB, True)] and w.current == common[0]


def deband_shaders(window):
    return [Path(s).name for s in window.props['glsl-shaders'] if Path(s).name.startswith('pmp-')]


def test_auto_deband_waits_for_the_warm_up(player):
    from test_auto_choices import playing
    window, warm = player, player.rca_warmup
    window.artifacts.setChecked(False)
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    preset = window.deband_choice.preset
    name = {'quality': 'detail-preserving', 'compressed': 'compressed video'}[preset]
    assert preset and deband_shaders(window) == []
    assert window.deband_status.startswith(
        f'Debanding off · auto · Deband {name} once it is prepared for this GPU (one time) · ')
    assert window._deband_value() == 'Auto · preparing…'
    # the job of the video's compile class (1920x1080 stands for 1280x720 too)
    job = (shader_warmup.DebandClass(1920, 1080, 8, (2, 2), preset), (('fmt', 'yuv420p'), ('gamma', 'pq')))
    assert job not in warm.requested    # asked once Auto's preset settles
    QApplication.processEvents()
    assert warm.requested[-1] == job
    # Another job finishing changes nothing; this one applies Deband
    window.sets.clear()
    window._rca_warmed((shader_warmup.DebandClass(1920, 1080, 10, (2, 2), preset), job[1]), True)
    assert window.sets == []
    warm.warm = True
    window._rca_warmed(job, True)
    assert deband_shaders(window)[0].startswith(f'pmp-1280x720-8bit-22-{preset}-')
    assert window.deband_status.startswith(f'Deband {name} · auto · ')
    # A shader that runs keeps running when its programs are not recorded for a new target
    warm.warm = False
    window.apply_picture()
    assert deband_shaders(window)
    # A preset the user chose applies at once, compiling in the player if need be
    other = 'compressed' if preset == 'quality' else 'quality'
    window.debander.setCurrentText(debander_label(other))
    assert other in deband_shaders(window)[0]


def test_auto_deband_comes_back_once_the_target_is_warm(player):
    """The programs may already be cached for the player's display, which mpv reports once
    the first frame is rendered."""
    from test_auto_choices import change, playing
    window, warm = player, player.rca_warmup
    window.artifacts.setChecked(False)
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    assert deband_shaders(window) == []
    warm.warm = True
    change(window, 'video-target-params', SDR_TARGET)
    assert deband_shaders(window) and window.deband_status.startswith('Deband ')


def test_deband_is_prewarmed_after_launch(player, monkeypatch):
    """Auto's two presets, the one the user chose, or nothing for mpv's built-in deband or
    with debanding off. With Restore on, each job is the pair the player runs."""
    window, warm = player, player.rca_warmup
    window.artifacts.setChecked(True)
    asked = []
    monkeypatch.setattr(warm, 'request', lambda job=None, prewarm=None, behind=False: asked.append(prewarm))
    monkeypatch.setattr(window, 'isVisible', lambda: True)
    monkeypatch.setattr(shader_warmup, 'RcaWarmup', lambda host, **options: warm)

    def prewarmed():
        asked.clear()
        window.enable_rca_warmup(delay_ms=0)
        for _ in range(3):
            QApplication.processEvents()      # the launch timer (0 ms)
        return [p for p in asked if p and isinstance(p[0][0], shader_warmup.DebandClass)]
    assert prewarmed() == [shader_warmup.deband_prewarm(tuple(pmp_deband.PRESETS), window._rca_mma())]
    window.artifacts.setChecked(False)
    assert prewarmed() == [shader_warmup.deband_prewarm(tuple(pmp_deband.PRESETS))]
    window.debander.setCurrentText(debander_label('compressed'))
    assert prewarmed() == [shader_warmup.deband_prewarm(('compressed',))]
    window.debander.setCurrentText(debander_label('builtin'))
    assert prewarmed() == []
    window.debander.setCurrentText(debander_label('auto'))
    window.deband.setChecked(False)
    assert prewarmed() == []


def test_an_odd_sized_clip_has_whole_y4m_frames(tmp_path):
    """Deband jobs have the video's own size, which may be odd: chroma rows and columns round up."""
    path = tmp_path / 'odd.y4m'
    shader_warmup.write_clip(pmp_deband.VideoFormat(1279, 719, 8, (2, 2)), path)
    data = path.read_bytes()
    frames = data[data.index(b'\n') + 1:].split(b'FRAME\n')[1:]
    assert [len(f) for f in frames] == [1279 * 719 + 2 * 640 * 360] * 2


def test_a_shader_without_the_awaited_passes_is_not_counted_warm(warmup, monkeypatch):
    """A job whose shader names none of the passes it waits for (the generator renamed them)
    would otherwise count as warm without compiling anything: it ends, not warmed, and says why."""
    monkeypatch.setattr(pmp_deband, 'PASS_PREFIX', 'RENAMED')
    w = warmup()
    w.target = shader_warmup.target(SDR_TARGET)
    results = []
    w.done.connect(lambda job, ok, why: results.append((job, ok, why)))
    w.request(DEBAND, prewarm=())
    assert results == [(DEBAND, False, shader_warmup.NO_PASSES)] and not FakeMpv.instances
    assert not w.is_warm(DEBAND)


def test_the_pair_keeps_the_chroma_layout_of_its_restore():
    """Restore's luma-only step runs before Deband on a 4:2:0 video too (Fit to this GPU): the pair's job keeps
    that Restore class's own chroma layout and matrix-core variant at the job's size, not Deband's layout, or
    the warm-up would prepare a pair the player never runs."""
    luma_only = rca.compile_class(VideoFormat(3840, 2160, 10, (2, 1)), mma=True)
    cls = shader_warmup.deband_class(pmp_deband.VideoFormat(3840, 2160, 10, (2, 2)), 'quality', luma_only)
    assert tuple(cls.sub) == (2, 2)
    assert cls.restore == rca.compile_class(VideoFormat(1920, 1080, 10, (2, 1)), mma=True)
    assert cls.restore != rca.compile_class(VideoFormat(1920, 1080, 10, (2, 2)), mma=True)


@pytest.mark.parametrize('size', [(1280, 720), (1920, 800), (1920, 1080), (3840, 2160)])
def test_deband_after_restore_is_warmed_behind_it(warmup, tmp_path, size):
    """Restore's output is what Deband reads in the player when both run: their programs are
    other programs than Deband's alone, so that job renders Restore's shader before Deband's.
    The pair is one job for every size of Deband's compile class, whichever of Restore's classes
    the video is in (1920x1080's or 3840x2160's: Deband's programs are the same after either).
    Restore's hooks run only at the size they were made for: its shader is the one for the
    job's size, and the job waits for Restore's passes too, so a Restore that did not run
    leaves the job unfinished instead of warm."""
    restore = rca.compile_class(VideoFormat(*size, 8))
    assert (restore.width, restore.height) == ((3840, 2160) if size == (3840, 2160) else (1920, 1080))
    cls = shader_warmup.deband_class(pmp_deband.VideoFormat(*size, 8, (2, 2)), 'quality', restore)
    assert cls == shader_warmup.DebandClass(1920, 1080, 8, (2, 2), 'quality', rca.compile_class(VideoFormat(1920, 1080, 8)))
    mma = shader_warmup.deband_class(pmp_deband.VideoFormat(*size, 8, (2, 2)), 'quality',
                                     rca.compile_class(VideoFormat(*size, 8), mma=True))
    assert mma.restore == rca.compile_class(VideoFormat(1920, 1080, 8), mma=True) != cls.restore
    size = (cls.width, cls.height)
    job = (cls, DEBAND[1])
    w = warmup()
    w.request(job, prewarm=())
    mpv = FakeMpv.instances[0]
    mpv.ready.emit()
    shaders = [Path(s) for s in mpv.props['glsl-shaders']]
    own = rca.shader_file(VideoFormat(*size, 8), 'detail', tmp_path / 'shaders')
    assert shaders == [own, pmp_deband.shader_path(cls.format, 'quality', tmp_path / 'shaders')]
    assert own.name.startswith(f'rca-{size[0]}x{size[1]}-8bit-22-')
    names = deband_descs(cls, tmp_path)
    restore_names = [line[len('//!DESC '):] for line in own.read_text(encoding='utf-8').splitlines()
                     if line.startswith('//!DESC RCA')]
    assert restore_names and w.expected == set(names) | set(restore_names)
    w._poll()
    mpv.rendered(names)
    assert w.results == [] and not w.is_warm(job)
    w._poll()
    mpv.rendered(names + restore_names)
    assert w.results == [(job, True)] and w.is_warm(job) and not w.is_warm(DEBAND)


def test_a_job_that_fails_before_it_launches_is_not_tried_again(warmup, monkeypatch):
    """A clip that cannot be written (a full disk) ends the job for the player's target, so
    the player stops waiting for it instead of asking again and again."""
    def full(*_):
        raise OSError('disk full')
    monkeypatch.setattr(shader_warmup, 'write_clip', full)
    w = warmup()
    w.target = shader_warmup.target(SDR_TARGET)
    w.request(DEBAND, prewarm=())
    assert w.results == [(DEBAND, False)] and w.ready(DEBAND) and not FakeMpv.instances


def test_auto_deband_after_auto_restore_waits_for_both(player):
    """With Restore before it, Deband's job is the pair's; Auto Deband also waits until Auto
    Restore runs, so neither compiles in the player."""
    from test_auto_choices import H264, change, playing, rca_shaders
    window, warm = player, player.rca_warmup
    ready = set()
    warm.ready = lambda job: job in ready
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    assert window.rca_choice.preset and window.deband_choice.preset
    job, rca_job = window._deband_auto_job(), window._rca_job()
    QApplication.processEvents()
    assert job[0].restore == rca_job[0] and job in warm.requested
    assert rca_shaders(window) == [] and deband_shaders(window) == []
    assert 'Deband compressed video once it is prepared for this GPU (one time)' in window.deband_status
    ready.add(job)                      # Deband's programs first: it still waits for Restore, and says so
    window._rca_warmed(job, True)
    assert deband_shaders(window) == [] and window._deband_value() == 'Auto · preparing…'
    assert window.deband_status.startswith(
        'Debanding off · auto · Deband compressed video once Restore is prepared for this GPU (one time) · ')
    ready.add(rca_job)
    window._rca_warmed(rca_job, True)
    shaders = [Path(s).name for s in window.props['glsl-shaders']]
    assert shaders.index(rca_shaders(window)[0]) < shaders.index(deband_shaders(window)[0])
    # Restore turned off: Deband keeps running, and its programs alone are prepared meanwhile
    warm.requested.clear()
    window.artifacts.setChecked(False)
    QApplication.processEvents()
    assert deband_shaders(window) and warm.requested[-1] == window._deband_auto_job()
    assert window._deband_auto_job()[0].restore is None


def test_with_rescale_on_the_doubler_is_warmed_by_the_window(player, warmup):
    """Rescale on (the default) beside Auto Restore and Auto Deband, through the real warm-up queue
    (mpv faked): the jobs the picture waits for come first; while the window does not double the
    picture, Double's programs are prepared behind them; a resize that doubles it moves them ahead of
    every job nobody waits for; a source this screen cannot double (4K on a 4K screen) asks for none."""
    from luxacris import doubler
    from test_auto_choices import H264, change, playing
    window = player
    assert window.rescale.isChecked()
    w = window.rca_warmup = warmup()
    w.done.connect(window._rca_warmed)

    def osd(width, height):
        change(window, 'osd-dimensions', {'w': width, 'h': height, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0})
        window._scaling_timer.timeout.emit()
        QApplication.processEvents()

    def double_jobs():
        return [job for job in [w.current, *w.queue] if job and isinstance(job[0], doubler.WarmClass)]
    playing(window, 1920, 1080, 'yuv420p', 'C:/videos/talk.mkv')
    change(window, 'track-list', [{**H264, 'demux-bitrate': 3e6}])
    osd(1920, 1080)
    QApplication.processEvents()
    waited = list(w.urgent.values())
    dbl = window._doubler_job(window._doubler_choice().model)
    assert window._rca_job() in waited and dbl not in waited and dbl in w.queue
    assert window.doubler_off.startswith('being prepared')
    order = [w.current, *w.queue]
    assert all(order.index(job) < order.index(dbl) for job in waited)        # behind what the picture waits for
    osd(3840, 2160)                    # 2x: now the picture waits for Double too
    assert w.urgent.get('WarmClass') == dbl
    order = [w.current, *w.queue]
    nobody = [job for job in order if job not in w.urgent.values()]
    assert all(order.index(dbl) < order.index(job) for job in nobody)
    # a 4K source at 1:1 on a 4K screen: no doubler, nothing to prepare for it
    w.queue = [job for job in w.queue if job not in double_jobs()]
    w.urgent.pop('WarmClass', None)
    playing(window, 3840, 2160, 'yuv420p', 'C:/videos/uhd.mkv')
    osd(3840, 2160)
    assert 'double' not in window.active_shaders and window.doubler_off == ''
    assert not [job for job in double_jobs() if job[0].width >= 3840]


def test_auto_deband_asks_only_for_the_preset_it_settles_on(player):
    """A local file's first pick (bitrate unknown) changes as soon as the bitrate arrives:
    only the settled preset's job is warmed."""
    from test_auto_choices import H264, change, playing
    window, warm = player, player.rca_warmup
    window.artifacts.setChecked(False)
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    assert window.deband_choice.preset == 'quality'
    change(window, 'track-list', [{**H264, 'demux-bitrate': 4e5}])
    assert window.deband_choice.preset == 'compressed'
    QApplication.processEvents()
    assert [job[0].preset for job in warm.requested if job and isinstance(job[0], shader_warmup.DebandClass)] == [
        'compressed']


def test_auto_deband_keeps_its_preset_until_the_new_one_is_prepared(player):
    from test_auto_choices import H264, change, playing
    window, warm = player, player.rca_warmup
    window.artifacts.setChecked(False)
    warm.warm = True
    playing(window, 1280, 720, 'yuv420p', 'C:/videos/talk.mkv')
    assert window.deband_choice.preset == 'quality'          # bitrate unknown
    running = deband_shaders(window)
    assert running and window._deband_value() == 'Auto · Deband detail'
    warm.warm = False
    change(window, 'track-list', [{**H264, 'demux-bitrate': 4e5}])
    assert window.deband_choice.preset == 'compressed'
    assert deband_shaders(window) == running
    assert window.deband_status.startswith(
        'Deband detail-preserving · auto · Deband compressed video once it is prepared for this GPU (one time) · ')
    assert window._deband_value() == 'Auto · Deband detail'
    warm.warm = True
    window._rca_warmed(window._deband_auto_job(), True)
    assert 'compressed' in deband_shaders(window)[0] and window.deband_status.startswith('Deband compressed video')


@pytest.mark.integration
@pytest.mark.serial                     # times the first frame after the warm-up
@pytest.mark.parametrize('restore', [False, True], ids=['alone', 'after-restore'])
def test_deband_warmup_serves_the_player(tmp_path, monkeypatch, restore):
    """The real warm-up, in a private shader cache: Auto Deband (after Auto Restore, or alone)
    plays without debanding while its programs compile beneath the picture, then runs at once;
    a later player of the same kind of video finds them cached and does not wait. The clip's
    size (1280x720) is not the jobs' (Deband's and Restore's compile classes: 1920x1080): the
    warm-up compiles at one size the programs the player runs at another, and its own vo-passes
    must list Restore's passes beside Deband's, else it warmed other programs than the player's
    (on Vulkan a compile in the player takes about a second, so the timing alone cannot tell)."""
    from PySide6.QtCore import QSettings
    from luxacris.app import PlayerWindow
    import luxacris.backend
    from test_rca_player import encode_h264, make_clip
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', tmp_path / 'gpu')
    monkeypatch.setattr(shader_warmup, 'PREWARM', ())
    monkeypatch.setattr(shader_warmup, 'DEBAND_SIZES', ())
    raw, clip = tmp_path / 'blocks.y4m', tmp_path / 'clip.mkv'
    make_clip(raw, 1280, 720, 8, frames=96)
    encode_h264(raw, clip, 40)          # a starved stream: Auto picks the compressed presets
    deband = shader_warmup.deband_class(pmp_deband.video_format({'w': 1280, 'h': 720, 'pixelformat': 'yuv420p'}),
                                        'compressed')
    expected = {pmp_deband.PASS_PREFIX: len(deband_descs(deband, tmp_path / 'count')), 'RCA': 11 if restore else 0}
    rendered = {}                       # warm-up job -> the passes its mpv reported when it finished
    event = shader_warmup.RcaWarmup._event

    def record(self, message):
        if self.requests.get(message.get('request_id')) == 'vo-passes':
            rendered[self.current] = [p.get('desc', '') for p in (message.get('data') or {}).get('fresh', [])]
        event(self, message)
    monkeypatch.setattr(shader_warmup.RcaWarmup, '_event', record)
    failed = []                         # why a warm-up job failed, with its mpv's last log lines
    finish = shader_warmup.RcaWarmup._finish

    def finished(self, ok, why=''):     # RcaWarmup._finish's own signature
        if not ok:
            failed.append((getattr(self, 'failure', ''), why,
                           (getattr(self.backend, 'last_log', '') or '').splitlines()[-12:]))
        finish(self, ok, why)
    monkeypatch.setattr(shader_warmup.RcaWarmup, '_finish', finished)

    def wait(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        return condition()

    def play():
        settings = QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat)
        settings.setValue('artifacts', restore)
        settings.setValue('rescale', False)     # no Double jobs beside it (test_doubler_player.py)
        window = PlayerWindow(str(clip), settings=settings)
        window.responses = {}
        window.backend.event.connect(
            lambda m: window.responses.update({m['request_id']: m}) if 'request_id' in m else None)
        window.show()
        window.enable_rca_warmup(delay_ms=0)
        window.results = []
        window.rca_warmup.done.connect(lambda job, ok: window.results.append((job, ok)))
        assert wait(lambda: window.backend.connected, 20)
        window.backend.set('loop-file', 'inf')
        return window

    def running(window):
        r = window.backend.command('get_property', 'vo-passes')
        wait(lambda: r in window.responses, 5)
        fresh = (window.responses.get(r, {}).get('data') or {}).get('fresh', [])
        return all(sum(p['desc'].startswith(k) for p in fresh) == n for k, n in expected.items())

    window = play()
    try:
        assert wait(lambda: window.deband_choice.preset == 'compressed' and window.rca_warmup.busy, 30), \
            window.deband_status
        warm = window.rca_warmup
        assert wait(lambda: window._deband_auto_job() in [warm.current, *warm.queue], 30), window.deband_status
        job = window._deband_auto_job()
        assert job[0] == shader_warmup.DebandClass(1920, 1080, 8, (2, 2), 'compressed',
                                                   window._rca_job()[0] if restore else None), job
        assert job[1] == (('fmt', 'nv12'),) + shader_warmup.SDR, job
        assert 'once it is prepared for this GPU' in window.deband_status
        assert window._deband_value() == 'Auto · preparing…'
        jobs = {job, window._rca_job()} if restore else {job}
        assert wait(lambda: jobs <= {j for j, _ in window.results}, 2 * shader_warmup.TIMEOUT), 'warm-up did not finish'
        assert all(ok for j, ok in window.results if j in jobs) and all(warm.is_warm(j) for j in jobs), failed
        if restore:
            assert (window._rca_job()[0].width, window._rca_job()[0].height) == (1920, 1080)
        assert all(sum(d.startswith(k) for d in rendered[job]) == n for k, n in expected.items()), rendered[job]
        start = time.monotonic()
        assert wait(lambda: running(window), 30), window.deband_status
        assert time.monotonic() - start < 5, 'compiled in the player despite the warm-up'
        assert window.deband_status.startswith('Deband compressed video · auto · ')
    finally:
        window.close()
        app.processEvents()
    window = play()
    try:
        start = time.monotonic()
        assert wait(lambda: running(window), 30), window.deband_status
        assert time.monotonic() - start < 8 and window.results == [] and not window.rca_warmup.busy
    finally:
        window.close()
        app.processEvents()


def test_the_tests_never_compile_into_the_users_gpu_cache():
    """tests/conftest.py points every test's mpvs, and the warm-up's record, at the tests' own cache
    (TEST_GPU_CACHE): an integration test that starts a warm-up without a tmp_path of its own never
    writes the user's GpuShaders folder or its luxacris-rca-warm.json."""
    import luxacris.backend
    from luxacris import config
    from conftest import TEST_GPU_CACHE
    assert luxacris.backend.GPU_SHADER_CACHE == Path(TEST_GPU_CACHE) != config.GPU_SHADER_CACHE
    QApplication.instance() or QApplication([])
    w = shader_warmup.RcaWarmup(None)
    try:
        assert w.state_file.parent == Path(TEST_GPU_CACHE)
    finally:
        w.stop()


def test_the_hdr_output_warm_up_is_out_of_reach_in_tests(monkeypatch):
    """conftest.no_hdr_ahead_by_default (this module does not opt in); a test's own monkeypatch still wins
    (a probe that measures the warm-up sets its own wait)."""
    from luxacris.app import PlayerWindow
    assert PlayerWindow.HDR_AHEAD_MS == 2 ** 31 - 1
    monkeypatch.setattr(PlayerWindow, 'HDR_AHEAD_MS', 30000)
    assert PlayerWindow.HDR_AHEAD_MS == 30000


def test_motions_forms_for_frames_faster_than_the_refreshes_warm_at_their_frames_a_refresh(warmup, tmp_path):
    """A job for one of Motion's forms for frames faster than the refreshes writes the player's shader for that form
    and runs it at the middle of its frames a refresh (glsl-shader-opts motion_f): its passes run only there, so a
    job without it would compile none of them and time out. Motion's other shaders run without options."""
    from luxacris import motion
    mids = {motion.FULL: '1.495', motion.LIGHTER: '1.495', motion.OVER2: '2.5', motion.OVER3: '3.5'}
    for form, mid in mids.items():
        job = shader_warmup.PluginClass('motion', (1920, 1080, 'sdr', False, form), 1920, 1080, 8, (1920, 1080))
        path = job.shader(tmp_path / 'shaders')
        assert path.name == motion.shader_name(1920, 1080, 'sdr', faster=form)
        assert path.read_text(encoding='utf-8') == motion.generate(1920, 1080, 'sdr', faster=form)
        assert job.shader_opts == {'motion_f': mid}
        assert motion.FASTER[0] < float(mid) < motion.FASTER[1] or motion.OVER[form][0] < float(mid) < motion.OVER[form][1]
        w = warmup()
        w.current = (job, (('fmt', 'yuv420p'),))
        w._launch()
        assert f'--glsl-shader-opts=motion_f={mid}' in FakeMpv.instances[-1].args
        w.stop()
    for variant in ((1920, 1080, 'sdr'), (1920, 1080, 'sdr', True)):
        job = shader_warmup.PluginClass('motion', variant, 1920, 1080, 8, (1920, 1080))
        assert job.shader_opts == {}
        w = warmup()
        w.current = (job, (('fmt', 'yuv420p'),))
        w._launch()
        assert not [a for a in FakeMpv.instances[-1].args if 'glsl-shader-opts' in str(a)]
        w.stop()


def test_a_10_bit_dither_job_asks_for_the_32_bit_stages_unless_the_player_found_them_refused(warmup, monkeypatch):
    """Dither's job at 10 bits warms the player's programs on the 32-bit output stages where its mpv build has
    them; once the player's mpv found libplacebo refusing them on this GPU it no longer asks for them, nor
    does the warm-up."""
    from luxacris import config, mpv_build
    monkeypatch.setattr(config, 'executable', lambda name: Path('mpv.exe'))
    monkeypatch.setattr(mpv_build, 'carries', lambda exe, patch: True)
    owner = QWidget()
    host = QWidget(owner)
    job = shader_warmup.PluginClass('dither', (10,), 64, 32, 10)
    for state, asked in (('unchecked', True), ('passed', True), ('refused', False)):
        owner._stages_state = state
        w = warmup(host)
        w.current = (job, (('fmt', 'yuv420p10'),))
        w._launch()
        assert any(config.OUTPUT_FLOAT32_OPTION in str(a) for a in FakeMpv.instances[-1].args) == asked, state
        w.stop()
    owner.deleteLater()


def test_with_the_stages_before_the_grain_the_warm_up_prepares_the_files_the_player_runs(warmup, tmp_path,
                                                                                        monkeypatch):
    """Where the mpv's build has the stages before the film grain (config.GRAIN_AFTER_PATCH), Restore, Deband and
    Denoise are warmed as the player runs them there: their files moved before the grain, named before written."""
    from luxacris import denoise as dnz
    from luxacris import pmp_deband, shader_forms
    monkeypatch.setattr(shader_warmup.RcaWarmup, '_grain_after', staticmethod(lambda: True))
    w = warmup()
    shaders = tmp_path / 'shaders'
    deband = shader_warmup.deband_class(pmp_deband.VideoFormat(1280, 720, 8, (2, 2)), 'quality')
    denoise = shader_warmup.denoise_class(dnz.VideoFormat(1280, 720, 8, (2, 2)), 'medium')
    restore = rca.compile_class(rca.VideoFormat(1280, 720, 8, (2, 2)))
    for cls in (deband, denoise):
        named = w._path(cls)
        assert named.name.endswith(f'{BEFORE_GRAIN_SUFFIX}.glsl') and not named.exists()
        assert w._shader(cls) == named and named.is_file()
    plain = rca.shader_file(restore, 'detail', shaders)
    assert w._shader(restore) == shader_forms.before_grain_path(plain)
    for cls in (deband, denoise, restore):
        text = w._shader(cls).read_text(encoding='utf-8')
        assert '//!HOOK LUMA_PREGRAIN' in text and '//!HOOK LUMA\n' not in text


def test_the_warm_up_reads_the_stages_before_the_grain_from_its_mpv(monkeypatch):
    from luxacris import mpv_build
    from luxacris.config import GRAIN_AFTER_PATCH
    monkeypatch.setattr(shader_warmup, 'executable', lambda name: 'C:/mpv/mpv.exe')
    monkeypatch.setattr(mpv_build, 'carries',
                        lambda mpv, prefix: (mpv, prefix) == ('C:/mpv/mpv.exe', GRAIN_AFTER_PATCH))
    assert shader_warmup.RcaWarmup._grain_after() is True

    def missing(name):
        raise OSError('no mpv')
    monkeypatch.setattr(shader_warmup, 'executable', missing)
    assert shader_warmup.RcaWarmup._grain_after() is False
