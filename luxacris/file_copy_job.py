# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's own process: `--copy <job.json>`, started by the player (local_copy), which reads its
messages and may ask it to stop (its mpv ends with it: child_jobs).

It plans the copy with a player of its own, then writes it:

1. The planning player (PlanningWindow) is the local player with the settings and the library in the job's
   folder, both made by the player that started it (prepare), so nothing of the viewer's is written: the
   viewer's settings, and the open video's own state as the viewer's player would save it now (its picture
   choices, its edition, its sound track and offset: the library entry a video opens with). No media session, no
   jump list, no handle on the desktop's HDR switch or display modes; its window off the desktop
   (luxacris.offscreen: never on a screen, never activated), its mpv rendering there, muted and paused. Its
   display is the file (PlanningDisplay), its display setup the file's (file_copy.file_setup).
2. It opens the video at its start, as the player opens a video it knows, keeps the viewer's choices whatever
   they cost (Fit to this GPU: Keep my choices; a file is not played in real time) and gives its picture the
   file's size (file_copy.file_size). It runs without the player's background preparation, so no plugin waits
   for one (the writing mpv compiles its programs before its first picture).
3. Once the player itself has nothing of the picture pending (Planner.pending: the video's picture rate settled,
   Deinterlacing's check with it; no doubler's shader being written, when another picture stands in) and its
   picture has held still, it reads what its mpv holds and the chain it set, makes the file's set of them
   (file_copy.file_options) and closes the player.
