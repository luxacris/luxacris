# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Deinterlacing Auto's check (luxacris.field_check) and the picture rate with real mpv. Run with LUXACRIS_INTEGRATION=1.

- The helper alone (no window, no sound, software decoding): the 'marked-interlaced' span, a
  progressive film picture whose frames are marked interlaced, reads progressive; a 1080i25 clip made of
  fields reads interlaced.
- The player on the GPU (off-screen, muted: the conftest window rules), Vulkan and Direct3D 11:
  'marked-interlaced' is deinterlaced at first (frames marked interlaced), then left progressive once
  checked, and mpv renders 25 pictures a second, which the picture rate, Dithering and Motion's rate read;
  the interlaced clip stays deinterlaced at 50. Each file settles on one rate only (Refresh rate switches
  once); on Vulkan the left-progressive file decodes zero-copy again.
- Film in 3:2 pulldown (generated: gradients telecined): the helper reads it as film, and true interlace, a
  telecined file with an interlaced passage and a 60i ticker over the film as interlaced; the player restores its
  film frames (23.976 a second, on a copy-back decoder) and the next file starts without the filter, its log clean.
  The film's frames keep their own times against the sound through a gap in the file, single missing frames and
  exact seeks (long-GOP H.264, a DVD's MPEG-2 in Matroska); 10 bits (SDR and PQ) and 4:2:2 stay 10 bits; the
  filters get the rate where mpv passes none.
Media: a span of your own video (kept outside the repository, tests/media.py), or a generated clip."""
from pathlib import Path
import re
import statistics
import subprocess
import time

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from luxacris import field_check, shader_warmup

pytestmark = [pytest.mark.integration]


def archived():
    """The 'marked-interlaced' span of your own video, one continuous file (tests/media.py;
    skips without it)."""
    import media
    return Path(media.span('marked-interlaced')[0])


@pytest.fixture
def interlaced(tmp_path):
    """4 s of 1080i25: testsrc2 at the field rate woven into top-field-first fields, marked interlaced."""
    from test_quality_tiers_mpv import ffmpeg
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make an interlaced clip')
    clip = tmp_path / 'i1080-25.mkv'
    subprocess.run([tool, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    'testsrc2=size=1920x1080:rate=50,format=yuv420p', '-t', '4', '-vf', 'interlace=scan=tff',
                    '-c:v', 'libx264', '-flags', '+ildct+ilme', '-x264-params', 'tff=1', '-b:v', '8M', str(clip)],
                   check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=120)
    return clip


def check(path):
    QApplication.instance() or QApplication([])
    checker, result, loop = field_check.FieldCheck(), [], QEventLoop()
    checker.finished.connect(lambda key, verdict: (result.append(verdict), loop.quit()))
    assert checker.start(str(path))
    QTimer.singleShot(field_check.TIMEOUT_MS + 5000, loop.quit)
    loop.exec()
    assert result, 'the check never finished'
    print(f'\n{Path(path).name}: {result[0].summary()} in {result[0].seconds:.2f} s')
    return result[0]


def test_the_helper_tells_a_progressive_picture_from_an_interlaced_one(monkeypatch, interlaced):
    monkeypatch.setattr(field_check, 'ENABLED', True)
    film = check(archived())
    assert film.progressive is True and film.counts.interlaced == 0 and film.samples == len(field_check.SAMPLES)
    assert film.counts.progressive >= field_check.MIN_PROGRESSIVE
    fields = check(interlaced)
    assert fields.progressive is False and fields.counts.progressive == 0


def settled_rates(monkeypatch):
    """Every settled picture rate the window announces, from its creation (mpv's first frame comes
    before player_on returns)."""
    from luxacris.app import PlayerWindow
    seen, own = [], PlayerWindow._picture_rate_now

    def now(self):
        rate = self.picture_rate()
        if rate.settled and self.loaded:
            seen.append((time.monotonic(), rate.fps))
        return own(self)
    monkeypatch.setattr(PlayerWindow, '_picture_rate_now', now)
    return seen


# Direct3D 11 deinterlacing at the field rate: test_quality_tiers_mpv.py::test_an_interlaced_video_is_budgeted_per_field
@pytest.mark.parametrize('api, clip', [('vulkan', 'marked'), ('vulkan', 'interlaced'), ('d3d11', 'marked')])
def test_the_player_renders_the_rate_auto_decided(tmp_path, monkeypatch, interlaced, api, clip):
    """One settled rate per file, never mpv's 25 before its deinterlacer starts nor 50 before Auto's
    verdict (Refresh rate switches once). On Vulkan the decoder went to vulkan-copy for the deinterlacer
    and decodes zero-copy again once the picture is left progressive; Direct3D 11 stays on d3d11va, except a
    progressive video at film rates up to 1080p, which goes to d3d11va-copy once its rate settles
    (PlayerWindow.FILM_COPY_SIZE and FILM_COPY_FPS)."""
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)    # the player's own decoder choice, the copy included
    path = archived() if clip == 'marked' else interlaced
    seen = settled_rates(monkeypatch)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, api, path)
    try:
        assert window.deinterlace.currentText() == 'Auto'
        wait(lambda: window.field_verdict is not None, 60, "Auto's check")
        progressive = clip == 'marked'
        assert window.field_verdict.progressive is progressive
        # Direct3D 11 with an empty shader cache: turning the deinterlacer off waits for libplacebo's
        # programs, 31 s on a quiet CPU and minutes on a loaded one (11.8), as long as a warm-up job may take
        wait(lambda: window.picture_rate().settled, shader_warmup.TIMEOUT, 'the picture rate to settle')
        rate = window.picture_rate()
        readings = []

        def steady():
            # mpv's own estimate of the rate after its filters, once three reads a second apart agree within
            # 2 % (after Direct3D 11's wait for the progressive chain, frames catch up: 26.6 for a while)
            readings.append(get('estimated-vf-fps') or 0)
            time.sleep(1)
            last = readings[-3:]
            return len(readings) > 3 and min(last) > 1 and max(last) - min(last) < 0.02 * min(last)
        wait(steady, shader_warmup.TIMEOUT, "mpv's estimate of the rendered rate")
        print(f'\n{clip}: {window._deinterlace_value()} · {rate.text()} · estimated-vf-fps {readings[-1]:.2f} · '
              f'{window.dither_status} · hwdec {window.hwdec}')
        if progressive:
            assert window.deinterlace_active is False and get('deinterlace') in (False, 'no')
            assert window._deinterlace_value() == 'Auto · progressive picture, not deinterlaced'
            assert rate.fps == pytest.approx(25.0) and not rate.deinterlaced
        else:
            assert window.deinterlace_active is True and window._deinterlace_value().startswith('Auto · active')
            assert rate.fps == pytest.approx(50.0) and rate.deinterlaced
        assert readings[-1] == pytest.approx(rate.fps, rel=0.05)              # what mpv really renders
        assert window._motion_rates()[1] == rate.fps == window.filtered_fps()   # Motion's rate is the same
        if window.output_depth == 8 and window.dither.currentText() == 'Auto':
            assert window.dither_status.endswith(rate.text())                   # Dithering names the rate it used
        assert 'Player: Deinterlacing Auto: the frames are marked interlaced; the picture is ' + (
            'progressive' if progressive else 'interlaced') in window.backend.last_log
        assert {fps for _, fps in seen} == {rate.fps}, seen        # one settled rate: Refresh rate switches once
        if progressive and api == 'vulkan':
            assert window.hwdec == 'vulkan' and ('Player: Deinterlacing Auto: not deinterlaced, so decoding with '
                                                 'vulkan again for this video') in window.backend.last_log
        elif api == 'vulkan':
            assert window.hwdec == 'vulkan-copy'
        else:
            w, h = window.video_params.get('w'), window.video_params.get('h')
            film = (progressive and rate.fps <= window.FILM_COPY_FPS
                    and w <= window.FILM_COPY_SIZE[0] and h <= window.FILM_COPY_SIZE[1])
            assert window.hwdec == ('d3d11va-copy' if film else 'd3d11va'), (w, h, rate.fps)
            assert film == any('Player: Decoding with d3d11va-copy for this video' in text for text in window.mpv_lines)
        assert not errors
    finally:
        window.close()
        app.processEvents()


def test_a_file_played_again_settles_at_once_and_is_not_deinterlaced_again(tmp_path, monkeypatch):
    """'marked-interlaced' twice in a row on Vulkan: the second time the session's verdict holds from its
    first frame (deinterlace=no, no switch to vulkan-copy, no second check), and the rate settles once,
    at 25, although mpv's output format is the same as the first time's."""
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', True)
    seen = settled_rates(monkeypatch)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', archived())
    try:
        wait(lambda: window.field_verdict is not None and window.picture_rate().settled
             and window.hwdec == 'vulkan', 60, 'the first play to settle at 25 on vulkan')
        hwdec_sets, own_set = [], window.backend.set
        window.backend.set = lambda name, value, *a, **k: (
            hwdec_sets.append(value) if name == 'file-local-options/hwdec' else None, own_set(name, value, *a, **k))[1]
        checks, own_start = [], window.field_check.start
        window.field_check.start = lambda *a, **k: (checks.append(a), own_start(*a, **k))[1]
        first = len(seen)
        window.url.setText(str(archived()))
        window.open_source()
        wait(lambda: len(seen) > first, 60, 'the second play to settle')
        later = time.monotonic() + 1          # a second more, the event loop running: a later rate is seen too
        while time.monotonic() < later:
            app.processEvents()
            time.sleep(0.02)
        assert {fps for _, fps in seen[first:]} == {25.0} and window.deinterlace_active is False
        assert hwdec_sets == [] and checks == [] and window.hwdec == 'vulkan'
        assert "this file's picture was found progressive earlier in this session" in window.backend.last_log
        assert not errors
    finally:
        window.close()
        app.processEvents()


# ------------------------------------------------------------------------------- film in 3:2 pulldown
H264 = ('-c:v', 'libx264', '-preset', 'fast', '-flags', '+ildct+ilme', '-x264-params', 'tff=1', '-field_order', 'tt',
        '-b:v', '8M')


def made(tmp_path, name, graph, seconds, video=H264, sound=False):
    """A generated clip, top field first, marked interlaced, from an FFmpeg filter graph ending in [v] (1080 H.264 by
    default), with a sine's sound where asked; frames left out of the graph stay missing (their times kept)."""
    from test_quality_tiers_mpv import ffmpeg
    tool = ffmpeg()
    if tool is None:
        pytest.skip('no FFmpeg to make the clip')
    clip = tmp_path / name
    audio = ['-f', 'lavfi', '-i', f'sine=frequency=440:duration={seconds}'] if sound else []
    mapped = ['-map', '0:a', '-c:a', 'aac'] if sound else []
    subprocess.run([tool, '-hide_banner', '-loglevel', 'error', '-y', *audio, '-filter_complex', graph, '-map', '[v]',
                    *mapped, '-t', str(seconds),
                    '-fps_mode', 'passthrough', *video, str(clip)],
                   check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=300)
    return clip


# FFmpeg's gradients: smooth moving colour, which field matching puts back together cleanly (testsrc2's fine
# pattern reads combed to it in every frame, and testsrc2 woven at the field rate shows repeated fields)
TELECINE = ('gradients=size=1920x1080:rate=24000/1001:speed=0.03:n=6:duration={s},format=yuv420p,'
            'telecine=first_field=top:pattern=23,setfield=tff,fps=30000/1001')
WOVEN = ('gradients=size=1920x1080:rate=60000/1001:speed=0.03:n=6:duration={s},format=yuv420p,interlace=scan=tff,'
         'setfield=tff,fps=30000/1001')


@pytest.fixture
def telecined(tmp_path):
    """24 s of film in 3:2 pulldown: moving gradients at 23.976 telecined to 29.97 frames."""
    return made(tmp_path, 'tc1080-2997.mkv', TELECINE.format(s=24) + '[v]', 24)


@pytest.fixture
def mixed(tmp_path):
    """The same telecine for 18 s, then 8 s of true interlace (the gradients' motion at the field rate woven), in one
    stream: the field check's places at 77 and 95 % fall in the interlaced part."""
    return made(tmp_path, 'mixed1080-2997.mkv', f"{TELECINE.format(s=18)}[t];{WOVEN.format(s=8)}[i];"
                                                "[t][i]concat=n=2:v=1:a=0[v]", 26)


@pytest.fixture
def ticker(tmp_path):
    """The telecine with a 60i ticker over it: a white bar, 24 lines high, moving 8 pixels a field near the bottom."""
    return made(tmp_path, 'ticker1080-2997.mkv',
                f"{TELECINE.format(s=24)},separatefields[f];color=c=white:size=200x12:rate=60000/1001[b];"
                "[f][b]overlay=x=W-mod(n*8\\,W+200):y=H-30:eval=frame:shortest=1,weave=first_field=top,"
                "setfield=tff[v]", 24)


def test_the_helper_tells_film_in_pulldown_from_true_interlace_a_mixed_file_and_a_ticker(monkeypatch, telecined,
                                                                                        mixed, interlaced, ticker):
    monkeypatch.setattr(field_check, 'ENABLED', True)
    film = check(telecined)
    assert film.progressive is False and film.film and film.film_places >= field_check.MIN_FILM_PLACES
    assert film.field_order == 'tff' and film.samples == len(field_check.SAMPLES)
    for clip in (mixed, interlaced, ticker):
        verdict = check(clip)
        assert verdict.progressive is False and not verdict.film
    assert 'not film: a place has interlaced motion beside the film (field matching left' in check(ticker).summary()


def test_the_film_filters_give_decimation_the_rate_where_mpv_passes_none(telecined):
    """mpv hands lavfi a rate of 0 for a file with no frame rate of its own (here: setpts strips the rate), which
    decimation refuses; the film's filters set the video's rate first."""
    from luxacris.app import PlayerWindow
    from luxacris.config import executable
    chain = PlayerWindow.film_filter('tff', 30000 / 1001).split(':lavfi=[', 1)[1][:-1]
    rate = 'fps=30000/1001:eof_action=pass,'
    assert chain.startswith(PlayerWindow.film_times(30000 / 1001) + ',' + rate)
    runs = {}
    for name, graph in (('film', chain), ('without the rate', chain.replace(rate, '', 1))):
        proc = subprocess.run([executable('mpv'), '--no-config', '--load-scripts=no', '--vo=null', '--audio=no',
                               '--hwdec=no', '--untimed', '--idle=no', '--force-window=no', '--terminal=yes',
                               '--msg-level=all=error,ffmpeg=error', '--frames=60',
                               f'--vf=lavfi=[setpts=PTS:strip_fps=1,{graph}]', str(telecined)],
                              capture_output=True, text=True, timeout=120,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        runs[name] = proc.stdout + proc.stderr
    assert 'is invalid' not in runs['film'] and 'Disabling filter' not in runs['film'], runs['film'][-600:]
    assert 'current rate of 1/0 is invalid' in runs['without the rate'], runs['without the rate'][-600:]


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_player_restores_film_in_pulldown_and_the_next_file_starts_without_it(tmp_path, monkeypatch, telecined,
                                                                                   mixed, api):
    """Telecined 1080 H.264: deinterlaced at first (59.94), then its film frames restored once checked: mpv renders
    23.976 frames a second, which the picture rate, Motion, Dithering and Fit's budget read, on one settled rate
    (Refresh rate switches once). The filters run on the CPU: Vulkan's decoder already went to vulkan-copy for the
    deinterlacer, Direct3D 11's goes from d3d11va to d3d11va-copy for this file. The mixed file next: the filter is
    out of mpv's chain and the file stays deinterlaced at 59.94."""
    from luxacris import quality_tiers
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)    # the player's own decoder choice, the copy included
    seen = settled_rates(monkeypatch)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, api, telecined)
    try:
        wait(lambda: window.field_verdict is not None, 60, "Auto's check")
        assert window.field_verdict.film, window.field_verdict
        wait(lambda: window.picture_rate().settled, shader_warmup.TIMEOUT, 'the picture rate to settle')
        rate = window.picture_rate()
        readings = []

        def steady():
            readings.append(get('estimated-vf-fps') or 0)
            time.sleep(1)
            last = readings[-3:]
            return len(readings) > 3 and min(last) > 1 and max(last) - min(last) < 0.02 * min(last)
        wait(steady, shader_warmup.TIMEOUT, "mpv's estimate of the rendered rate")
        budget = window.frame_budget()
        deinterlaced = quality_tiers.budget(60000 / 1001, window.display_fps, speed=window.playback_speed())
        print(f'\nfilm: {window._deinterlace_value()} · {rate.text()} · estimated-vf-fps {readings[-1]:.2f} · '
              f'{window.dither_status} · hwdec {window.hwdec} · budget {budget} ms '
              f'(deinterlaced {deinterlaced} ms) · Fit {window.gpu_fit_line()} · {window.decoder_notes()}')
        assert rate.fps == pytest.approx(24000 / 1001) and rate.film and not rate.deinterlaced
        assert readings[-1] == pytest.approx(rate.fps, rel=0.05)              # what mpv really renders
        assert window.deinterlace_active is False and get('deinterlace') in (False, 'no')
        assert any(entry.get('label') == 'luxacris-film' for entry in get('vf') or [])
        assert window._deinterlace_value() == 'Auto · film frames restored'
        assert window.hwdec == ('vulkan-copy' if api == 'vulkan' else 'd3d11va-copy')
        # the copy's nv12 frames, converted for field matching, keep H.264's chroma location (named again)
        out, source = get('video-out-params') or {}, get('video-params') or {}
        assert out.get('chroma-location') == source.get('chroma-location') == 'mpeg2/4/h264', (out, source)
        assert window._motion_rates()[1] == rate.fps == window.filtered_fps()   # Motion's rate is the same
        if window.output_depth == 8 and window.dither.currentText() == 'Auto':
            assert window.dither_status.endswith(rate.text())
        assert budget and budget >= deinterlaced                                # Fit's budget at the film's rate
        assert {fps for _, fps in seen} == {rate.fps}, seen        # one settled rate: Refresh rate switches once
        assert 'its film frames are restored' in window.backend.last_log
        assert not any('Disabling filter' in text for text in window.mpv_lines) and not errors
        assert sum('is still interlaced' in text for text in window.mpv_lines) <= 1    # logged once a video
        first = len(seen)
        window.url.setText(str(mixed))
        window.open_source()
        wait(lambda: len(seen) > first and window.field_verdict is not None and window.picture_rate().settled,
             shader_warmup.TIMEOUT, 'the mixed file to settle')
        rate = window.picture_rate()
        print(f'mixed: {window._deinterlace_value()} · {rate.text()} · {window.field_verdict.summary()} · '
              f'hwdec {window.hwdec}')
        assert not window.field_verdict.film and rate.deinterlaced and rate.fps == pytest.approx(60000 / 1001)
        assert not any(entry.get('label') == 'luxacris-film' for entry in get('vf') or [])
        assert window._film_sent == '' and not errors
        # the filter left mpv's chain before the file loaded: the next file's frames never met it
        assert not any('Disabling filter' in text or 'failed to configure the filter graph' in text
                       for text in window.mpv_lines)
    finally:
        window.close()
        app.processEvents()


