# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's own process: `--copy <job.json>`, started by the player (local_copy), which reads its
messages and may ask it to stop (its mpv ends with it: child_jobs).

It plans the copy with a player of its own, then writes it:

1. The planning player (PlanningWindow) is the local player with the settings and the library in the job's
   folder, both made by the player that started it (prepare), so nothing of the viewer's is written: the
   viewer's settings, and the open video's own state as the viewer's player would save it now (its picture
   choices, its edition, its sound track and offset, the subtitle files added to it: the library entry a video
   opens with), with the subtitle track to draw into the picture as the one it shows. No media session, no jump
   list, no handle on the desktop's HDR switch or display modes; its window off the desktop (luxacris.offscreen:
   never on a screen, never activated), its mpv rendering there, muted and paused. Its display is the file
   (PlanningDisplay), its display setup the file's (file_copy.file_setup).
2. It opens the video at its start, as the player opens a video it knows, keeps the viewer's choices whatever
   they cost (Fit to this GPU: Keep my choices; a file is not played in real time) and gives its picture the
   file's size (file_copy.file_size). It runs without the player's background
   preparation, so no plugin waits for one (the writing mpv compiles its programs before its first picture).
3. Once the player itself has nothing of the picture pending (Planner.pending: the video's picture rate settled,
   Deinterlacing's check with it; no doubler's shader being written, when another picture stands in) and its
   picture has held still, it reads what its mpv holds, the chain it set and the video's tracks (the speakers of
   each sound track it writes in a format as mpv names them once it decodes it: hear), makes the file's set and its
   tracks of them (file_copy.file_options, file_tracks.plan) and closes the player.
