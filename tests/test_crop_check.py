# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Auto crop's check (luxacris.crop_check): the helper's output read per place, the rule, a whole check.
In the player: tests/test_local_view.py; the helper with real mpv: tests/test_local_view_integration.py."""
import math

import pytest
from PySide6.QtCore import QObject, QProcess, Signal

from luxacris import crop_check
from luxacris.crop_check import (CHANGING, MIXED, NO_BARS, NO_SEEK, OTHER_SIZE, SIZE_CHANGES, TOO_DARK, Crop,
                                 decide)


def line(x1, x2, y1, y2, t=0.084):
    """cropdetect's line as mpv prints it (ffmpeg=v), for a frame at `t` seconds of the file."""
    return (f'[ffmpeg] Parsed_cropdetect_0: x1:{x1} x2:{x2} y1:{y1} y2:{y2} w:{x2 - x1 + 1} h:{y2 - y1 + 1} x:{x1} '
            f'y:{y1} pts:84000 t:{t:.6f} limit:0.094118 crop={x2 - x1 + 1}:{y2 - y1 + 1}:{x1}:{y1}')


SCOPE = (0, 3839, 276, 1883)          # a 2.39:1 film in a 3840x2160 frame (measured on a UHD film)


def output(places, size=(3840, 2160), times=None, frames=(0.0, 0.042), opening=()):
    """The helper's output for a check of these places' bounds: the file's opening first (its start, at `frames`,
    the picture at `opening`'s size: the places' unless given; None: no opening read), then each place's
    `Playing:` line and its frames' cropdetect lines (at `frames` after the place's first, at 6 s, 16 s, ... unless
    `times` gives them), each size named once, after the first frame at it (as mpv prints it)."""
    lines, named = [], None
    if opening is not None:
        named = size if opening == () else opening
        lines += ['Playing: f.mkv', *[line(0, 9, 0, 9, t=offset) for offset in frames]]
        if named is not None:
            lines.insert(2, f'VO: [null] {named[0]}x{named[1]} yuv420p10')
    for n, bounds in enumerate(places):
        start = times[n] if times is not None else 6.0 + 10.0 * n
        place = ['Playing: f.mkv', *[line(*bounds, t=start + offset) for offset in frames]]
        if n == 0 and size is not None and size != named:
            place.insert(2, f'VO: [null] {size[0]}x{size[1]} yuv420p10')
        lines += place
    return '\n'.join(lines)


def test_each_places_last_bounds_are_read_and_an_all_black_place_shows_no_picture():
    text = '\n'.join([
        'Playing: C:\\films\\a film.mkv',
        ' ● Video  --vid=1  (hevc 3840x2160 23.976 fps) [default]',
        line(0, 3663, 276, 1883),                   # the bounds grow as the place's frames are read
        line(0, 3839, 276, 1883),
        'Playing: C:\\films\\a film.mkv',
        line(3839, 0, 2159, 0),                     # all black: cropdetect's bounds never met
        'Playing: C:\\films\\a film.mkv',
        'Failed to recognize file format.',         # no frame decoded there: no place
        'Playing: C:\\films\\a film.mkv',
        line(10, 3829, 300, 1850),
        'Exiting... (End of file)'])
    assert crop_check.parse(text) == [(0, 3839, 276, 1883), None, (10, 3829, 300, 1850)]
    assert crop_check.parse('') == [] and crop_check.parse(None) == []
    # A small bright object on black: its columns pass cropdetect's limit, no row's average does (and the
    # other way round): no picture there.
    assert crop_check.parse(f'Playing: f.mkv\n{line(900, 949, 1079, 0)}') == [None]
    assert crop_check.parse(f'Playing: f.mkv\n{line(1919, 0, 500, 549)}') == [None]


def test_each_places_frame_times_and_the_pictures_size_are_read():
    text = '\n'.join([
        'Playing: f.mkv', line(*SCOPE, t=6.0), 'VO: [null] 3840x2160 yuv420p10', line(*SCOPE, t=6.042),
        'Playing: f.mkv', line(*SCOPE, t=15.0),                 # the size holds until mpv names another
        'Playing: f.mkv', 'VO: [null] 720x480 => 853x480 yuv420p', line(0, 719, 60, 419, t=24.0),
        'Playing: f.mkv'])                                      # no frame decoded: no place
    assert crop_check.read(text) == [(SCOPE, 6.0, 6.042, (3840, 2160)), (SCOPE, 15.0, 15.0, (3840, 2160)),
                                     ((0, 719, 60, 419), 24.0, 24.0, (720, 480))]
    assert crop_check.read(f'Playing: f.mkv\n{line(*SCOPE, t=6.0)}') == [(SCOPE, 6.0, 6.0, None)]