4. It runs mpv to write the file (file_copy.command) and reads its progress. The file is whole when mpv ends
   with 0 (the output's own check of its end), drew the picture in the rectangle the set was made for, and
   libplacebo disabled none of its shaders; anything else removes the file and says why.

The file being written (part_file) is this process's own: it gives it the name when whole and removes it at
every other end, the player's "stop" among them (Stop), once its mpv has ended and let go of it.

Messages: one JSON object a line on stdout (say). {"stage": "preparing"},
{"stage": "writing", "position": s, "duration": s, "size": [w, h], "motion": why Motion has no picture or ''},
{"stage": "done"}, {"stage": "failed", "why": text for the viewer}. The exit code: 0 done, 1 failed.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from . import file_copy as F

SETTLE_LIMIT_S = 120.0    # the longest the planning player's picture may take to hold still
LOAD_S = 120.0            # a file on a sleeping network share
SETTLE_S = 1.5            # the player's picture unchanged for this long before it is read
STATUS = 'copy ${=time-pos} ${=duration} ${glsl-shaders-disabled}'
STATUS_LINE = re.compile(r'^copy (?P<position>-?[\d.]+) (?P<duration>-?[\d.]+) ?(?P<disabled>.*)$')
PICTURE_LINE = re.compile(r'The picture (?P<w>\d+)x(?P<h>\d+) at -?\d+,-?\d+ of the \d+x\d+ file')
MESSAGES = f'all=warn,statusline=status,vo/{F.OUTPUT}=info'
PROGRESS_S = 0.5          # the least time between two "writing" messages
LOG = 'copy'              # its own Playback log, beside the players'
MPV_LOG = 'mpv.log'       # the writing mpv's own log, in the job's folder: its lines with their levels
LIBRARY = 'library.json'  # the planning player's library, in the job's folder: the open video's own state
LOG_LINE = re.compile(r'^\[\s*[\d.]+\]\[(?P<level>\w)\]\[(?P<module>[^\]]*)\] (?P<text>.*)$')
STOP = 'stop'             # the player's word on stdin: end the copy


class Failed(Exception):
    """The copy is not made: the reason, in words for the viewer."""


class Stop:
    """The player's word to end the copy: the line STOP on `source` (stdin; local_copy.cancel writes it). The
    writing mpv is ended at once; the copy's process then finds it ended (write), or finds the word while it plans
    (Planner.wait), and ends as a copy that failed: its part removed after its mpv let go of it."""

    def __init__(self, source):
        self.asked = threading.Event()
        self.process = None
        if source is not None:
            threading.Thread(target=self.listen, args=(source,), daemon=True).start()

    def listen(self, source):
        try:
            for line in source:
                if line.strip() == STOP:
                    self.asked.set()
                    if self.process is not None:
                        self.process.kill()
                    return
        except (OSError, ValueError):
            pass                        # no stdin to read (closed with the player): nothing asks

    def watch(self, process):
        """`process`, the writing mpv, ends when the word comes (or came already)."""
        self.process = process
        if self.asked.is_set():
            process.kill()

    def check(self):
        if self.asked.is_set():
            raise Failed('it was cancelled')


def say(stage, **more):
    print(json.dumps({'stage': stage, **more}), flush=True)


# ------------------------------------------------------------------ the job, made by the player that starts it
def prepare(folder, settings, shared, job, record):
    """Write the job to `folder` (made, empty): the planning player's settings (`settings`: the window's own, every
    key copied to local.ini; `shared`: {file name: QSettings} of the stores both players share, copied beside it,
    as a player with injected settings reads them), its library (`record`: the open video's state for its copy,
    local_copy's record, in the form the player saves one, always with the picture's choices: Planner.open ends
    a copy whose video opened without any; kept with the video at its start and the view a file's,
    file_copy.file_extras) and job.json (`job`: source, target, kind, peak, rate, size, encoder). Returns the job
    file's path. The planning player's own differences are set on the copy: its display setup the file's, the
    display's switches off, no Auto crop, no thumbnails."""
    from . import display_output as D
    from .local_library import Library
    from .settings_check import ini_store
    folder = Path(folder)
    (path, _position, duration), kept = record
    Library(folder / LIBRARY).record(path, 0.0, duration, aid=kept.get('aid'),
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

    def read(self, size):
        """(the file's set, file_copy.Plan; the picture's rectangle in the file; the sound track's id or None; the
        edition of a video with several, or None) from the settled player."""
        from . import local_view, picture_status
        window, job = self.window, self.job
        if window.tier_steps or window.motion_slow is not None or window.motion_fit is not None:
            raise Failed('the planning player gave up a step of the picture, which a copy never does')
        if window.preparing():
            raise Failed('the planning player left out ' + ', '.join(window.preparing())
                         + ' until prepared, which a copy never does')
        if self.pending():
            raise Failed(f'the planning player still waited: {self.pending()}')
        for _ in range(5):
            if not self.sized():
                raise Failed("the picture lost the file's size")
            chain, _props = window.picture_sent()
            names = [name for name in self.ask('options') or [] if F.picture_option(name)]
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
        level = F.motion_level(window.motion_auto, window._motion_level(), video, job.get('rate'))
        plan = F.file_options(held, chain, video, window.display_setup(), level, picture, peak=job['peak'],
                              rate=job.get('rate'), audio_offset=window.file_audio_offset(),
                              build=tuple(window.display.options), cap=window.motion_cap())
        track = window.current_audio_track()
        editions = self.ask_all(['edition-list', 'current-edition'])
        several = len(editions.get('edition-list') or ()) > 1 and isinstance(editions.get('current-edition'), int)
        return plan, picture, track.get('id') if track else None, editions['current-edition'] if several else None

    def close(self):
        self.window.close()
        self.app.processEvents()


# ------------------------------------------------------------------ the writing
def cache_arguments():
    """The renderer's arguments for its compiled programs, as the player's own mpv has them."""
    from .backend import GPU_SHADER_CACHE
    return ['--gpu-shader-cache=yes', f'--gpu-shader-cache-dir={GPU_SHADER_CACHE}']


def described(job, plan, size):
    """The copy in a line, for its Playback log: the file's size, rate and encoder, the shaders in its picture and
    why Motion adds none of its own."""
    rate = f"{job['rate']:g} fps" if job.get('rate') else "the video's rate"
    shaders = ', '.join(Path(str(path)).name for path in plan.options.get('glsl-shaders') or ()) or 'none'
    motion = f'; Motion: {plan.motion_off}' if plan.motion_off else ''
    return (f"Copy: {size[0]} × {size[1]} at {rate}, {F.ENCODERS[job['encoder']].codec}, {job['kind'].upper()}; "
            f'shaders: {shaders}{motion}')


def reason(mpv_log):
    """mpv's first error in its log file, '' where it has none (the lines of the log carry their level; what mpv
    prints does not, and a warning may come first there)."""
    try:
        with open(mpv_log, encoding='utf-8', errors='replace') as lines:
            for line in lines:
                found = LOG_LINE.match(line.rstrip())
                if found and found['level'] in ('e', 'f'):
                    return f"{found['text']} ({found['module']})"
    except OSError:
        pass
    return ''


def write(mpv, job, plan, size, picture, mpv_log, track=None, edition=None, stop=None, run=subprocess.Popen,
          log=lambda line: None):
    """Run mpv to the file's end; Failed unless the file is whole. `track`, `edition`: the sound track and the
    edition the planning player plays (file_copy.command); `stop`: the player's word to end (Stop), which ends
    mpv; `mpv_log`: the file mpv logs to, read for its reason where it fails; `log` takes what mpv prints besides
    its progress. What is written to mpv's stderr is not mpv's (an encoder's own lines, as x265's statistics): it
    is read apart, so it never runs into a progress line. mpv has ended, and let go of the file, when this
    returns or raises."""
    from . import child_jobs
    arguments = [*F.command(mpv, job['source'], part_file(job['target']), plan, size, job['encoder'], track, edition,
                            cache_arguments()),
                 f'--msg-level={MESSAGES}', f'--term-status-msg={STATUS}', f'--log-file={mpv_log}']
    process = run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0))
    child_jobs.contain_mpv(process.pid)
    if stop is not None:
        stop.watch(process)
    beside = threading.Thread(target=lambda: [log(raw.decode('utf-8', 'replace').rstrip()) for raw in process.stderr],
                              daemon=True)
    beside.start()
    drawn, disabled, said = None, '', 0.0
    for raw in process.stdout:
        line = raw.decode('utf-8', 'replace').strip()
        status = STATUS_LINE.match(line)
        if status:
            disabled = status['disabled'].strip()
            if disabled and disabled != '(unavailable)':
                process.kill()
                break
            if time.monotonic() - said >= PROGRESS_S:
                said = time.monotonic()
                say('writing', position=float(status['position']), duration=float(status['duration']),
                    size=list(size), motion=plan.motion_off)
            continue
        if line:
            log(line)
        found = PICTURE_LINE.search(line)
        if found:
            drawn = (int(found['w']), int(found['h']))
    code = process.wait()
    beside.join(5)
    if stop is not None:
        stop.check()
    if disabled and disabled != '(unavailable)':
        raise Failed(f'a shader stopped while the copy was written: {disabled}')
    if code != 0:
        raise Failed(f'the video renderer ended with {code}: ' + (reason(mpv_log) or 'no reason given'))
    if drawn != tuple(picture):
        raise Failed(f'the picture was drawn at {drawn}, not at {tuple(picture)} as planned')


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


