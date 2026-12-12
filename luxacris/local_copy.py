# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Processed copy in the local player: a block of its own (the file's size, frame rate, HDR peak and encoder, its
sound and subtitle tracks, Save a copy…, the progress and Cancel).

The copy is planned and written by a process of its own (luxacris.file_copy_job), which this feature starts with a
job (file_copy_job.prepare: the viewer's settings and the open video's own state copied to the job's folder, the
video and the choices here), reads (its messages, one JSON object a line) and can ask to stop. The file being
written is that process's own. What a file's picture is belongs to luxacris.file_copy, what its tracks can be to
luxacris.file_tracks. A choice that cannot be taken says why on its own row (design 10 R6); nothing stands in for
it.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QFileDialog

from . import file_copy as F, file_tracks as T
from . import local_features
from .local_features import Feature
from .picture_status import Reason
from .player_ui import osd_literal

PAGE, SIZE_PAGE, RATE_PAGE, PEAK_PAGE, ENCODER_PAGE = 'copy', 'copy_size', 'copy_rate', 'copy_peak', 'copy_encoder'
SOUND_PAGE, SUBTITLES_PAGE, DRAWN_PAGE = 'copy_sound', 'copy_subtitles', 'copy_drawn'
TRACK_PAGE = 'copy_track:'      # one track's choices, of one video: 'copy_track:<video>:audio:2'
TITLE = 'Processed copy'
GLYPH = 'content-save-outline'
SIZE_NAMES = {'video': "The video's size", '1080p': '1080p · fits 1920 × 1080', '4k': '4K · fits 3840 × 2160'}
DEFAULT_SIZE = '4k'
NOTE = ('Writes this video to a new file with the picture the player makes of it, every plugin you have on: HDR '
        'video as HDR10, SDR video as SDR. The whole picture is in it (Picture size does not apply), without Room '
        'or Dither. Sound and Subtitles say which tracks go with it, and how.')
RATE_NOTE = ('At a set frame rate Motion works as on a display of that rate, with your Motion choice. At the '
             "video's own rate Motion has nothing to add.")
TRACKS_NOTE = 'These choices are for this video only; the next video starts with every track kept as it is.'
DRAWN_NOTE = ('Drawn into the picture as the player shows it, with your Size and position and Text style. A track '
              'can be kept as a track as well.')
HOW_NAMES = {T.KEEP: 'Kept as it is', T.SRT: 'SRT', T.OUT: 'Left out'}
LAYOUT = 'Speaker layout'
LAYOUT_NOTE = 'Mixed as the player plays the track on speakers of that layout.'
KEPT_LAYOUT = Reason('A track kept as it is keeps its own speakers: written in a format, it can be mixed down.',
                     'Kept as it is')
READING = Reason("The player is reading this track's speakers: mpv names them once it has played the track.",
                 'Reading…')
UNNAMED = Reason("mpv does not name this track's speakers: it is written as mpv plays it.", 'Not known')
NOT_IN_BUILD = Reason("This video renderer cannot write a copy: the player's own mpv build from this version on "
                      'can.', 'Not in this mpv')
NO_VULKAN = Reason('A copy is written with Vulkan, and the video renderer does not run on Vulkan here.',
                   'Needs Vulkan')
NO_FFMPEG = Reason("This video renderer has no ffmpeg.exe beside it, the program that puts a copy's picture and "
                   "tracks together: the player's own mpv build has it.", 'Not in this mpv')
BUSY = Reason('A copy is being written: its choices wait for its end.', 'While a copy writes')
# The GPU makers' encoders: the maker's PCI vendor id and name (the encoder runs on a GPU of that maker anywhere in
# the PC: the output hands it the picture in the system's memory)
MAKERS = {'amf': (0x1002, 'AMD'), 'nvenc': (0x10DE, 'NVIDIA'), 'qsv': (0x8086, 'Intel')}
FILTER = 'Matroska video (*.mkv)'
STOP_MS = 15000         # the longest a copy asked to stop may take to end its mpv and remove its part
JOB_PREFIX = 'luxacris-copy-'   # a job's folder, in the system's temporary folder (CopyFeature.start)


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