def test_a_size_named_twice_within_a_place_is_a_size_change():
    """A picture whose size changes inside a place (a stream that starts small) is of no one size there: its
    bounds may be of either picture, and nothing is cropped."""
    small = (0, 639, 46, 313)                       # a 2.39:1 picture in 640x360
    check = crop_check.CropCheck()

    def checked(place, before, after):
        """The check where place `place` names the size `before` ahead of its first frame and `after` behind it."""
        lines = output([small] * 10, size=(640, 360)).split('\n')
        at = [n for n, text in enumerate(lines) if text.startswith('Playing:')][place + 1]    # after the opening
        lines.insert(at + 2, f'VO: [null] {after[0]}x{after[1]} yuv420p')
        lines.insert(at + 1, f'VO: [null] {before[0]}x{before[1]} yuv420p')
        return check.verdict('\n'.join(lines), 1.0, '', 0)
    for place in (0, 9):
        verdict, failure = checked(place, (640, 360), (640, 360))       # named again, the same: one size
        assert failure == '' and verdict.size == (640, 360) and verdict.found() == Crop('640x268+0+46'), place
        verdict, failure = checked(place, (320, 180), (640, 360))
        assert failure == '' and verdict.sizes[place] == MIXED and verdict.size is None, place
        assert verdict.crop(640, 360) == verdict.found() == Crop(reason=SIZE_CHANGES), place
    # Every place changes within it: no size either.
    every = crop_check.Verdict((small,) * 10, '', 1.0, (MIXED,) * 10)
    assert every.size is None and every.found() == Crop(reason=SIZE_CHANGES)


def test_the_crop_is_the_widest_picture_seen_top_and_bottom_only_for_a_letterboxed_film():
    # Dark places show less than the picture; the union is the film's whole 2.39:1 picture, and its thin
    # edge columns stay (a crop of the height alone keeps a 3840-wide picture 1:1 on a 3840-wide screen).
    places = [SCOPE] * 7 + [(40, 3800, 276, 1883), (0, 3839, 280, 1880), (12, 3839, 276, 1883)]
    assert decide(places, 3840, 2160) == Crop('3840x1608+0+276')
    # Bounds on odd rows widen to even ones: nothing of the picture is cut.
    assert decide([(0, 1919, 137, 942)] * 10, 1920, 1080) == Crop('1920x808+0+136')
    assert decide([(0, 1919, 138, 941)] * 10, 1920, 1080) == Crop('1920x804+0+138')


def test_a_pillarboxed_film_is_cropped_left_and_right_only():
    assert decide([(238, 1681, 0, 1079)] * 10, 1920, 1080) == Crop('1444x1080+238+0')
    assert decide([(240, 1679, 2, 1077)] * 10, 1920, 1080) == Crop('1440x1080+240+0')   # thin rows stay
    assert decide([(6, 1913, 138, 941)] * 10, 1920, 1080) == Crop('1920x804+0+138')     # thin columns stay


def test_bars_thinner_than_a_hundredth_are_no_bars():
    # 1080 rows: bars of 10 rows together stay (under 1 %), 12 go
    assert decide([(0, 1919, 5, 1074)] * 10, 1920, 1080) == Crop(reason=NO_BARS)
    assert decide([(0, 1919, 6, 1073)] * 10, 1920, 1080) == Crop('1920x1068+0+6')
    assert decide([SCOPE[:2] + (0, 2159)] * 10, 3840, 2160) == Crop(reason=NO_BARS)
    # 1000 rows: bars of exactly a hundredth go, 9 rows stay; the same for columns
    assert decide([(0, 1919, 5, 994)] * 10, 1920, 1000) == Crop('1920x992+0+4')
    assert decide([(0, 1919, 5, 995)] * 10, 1920, 1000) == Crop(reason=NO_BARS)
    assert decide([(5, 994, 0, 1079)] * 10, 1000, 1080) == Crop('992x1080+4+0')
    assert decide([(5, 995, 0, 1079)] * 10, 1000, 1080) == Crop(reason=NO_BARS)


def test_a_picture_with_bars_on_all_four_sides_is_cropped_both_ways():
    # Each way apart: top and bottom where theirs take a hundredth of the height, left and right of the width.
    assert decide([(30, 289, 36, 143)] * 10, 320, 180) == Crop('260x108+30+36')
    assert decide([(30, 289, 1, 178)] * 10, 320, 180) == Crop('260x180+30+0')