def run(job_path):
    """Plan and write the job at `job_path`; returns the exit code."""
    from . import player_log
    journal = player_log.get(LOG)
    job_path = Path(job_path)
    job = json.loads(job_path.read_text(encoding='utf-8'))
    part = part_file(job['target'])
    stop = Stop(sys.stdin)
    try:
        app = application()
        say('preparing')
        planner = Planner(app, job, job_path.parent, stop)
        try:
            planner.open()
            size = planner.size()
            planner.settled()
            plan, picture, track, edition = planner.read(size)
            mpv = planner.window.backend.mpv_path
        finally:
            planner.close()
        journal.info(described(job, plan, size))
        write(mpv, job, plan, size, picture, job_path.with_name(MPV_LOG), track, edition, stop, log=journal.info)
        os.replace(part, job['target'])
    except Failed as failure:
        why = str(failure)
    except OSError as error:
        why = f'the copy could not be given its name: {error.strerror}'
    except Exception as error:      # noqa: BLE001 - anything else is said too: nothing waits for an answer
        journal.exception('Copy: stopped')
        why = f'the copy stopped: {type(error).__name__}: {error}'
    else:
        journal.info('Copy: saved')
        say('done')
        return 0
    remove(part)
    journal.info(f'Copy: not saved: {why}')
    say('failed', why=why)
    return 1


def part_file(target):
    """The file the copy is written to, beside `target`, which takes its place only once the copy is whole: a
    file of that name stays as it was until then."""
    target = Path(target)
    return target.with_name(target.name + '.part')


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