# showinfo before and after the film's filters: each frame's time and checksum (mpv logs FFmpeg's info at ffmpeg=v)
SHOWINFO = re.compile(r'Parsed_showinfo_(\d+): n:\s*(\d+) pts:\s*-?\d+ pts_time:(-?[\d.e+-]+).*?checksum:([0-9A-F]{8})')
LOGGED = ('--msg-level=all=warn,ffmpeg=v,ytdl_hook=info', '--ao=null')


def timed_film_filter(monkeypatch):
    """The film's filters between two showinfo filters, the frames planar 8-bit first (a copy-back decoder's nv12,
    converted only after the first showinfo, would match no frame out by its checksum)."""
    from luxacris.app import PlayerWindow
    own = PlayerWindow.film_filter.__func__

    def timed(cls, order, rate, chroma=None):
        chain = own(cls, order, rate, chroma)
        return chain.replace(':lavfi=[', ':lavfi=[format=yuv420p,showinfo,', 1)[:-1] + ',showinfo]'
    monkeypatch.setattr(PlayerWindow, 'film_filter', classmethod(timed))


def leads(lines):
    """Per run of mpv's filters (a new one at each seek: showinfo counts from 0 again), how far each frame shown runs
    ahead of its time: the time of the input frame it came from (the same checksum, the nearest in time; frames field
    matching put together from two have none) less the time it is shown at."""
    rows = [(int(m[1]), int(m[2]), float(m[3]), m[4]) for m in map(SHOWINFO.search, '\n'.join(lines).splitlines()) if m]
    first, last = min(r[0] for r in rows), max(r[0] for r in rows)
    runs = []
    for index, n, at, checksum in rows:
        if index == first and n == 0:
            runs.append(({}, []))
        if not runs:
            continue
        seen, out = runs[-1]
        if index == first:
            seen.setdefault(checksum, []).append(at)
        elif index == last and checksum in seen:
            out.append(round(min(seen[checksum], key=lambda t: abs(t - at)) - at, 4))
    return [out for _, out in runs]