def test_bars_that_change_through_the_video_crop_nothing():
    # A film with IMAX scenes: 1.90:1 (35-row bars in 1080) at some places, 2.39:1 at the others. Where the
    # widest picture is seen at fewer than two thirds of the places, nothing is cropped.
    imax, scope = (0, 1919, 35, 1044), (0, 1919, 138, 941)
    assert decide([imax] * 7 + [scope] * 3, 1920, 1080) == Crop('1920x1012+0+34')
    assert decide([imax] * 6 + [scope] * 4, 1920, 1080) == Crop(reason=CHANGING)
    assert decide([imax] * 2 + [scope] * 8, 1920, 1080) == Crop(reason=CHANGING)
    # Within the tolerance (half a hundredth, at least 4 pixels) bars are the same.
    near = (0, 1919, 140, 940)
    assert decide([scope] * 5 + [near] * 5, 1920, 1080) == Crop('1920x804+0+138')
    far = (0, 1919, 144, 941)
    assert decide([scope] * 3 + [far] * 7, 1920, 1080) == Crop(reason=CHANGING)
    # On a small picture the tolerance is 4 pixels (half a hundredth of 360 rows is less).
    small = (0, 639, 46, 313)
    assert decide([small] * 3 + [(0, 639, 49, 311)] * 7, 640, 360) == Crop('640x268+0+46')
    assert decide([small] * 3 + [(0, 639, 51, 311)] * 7, 640, 360) == Crop(reason=CHANGING)
    # The ends count apart: a place that reaches the top but not the bottom does not agree.
    assert decide([scope] * 3 + [(0, 1919, 138, 930)] * 7, 1920, 1080) == Crop(reason=CHANGING)
    # Only the cropped way counts: places narrower left and right agree on a letterbox.
    assert decide([scope] * 3 + [(300, 1600, 138, 941)] * 7, 1920, 1080) == Crop('1920x804+0+138')


def test_full_frame_scenes_at_fewer_than_two_thirds_of_the_places_vary_the_edges():
    """A film with full-frame IMAX scenes: the widest picture has no bars, yet other places show bars. The video
    has none only where two thirds of the places that show a picture show none either."""
    full, scope = (0, 1919, 0, 1079), (0, 1919, 138, 941)
    for n in range(1, 7):
        assert decide([full] * n + [scope] * (10 - n), 1920, 1080) == Crop(reason=CHANGING), n
    for n in range(7, 11):
        assert decide([full] * n + [scope] * (10 - n), 1920, 1080) == Crop(reason=NO_BARS), n
    # Bars thinner than a hundredth are none; places all black do not count.
    thin = (0, 1919, 5, 1074)
    assert decide([full] * 3 + [thin] * 4 + [scope] * 3, 1920, 1080) == Crop(reason=NO_BARS)
    assert decide([full] * 4 + [scope] * 2 + [None] * 4, 1920, 1080) == Crop(reason=NO_BARS)
    assert decide([full] * 3 + [scope] * 3 + [None] * 4, 1920, 1080) == Crop(reason=CHANGING)
    # Left and right count too: a pillarboxed film with full-frame scenes.
    assert decide([full] * 3 + [(238, 1681, 0, 1079)] * 7, 1920, 1080) == Crop(reason=CHANGING)


def test_places_all_black_do_not_count_and_too_few_pictures_tell_nothing():
    scope = (0, 1919, 138, 941)
    assert decide([scope] * 5 + [None] * 5, 1920, 1080) == Crop('1920x804+0+138')
    assert decide([scope] * 4 + [None] * 6, 1920, 1080) == Crop(reason=TOO_DARK)
    assert decide([], 1920, 1080) == Crop(reason=TOO_DARK)


def test_bounds_outside_the_picture_crop_nothing():
    assert decide([SCOPE] * 10, 1920, 1080) == Crop(reason=OTHER_SIZE)
    assert decide([(0, 2559, 138, 941)] * 10, 1920, 1080) == Crop(reason=OTHER_SIZE)      # wider only
    assert decide([SCOPE] * 10, None, None) == Crop(reason=OTHER_SIZE)
    assert decide([SCOPE] * 10, 3840, 2160) == Crop('3840x1608+0+276')