def layout_name(layout):
    """A layout as the player's Speaker layout names one of its speakers ('5.1 surround' for 5.1(side) too,
    'Stereo'), else in the viewer's words (file_tracks.layout_label: 'Mono', '6.1'); 'auto', a track's own whose
    speakers mpv does not name."""
    from .local_audio import CHANNELS
    if layout == 'auto':
        return 'Its own'
    usual = next((usual for usual in T.USUAL if T.same_layout(layout, usual)), None)
    return CHANNELS.get(usual) or T.layout_label(usual or layout)


def clock(seconds):
    seconds = max(0, int(seconds))
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}' if seconds >= 3600 \
        else f'{seconds // 60}:{seconds % 60:02d}'


def identity(path):
    """What tells a file at `path` apart from one written there later (None where there is none)."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def remove_made(folder):
    """Remove what the copy of the job in `folder` made beside its file (file_copy_job.made: its part file and
    pieces, nothing it did not make), and the job's folder where it is one the player makes (JOB_PREFIX in the
    system's temporary folder); the part left where it cannot be removed ('' where none is)."""
    from . import file_copy_job
    made = file_copy_job.made(folder) if folder else []
    file_copy_job.unmake(made)
    folder = Path(folder) if folder else None
    if folder is not None and folder.parent == Path(tempfile.gettempdir()) and folder.name.startswith(JOB_PREFIX):
        shutil.rmtree(folder, ignore_errors=True)
    return next((path.name for path in made if path.name.endswith('.part') and path.exists()), '')


def writing_to(target, jobs=None):
    """Whether a copy whose process still runs (this player's or another's) writes to `target`."""
    wanted = os.path.normcase(os.path.abspath(target))
    for job in _records(jobs):
        if os.path.normcase(os.path.abspath(str(job.get('target') or ''))) == wanted and _living(job):
            return True
    return False


def _records(jobs=None):
    """The copies' records (CopyFeature.keep_record) as {..., 'file': the record's path}; one that cannot be read
    as {'file'} alone."""
    for record in sorted(Path(jobs or records()).glob('*.json')):
        try:
            job = json.loads(record.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            job = None
        yield {**job, 'file': record} if isinstance(job, dict) else {'file': record}


def _living(job):
    from .display_mode import process_started
    return bool(job.get('pid')) and process_started(job['pid']) == job.get('started')


def records():
    """The folder of the copies' records, one a copy being made (what it leaves if its process dies: sweep), in
    the player's local data folder as it is now."""
    return local_features.LOCAL_DATA / 'copies'


def sweep(jobs=None):
    """Remove what copies whose process is gone left (what each made beside its file, and its job's folder), from
    the record each copy keeps while it is made (CopyFeature.start); a copy whose process still runs, another
    player's too, is left as it is."""
    for job in _records(jobs):
        if _living(job):
            continue
        remove_made(job.get('folder'))
        try:
            job['file'].unlink()
        except OSError:
            pass


class CopyFeature(Feature):
    PAGES = {PAGE: TITLE, SIZE_PAGE: 'Size', RATE_PAGE: 'Frame rate', PEAK_PAGE: 'HDR peak', ENCODER_PAGE: 'Encoder',
             SOUND_PAGE: 'Sound', SUBTITLES_PAGE: 'Subtitles', DRAWN_PAGE: 'In the picture'}
    PARENTS = {SIZE_PAGE: PAGE, RATE_PAGE: PAGE, PEAK_PAGE: PAGE, ENCODER_PAGE: PAGE, SOUND_PAGE: PAGE,
               SUBTITLES_PAGE: PAGE, DRAWN_PAGE: SUBTITLES_PAGE}
    OBSERVE = ('current-demuxer',)

    def __init__(self, window):
        super().__init__(window)
        self.size, self.rate, self.peak, self.encoder = DEFAULT_SIZE, None, F.PEAK, None
        self.process = None         # the copy's own process while one is planned or written
        self.folder = None          # its job's folder (a TemporaryDirectory)
        self.target = ''            # the file being written
        self.before = None          # identity() of a file of that name before the copy
        self.record_file = None     # its record in records()
        self.message = None         # the process's last message
        self.ended = ''             # how the last copy ended, for the page
        self._pending = b''
        self.demuxer = ''           # mpv's current-demuxer: TIMELINE for a video played as parts joined together
        self.chosen = {}            # {(kind, id): how} the viewer chose for this video's tracks
        self.layouts = {}           # {id: layout} the viewer chose for this video's sound tracks (None: its own)
        self.heard = {}             # {id: layout} of its sound tracks whose speakers a helper mpv read ('': none)
        self.hearing = None         # that helper while it reads one (hear)
        self.drawn = None           # the subtitle track drawn into the picture (mpv's id)
        self.choices_of = None      # the video they are of
        self.video = 0              # its number: a track's page belongs to the video it was opened for
        window.copy_job = self      # its `busy`: Fit to this GPU takes no reading while a copy is written

    @property
    def busy(self):
        return self.writing()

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
        sweep()

    def choose(self, key, value):
        setattr(self, key, value)
        self.settings.setValue(f'copy/{key}', 0 if value is None else value)

    def chosen_encoder(self):
        """The encoder that writes: the one chosen, else the one of the GPU the picture is rendered on (x265 where
        its maker has none here)."""
        return self.encoder or self.gpu_encoder()

    def rendering_gpu(self):
        """The GPU mpv's Vulkan renderer runs on, as the player's probe of it answered (asked at the player's
        start; this never starts it or waits for it): its Device, None where none answered."""
        from . import matrix_cores
        device = matrix_cores.answered() if self.window.render_api() == 'vulkan' else None
        return None if device is None or device is matrix_cores.PENDING else device

    def gpu_encoder(self):
        """The encoder of the GPU mpv's Vulkan renderer runs on; x265 for another maker or no answer."""
        from . import matrix_cores
        vendor = getattr(self.rendering_gpu(), 'vendor', None)
        return {matrix_cores.AMD: 'amf', matrix_cores.NVIDIA: 'nvenc', matrix_cores.INTEL: 'qsv'}.get(vendor, 'x265')

    def encoder_reason(self, key):
        """Why encoder `key` cannot write here (a Reason), None where it can: a GPU maker's encoder needs a GPU of
        that maker in the PC (matrix_cores.makers), whichever GPU the picture is rendered on."""
        from . import matrix_cores
        if key not in MAKERS or MAKERS[key][0] in matrix_cores.makers():
            return None
        maker = MAKERS[key][1]
        return Reason(f'This PC has no {maker} GPU, which this encoder runs on.', f'No {maker} GPU here')

    # -- the tracks
    def joined(self):
        """Whether the video plays as parts joined together (an edition of parts, an EDL), as mpv opened it."""
        return self.demuxer == T.TIMELINE

    def property(self, name, data):
        if name == 'current-demuxer':
            self.demuxer = data if isinstance(data, str) else ''

    def file_loaded(self):
        """Another video: its choices start again (own), the speakers of its tracks are read again (an edition holds
        tracks of its own); an open page of the video before is drawn again as the player's values change with the
        load (track pages are live pages)."""
        self.stop_hearing()
        self.heard = {}
        self.own()

    def file_closed(self):
        self.file_loaded()

    def own(self):
        """The viewer's choices for the tracks of the open video: none yet for another video."""
        if self.choices_of != self.window.local_path:
            self.choices_of, self.chosen, self.layouts, self.drawn = self.window.local_path, {}, {}, None
            self.video += 1
        return self.chosen

    def tracks(self, kind):
        """The open video's tracks of `kind` ('audio', 'sub') as mpv lists them."""
        w = self.window
        self.own()
        return [t for t in w.media_tracks if t.get('type') == kind] if w.loaded else []

    def how(self, track):
        """What the copy makes of `track`: the viewer's choice where it can be taken, else the default
        (file_tracks.default_how)."""
        chosen = self.own().get((track.get('type'), track.get('id')))
        if chosen is not None and T.refusal(self.sound(track) or track, chosen, self.joined()) is None:
            return chosen
        return T.default_how(track, self.joined())

    def chosen_layout(self, track):
        """The viewer's choice of layout for sound track `track` (a layout; None: none, its own), taken
        where its format writes it (file_tracks.layout)."""
        self.own()
        return self.layouts.get(track.get('id'))

    def sound(self, track):
        """Sound track `track` with its speakers as the copy reads them, mpv's name of them once it decodes it (a
        helper mpv reads those its track list names by its channels alone: hear); None while they are read."""
        if T.named(str(track.get('demux-channels') or '')) or track.get('external'):
            return track
        heard = self.heard.get(track.get('id'))
        return None if heard is None else {**track, 'demux-channels': heard}

    def hear(self):
        """Read the speakers of the open video's next sound track whose speakers mpv has not named, in the
        background, one track at a time (file_tracks.hear_command: a helper mpv plays it): its rows say them once
        read."""
        w = self.window
        mpv = getattr(w.backend, 'mpv_path', None)
        track = next((t for t in self.tracks('audio') if self.sound(t) is None), None)
        if self.hearing is not None or track is None or not mpv or self.uncopyable() is not None:
            return
        from . import child_jobs, local_disc
        arguments = T.hear_command(mpv, w.local_path, track.get('id'), local_disc.playing_edition(w))
        process = self.hearing = QProcess(w)
        process.finished.connect(lambda *_: self._heard(process, track.get('id')))
        process.finished.connect(process.deleteLater)
        process.errorOccurred.connect(lambda error: error == QProcess.ProcessError.FailedToStart
                                      and self._heard(process, track.get('id')))
        process.start(arguments[0], arguments[1:])
        if process.processId():
            child_jobs.MPV.assign_pid(process.processId())      # it ends with the player

    def unread(self):
        """What a sound track's rows say of speakers not read yet: that they are being read (READING), where a copy
        can be made of the open video; else why none can (uncopyable), the reader reading for copies only."""
        return self.uncopyable() or READING

    def stop_hearing(self):
        """End the reading under way: its end reads nothing (_heard), and no other starts after it."""
        process, self.hearing = self.hearing, None
        if process is not None:
            process.kill()

    def _heard(self, process, number):
        if process is not self.hearing:         # one of a video before
            return
        self.hearing = None
        self.heard[number] = T.heard(bytes(process.readAllStandardOutput()).decode('utf-8', 'replace'), number)
        self._changed()
        self.hear()

    def how_name(self, track, how=None):
        how = self.how(track) if how is None else how
        if how in T.SOUND:
            sound = self.sound(track)
            down = ('…' if self.unread() is READING else '') if sound is None else \
                T.layout_note(sound, how, self.chosen_layout(track))
            return T.SOUND[how].label + (f' · {down}' if down else '')
        return HOW_NAMES[how]

    def tracks_value(self, kind):
        tracks = self.tracks(kind)
        if not tracks:
            return 'None in this video'
        if len(tracks) == 1:
            return self.how_name(tracks[0])
        hows = [self.how(t) for t in tracks]
        taken = sum(how != T.OUT for how in hows)
        if not taken:
            return 'None'
        return 'All kept' if all(how == T.KEEP for how in hows) else f'{taken} of {len(tracks)} tracks'

    def drawn_track(self):
        return next((t for t in self.tracks('sub') if t.get('id') == self.drawn), None)

    def subtitles_value(self):
        value = self.tracks_value('sub')
        return f'{value} · in the picture' if self.drawn_track() else value

    # -- what can be copied
    def writing(self):
        return self.process is not None

    def unavailable(self):
        """Why no copy of the open video can be started now (a Reason), None where one can: uncopyable's reason, else
        the encoder chosen's."""
        return self.uncopyable() or self.encoder_reason(self.chosen_encoder())

    def uncopyable(self):
        """Why this player makes no copy of the open video (a Reason), None where it can: the open video, the
        renderer and its build; the encoder, the viewer's to change, apart (unavailable)."""
        from . import mpv_build
        w = self.window
        if not w.loaded:
            return Reason('Open a video to save a processed copy of it.', 'No video open')
        if not w.local_path or getattr(w, 'stream_url', ''):
            return Reason('A copy is made of a video file on a drive; not of a web video yet.', 'Not for a web video')
        if w.media is not None and w.media.kind != 'file':
            return Reason('A copy is made of a video file; not of a disc yet.', 'Not for a disc')
        mpv = getattr(w.backend, 'mpv_path', None)
        if not mpv_build.carries(mpv, F.PATCH):
            return NOT_IN_BUILD
        if not T.ffmpeg_path(mpv).is_file():
            return NO_FFMPEG
        if w.render_api() != 'vulkan':
            return NO_VULKAN
        if w.display.kind() is None:
            return Reason("The video's kind (SDR or HDR) is not known yet.", 'Not ready yet')
        return None

    # -- the menu
    def main_rows(self):
        reason = None if self.writing() else self.unavailable()
        return [('after:post', (TITLE, self.row_value() or (reason.short if reason else ''), GLYPH, PAGE))]

    def row_value(self):
        """What the copy being made does now ('' where none is)."""
        if not self.writing():
            return ''
        m = self.message or {}
        if m.get('stage') != 'writing':
            return 'Preparing…'
        done = self.done_text(m)
        step = m.get('step')
        if step == 'sound':
            return f"Sound {m.get('track')} of {m.get('of')} · {done}"
        if step == 'join':
            return f'Putting together · {done}'
        return f'Writing · {done}'

    @staticmethod
    def done_text(m):
        """'25 %' of a step whose length is known, else the time written ('0:42')."""
        if m.get('duration'):
            return f"{min(100, int(100 * m['position'] / m['duration']))} %"
        return clock(m.get('position') or 0)

    def live_value(self):
        m = self.message or {}
        return (self.writing(), m.get('stage'), m.get('step'), m.get('track'), self.ended, self.demuxer,
                tuple(sorted(self.heard.items())))

    def status_line(self):
        if not self.writing():
            return self.ended
        name = os.path.basename(self.target)
        m = self.message or {}
        if m.get('stage') != 'writing':
            return f'Preparing {name}…'
        known = bool(m.get('duration'))
        done = self.done_text(m)
        length = f"{clock(m.get('position') or 0)} of {clock(m['duration'])}" if known else 'written'
        step = m.get('step')
        if step == 'sound':
            return f"Writing {name} · sound track {m.get('track')} of {m.get('of')} · {done} · {length}"
        if step == 'join':
            return f'Writing {name} · putting the file together · {done}'
        size = m.get('size') or [0, 0]
        motion = f" · Motion: {m['motion']}" if m.get('motion') and self.rate else ''
        if not known:
            return f'Writing {name} · the picture · {done} written · {size[0]} × {size[1]}{motion}'
        return f'Writing {name} · the picture · {done} · {length} · {size[0]} × {size[1]}{motion}'

    def status_text(self, page):
        return self.status_line() if page == PAGE else None

    def fill(self, menu, page):
        if page == PAGE:
            return self.fill_page(menu)
        if page in (SOUND_PAGE, SUBTITLES_PAGE):
            return self.fill_tracks(menu, page)
        if page == DRAWN_PAGE:
            return self.fill_drawn(menu)
        if page.startswith(TRACK_PAGE):
            return self.fill_track(menu, page)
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
                                                                      menu.options(page, name)),
                     reason=self.encoder_reason(value) if key == 'encoder' else None)
        if page == ENCODER_PAGE:
            menu.note('The GPU encoders are fast; x265 runs on the processor and makes smaller files. An encoder '
                      'that cannot write a picture stops the copy and says why.', 'muted')
        return True

    def fill_page(self, menu):
        menu.note(NOTE)
        w = self.window
        hdr = w.loaded and w.display.kind() == 'hdr'
        rows = ((SIZE_PAGE, 'Size', SIZE_NAMES[self.size], 'aspect-ratio', None),
                (RATE_PAGE, 'Frame rate', rate_name(self.rate), 'sine-wave', None),
                (PEAK_PAGE, 'HDR peak', f'{self.peak} nits', 'hdr',
                 None if hdr or not w.loaded else Reason('An SDR video is written as SDR.', 'Not used · SDR video')),
                (ENCODER_PAGE, 'Encoder', F.ENCODERS[self.chosen_encoder()].label, 'chip', None),
                (SOUND_PAGE, 'Sound', self.tracks_value('audio'), 'music-note-outline', None),
                (SUBTITLES_PAGE, 'Subtitles', self.subtitles_value(), 'subtitles-outline', None))
        busy = self.writing()
        for page, title, value, glyph, reason in rows:
            reason = BUSY if busy and reason is None else reason
            menu.row(title, value, glyph, callback=lambda _=False, page=page: menu.options(page), arrow=True,
                     reason=reason)
        menu.status_note = menu.note(self.status_line())
        if busy:
            menu.row('Cancel', glyph='close', callback=menu._stay(PAGE, self.cancel, 'Save a copy…'))
        else:
            menu.row('Save a copy…', glyph=GLYPH, callback=menu._stay(PAGE, self.save, 'Save a copy…'),
                     opens='dialog', reason=self.unavailable())
        return True

    def fill_tracks(self, menu, page):
        kind = 'audio' if page == SOUND_PAGE else 'sub'
        tracks = self.tracks(kind)
        if kind == 'audio':
            self.hear()
        menu.note(TRACKS_NOTE if tracks else
                  ('This video has no sound tracks.' if kind == 'audio' else 'This video has no subtitle tracks.'))
        for track in tracks:
            key = f'{TRACK_PAGE}{self.video}:{kind}:{track.get("id")}'
            title = self.window.track_label(track)
            menu.TITLES[key], menu.PARENTS[key] = title, page
            menu.row(title, self.how_name(track), callback=lambda _=False, key=key: menu.options(key), arrow=True)
        if kind == 'sub':
            drawn = self.drawn_track()
            menu.row('In the picture', self.window.short_track_name(drawn) if drawn else 'Off',
                     callback=lambda _=False: menu.options(DRAWN_PAGE), arrow=True,
                     reason=BUSY if self.writing() else None)
        return True

    def track_of(self, page):
        """The track a page is of, None where the page is of another video than the one open."""
        video, kind, number = (page[len(TRACK_PAGE):].split(':') + ['', '', ''])[:3]
        tracks = self.tracks(kind)
        if video != str(self.video):
            return None
        return next((t for t in tracks if str(t.get('id')) == number), None)

    def choose_track(self, page, how):
        """The viewer's pick on a track's page: for that track of that video only."""
        track = self.track_of(page)
        if track is not None:
            self.own()[(track.get('type'), track.get('id'))] = how

    def choose_layout(self, page, choice):
        """The viewer's speaker layout on a sound track's page (a layout, or None for its own and the format's
        own pick): for that track of that video only, taken by every format that writes it (file_tracks.layout)."""
        track = self.track_of(page)
        if track is not None:
            self.layouts[track.get('id')] = choice

    def fill_track(self, menu, page):
        track = self.track_of(page)
        if track is None:       # the video changed under the page
            menu.TITLES.setdefault(page, 'Track')
            menu.note('This track is not in the video playing now.')
            return True
        kind, joined = track.get('type'), self.joined()
        from .local_media import channel_label, codec_label
        own = ' '.join(part for part in (codec_label(track), channel_label(track) if kind == 'audio' else '') if part)
        values, sound = {T.KEEP: own}, None
        if kind == 'audio':
            self.hear()
            sound, chosen = self.sound(track), self.chosen_layout(track)
            unread = '…' if self.unread() is READING else ''        # its speakers: being read, or never here
            for how in T.SOUND:
                rate = T.bitrate(how, 2 if sound is None else T.written_channels(sound, how, chosen) or 2)
                down = '' if sound is None else T.layout_note(sound, how, chosen)
                values[how] = ' · '.join(p for p in (down, (unread if sound is None else f'{rate} kbit/s') if rate
                                                     else 'No loss') if p)
        else:
            values[T.SRT] = ''
        values[T.OUT] = ''
        current, parent = self.how(track), menu.PARENTS.get(page, SOUND_PAGE)
        title = menu.TITLES.get(page, '')
        names = {T.KEEP: 'Keep as it is', T.OUT: 'Leave out', T.SRT: 'SRT',
                 **{how: fmt.label for how, fmt in T.SOUND.items()}}
        for how, value in values.items():
            reason = BUSY if self.writing() else T.refusal(sound or track, how, joined)
            menu.row(names[how], value, checked=how == current, reason=reason,
                     callback=lambda _=False, how=how: (self.choose_track(page, how), menu.options(parent, title)))
        if kind == 'audio' and current != T.OUT:
            self.fill_layouts(menu, page, track, current, (parent, title))
        return True

    def fill_layouts(self, menu, page, track, how, back):
        """A sound track's Speaker layout, under its formats: the layouts it can be written in with format `how`
        (file_tracks.layouts), named as the player's Speaker layout names them, the one written ticked, a mix that
        leaves the LFE out saying so; its own alone, greyed with why, where it is kept as it is. A pick goes `back`
        (the track's row on its list), as a format's does."""
        menu.section(LAYOUT)
        sound, busy = self.sound(track), BUSY if self.writing() else None
        own = '' if sound is None else T.own_layout(sound)
        if how not in T.SOUND or not own:       # kept as it is, or its speakers not known (yet)
            why = KEPT_LAYOUT if how not in T.SOUND else self.unread() if sound is None else UNNAMED
            menu.row(layout_name(own or 'auto'), checked=True, reason=busy or why)
            return
        written = T.layout(sound, how, self.chosen_layout(track))
        for name, choice, reason in T.layouts(sound, how):
            value = 'Its own' if name == own else 'Without the LFE' if T.left_out(own, name) else ''
            menu.row(layout_name(name), value, checked=name == written, reason=busy or reason,
                     callback=lambda _=False, choice=choice: (self.choose_layout(page, choice), menu.options(*back)))
        menu.note(LAYOUT_NOTE, 'muted')

    def fill_drawn(self, menu):
        menu.note(DRAWN_NOTE)
        busy = BUSY if self.writing() else None
        menu.row('Off', checked=self.drawn_track() is None, reason=busy,
                 callback=lambda _=False: (setattr(self, 'drawn', None), menu.options(SUBTITLES_PAGE, 'In the picture')))
        for track in self.tracks('sub'):
            menu.row(self.window.track_label(track), checked=track.get('id') == self.drawn, reason=busy,
                     callback=lambda _=False, track=track: (setattr(self, 'drawn', track.get('id')),
                                                            menu.options(SUBTITLES_PAGE, 'In the picture')))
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
        """The copy as the job names it: the video, the file, the picture's choices, and the tracks: each taken
        by mpv's id with what it becomes (an external file's by its file and its id there too; a sound track
        written in a format with the viewer's choice of layout, which the copy resolves on the track as it reads it),
        the subtitle track drawn and the player's subtitle delay."""
        w = self.window

        def taken(kind):
            return [{'id': t.get('id'), 'how': how, 'codec': str(t.get('codec') or ''),
                     'file': str(t.get('external-filename') or '') if t.get('external') else '',
                     'src': t.get('src-id'),
                     **({'layout': self.chosen_layout(t)} if how in T.SOUND and self.chosen_layout(t) else {})}
                    for t in self.tracks(kind) for how in (self.how(t),) if how != T.OUT]
        drawn = self.drawn_track()
        return {'source': w.local_path, 'target': target, 'kind': w.display.kind(), 'peak': self.peak,
                'rate': self.rate, 'size': self.size, 'encoder': self.chosen_encoder(), 'sound': taken('audio'),
                'subtitles': taken('sub'),
                'drawn': None if drawn is None else {
                    'id': drawn.get('id'), 'file': str(drawn.get('external-filename') or '') if drawn.get('external')
                    else '', 'src': drawn.get('src-id'), 'codec': str(drawn.get('codec') or '')},
                'sub_delay': w.subtitle_delay()}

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
        if writing_to(target):
            self.finish(f'Not saved: another copy is being written to {os.path.basename(target)} now.')
            return
        self.settings.setValue('copy/folder', os.path.dirname(target))
        self.start({**job, 'target': target}, record)

    def record(self):
        """The open video's state for its copy, in the form the player saves it (LocalPlayerWindow._record_args,
        whatever the video's length), with every picture choice in effect now as the video's own: the copy's
        player shows this picture whatever preset its own rules choose."""
        from . import local_film
        args, kept = self.window._record_args(saved=False)
        return args, {**kept, 'extras': {**kept['extras'], **local_film.feature_of(self.window).whole()}}

    def start(self, job, record):
        """Start the copy's process for `job` (job(), with its target) and `record` (record())."""
        from . import child_jobs, file_copy_job
        from .display_mode import process_started
        sweep()
        self.window.settings.sync()
        target = job['target']
        self.folder = tempfile.TemporaryDirectory(prefix=JOB_PREFIX, ignore_cleanup_errors=True)
        try:
            job = file_copy_job.prepare(self.folder.name, self.window.settings, self.shared_stores(), job, record)
        except (OSError, F.Undecided) as error:
            self.finish(f'Not saved: {error}')
            return
        program, arguments, cwd = job_command(job)
        self.target, self.message, self.ended, self._pending = target, None, '', b''
        self.before = identity(target)
        process = QProcess(self.window)
        process.setWorkingDirectory(cwd)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._error)
        self.process = process
        process.start(program, arguments)
        pid = process.processId()
        if pid:
            child_jobs.MPV.assign_pid(pid)      # it ends with the player, whatever way that exits
            self.keep_record(pid, process_started(pid), target)
        self._changed()

    def keep_record(self, pid, started, target):
        """The copy's record in records() while it is made: what sweep removes if its process dies."""
        try:
            folder = records()
            folder.mkdir(parents=True, exist_ok=True)
            self.record_file = folder / f'{pid}-{started}.json'
            self.record_file.write_text(json.dumps({'pid': pid, 'started': started, 'target': target,
                                                    'folder': self.folder.name}), encoding='utf-8')
        except OSError:
            self.record_file = None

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
        # the file has its name: said once it has it, or seen so where the process ended before its last word (the
        # part it made gone, and the file of that name another than before the copy)
        from . import file_copy_job
        part = file_copy_job.part_file(target)
        named = message.get('stage') == 'done' or (
            part in file_copy_job.made(self.folder.name) and not part.exists()
            and identity(target) not in (None, self.before))
        if named:                                  # nothing after it can undo that
            self.finish(f'Saved · {os.path.basename(target)}', f'Copy saved · {name}')
        elif cancelled:                            # asked to stop (cancel): whatever it said or left
            self.finish(f'Cancelled: nothing was saved.{self.part_left()}', 'Copy cancelled')
        elif message.get('stage') == 'failed':     # said once its part is removed
            why = message.get('why')
            self.finish(f'Not saved: {why}.{self.part_left()}', f'Copy not saved · {osd_literal(str(why))}')
        else:                                      # the copy's process ended without a word: its part is left to us
            why = 'the copy stopped before it was whole'
            self.finish(f'Not saved: {why}.{self.part_left()}', f'Copy not saved · {why}')

    def finish(self, ended, osd=''):
        self.ended = ended
        self.folder = None          # the job's folder goes with it
        if self.record_file is not None:
            try:
                self.record_file.unlink()
            except OSError:
                pass
            self.record_file = None
        again = getattr(self.window, '_tier_rendering_again', None)
        if again is not None:
            again()                 # Fit to this GPU counts no frame drawn while the copy shared the GPU
        if osd:
            self.window.show_text(osd, 5000)
        self._changed()

    def part_left(self):
        """Remove what a copy's process made and left behind when it ended without removing it (its part file, its
        pieces); what to tell the viewer where the part cannot be removed ('' where it is gone)."""
        left = remove_made(self.folder.name)
        return f' Its unfinished file is still there: {left}' if left else ''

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
        self.stop_hearing()
        self.cancel()

    def _changed(self):
        menu = getattr(self.window, 'settings_menu', None)
        if menu is not None:
            menu.refresh_status()


FEATURES = (CopyFeature,)
