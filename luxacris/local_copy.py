# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Processed copy in the local player: the Video page's row and its page (the file's size, frame rate, HDR peak
and encoder, Save a copy…, the progress and Cancel).

The copy is planned and written by a process of its own (luxacris.file_copy_job), which this feature starts with a
job (file_copy_job.prepare: the viewer's settings and the open video's own state copied to the job's folder, the
video and the choices here), reads (its messages, one JSON object a line) and can ask to stop. The file being
written is that process's own. What a file's picture is belongs to luxacris.file_copy. A choice that cannot be taken says why on its own row (design 10 R6); nothing stands in for
it.
"""
import json
import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QFileDialog

from . import file_copy as F
from .local_features import Feature
from .picture_status import Reason
from .player_ui import osd_literal

PAGE, SIZE_PAGE, RATE_PAGE, PEAK_PAGE, ENCODER_PAGE = 'copy', 'copy_size', 'copy_rate', 'copy_peak', 'copy_encoder'
TITLE = 'Processed copy'
GLYPH = 'content-save-outline'
SIZE_NAMES = {'video': "The video's size", '1080p': '1080p · fits 1920 × 1080', '4k': '4K · fits 3840 × 2160'}
DEFAULT_SIZE = '4k'
NOTE = ('Writes this video to a new file with the picture the player makes of it, every plugin you have on: HDR '
        'video as HDR10, SDR video as SDR. The whole picture is in it (Picture size does not apply), without '
        'subtitles, Room or Dither. The sound is the track playing now, without loss (FLAC); other tracks and '
        'subtitle tracks are not copied.')
RATE_NOTE = ('At a set frame rate Motion works as on a display of that rate, with your Motion choice. At the '
             "video's own rate Motion has nothing to add.")
NOT_IN_BUILD = Reason("This video renderer cannot write a copy: the player's own mpv build from this version on "
                      'can.', 'Not in this mpv')
NO_VULKAN = Reason('A copy is written with Vulkan, and the video renderer does not run on Vulkan here.',
                   'Needs Vulkan')
FILTER = 'Matroska video (*.mkv)'
STOP_MS = 15000         # the longest a copy asked to stop may take to end its mpv and remove its part


def job_command(job):
    """(program, arguments, working folder) of the copy's own process: the frozen core's local player, or this
    package under the running Python (python.exe for pythonw.exe, so its messages have somewhere to go)."""
    exe = Path(sys.executable)
    if getattr(sys, 'frozen', False):
        return str(exe), ['--local', '--copy', str(job)], str(exe.parent)
    if exe.name.lower() == 'pythonw.exe' and exe.with_name('python.exe').is_file():
        exe = exe.with_name('python.exe')
    return str(exe), ['-m', 'luxacris', '--local', '--copy', str(job)], str(Path(__file__).resolve().parent.parent)


def same_file(one, other):
    """Whether two paths name one file (another spelling, a junction, a mapped drive and its share); a path that
    does not exist names none."""
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


def rate_name(rate):
    return "The video's" if rate is None else f'{rate:g} fps'


def clock(seconds):
    seconds = max(0, int(seconds))
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}' if seconds >= 3600 \
        else f'{seconds // 60}:{seconds % 60:02d}'


class CopyFeature(Feature):
    PAGES = {PAGE: TITLE, SIZE_PAGE: 'Size', RATE_PAGE: 'Frame rate', PEAK_PAGE: 'HDR peak', ENCODER_PAGE: 'Encoder'}
    PARENTS = {PAGE: 'video', SIZE_PAGE: PAGE, RATE_PAGE: PAGE, PEAK_PAGE: PAGE, ENCODER_PAGE: PAGE}

    def __init__(self, window):
        super().__init__(window)
        self.size, self.rate, self.peak, self.encoder = DEFAULT_SIZE, None, F.PEAK, None
        self.process = None         # the copy's own process while one is planned or written
        self.folder = None          # its job's folder (a TemporaryDirectory)
        self.target = ''            # the file being written
        self.message = None         # the process's last message
        self.ended = ''             # how the last copy ended, for the page
        self._pending = b''

    # -- settings
    def restore(self, settings):
        size = settings.value('copy/size', DEFAULT_SIZE)
        self.size = size if size in F.SIZES else DEFAULT_SIZE
        try:
            rate = float(settings.value('copy/rate', 0) or 0)
            peak = int(settings.value('copy/peak', F.PEAK))
        except (TypeError, ValueError):
            rate, peak = 0.0, F.PEAK
        self.rate = rate if rate in F.RATES else None
        self.peak = peak if peak in F.PEAKS else F.PEAK
        encoder = settings.value('copy/encoder', '')
        self.encoder = encoder if encoder in F.ENCODERS else None

    def choose(self, key, value):
        setattr(self, key, value)
        self.settings.setValue(f'copy/{key}', 0 if value is None else value)

    def chosen_encoder(self):
        """The encoder that writes: the one chosen, else the one of the GPU the picture is rendered on (x265 where
        its maker has none here)."""
        return self.encoder or self.gpu_encoder()

    def gpu_encoder(self):
        """The encoder of the GPU mpv's Vulkan renderer runs on, as the player's probe of it answered (asked at
        the player's start; this never starts it or waits for it); x265 for another maker or no answer."""
        from . import matrix_cores
        device = matrix_cores.answered() if self.window.render_api() == 'vulkan' else None
        vendor = getattr(device, 'vendor', None)
        return {matrix_cores.AMD: 'amf', matrix_cores.NVIDIA: 'nvenc', matrix_cores.INTEL: 'qsv'}.get(vendor, 'x265')

    # -- what can be copied
    def writing(self):
        return self.process is not None

    def unavailable(self):
        """Why no copy of the open video can be started now (a Reason), None where one can."""
        from . import mpv_build
        w = self.window
        if not w.loaded:
            return Reason('Open a video to save a processed copy of it.', 'No video open')
        if not w.local_path or getattr(w, 'stream_url', ''):
            return Reason('A copy is made of a video file on a drive; not of a web video yet.', 'Not for a web video')
        if w.media is not None and w.media.kind != 'file':
            return Reason('A copy is made of a video file; not of a disc yet.', 'Not for a disc')
        if not mpv_build.carries(getattr(w.backend, 'mpv_path', None), F.PATCH):
            return NOT_IN_BUILD
        if w.render_api() != 'vulkan':
            return NO_VULKAN
        if w.display.kind() is None:
            return Reason("The video's kind (SDR or HDR) is not known yet.", 'Not ready yet')
        if w.duration <= 0:
            return Reason("A copy needs the video's length, which is not known.", 'Length not known')
        track = w.current_audio_track()
        if track and (track.get('external') or track.get('external-filename')):
            return Reason('A copy takes its sound from the video file itself; not from another file yet.',
                          'Not with sound from another file')
        return None

    # -- the menu
    def main_rows(self):
        reason = None if self.writing() else self.unavailable()
        return [('video', (TITLE, self.row_value() or (reason.short if reason else ''), GLYPH, PAGE))]

    def row_value(self):
        """What the copy being made does now ('' where none is)."""
        if not self.writing():
            return ''
        m = self.message or {}
        if m.get('stage') == 'writing' and m.get('duration'):
            return f"Writing · {min(100, int(100 * m['position'] / m['duration']))} %"
        return 'Preparing…'

    def live_value(self):
        m = self.message or {}
        return self.writing(), m.get('stage'), self.ended

    def status_line(self):
        if not self.writing():
            return self.ended
        name = os.path.basename(self.target)
        m = self.message or {}
        if m.get('stage') == 'writing' and m.get('duration'):
            size = m.get('size') or [0, 0]
            motion = f" · Motion: {m['motion']}" if m.get('motion') and self.rate else ''
            return (f"Writing {name} · {min(100, int(100 * m['position'] / m['duration']))} % · "
                    f"{clock(m['position'])} of {clock(m['duration'])} · {size[0]} × {size[1]}{motion}")
        return f'Preparing {name}…'

    def status_text(self, page):
        return self.status_line() if page == PAGE else None

    def fill(self, menu, page):
        if page == PAGE:
            return self.fill_page(menu)
        choices = {SIZE_PAGE: ('size', SIZE_NAMES), RATE_PAGE: ('rate', {rate: rate_name(rate) for rate in F.RATES}),
                   PEAK_PAGE: ('peak', {peak: f'{peak} nits' for peak in F.PEAKS}),
                   ENCODER_PAGE: ('encoder', {key: encoder.label for key, encoder in F.ENCODERS.items()})}
        if page not in choices:
            return False
        key, names = choices[page]
        current = self.chosen_encoder() if key == 'encoder' else getattr(self, key)
        if page == RATE_PAGE:
            menu.note(RATE_NOTE)
        for value, name in names.items():
            menu.row(name, checked=value == current,
                     callback=lambda _=False, value=value, name=name: (self.choose(key, value),
                                                                      menu.options(page, name)))
        if page == ENCODER_PAGE:
            menu.note('The GPU encoders are fast; x265 runs on the processor and makes smaller files. An encoder '
                      'that cannot write on this PC stops the copy and says why.', 'muted')
        return True

    def fill_page(self, menu):
        menu.note(NOTE)
        w = self.window
        hdr = w.loaded and w.display.kind() == 'hdr'
        rows = ((SIZE_PAGE, 'Size', SIZE_NAMES[self.size], None),
                (RATE_PAGE, 'Frame rate', rate_name(self.rate), None),
                (PEAK_PAGE, 'HDR peak', f'{self.peak} nits',
                 None if hdr or not w.loaded else Reason('An SDR video is written as SDR.', 'Not used · SDR video')),
                (ENCODER_PAGE, 'Encoder', F.ENCODERS[self.chosen_encoder()].label, None))
        busy = self.writing()
        for page, title, value, reason in rows:
            reason = Reason('A copy is being written.', value) if busy and reason is None else reason
            menu.row(title, value, callback=lambda _=False, page=page: menu.options(page), arrow=True, reason=reason)
        menu.status_note = menu.note(self.status_line())
        if busy:
            menu.row('Cancel', callback=menu._stay(PAGE, self.cancel, 'Save a copy…'))
        else:
            menu.row('Save a copy…', callback=menu._stay(PAGE, self.save, 'Save a copy…'), opens='dialog',
                     reason=self.unavailable())
        return True

    # -- the copy
    def ask_path(self):
        """The file Save a copy… writes (the dialog; tests replace it). '' when cancelled."""
        source = Path(self.window.local_path)
        folder = str(self.settings.value('copy/folder', '') or '')
        start = Path(folder if folder and os.path.isdir(folder) else source.parent) / f'{source.stem} (copy){F.EXTENSION}'
        path, _ = QFileDialog.getSaveFileName(self.window, 'Save a copy', str(start), FILTER)
        return path

    def job(self, target):
        w = self.window
        return {'source': w.local_path, 'target': target, 'kind': w.display.kind(), 'peak': self.peak,
                'rate': self.rate, 'size': self.size, 'encoder': self.chosen_encoder()}

    def shared_stores(self):
        """{file name: store} of the settings both players share that a player with injected settings reads beside
        its own file: the presets and Your shaders."""
        from . import app_ids, preset_player, settings_check, user_shader_player, user_shaders
        settings = self.window.settings
        return {preset_player.SHARED_INI: settings_check.open_store(
                    app_ids.PRESETS_SCOPE, player=settings, sibling=preset_player.SHARED_INI,
                    file=preset_player.SHARED_FILE),
                user_shader_player.SHARED_INI: settings_check.open_store(
                    user_shaders.SHARED_SCOPE, player=settings, sibling=user_shader_player.SHARED_INI,
                    file=user_shader_player.SHARED_FILE)}

    def save(self):
        if self.writing() or self.unavailable():
            return
        # the video and its state as Save a copy… was chosen: the next one may play when the dialog closes
        job, record = self.job(''), self.record()
        target = self.ask_path()
        if not target:
            return
        if not target.lower().endswith(F.EXTENSION):
            target += F.EXTENSION
        if same_file(target, job['source']):
            self.finish('Not saved: a copy cannot replace the video it is made of.')
            return
        self.settings.setValue('copy/folder', os.path.dirname(target))
        self.start({**job, 'target': target}, record)

    def record(self):
        """The open video's state for its copy, in the form the player saves it (LocalPlayerWindow._record_args;
        None while it saves none), with every picture choice in effect now as the video's own: the copy's player
        shows this picture whatever preset its own rules choose."""
        from . import local_film
        record = self.window._record_args()
        if record is None:
            return None
        args, kept = record
        return args, {**kept, 'extras': {**kept['extras'], **local_film.feature_of(self.window).whole()}}

    def start(self, job, record):
        """Start the copy's process for `job` (job(), with its target) and `record` (record())."""
        from . import child_jobs, file_copy_job
        self.window.settings.sync()
        target = job['target']
        if record is None:
            self.finish('Not saved: the video is not ready yet.')
            return
        self.folder = tempfile.TemporaryDirectory(prefix='luxacris-copy-', ignore_cleanup_errors=True)
        try:
            job = file_copy_job.prepare(self.folder.name, self.window.settings, self.shared_stores(), job, record)
        except (OSError, F.Undecided) as error:
            self.finish(f'Not saved: {error}')
            return
        program, arguments, cwd = job_command(job)
        self.target, self.message, self.ended, self._pending = target, None, '', b''
        process = QProcess(self.window)
        process.setWorkingDirectory(cwd)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._error)
        self.process = process
        process.start(program, arguments)
        if process.processId():
            child_jobs.MPV.assign_pid(process.processId())      # it ends with the player, whatever way that exits
        self._changed()

    def _read(self):
        if self.process is None:
            return
        self._pending += bytes(self.process.readAllStandardOutput())
        *lines, self._pending = self._pending.split(b'\n')
        for line in lines:
            try:
                message = json.loads(line.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if isinstance(message, dict) and 'stage' in message:
                self.message = message
        self._changed()

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart and self.process is not None:
            self._finished(1, QProcess.ExitStatus.CrashExit)

    def _finished(self, _code=0, _status=None, cancelled=False):
        if self.process is None:
            return
        self._read()
        message, target = self.message or {}, self.target
        self.process.deleteLater()
        self.process = None
        name = osd_literal(os.path.basename(target))
        if message.get('stage') == 'done':         # said once the file has its name: nothing after it can undo that
            self.finish(f'Saved · {os.path.basename(target)}', f'Copy saved · {name}')
        elif cancelled:                            # asked to stop (cancel): whatever it said or left
            self.finish(f'Cancelled: nothing was saved.{self.part_left(target)}', 'Copy cancelled')
        elif message.get('stage') == 'failed':     # said once its part is removed
            why = message.get('why')
            self.finish(f'Not saved: {why}.', f'Copy not saved · {osd_literal(str(why))}')
        else:                                      # the copy's process ended without a word: its part is left to us
            why = 'the copy stopped before it was whole'
            self.finish(f'Not saved: {why}.{self.part_left(target)}', f'Copy not saved · {why}')

    def finish(self, ended, osd=''):
        self.ended = ended
        self.folder = None          # the job's folder goes with it
        if osd:
            self.window.show_text(osd, 5000)
        self._changed()

    def part_left(self, target):
        """Remove the part a copy's process left behind when it ended without removing it; what to tell the viewer
        where it cannot be removed ('' where it is gone)."""
        from . import file_copy_job
        part = file_copy_job.part_file(target)
        file_copy_job.remove(part)
        return f' Its unfinished file is still there: {part.name}' if part.exists() else ''

    def cancel(self):
        """End the copy being made. Its process is asked to stop: it ends its mpv, waits until that has let go of
        the part, removes it and exits. One that does not answer in STOP_MS is ended. Its end is said here, by the
        process's last message as every end is (_finished): a file that had its name before the word arrived is
        saved, and a part left behind is removed where it can be."""
        process = self.process
        if process is None:
            return
        from . import file_copy_job
        process.finished.disconnect(self._finished)
        process.write((file_copy_job.STOP + '\n').encode())
        process.closeWriteChannel()
        if not process.waitForFinished(STOP_MS):
            process.kill()
            process.waitForFinished(5000)
        self._finished(cancelled=True)

    def close(self):
        self.cancel()

    def _changed(self):
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None:
            menu.refresh_status()


FEATURES = (CopyFeature,)