def test_a_verdict_needs_the_whole_check():
    check = crop_check.CropCheck()
    places = output([SCOPE] * 10)
    verdict, failure = check.verdict(places, 4.2, '', 0)
    assert failure == '' and verdict.places == (SCOPE,) * 10 and verdict.seconds == 4.2
    assert verdict.sizes == ((3840, 2160),) * 10 and verdict.size == (3840, 2160)
    assert verdict.crop(3840, 2160) == verdict.found() == Crop('3840x1608+0+276')
    assert verdict.summary() == '10 places, 10 with a picture'
    part = output([SCOPE] * 4)
    assert check.verdict(part, 1.0, '', 0)[1] == 'the check read 5 of 11 parts of the file (its start and 10 places)'
    assert check.verdict('', 1.0, '', 0)[1] == 'the check decoded no frames'
    assert check.verdict(places, 1.0, '', 1)[1] == 'the check ended with an error (mpv exit code 1)'
    assert check.verdict(places, 1.0, '', None)[1] == 'the check ended with an error'
    verdict, failure = check.verdict(places, 60.0, 'the check took longer than 60 s', None)
    assert failure == 'the check took longer than 60 s'
    assert verdict.crop(3840, 2160) == verdict.found() == Crop(reason='not checked: the check took longer than 60 s')
    assert verdict.summary() == 'the check took longer than 60 s'
    # Without the picture's size nothing says which picture the bounds are of.
    assert check.verdict(output([SCOPE] * 10, size=None), 1.0, '', 0)[1] == 'the check could not read the picture size'


def test_the_files_opening_is_read_for_its_picture_size_alone():
    """The helper reads the file's start first: mpv draws a file's first frames before the player hears their
    size, so a crop is kept with a file only where it starts at the places' size (local_view). The opening's
    size is the verdict's opening; its bounds count for nothing, and its frames may reach into the first place's
    (a short file)."""
    check = crop_check.CropCheck()
    verdict, failure = check.verdict(output([SCOPE] * 10), 4.2, '', 0)
    assert failure == '' and verdict.opening == verdict.size == (3840, 2160) and verdict.places == (SCOPE,) * 10
    advert, failure = check.verdict(output([SCOPE] * 10, opening=(1920, 1080)), 4.2, '', 0)
    assert failure == '' and advert.opening == (1920, 1080) and advert.sizes == ((3840, 2160),) * 10
    assert advert.found() == advert.crop(3840, 2160) == Crop('3840x1608+0+276')
    short, failure = check.verdict(output([SCOPE] * 10, times=[0.02, *range(16, 106, 10)]), 4.2, '', 0)
    assert failure == '' and short.opening == (3840, 2160)
    # Its size not read: the check is not whole.
    assert check.verdict(output([SCOPE] * 10, opening=None), 1.0, '', 0)[1] != ''
    bare = output([SCOPE] * 10, opening=None).split('\n')
    assert check.verdict('\n'.join(['Playing: f.mkv', line(0, 9, 0, 9, t=0.0), *bare]), 1.0, '', 0)[1] == \
        'the check could not read the picture size'


def test_places_not_read_where_they_were_asked_tell_nothing():
    """The helper seeks to the keyframe before each start, and where its mpv knows no duration (a file written
    live, a raw stream) it starts every place at the beginning: places that read one moment count for nothing."""
    check, seek = crop_check.CropCheck(), NO_SEEK

    def failure(**kwargs):
        return check.verdict(output([SCOPE] * 10, **kwargs), 1.0, '', 0)[1]
    assert failure() == ''
    assert failure(frames=(0.0,)) == ''                                        # a place of one frame
    assert failure(times=[1.0] * 10) == seek                                    # no duration known
    assert failure(times=[1.0, 1.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0]) == seek       # few keyframes
    # A place whose first frame is not after the place before's last reads that part again.
    assert failure(times=[6.0, 16.0, 16.04, 36.0, 46.0, 56.0, 66.0, 76.0, 86.0, 96.0]) == seek
    assert failure(times=[6.0, 16.0, 16.05, 36.0, 46.0, 56.0, 66.0, 76.0, 86.0, 96.0]) == ''
    assert failure(times=[6.0, 16.0, 16.042, 36.0, 46.0, 56.0, 66.0, 76.0, 86.0, 96.0]) == seek    # its last frame
    assert failure(frames=(0.042, 0.0)) == seek                                 # frames going back
    assert failure(times=[math.nan, *range(16, 106, 10)]) == seek               # a time that is no number
    assert failure(times=[-1.0] * 10) == seek                                   # frames without times