# Long-GOP H.264 (a key frame every 10 s) with single frames missing (470, 533, 781) and a 2 s gap (540-599); a DVD's
# MPEG-2 (720x480, a key frame every 15 frames) in Matroska
HOLES = 'select=not(eq(n\\,470)+eq(n\\,533)+eq(n\\,781)+between(n\\,540\\,599))'
LONG_GOP = ('-c:v', 'libx264', '-preset', 'fast', '-flags', '+ildct+ilme', '-x264-params',
            'tff=1:keyint=300:min-keyint=300:scenecut=0', '-field_order', 'tt', '-b:v', '8M')
DVD = ('-c:v', 'mpeg2video', '-b:v', '6M', '-g', '15', '-bf', '2', '-flags', '+ildct+ilme', '-field_order', 'tt')


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
@pytest.mark.parametrize('kind', ['long-gop', 'dvd'])
def test_the_film_frames_keep_their_times_against_the_sound(tmp_path, monkeypatch, api, kind):
    """Played in real time with its sound through the holes, then exact seeks into the middle of a GOP: each film frame
    is shown at its own time (as main's deinterlacer shows each field), never ahead of the sound by more than a
    frame; held frames fill the holes. mpv's own A-V reads 0 either way, so the frames' times are compared."""
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    timed_film_filter(monkeypatch)
    if kind == 'long-gop':
        clip = made(tmp_path, 'holes1080.mkv', f'{TELECINE.format(s=40)},{HOLES}[v]', 40, LONG_GOP, sound=True)
        seeks = (27.7, 6.3, 33.1)
    else:
        clip = made(tmp_path, 'dvd480.mkv', TELECINE.format(s=40).replace('1920x1080', '720x480') + '[v]', 40, DVD,
                    sound=True)
        seeks = (28.4, 10.45)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, api, clip, extra=LOGGED)
    try:
        wait(lambda: window._film_running(), shader_warmup.TIMEOUT, lambda: f'the film: {window.field_verdict}')

        def play(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                app.processEvents()
                time.sleep(0.02)
        if kind == 'long-gop':
            wait(lambda: (get('time-pos') or 0) > 27, 60, 'the holes to play through')
        else:
            play(4)
        for target in seeks:
            window.backend.command('seek', target, 'absolute+exact')
            play(4)
        runs = [run for run in leads(window.mpv_lines) if len(run) >= 20]
        print(f'\n{kind} on {api}: ' + ', '.join(f'{statistics.median(r):+.3f} ({min(r):+.3f} to {max(r):+.3f}, '
                                                  f'{len(r)} frames)' for r in runs))
        shown = [line for text in window.mpv_lines for line in text.splitlines() if 'showinfo' in line]
        assert len(runs) >= len(seeks) + 1, (len(window.mpv_lines), len(shown), shown[:2], window.mpv_lines[-3:])
        for run in runs:
            assert abs(statistics.median(run)) <= 0.010 and max(run) <= 0.045, run
        assert window._film_running() and not errors
    finally:
        window.close()
        app.processEvents()


def last_run(lines):
    """The frames into and out of the film's filters in their last run (since the last seek): (time, checksum) each."""
    rows = [(int(m[1]), int(m[2]), float(m[3]), m[4]) for m in map(SHOWINFO.search, '\n'.join(lines).splitlines()) if m]
    first, last = min(r[0] for r in rows), max(r[0] for r in rows)
    begun = max(k for k, r in enumerate(rows) if r[0] == first and r[1] == 0)
    rows = rows[begun:]
    return ([(at, checksum) for index, _, at, checksum in rows if index == first],
            [(at, checksum) for index, _, at, checksum in rows if index == last])


@pytest.mark.parametrize('frames, seconds, delay', [(716, 23.893, 0), (720, 24.03, 0), (720, 24.43, 0.417)],
                         ids=['rounded-down', 'rounded-up', 'delayed-start'])
@pytest.mark.parametrize('decoding', ['default', 'software'])
@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
def test_the_last_film_frame_arrives(tmp_path, monkeypatch, api, decoding, frames, seconds, delay):
    """Played to its end (the player keeps the file open there) after a seek 2 s before it: the clip's last frame, a
    whole film frame, comes out of the film's filters, its checksum among the frames they give. 720 frames: the last
    the fifth of its five, its time in Matroska's milliseconds just after its place at 29.97; 716: the first of its
    five, its time just before its place; 720 frames from 0.417 s after the sound's start, half a frame's time from
    the rate's places. The
    rate step dropped the last two where the frames' times were not put on its grid from the first frame's place
    (measured, every decoder). Without the chain's eof_action=pass, fps drops the last frame in software decoding (the
    copy-back decoders' last frame came through; measured), and without tpad field matching holds back one frame at
    the end: without both, the last two film frames are lost."""
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    if decoding == 'software':
        monkeypatch.setenv('LUXACRIS_HWDEC', 'no')
    timed_film_filter(monkeypatch)
    # a delayed start after the sound's (FFmpeg starts a file of video alone at its first frame), its times kept by
    # the encoder's time base (FFmpeg's default for 29.97 puts them on whole frames)
    later = f',settb=1/90000,setpts=PTS+{delay}/TB' if delay else ''
    video = (*H264[:2], '-enc_time_base:v', '1:90000', *H264[2:]) if delay else H264
    clip = made(tmp_path, f'end1080-{frames}-{delay}.mkv', TELECINE.format(s=25) + later + '[v]', seconds, video,
                sound=bool(delay))                  # -t: the frames asked (the last one's time checked)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, api, clip, extra=LOGGED)
    try:
        wait(lambda: window._film_running(), shader_warmup.TIMEOUT, lambda: f'the film: {window.field_verdict}')
        window.backend.set('loop-file', 'no')
        window.backend.command('seek', 22, 'absolute+exact')
        wait(lambda: get('eof-reached') is True, 60, 'the end of the file')
        into, out = last_run(window.mpv_lines)
        last = (frames - 1) * 1001 / 30000 + delay  # the clip's last frame
        decoder = get('hwdec-current')
        print(f'\nend on {api}, {decoding} decoding ({decoder}): {len(into)} frames in from {into[0][0]:.3f} to '
              f'{into[-1][0]:.3f}, {len(out)} out to {out[-1][0]:.3f}')
        if decoding == 'software':
            assert decoder in ('no', ''), decoder
        assert into[-1][0] == pytest.approx(last, abs=0.002), into[-3:]
        assert into[-1][1] in {checksum for _, checksum in out}, (into[-3:], out[-3:])
        assert window._film_running() and not errors
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize('late, film, keys', [(0.0186, False, None), (0.013, True, None), (0.016, False, 1),
                                              (0.016, False, 0)],
                         ids=['18.6ms', '13ms', '16ms-keys-on-late-frames', '16ms-keys-on-frames-in-time'])
def test_the_helper_refuses_film_whose_frames_alternate_around_the_rate(tmp_path, monkeypatch, late, film, keys):
    """Film in 3:2 pulldown at 29.97, every other frame `late` s late (its steps alternating 14.8 and 52 ms at
    18.6 ms): a frame that late takes the next one's place in the film's filters, which drop the next and show it
    twice (field_check.early), so the check refuses the film; 13 ms late, each frame keeps its place (14 ms, in
    Matroska's milliseconds, puts a late frame up to 15 ms after one in time, past the place's half less FILM_LEAD from
    some frames: such a place counts them). 16 ms late with a
    key frame (where each of the check's places starts) every 30 frames on a late frame, or on one in time: refused
    either way, as the filters time the frames from the first they get, which may be either. The encoder's time base
    keeps the late times (at the video's own, x264 puts each frame back on the rate's ticks)."""
    monkeypatch.setattr(field_check, 'ENABLED', True)
    video = (*H264[:2], '-enc_time_base:v', '1:90000', *H264[2:])
    if keys is not None:
        video = (*('tff=1:scenecut=0' if arg == 'tff=1' else arg for arg in video), '-g', '150',
                 '-force_key_frames', f'expr:eq(mod(n-{keys},30),0)')
    clip = made(tmp_path, f'alternating-{round(late * 1000)}-{keys}.mkv',
                TELECINE.format(s=24) + f",settb=1/90000,setpts='N*1001/30000/TB+if(mod(N,2),{late}/TB,0)'[v]", 24,
                video)
    verdict = check(clip)
    assert verdict.film is film, verdict.summary()
    if not film:
        assert 'uneven frame times' in verdict.summary(), verdict.summary()


MPEG2_TS = ('-c:v', 'mpeg2video', '-q:v', '2', '-g', '15', '-bf', '2', '-flags', '+ildct+ilme', '-field_order', 'tt',
            '-f', 'mpegts')


@pytest.mark.parametrize('sound', [False, True], ids=['silent', 'with-sound'])
def test_film_whose_times_start_again_partway_is_shown_to_its_end(tmp_path, monkeypatch, sound):
    """A transport stream whose second half's times start again from its first's (two recordings joined, a disc's
    next programme), its film restored: the film's filters take a time that goes back more than a second as one
    frame's step, so the second half's film frames come out too (the rate step would drop every frame whose time went
    back); with sound, mpv starts its playback again at the sound's reset (the control)."""
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', False)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    timed_film_filter(monkeypatch)
    halves = [made(tmp_path, f'half{k}.ts', TELECINE.format(s=6).replace('gradients=', f'gradients=seed={k + 1}:', 1)
                   + '[v]', 6, MPEG2_TS, sound=sound) for k in range(2)]
    clip = tmp_path / 'joined.ts'
    clip.write_bytes(b''.join(half.read_bytes() for half in halves))
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip, extra=LOGGED)
    try:
        window.backend.set('loop-file', 'no')
        window._fields_checked(None, field_check.decide([field_check.Counts(61, 0, 0, 0, 51, 12, 12, 25, 24)] * 6,
                                                        0.9))
        wait(lambda: window._film_running(), shader_warmup.TIMEOUT, lambda: f'the film: {window.field_verdict}')
        wait(lambda: get('eof-reached') is True, 60, 'the end of the file')
        rows = [(int(m[1]), float(m[3])) for m in map(SHOWINFO.search, '\n'.join(window.mpv_lines).splitlines()) if m]
        first, last = min(r[0] for r in rows), max(r[0] for r in rows)
        into = [at for index, at in rows if index == first]
        out = [at for index, at in rows if index == last]
        back = sum(1 for a, b in zip(into, into[1:]) if b < a - 1)
        print(f'\njoined ({"with sound" if sound else "silent"}): {len(into)} frames in, {back} times back, '
              f'{len(out)} out, from {out[0]:.3f} to {out[-1]:.3f}')
        assert len(into) >= 300, len(into)
        assert len(out) >= 0.75 * len(into), (len(into), len(out))
        assert window._film_running() and not errors
    finally:
        window.close()
        app.processEvents()