4. It writes the file in pieces, in a folder beside it (pieces_folder): the picture alone (file_copy.command), each
   sound track in another format by a sound-only run of mpv (file_tracks.sound_command), then the build's ffmpeg
   program puts them and the tracks kept as they are together into the part file (file_tracks.join_command), and
   mpv reads it back. The file is whole when each mpv ends with 0 (the output's own check of its end), the
   picture was drawn in the rectangle the set was made for, libplacebo disabled none of its shaders, ffmpeg ended
   with 0 and the file read back holds the tracks planned with its picture's length (file_tracks.check); anything
   else removes the part and the pieces and says why.

The file being written (part_file) and the pieces' folder (pieces_folder) are this process's own where it made
them (claim: each only where none is there, said in the job's folder, MADE): it gives the file the name when
whole, at one point the player's "stop" (Stop) also takes, and removes what it made at every other end, once the
program writing has ended and let go of it. Nothing it did not make is removed.

Messages: one JSON object a line on stdout (say). {"stage": "preparing"},
{"stage": "writing", "step": "picture", "position": s, "duration": s or null, "size": [w, h], "motion": why
Motion has no picture or ''}, {"stage": "writing", "step": "sound", "track": n, "of": m, "position", "duration"},
{"stage": "writing", "step": "join", "position", "duration"}, {"stage": "done"},
{"stage": "failed", "why": text for the viewer}. The exit code: 0 done, 1 failed.
"""
import collections
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import NamedTuple

from . import file_copy as F, file_tracks as T

SETTLE_LIMIT_S = 120.0    # the longest the planning player's picture may take to hold still
LOAD_S = 120.0            # a file on a sleeping network share
SETTLE_S = 1.5            # the player's picture unchanged for this long before it is read
STATUS = 'copy ${=time-pos} ${=duration} ${glsl-shaders-disabled}'
NUMBER = r'-?[\d.]+|\(unavailable\)'
STATUS_LINE = re.compile(rf'^copy (?P<position>{NUMBER}) (?P<duration>{NUMBER}) ?(?P<disabled>.*)$')
PICTURE_LINE = re.compile(r'The picture (?P<w>\d+)x(?P<h>\d+) at -?\d+,-?\d+ of the \d+x\d+ file')
MESSAGES = f'all=warn,statusline=status,vo/{F.OUTPUT}=info'
PROGRESS_S = 0.5          # the least time between two "writing" messages
LOG = 'copy'              # its own Playback log, beside the players'
MPV_LOG = 'mpv.log'       # the writing mpv's own log, in the job's folder: its lines with their levels
MADE = 'made.json'        # what the copy made beside its file, in the job's folder (claim; local_copy reads it)
LIBRARY = 'library.json'  # the planning player's library, in the job's folder: the open video's own state
LOG_LINE = re.compile(r'^\[\s*[\d.]+\]\[(?P<level>\w)\]\[(?P<module>[^\]]*)\] (?P<text>.*)$')
STOP = 'stop'             # the player's word on stdin: end the copy
FULL = 256 * 1024 * 1024  # bytes: a drive with less free is full, for a copy that failed there


class Failed(Exception):
    """The copy is not made: the reason, in words for the viewer."""


class Stop:
    """The player's word to end the copy: the line STOP on `source` (stdin; local_copy.cancel writes it). The
    program writing is ended at once; the copy's process then finds it ended (write), or finds the word while it
    plans (Planner.wait), and ends as a copy that failed: its part and pieces removed after the program let go of
    them."""

    def __init__(self, source):
        self.asked = threading.Event()
        self.process = None
        self.lock = threading.Lock()        # the word and the file's name: one comes first (commit)
        if source is not None:
            threading.Thread(target=self.listen, args=(source,), daemon=True).start()

    def listen(self, source):
        try:
            for line in source:
                if line.strip() == STOP:
                    with self.lock:
                        self.asked.set()
                    if self.process is not None:
                        self.process.kill()
                    return
        except (OSError, ValueError):
            pass                        # no stdin to read (closed with the player): nothing asks

    def watch(self, process):
        """`process`, the program writing now, ends when the word comes (or came already)."""
        self.process = process
        if self.asked.is_set():
            process.kill()

    def check(self):
        if self.asked.is_set():
            raise Failed('it was cancelled')

    def commit(self, part, target):
        """Give the whole part the target's name, unless the word came first: after this the copy is saved, a
        word that comes later included."""
        with self.lock:
            self.check()
            os.replace(part, target)


def say(stage, **more):
    print(json.dumps({'stage': stage, **more}), flush=True)


# ------------------------------------------------------------------ the job, made by the player that starts it
def prepare(folder, settings, shared, job, record):
    """Write the job to `folder` (made, empty): the planning player's settings (`settings`: the window's own, every
    key copied to local.ini; `shared`: {file name: QSettings} of the stores both players share, copied beside it,
    as a player with injected settings reads them), its library (`record`: the open video's state for its copy,
    local_copy's record, in the form the player saves one, always with the picture's choices: Planner.open ends
    a copy whose video opened without any; kept with the video at its start, the view a file's,
    file_copy.file_extras, the subtitle files added to the video and, as the track shown, the one the copy
    draws into its picture or none) and job.json (`job`: source, target, kind, peak, rate, size, encoder, the
    tracks: local_copy.CopyFeature.job). Returns the job file's path. The planning player's own differences are
    set on the copy: its display setup the file's, the display's switches off, no Auto crop, no thumbnails."""
    from . import display_output as D
    from .local_library import Library
    from .settings_check import ini_store
    folder = Path(folder)
    (path, _position, duration), kept = record
    drawn = job.get('drawn') or {}
    Library(folder / LIBRARY).record(path, 0.0, duration, aid=kept.get('aid'),
                                     sid=None if drawn.get('file') else drawn.get('id') or 'no',
                                     external_subs=kept.get('external_subs') or (),
                                     sid_external=drawn.get('file') or None,
                                     extras=F.file_extras(kept.get('extras')))
    copies = {'local.ini': settings, **shared}
    for name, source in copies.items():
        store = ini_store(folder / name)
        for key in source.allKeys():
            store.setValue(key, source.value(key))
        if name == 'local.ini':
            setup = F.file_setup(D.load_display({key: source.value(f'display/{key}')
                                                 for key in D.dump_display(D.DisplaySetup())}),
                                 job['kind'], job['peak'])
            for key, value in D.dump_display(setup).items():
                store.setValue(f'display/{key}', value)
            for key, value in (('display/refresh_match', 'off'), ('display/hdr_switch', 'off'),
                               ('view/auto_crop', False), ('previews/mode', 'off'), ('queue/items', '')):
                store.setValue(key, value)
        store.sync()
    path = folder / 'job.json'
    path.write_text(json.dumps(job, indent=1), encoding='utf-8')
    return path


# ------------------------------------------------------------------ the planning player
def planning_classes():
    """(PlanningWindow, PlanningDisplay): made once Qt and the player are imported."""
    from .display_integration import DisplayIntegration
    from .local_app import LocalPlayerWindow

    class PlanningDisplay(DisplayIntegration):
        """The planning player's display is the file, not the monitor its window is parked beside."""
        file_kind = 'sdr'

        def probe(self):
            super().probe()
            self.info = F.file_display(self.file_kind)
            return self.info

    class PlanningWindow(LocalPlayerWindow):
        LOG_NAME = LOG
        display_class = PlanningDisplay

        def mpv_arguments(self):
            return [*super().mpv_arguments(), '--pause=yes']

    return PlanningWindow, PlanningDisplay


class Reading(NamedTuple):
    """What the settled planning player gives the writing: the file's set (file_copy.Plan), the picture's
    rectangle in the file, the edition of a video with several (None) and the file's tracks (file_tracks.plan's,
    each with its offset)."""
    plan: F.Plan
    picture: tuple
    edition: object
    tracks: list


class Planner:
    """The planning player for one job, and what is read from it."""

    def __init__(self, app, job, folder, stop):
        from . import local_hdr, local_refresh, local_shell
        from .local_library import Library
        from .offscreen import park_all
        from .settings_check import ini_store
        self.app, self.job, self.stop = app, job, stop
        # this process serves no desktop: no media session or jump list, and no handle on Windows HDR or the
        # display's modes (a player's start otherwise restores what a crashed one left switched)
        local_shell.SMTC_ENABLED = local_shell.JUMPLIST_ENABLED = False
        local_hdr.SYSTEM = local_refresh.SYSTEM = None
        window_class, display_class = planning_classes()
        display_class.file_kind = job['kind']
        self.window = window_class(settings=ini_store(Path(folder) / 'local.ini'),
                                   library=Library(Path(folder) / LIBRARY))
        self.errors, self.replies = [], {}
        backend = self.window.backend
        backend.error.connect(self.errors.append)
        backend.event.connect(lambda m: self.replies.update({m['request_id']: m}) if 'request_id' in m else None)
        park_all(self.window)
        self.window.show()

    # -------------------------------------------------------------- waiting and asking
    def wait(self, condition, seconds, what):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return
            self.stop.check()
            if self.window.backend.failed:
                raise Failed(f'the video renderer stopped: {(self.errors or ["no reason given"])[-1]}')
            time.sleep(0.02)
        raise Failed(what)

    def pause(self, seconds):
        end = time.monotonic() + seconds
        self.wait(lambda: time.monotonic() >= end, seconds + 5, '')

    def ask_all(self, names, seconds=60.0):
        """{name: value} of mpv's properties `names`; a property mpv does not have is left out."""
        backend = self.window.backend
        asked = {backend.command('get_property', name): name for name in names}
        self.wait(lambda: all(request in self.replies for request in asked), seconds,
                  'the video renderer did not answer')
        out = {}
        for request, name in asked.items():
            reply = self.replies.pop(request)
            if reply.get('error') == 'success':
                out[name] = reply.get('data')
        return out

    def ask(self, name):
        return self.ask_all([name]).get(name)

    # -------------------------------------------------------------- the steps
    def open(self):
        window, job = self.window, self.job
        self.wait(lambda: window.backend.connected, 60, 'the video renderer did not start')
        if window.render_api() not in (None, 'vulkan'):
            raise Failed('a copy is written with Vulkan, which the video renderer does not run on here')
        window.open_path(job['source'], start=0)
        self.wait(lambda: window.loaded and bool(window.video_params), LOAD_S, 'the video did not open')
        from . import local_film
        if not local_film.feature_of(window).restored:
            # the job's library gave the open no entry (it knows a video by its file's size too): the video has
            # the settings' picture, not the one the copy was asked of
            raise Failed('the video file changed while its copy was prepared')
        window.backend.set('pause', True)
        self.wait(lambda: window.paused, 20, 'the video did not pause')
        # after the video's own choices (set as it opened), of which Fit to this GPU is one
        window.set_picture({'gpuFit': 'Keep my choices'})
        from . import local_view
        view = local_view.feature_of(window)
        if (view.mode, view.zoom, view.crop) != ('fit', 0.0, ''):
            raise Failed('the picture size of the copy is not Fit')
        self.wait(lambda: window.display.kind() is not None, 30, "the video's kind (SDR or HDR) was not read")
        if window.display.kind() != job['kind']:
            raise Failed(f"the video reads as {window.display.kind().upper()} here, not as {job['kind'].upper()}")

    def size(self):
        """Give the picture the file's size, in the screen's pixels; returns it."""
        import ctypes
        out = self.ask('video-out-params') or {}
        shape = (out.get('dw'), out.get('dh'))
        if not all(isinstance(side, int) and side > 0 for side in shape):
            raise Failed("the video's size was not read")
        if str(out.get('rotate') or 0) in ('90', '270'):
            shape = shape[::-1]
        size = F.file_size(shape, self.job['size'])
        surface = int(self.window.video.winId())
        NOMOVE, NOZORDER, NOACTIVATE = 0x0002, 0x0004, 0x0010

        def sized():
            ctypes.windll.user32.SetWindowPos(surface, None, 0, 0, size[0], size[1], NOMOVE | NOZORDER | NOACTIVATE)
            osd = self.ask('osd-dimensions') or {}
            return (osd.get('w'), osd.get('h')) == size
        self.wait(sized, 30, f"the picture did not take the file's size, {size[0]} × {size[1]}")
        self.sized = sized
        return size

    def pending(self):
        """What the planning player's picture still waits for, in the player's own record ('' when nothing): the
        video's picture rate (the first frame through mpv's filters, Deinterlacing Auto's check and mpv's taking
        of its verdict), one of Your shaders whose file is still read or checked, and a doubler's shader being
        written, when another picture stands in."""
        window = self.window
        if not window.picture_rate().settled:
            return "the video's picture rate was not settled (Deinterlacing's check)"
        waiting = [state.entry.name for state in window.your_shaders.states if state.wanted and state.waiting]
        if waiting:
            return f"Your shaders: {', '.join(waiting)} not ready"
        return window.double_awaited()

    def settled(self):
        """Wait until the player's picture for this output is whole and holds still: nothing of it pending, the
        output's signal the file's, the picture sent and unchanged for SETTLE_S at the file's size."""
        window, kind = self.window, self.job['kind']
        seen = {'at': time.monotonic(), 'sent': None}

        def whole():
            sent = window.picture_sent()
            if self.pending() or sent is None or window.output_trc() != ('sdr' if kind == 'sdr' else 'pq'):
                seen['sent'] = None
                return False
            if seen['sent'] is not sent:
                seen['sent'], seen['at'] = sent, time.monotonic()
            return time.monotonic() - seen['at'] >= SETTLE_S
        try:
            self.wait(whole, SETTLE_LIMIT_S, "the planning player's picture did not hold still")
        except Failed:
            self.stop.check()
            if self.pending():
                raise Failed(f'the planning player still waited: {self.pending()}') from None
            raise

    def drawn(self):
        """The planning player's track (its track-list entry) the copy draws into its picture (the one it shows,
        prepare), None for none; Failed where it shows another than asked."""
        wanted = self.job.get('drawn')
        if not wanted:
            return None
        track = self.match('sub', wanted)
        shown = self.window.subtitles.currentData()
        if shown != track.get('id'):
            raise Failed('the subtitle track to draw into the picture was not shown by the planning player')
        return track

    def match(self, kind, wanted):
        """The planning player's track of `kind` for a job's track (local_copy.CopyFeature.job): a track of the
        video by mpv's id, one of another file by that file and its id there."""
        from .local_copy import same_file
        for track in self.window.media_tracks:
            if track.get('type') != kind:
                continue
            if wanted.get('file'):
                own = str(track.get('external-filename') or '')
                if track.get('external') and track.get('src-id') == wanted.get('src') and (
                        os.path.normcase(own) == os.path.normcase(wanted['file']) or same_file(own, wanted['file'])):
                    return track
            elif not track.get('external') and track.get('id') == wanted.get('id') \
                    and str(track.get('codec') or '') == wanted.get('codec'):
                return track
        if wanted.get('file'):
            raise Failed(f"the subtitle file {Path(wanted['file']).name} was not opened with the video")
        raise Failed('the video file changed while its copy was prepared: a track chosen is not in it')

    def read(self, size):
        """The settled player's Reading."""
        from . import local_view, picture_status
        window, job = self.window, self.job
        if window.tier_steps or window.motion_slow is not None or window.motion_fit is not None:
            raise Failed('the planning player gave up a step of the picture, which a copy never does')
        if window.preparing():
            raise Failed('the planning player left out ' + ', '.join(window.preparing())
                         + ' until prepared, which a copy never does')
        if self.pending():
            raise Failed(f'the planning player still waited: {self.pending()}')
        drawn = self.drawn()
        for _ in range(5):
            if not self.sized():
                raise Failed("the picture lost the file's size")
            chain, _props = window.picture_sent()
            names = [name for name in self.ask('options') or []
                     if F.picture_option(name) or (drawn is not None and F.subtitle_option(name))]
            infos = self.ask_all([f'option-info/{name}' for name in names])
            values = self.ask_all([f'options/{name}' for name in names])
            held = {name: values[f'options/{name}'] for name in names
                    if f'options/{name}' in values and 'default-value' in (infos.get(f'option-info/{name}') or {})
                    and values[f'options/{name}'] != infos[f'option-info/{name}']['default-value']}
            if window.picture_sent() is not None and window.picture_sent()[0] is chain \
                    and [str(p) for p in held.get('glsl-shaders') or []] == list(chain):
                break
            self.pause(SETTLE_S)        # the player set its picture again meanwhile: read once it holds still
        else:
            raise Failed("the planning player's picture did not hold still")
        picture = picture_status.video_rect(self.ask('osd-dimensions'))
        if picture is None:
            raise Failed("the picture's place in the file was not read")
        view = local_view.feature_of(window)
        if (view.mode, view.zoom, view.crop) != ('fit', 0.0, ''):
            raise Failed('the picture size of the copy is not Fit')
        video = F.Video(window.filtered_fps(), job['kind'], int((window.video_params or {}).get('rotate') or 0))
        if not video.fps:
            raise Failed("the video's frame rate was not read")
        tracks = list(window.media_tracks)
        files = list(dict.fromkeys(str(t.get('external-filename')) for t in sorted(
            (t for t in tracks if t.get('type') == 'sub' and t.get('external') and t.get('external-filename')),
            key=lambda t: t.get('id') or 0)))
        state = self.ask_all(['edition-list', 'current-edition', 'current-demuxer', 'demuxer-start-time'])
        # the source's own start, where the player's timeline starts (the pieces' own: file_tracks)
        start = float(state.get('demuxer-start-time') or 0.0)
        # the viewer's subtitle delay (the planning mpv's holds its own Motion's lag too)
        sub_delay = float(job.get('sub_delay') or 0.0)
        level = F.motion_level(window.motion_auto, window._motion_level(), video, job.get('rate'))
        plan = F.file_options(held, chain, video, window.display_setup(), level, picture, peak=job['peak'],
                              rate=job.get('rate'), audio_offset=window.file_audio_offset(),
                              build=tuple(window.display.options), cap=window.motion_cap(),
                              drawn=None if drawn is None else drawn.get('id'),
                              subtitle_files=files if drawn is not None else (), sub_delay=sub_delay)
        playing = window.current_audio_track()
        several = len(state.get('edition-list') or ()) > 1 and isinstance(state.get('current-edition'), int)
        edition = state['current-edition'] if several else None
        sound = [(self.match('audio', t)['id'], t) for t in job.get('sound') or ()]
        chosen = {**{('audio', id): t['how'] for id, t in sound},
                  **{('sub', self.match('sub', t)['id']): t['how'] for t in job.get('subtitles') or ()}}
        written = {id for id, t in sound if t['how'] in T.SOUND}
        tracks = [hear(window.backend.mpv_path, job['source'], t, edition)
                  if t.get('type') == 'audio' and t.get('id') in written else t for t in tracks]
        try:
            planned = T.plan(tracks, chosen, job['source'], state.get('current-demuxer') == T.TIMELINE,
                             playing=playing.get('id') if playing else None,
                             delays={'audio': plan.options.get(F.DELAY, 0.0), 'sub': sub_delay + plan.lag},
                             start=start, drawn=None if drawn is None else drawn.get('id'),
                             layouts={id: t['layout'] for id, t in sound if t.get('layout')})
        except ValueError as why:
            raise Failed(str(why)) from None
        return Reading(plan, picture, edition, planned)

    def close(self):
        self.window.close()
        self.app.processEvents()


# ------------------------------------------------------------------ the writing
def cache_arguments():
    """The renderer's arguments for its compiled programs, as the player's own mpv has them."""
    from .backend import GPU_SHADER_CACHE
    return ['--gpu-shader-cache=yes', f'--gpu-shader-cache-dir={GPU_SHADER_CACHE}']


def described(job, reading, size):
    """The copy in a line, for its Playback log: the file's size, rate and encoder, the shaders in its picture,
    why Motion adds none of its own, and its tracks."""
    plan = reading.plan
    rate = f"{job['rate']:g} fps" if job.get('rate') else "the video's rate"
    shaders = ', '.join(Path(str(path)).name for path in plan.options.get('glsl-shaders') or ()) or 'none'
    motion = f'; Motion: {plan.motion_off}' if plan.motion_off else ''
    tracks = ', '.join(f"{t.kind} {t.id} {'kept' if t.how == T.KEEP else t.how}" for t in reading.tracks) or 'none'
    drawn = plan.options.get('sid')
    return (f"Copy: {size[0]} × {size[1]} at {rate}, {F.ENCODERS[job['encoder']].codec}, {job['kind'].upper()}; "
            f"shaders: {shaders}{motion}; tracks: {tracks}"
            + (f'; subtitles {drawn} in the picture' if drawn not in (None, 'no') else ''))


def reason(mpv_log, ran=None):
    """mpv's first error in its log file (the lines of the log carry their level; what mpv prints does not, and a
    warning may come first there), else what the run `ran` said last (a run that ends at once leaves its log
    short); '' where neither has one."""
    try:
        with open(mpv_log, encoding='utf-8', errors='replace') as lines:
            for line in lines:
                found = LOG_LINE.match(line.rstrip())
                if found and found['level'] in ('e', 'f'):
                    return f"{found['text']} ({found['module']})"
    except OSError:
        pass
    return ran.said[-1] if ran is not None and ran.said else ''


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


class Ran(NamedTuple):
    """What a run of mpv printed: its exit code, the rectangle its output drew the picture in, the shaders
    libplacebo disabled, the length played (None where not said) and the last lines it said besides its status
    (SAID; stdout and stderr alike: a refusal of the build's comes on stdout)."""
    code: int
    drawn: tuple
    disabled: str
    duration: float
    said: tuple = ()


SAID = 40                   # the lines of what an mpv run said that the job keeps


def run_mpv(arguments, message, stop=None, run=subprocess.Popen, log=lambda line: None):
    """Run mpv's `arguments` (an encode, its status lines STATUS) to their end, saying its progress as `message`
    ({step: ...}) adds to it; `log` takes what it prints besides. What is written to mpv's stderr is not mpv's (an
    encoder's own lines, as x265's statistics): it is read apart, so it never runs into a progress line. mpv has
    ended, and let go of its file, when this returns."""
    from . import child_jobs
    process = run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
    child_jobs.contain_mpv(process.pid)
    if stop is not None:
        stop.watch(process)
    said_lines = collections.deque(maxlen=SAID)

    def say_line(line):
        if line:
            said_lines.append(line)
            log(line)
    beside = threading.Thread(
        target=lambda: [say_line(raw.decode('utf-8', 'replace').rstrip()) for raw in process.stderr], daemon=True)
    beside.start()
    # said: when progress was said last; never yet, so the first is said at once, whatever the clock reads
    drawn, disabled, said, first, duration = None, '', float('-inf'), None, None
    for raw in process.stdout:
        line = raw.decode('utf-8', 'replace').strip()
        status = STATUS_LINE.match(line)
        if status:
            disabled = status['disabled'].strip()
            if disabled and disabled != '(unavailable)':
                process.kill()
                break
            position, duration = number(status['position']), number(status['duration'])
            if position is not None and first is None:
                first = position        # the run's first time: progress counts from there
            if position is not None and time.monotonic() - said >= PROGRESS_S:
                said = time.monotonic()
                say('writing', **message, position=max(0.0, position - first), duration=duration)
            continue
        say_line(line)
        found = PICTURE_LINE.search(line)
        if found:
            drawn = (int(found['w']), int(found['h']))
    code = process.wait()
    beside.join(5)
    return Ran(code, drawn, disabled if disabled != '(unavailable)' else '', duration, tuple(said_lines))


def run_ffmpeg(arguments, message, duration, stop=None, run=subprocess.Popen):
    """Run the build's ffmpeg program's `arguments` (join_command's) to their end, saying its progress as
    `message` adds to it (`duration`: the file's length, s, None where not known); (its exit code, its errors)."""
    from . import child_jobs
    process = run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
    child_jobs.contain_mpv(process.pid)
    if stop is not None:
        stop.watch(process)
    errors = []
    beside = threading.Thread(target=lambda: errors.extend(raw.decode('utf-8', 'replace').strip()
                                                           for raw in process.stderr), daemon=True)
    beside.start()
    said = float('-inf')        # never yet: the first progress line is said at once (run_mpv)
    for raw in process.stdout:
        found = T.PROGRESS.match(raw.decode('utf-8', 'replace').strip())
        if found and time.monotonic() - said >= PROGRESS_S:
            said = time.monotonic()
            say('writing', **message, position=int(found[1]) / 1e6, duration=duration)
    code = process.wait()
    beside.join(5)
    return code, [line for line in errors if line]


def encoder_refusal(mpv_log, ran=None):
    """mpv's words where the encoder did not start (its own refusal, ENCODER_REFUSED), in its log or in what the run
    `ran` said, else None."""
    try:
        text = Path(mpv_log).read_text(encoding='utf-8', errors='replace')
    except OSError:
        text = ''
    text += '\n'.join(ran.said if ran is not None else ())
    return text if any(words in text for words in ENCODER_REFUSED) else None


# mpv's own words where the encoder it was given did not open (common/encode_lavc.c)
ENCODER_REFUSED = ('Could not initialize encoder', 'Could not open encoder')
# The sizes an encoder takes on this GPU, where its refusal names them (AMD's: the build's ffmpeg-0004-*)
SIZES_TAKEN = re.compile(r'The encoder takes pictures of (\d+)x(\d+) to (\d+)x(\d+) on this GPU, not (\d+)x(\d+)')


def picture_failed(job, size, ran, mpv_log):
    """The viewer's words for a picture mpv did not write."""
    refused = encoder_refusal(mpv_log, ran)
    if refused is not None:
        name = F.ENCODERS[job['encoder']].label.split(' · ')[0]
        other = '' if job['encoder'] == 'x265' else ', or the encoder x265'
        taken = SIZES_TAKEN.search(refused)
        if taken:
            low, high, own = (' × '.join(taken.group(n, n + 1)) for n in (1, 3, 5))
            return (f'the encoder {name} takes pictures of {low} to {high} on this GPU, not {own}: choose a size '
                    f"inside them{other} (its own words are in the copy's Playback log)")
        rate = f"{job['rate']:g} fps" if job.get('rate') else "the video's frame rate"
        return (f'the encoder {name} did not start for a picture of {size[0]} × {size[1]} at {rate}: try another '
                f"size{other} (its own words are in the copy's Playback log)")
    return f'the video renderer ended with {ran.code}: ' + (reason(mpv_log, ran) or 'no reason given')


def sound_failed(track, place, count, ran, mpv_log):
    """The viewer's words for a sound track (`track`, plan's: the `place` of `count` written by mpv) not written."""
    head = f'sound track {place} of {count} was not written: '
    if encoder_refusal(mpv_log, ran) is not None:
        layout = '' if track.layout == 'auto' else f' in {T.layout_label(track.layout)}'
        return (head + f'the encoder of {T.SOUND[track.how].label} did not start for this track{layout}: choose '
                f"another format for it (its own words are in the copy's Playback log)")
    return head + f'mpv ended with {ran.code}: ' + (reason(mpv_log, ran) or 'no reason given')


def write(mpv, job, reading, size, mpv_log, stop=None, run=subprocess.Popen, log=lambda line: None):
    """Write the file's part (part_file) from its pieces (pieces_folder); Failed unless it is whole. `reading`:
    the planning player's (Reading); `stop`: the player's word to end (Stop), which ends the program writing;
    `mpv_log`: the file each mpv logs to, read for its reason where it fails; `log` takes what the programs print
    besides their progress. Each program has ended, and let go of its file, when this returns or raises."""
    target = Path(job['target'])
    part, pieces = part_file(target), pieces_folder(target)        # the job's own (claim)
    picture = pieces / 'picture.mkv'
    plan = reading.plan
    logged = [f'--msg-level={MESSAGES}', f'--term-status-msg={STATUS}', f'--log-file={mpv_log}']
    ran = run_mpv([*F.command(mpv, job['source'], picture, plan, size, job['encoder'], None, reading.edition,
                              cache_arguments()), *T.PIECE, *logged],
                  {'step': 'picture', 'size': list(size), 'motion': plan.motion_off}, stop, run, log)
    if stop is not None:
        stop.check()
    if ran.disabled:
        raise Failed(f'a shader stopped while the copy was written: {ran.disabled}')
    if ran.code != 0:
        raise Failed(picture_failed(job, size, ran, mpv_log))
    if ran.drawn != tuple(reading.picture):
        raise Failed(f'the picture was drawn at {ran.drawn}, not at {tuple(reading.picture)} as planned')
    start = first_time(mpv, picture, run)          # on the player's timeline, as the piece is (file_tracks)
    if start is None:
        raise Failed('the picture written could not be read back')
    sounds = [t for t in reading.tracks if t.how in T.SOUND]
    written = {}
    for place, track in enumerate(sounds, start=1):
        written[track.id] = pieces / f'sound-{track.id}.mka'
        step = {'step': 'sound', 'track': place, 'of': len(sounds)}
        say('writing', **step, position=0.0, duration=ran.duration)        # the step is said as it starts
        done = run_mpv([*T.sound_command(mpv, job['source'], written[track.id], track, start, reading.edition),
                        *logged], step, stop, run, log)
        if stop is not None:
            stop.check()
        if done.code != 0:
            raise Failed(sound_failed(track, place, len(sounds), done, mpv_log))
        back = read_back(mpv, written[track.id], run)       # in the layout planned
        differs = 'it could not be read back' if back is None else T.layout_read(track, back[0])
        if differs:
            raise Failed(f'sound track {place} of {len(sounds)} was not written as planned: {differs}')
    say('writing', step='join', position=0.0, duration=ran.duration)
    code, errors = run_ffmpeg(T.join_command(T.ffmpeg_path(mpv), picture, written, reading.tracks, start, part),
                              {'step': 'join'}, ran.duration, stop, run)
    for line in errors:
        log(line)
    if stop is not None:
        stop.check()
    if code != 0:
        raise Failed(f'the file was not put together: ffmpeg ended with {code}: '
                     + (errors[-1] if errors else 'no reason given'))
    back = read_back(mpv, part, run)
    whole = read_back(mpv, picture, run)
    if back is None or whole is None:
        raise Failed('the file written could not be read back')
    # mpv's length of a piece on the player's timeline is its end there
    differs = T.check(T.planned(reading.tracks), back[0], whole[1] - start if whole[1] else None, back[1])
    if differs:
        raise Failed(f'the file written is not the one planned: {differs}')


def first_time(mpv, picture, run=subprocess.Popen):
    """The picture piece's first time on the player's timeline, which is the piece's own (no picture is before 0
    there), as the build's ffmpeg reads it (None where it reads none)."""
    process = run(T.first_time_command(T.ffmpeg_path(mpv), picture), stdout=subprocess.PIPE,
                  stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    out, _ = process.communicate(timeout=120)
    return T.first_time(out.decode('utf-8', 'replace'))


def hear(mpv, source, track, edition=None, run=subprocess.Popen):
    """Sound track `track` (mpv's track-list entry) with its speakers as mpv names them once it decodes it: read by
    a helper mpv (file_tracks.hear_command) where the track list names them by its channels alone ('' where it names
    none)."""
    if T.named(str(track.get('demux-channels') or '')):
        return track
    process = run(T.hear_command(mpv, source, track['id'], edition), stdout=subprocess.PIPE,
                  stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    out, _ = process.communicate(timeout=120)
    return {**track, 'demux-channels': T.heard(out.decode('utf-8', 'replace'), track['id'])}


def read_back(mpv, path, run=subprocess.Popen):
    """What a helper mpv reads of a written file: file_tracks.read_back's (tracks, length), None where it reads
    nothing."""
    process = run(T.read_back_command(mpv, path), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                  stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    out, _ = process.communicate(timeout=120)
    return T.read_back(out.decode('utf-8', 'replace'))


def application():
    """The copy's process made its own, for good: Windows' error boxes off, the application with the player's
    look and Qt's own dialogs, and every window and mpv of it off the user's desktop
    (package_check.keep_off_desktop). -> the application."""
    from .package_check import keep_off_desktop, quiet_system_errors
    quiet_system_errors()               # before Qt and the player load, before mpv starts
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QApplication
    from .app import STYLE
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    app = QApplication(sys.argv[:1])
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    keep_off_desktop(app)
    return app


def full(target):
    """The words for a copy that failed on a drive with no room left (FULL), '' where it has room."""
    try:
        free = shutil.disk_usage(Path(target).parent).free
    except OSError:
        return ''
    if free >= FULL:
        return ''
    return (f'the drive of {Path(target).parent} is full: a copy needs room for about twice its size there until '
            'it is put together')


def claim(folder, target):
    """Make the copy's pieces folder and its part file beside `target`, each only where none is there, and say
    each in the job's `folder` (MADE) as it is made: a copy, and the player's sweep after one that died, remove
    what it made and nothing else. -> [what was made]; Failed where one is there already (another copy writes
    to that file, or one left it)."""
    made, record = [], Path(folder) / MADE
    for path, make in ((pieces_folder(target), lambda path: path.mkdir()),
                       (part_file(target), lambda path: open(path, 'xb').close())):
        try:
            make(path)
        except FileExistsError:
            unmake(made)                    # both or neither, and the record no longer lists it
            record.write_text('[]', encoding='utf-8')
            raise Failed(f'{path.name} is in the way beside it: another copy writes to that file, or left it') from None
        made.append(path)
        record.write_text(json.dumps([str(p) for p in made]), encoding='utf-8')
    return made


def made(folder):
    """What a copy made beside its file, as its job's `folder` says (claim): its part file and its pieces
    folder, by those names only; [] where it says nothing."""
    try:
        paths = json.loads((Path(folder) / MADE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [Path(p) for p in paths if isinstance(p, str) and p.endswith(('.part', '.pieces'))] \
        if isinstance(paths, list) else []


def unmake(paths):
    """Remove what a copy made (made's), a pieces folder with what is in it."""
    for path in paths:
        if path.name.endswith('.pieces'):
            shutil.rmtree(path, ignore_errors=True)
        else:
            remove(path)


def run(job_path):
    """Plan and write the job at `job_path`; returns the exit code."""
    from . import player_log
    journal = player_log.get(LOG)
    job_path = Path(job_path)
    job = json.loads(job_path.read_text(encoding='utf-8'))
    part, mine = part_file(job['target']), []
    stop = Stop(sys.stdin)
    try:
        app = application()
        say('preparing')
        planner = Planner(app, job, job_path.parent, stop)
        try:
            planner.open()
            size = planner.size()
            planner.settled()
            reading = planner.read(size)
            mpv = planner.window.backend.mpv_path
        finally:
            planner.close()
        journal.info(described(job, reading, size))
        if not T.ffmpeg_path(mpv).is_file():
            raise Failed(f'this mpv build has no ffmpeg program beside it ({T.ffmpeg_path(mpv).name})')
        mine = claim(job_path.parent, job['target'])
        write(mpv, job, reading, size, job_path.with_name(MPV_LOG), stop, log=journal.info)
        stop.commit(part, job['target'])
    except Failed as failure:
        why = str(failure)
    except OSError as error:
        why = f'the copy could not be given its name: {error.strerror}'
    except Exception as error:      # noqa: BLE001 - anything else is said too: nothing waits for an answer
        journal.exception('Copy: stopped')
        why = f'the copy stopped: {type(error).__name__}: {error}'
    else:
        unmake(mine)                    # the pieces (the part has the target's name now)
        journal.info('Copy: saved')
        say('done')
        return 0
    why = full(job['target']) or why
    unmake(mine)
    journal.info(f'Copy: not saved: {why}')
    say('failed', why=why)
    return 1


def part_file(target):
    """The file the copy is written to, beside `target`, which takes its place only once the copy is whole: a
    file of that name stays as it was until then."""
    target = Path(target)
    return target.with_name(target.name + '.part')


def pieces_folder(target):
    """The folder of the copy's pieces beside `target` (a copy needs about twice its size there until it is put
    together): never in the system's temporary folder, which may be on a smaller drive."""
    target = Path(target)
    return target.with_name(target.name + '.pieces')


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