def test_bounds_read_at_another_picture_size_crop_nothing():
    whole = crop_check.Verdict((SCOPE,) * 10, '', 4.2, ((3840, 2160),) * 10)
    assert whole.crop(3840, 2160) == Crop('3840x1608+0+276')
    # Read on a 1920x1080 track: on a 3840x2160 one it would show the picture's upper left quarter.
    small = crop_check.Verdict(((0, 1919, 138, 941),) * 10, '', 4.2, ((1920, 1080),) * 10)
    assert small.crop(3840, 2160) == Crop(reason=OTHER_SIZE) and small.found() == Crop('1920x804+0+138')
    changing = crop_check.Verdict((SCOPE,) * 10, '', 4.2, ((3840, 2160),) * 5 + ((1920, 1080),) * 5)
    assert changing.size is None and changing.crop(3840, 2160) == changing.found() == Crop(reason=SIZE_CHANGES)


def test_the_helper_decodes_through_cropdetect_without_a_window_sound_or_hardware(tmp_path):
    args = crop_check.arguments(tmp_path / 'film.mkv', vid=2)
    assert {'--vo=null', '--audio=no', '--hwdec=no', '--untimed', '--no-config', '--load-scripts=no',
            '--force-window=no', '--media-controls=no', f'--frames={crop_check.FRAMES}'} <= set(args)
    assert '--vf=lavfi=[cropdetect=reset_count=0:round=2]' in args and '--vid=2' in args
    assert '--msg-level=all=error,ffmpeg=v,cplayer=info' in args
    assert '--video-rotate=no' in args      # the coded picture's bounds and size, as playback's video-params
    starts = [a for a in args if a.startswith('--start=')]
    # the file's start (its picture's size there), then the 10 places
    assert starts == ['--start=0%', *[f'--start={s * 100:g}%' for s in crop_check.SAMPLES]] and len(starts) == 11
    assert args.count(str(tmp_path / 'film.mkv')) == 11
    assert not [a for a in args if a.startswith('--edition')]
    edition = crop_check.arguments(tmp_path / 'film.mkv', vid=2, edition=1)     # the edition playing
    assert [a for a in edition if a.startswith(('--edition=', '--vid='))] == ['--vid=2', '--edition=1']
    first = crop_check.arguments(tmp_path / 'film.mkv', vid=2, edition=0)       # the first edition, asked for
    assert [a for a in first if a.startswith(('--edition=', '--vid='))] == ['--vid=2', '--edition=0']