def test_film_let_go_at_4x_while_deinterlacing_is_off_is_restored_only_under_auto(tmp_path, monkeypatch):
    """Telecined 1080 at 4×: its CPU filters fall behind and the film is let go, the speed in the reason (measured
    at 1080). Deinterlacing Off, then 1×: nothing is restored or said, the reason kept; Auto again at 1×: the film's
    frames are restored, once, the Playback log saying so."""
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    clip = made(tmp_path, 'tc1080-40.mkv', TELECINE.format(s=40) + '[v]', 40)
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, 'vulkan', clip, extra=('--ao=null',))
    note = "the film's frames are restored again"

    def hold(seconds):
        end = time.monotonic() + seconds
        wait(lambda: time.monotonic() >= end, seconds + 5, 'time')
    try:
        wait(lambda: window._film_running(), shader_warmup.TIMEOUT, lambda: f'the film: {window.field_verdict}')
        window.backend.set('loop-file', 'inf')
        window.speed.setValue(4.0)
        wait(lambda: bool(window.pulldown_off), 30, 'the film let go at 4×')
        reason = window.pulldown_off
        assert reason.startswith('the CPU filters it needs fell behind at 4×'), reason
        window.deinterlace.setCurrentText('Off')
        window.speed.setValue(1.0)
        hold(2.5)
        assert window.pulldown_off == reason and not window._film_sent and note not in window.backend.last_log
        assert get('deinterlace') is False
        window.deinterlace.setCurrentText('Auto')
        wait(lambda: window._film_running(), 20, 'the film restored at 1×')
        hold(2.5)
        assert window._film_running() and window.pulldown_off == ''
        assert window.backend.last_log.count(note) == 1, window.backend.last_log[-2000:]
        assert f"Player: Deinterlacing Auto: at 1× {note}" in window.backend.last_log
        assert not errors
    finally:
        window.close()
        app.processEvents()


# PQ's frames are tagged in the graph (setparams): FFmpeg's encoder options alone leave the transfer and primaries
# unknown, and mpv would read the clip as SDR
TEN_BITS = {
    'sdr10': ('format=yuv420p10le', ('-pix_fmt', 'yuv420p10le', '-profile:v', 'high10')),
    'pq10': ('format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc',
             ('-pix_fmt', 'yuv420p10le', '-profile:v', 'high10', '-chroma_sample_location', 'topleft')),
    '422': ('format=yuv422p10le', ('-pix_fmt', 'yuv422p10le', '-profile:v', 'high422')),
}


@pytest.mark.parametrize('api', ['vulkan', 'd3d11'])
@pytest.mark.parametrize('kind', list(TEN_BITS))
def test_ten_bit_film_stays_ten_bits(tmp_path, monkeypatch, api, kind):
    """Field matching reads an 8-bit copy and puts the fields together from the frames as decoded: 10 bits out, PQ's
    transfer and BT.2020 kept, 4:2:2 kept, the chroma location kept (PQ's here top left, mpv's `uhd`)."""
    from test_quality_tiers_mpv import player_on
    monkeypatch.setattr(field_check, 'ENABLED', True)
    monkeypatch.delenv('LUXACRIS_HWDEC', raising=False)
    depth, args = TEN_BITS[kind]
    clip = made(tmp_path, f'{kind}.mkv', TELECINE.format(s=24).replace('format=yuv420p', depth) + '[v]', 24,
                (*H264[:2], *args, *H264[2:]))
    app, window, wait, get, errors = player_on(tmp_path, monkeypatch, api, clip)
    try:
        wait(lambda: window._film_running(), shader_warmup.TIMEOUT, lambda: f'the film: {window.field_verdict}')
        wait(lambda: window.picture_rate().settled, shader_warmup.TIMEOUT, 'the picture rate to settle')
        out, source = get('video-out-params') or {}, get('video-params') or {}
        print(f'\n{kind} on {api}: {window.hwdec} -> {out.get("pixelformat")} {out.get("gamma")} '
              f'{out.get("primaries")} chroma {out.get("chroma-location")} (in {source.get("chroma-location")})')
        assert out.get('pixelformat') == ('yuv422p10' if kind == '422' else 'yuv420p10'), out
        assert out.get('chroma-location') == source.get('chroma-location'), (out, source)
        if kind == 'pq10':
            assert source.get('gamma') == 'pq' and source.get('primaries') == 'bt.2020', source
            assert out.get('gamma') == 'pq' and out.get('primaries') == 'bt.2020', out
            assert out.get('chroma-location') == 'uhd', out
        assert window.picture_rate().fps == pytest.approx(24000 / 1001) and not errors
    finally:
        window.close()
        app.processEvents()