def test_without_mpv_the_crop_check_says_so(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from luxacris import config
    app = QApplication.instance() or QApplication([])
    video = tmp_path / 'a.mkv'
    video.write_bytes(b'\0' * 64)
    monkeypatch.setattr(config, 'executable', lambda name: None)
    check, verdicts = crop_check.CropCheck(), []
    check.finished.connect(lambda key, verdict: verdicts.append((key, verdict)))
    assert check.start(str(video), 1)
    app.processEvents()
    ((key, verdict),) = verdicts
    assert isinstance(verdict, crop_check.Verdict) and verdict.failure == 'mpv was not found for the check'
    assert verdict.crop(3840, 2160) == Crop(reason='not checked: mpv was not found for the check')
    assert key[3:] == (1, None) and crop_check.CropCheck.CACHE == {}


def test_a_failed_crop_check_reaches_the_players_log_under_its_name(tmp_path, monkeypatch):
    """Like Deinterlacing Auto's (test_mpv_process): the reason and mpv's last output go to the owner's journal,
    and a verdict that could not tell is not kept for the session."""
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    video = tmp_path / 'a.mkv'
    video.write_bytes(b'\0' * 64)
    broken = tmp_path / 'mpv.exe'
    broken.write_bytes(b'')
    owner = QObject()
    lines = []
    owner.journal = type('Journal', (), {'info': lambda self, line: lines.append(line)})()
    check = crop_check.CropCheck(owner, executable=str(broken))
    verdicts = []
    check.finished.connect(lambda key, verdict: verdicts.append(verdict))
    assert check.start(str(video))
    assert verdicts and verdicts[0].failure == 'the check could not start mpv'
    assert lines == ['crop check: the check could not start mpv; mpv said: ']
    assert crop_check.CropCheck.CACHE == {}


class FakeProcess(QObject):
    """The part of QProcess a helper check uses: its calls recorded, nothing run; the class's `output`, `status`
    and `code` are what the helper gives."""
    ProcessChannelMode, ProcessState = QProcess.ProcessChannelMode, QProcess.ProcessState
    ExitStatus, ProcessError = QProcess.ExitStatus, QProcess.ProcessError
    readyReadStandardOutput, finished, errorOccurred, started = Signal(), Signal(), Signal(), Signal()
    made, output, status, code = [], b'', QProcess.ExitStatus.CrashExit, 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.calls = []
        type(self).made.append(self)

    def setProcessChannelMode(self, mode):
        self.calls.append(('mode', mode))

    def start(self, program, args):
        self.calls.append(('start', program, list(args)))

    def readAllStandardOutput(self):
        output, type(self).output = type(self).output, b''
        return output

    def state(self):
        return QProcess.ProcessState.Running

    def kill(self):
        self.calls.append(('kill',))

    def waitForFinished(self, ms):
        self.calls.append(('wait', ms))
        return True

    def exitStatus(self):
        return self.status

    def exitCode(self):
        return self.code


@pytest.mark.parametrize('kind', ['field', 'crop'])
def test_each_check_gives_up_after_its_own_time_and_keeps_its_own_verdicts(kind, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from luxacris import field_check
    QApplication.instance() or QApplication([])
    cls, module = (field_check.FieldCheck, field_check) if kind == 'field' else (crop_check.CropCheck, crop_check)
    monkeypatch.setattr(field_check, 'QProcess', FakeProcess)
    monkeypatch.setattr(FakeProcess, 'made', [])
    video = tmp_path / 'a.mkv'
    video.write_bytes(b'\0' * 64)
    owner, lines = QObject(), []
    owner.journal = type('Journal', (), {'info': lambda self, line: lines.append(line)})()
    check, verdicts = cls(owner, executable='mpv.exe'), []
    check.finished.connect(lambda key, verdict: verdicts.append(verdict))

    monkeypatch.setattr(FakeProcess, 'output', b'some output')
    assert check.start(str(video), 2) and check.running
    (process,) = FakeProcess.made
    assert process.calls == [('mode', QProcess.ProcessChannelMode.MergedChannels),
                             ('start', 'mpv.exe', module.arguments(str(video), 2))]
    assert check._timer.isActive() and check._timer.interval() == module.TIMEOUT_MS
    check._timeout()
    assert len(verdicts) == 1 and not check.running and ('kill',) in process.calls
    assert lines == [f'{cls.NAME}: the check took longer than {module.TIMEOUT_MS // 1000} s; mpv said: some output']
    assert field_check.FieldCheck.CACHE == crop_check.CropCheck.CACHE == {}
    if kind == 'crop':
        # A whole check: kept for the session in the crop check's own verdicts, not Deinterlacing Auto's.
        monkeypatch.setattr(FakeProcess, 'output', output([SCOPE] * 10).encode())
        monkeypatch.setattr(FakeProcess, 'status', QProcess.ExitStatus.NormalExit)
        monkeypatch.setattr(FakeProcess, 'code', 0)
        assert check.start(str(video), 2)
        FakeProcess.made[-1].finished.emit()
        assert verdicts[-1].failure == '' and verdicts[-1].crop(3840, 2160) == Crop('3840x1608+0+276')
        assert list(crop_check.CropCheck.CACHE.values()) == [verdicts[-1]] and field_check.FieldCheck.CACHE == {}
        # Each video track and edition has its own: another is decoded, the same is not again.
        made = len(FakeProcess.made)
        assert check.start(str(video), 3) and len(FakeProcess.made) == made + 1
        assert check.start(str(video), 2, 1) and len(FakeProcess.made) == made + 2
        assert FakeProcess.made[-1].calls[1] == ('start', 'mpv.exe', crop_check.arguments(str(video), 2, edition=1))
        assert check.start(str(video), 2) and len(FakeProcess.made) == made + 2
        check.cancel()


def test_a_check_whose_start_decoded_nothing_says_how_much_it_read():
    """The file's start decoded no frame, all 10 places did: the reason counts the parts read, not one place
    short; the start alone read is one part, not no frames."""
    check = crop_check.CropCheck()
    text = '\n'.join(['Playing: f.mkv', 'VO: [null] 3840x2160 yuv420p10', output([SCOPE] * 10, opening=None)])
    assert check.verdict(text, 1.0, '', 0)[1] == 'the check read 10 of 11 parts of the file (its start and 10 places)'
    assert (check.verdict(output([]), 1.0, '', 0)[1]
            == 'the check read 1 of 11 parts of the file (its start and 10 places)')
