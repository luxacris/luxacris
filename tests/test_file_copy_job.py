# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's own process (luxacris.file_copy_job) without mpv: the job the player prepares, and how the
writing reads mpv and decides that a file is whole. The planning player and real writing:
tests/test_file_copy_mpv.py."""
import json
from pathlib import Path
import types

import pytest

from luxacris import config as C, display_output as D, file_copy as F, file_copy_job as J, file_tracks as T
from luxacris.local_library import SUBS_OFF, Library
from luxacris.settings_check import ini_store

PLAN = F.Plan({'glsl-shaders': ['C:\\s\\one.glsl'], 'target-trc': 'bt.1886'}, 0.0, '')
JOB = {'source': 'C:\\films\\a.mkv', 'target': 'C:\\out\\a.mkv', 'kind': 'sdr', 'peak': 1000, 'rate': None,
       'size': '1080p', 'encoder': 'x265', 'sound': [{'id': 2, 'how': 'keep', 'codec': 'ac3', 'file': '', 'src': 2}],
       'subtitles': [], 'drawn': None, 'sub_delay': 0.0}
KEPT = T.Track('audio', 2, 'keep', JOB['source'], 'i:2', codec='ac3', channels=6, default=True)
FLAC = T.Track('audio', 3, 'flac', JOB['source'], 'i:3', codec='flac', channels=2, default=False, offset=0.25)
READING = J.Reading(PLAN, (1920, 1080), None, [KEPT])
BACK = ('COPYTRACKS [{"type": "video", "codec": "hevc"}, '
        '{"type": "audio", "codec": "ac3", "demux-channel-count": 6}]\nCOPYLENGTH 20.0')
PICTURE_BACK = 'COPYTRACKS [{"type": "video", "codec": "hevc"}]\nCOPYLENGTH 20.0'
# a sound piece mpv wrote, read back: its one track decoded, its speakers named
PIECE_BACK = ('COPYTRACKS [{"type": "audio", "codec": "flac", "demux-channel-count": 2, "demux-channels": "stereo"}]\n'
              'COPYLENGTH 20.0')
# the picture piece's first packet as the build's ffmpeg prints it (file_tracks.first_time_command; recorded)
FIRST = ('#format: frame checksums\n#version: 2\n#hash: MD5\n#tb 0: 1/1000\n#media_type 0: video\n#codec_id 0: hevc\n#stream#, dts,        pts, duration,     size, hash\n0,        -82,          0,       42,     3942, 31de3dbb177d90d48f53c8821f636432')


class Mpv:
    """A program as write() runs it: the lines it prints, its exit code."""
    pid = 0

    def __init__(self, out=(), err=(), code=0):
        self.stdout = [line.encode() + b'\r\n' for line in out]
        self.stderr = [line.encode() + b'\n' for line in err]
        self.code, self.killed, self.arguments = code, False, None

    def __call__(self, arguments, **_):
        self.arguments = arguments
        return self

    def kill(self):
        self.killed = True

    def wait(self):
        return self.code

    def communicate(self, timeout=None):
        return b''.join(self.stdout), b''


class Programs:
    """Every program write() runs, by what it is: the picture's mpv, a sound track's, the build's ffmpeg program
    and the helper mpv that reads a file back (each sound piece, the part, then the picture; `piece_back` what it
    prints of every piece, or {piece's name: what it prints}); `ran` lists their arguments in order."""

    def __init__(self, picture, sound=None, join=None, back=BACK, picture_back=PICTURE_BACK, first=FIRST,
                 piece_back=PIECE_BACK):
        self.made = {'picture': picture, 'sound': sound or Mpv(out=['copy 1.0 20.0 ']), 'join': join or Mpv(),
                     'first': Mpv(out=first.splitlines()), 'back': Mpv(out=back.splitlines()),
                     'picture back': Mpv(out=picture_back.splitlines())}
        self.pieces = {name: Mpv(out=text.splitlines())
                       for name, text in (piece_back if isinstance(piece_back, dict) else {'': piece_back}).items()}
        self.ran = []

    def kind(self, arguments):
        if arguments[0].endswith('ffmpeg.exe'):
            return 'first' if '-frames:v' in arguments else 'join'
        if '--vo=null' in arguments:
            return {'picture.mkv': 'picture back', '.mka': 'piece back'}.get(
                next((end for end in ('picture.mkv', '.mka') if arguments[-1].endswith(end)), ''), 'back')
        return 'sound' if '--vid=no' in arguments else 'picture'

    def __call__(self, arguments, **_):
        kind = self.kind(arguments)
        self.ran.append((kind, arguments))
        if kind == 'piece back':
            return self.pieces.get(Path(arguments[-1]).name, self.pieces.get(''))(arguments)
        return self.made[kind](arguments)


@pytest.fixture(autouse=True)
def no_job(monkeypatch):
    from luxacris import child_jobs
    monkeypatch.setattr(child_jobs, 'contain_mpv', lambda pid: True)
    monkeypatch.setattr(J, 'cache_arguments', lambda: ['--gpu-shader-cache=yes'])
    monkeypatch.setattr(J, 'PROGRESS_S', 0.0)
    # run() in a test is not a process of its own: the real setup would keep this process's later windows and mpv
    # off the desktop, for every test after it
    monkeypatch.setattr(J, 'application', lambda: 'the application')


APPLICATION = J.application


def test_the_copys_process_is_made_its_own_before_its_player(monkeypatch):
    """On stand-ins: the real setup changes its process for good. It runs for real in the real-player tests'
    processes (test_file_copy_mpv.py)."""
    import sys
    import PySide6.QtCore
    import PySide6.QtWidgets
    from luxacris import app as player, package_check
    did = []

    class Core:
        @staticmethod
        def setAttribute(which):
            did.append(('dialogs', which))

    class Application:
        def __init__(self, arguments):
            did.append(('application', arguments))

        def setStyle(self, name):
            did.append(('style', name))

        def setStyleSheet(self, sheet):
            did.append(('sheet', sheet))
    monkeypatch.setattr(PySide6.QtCore, 'QCoreApplication', Core)
    monkeypatch.setattr(PySide6.QtWidgets, 'QApplication', Application)
    monkeypatch.setattr(package_check, 'quiet_system_errors', lambda: did.append('no error boxes'))
    monkeypatch.setattr(package_check, 'keep_off_desktop', lambda app: did.append(('off the desktop', app)))
    made = APPLICATION()
    assert did == ['no error boxes',                                # before anything of Qt
                   ('dialogs', PySide6.QtCore.Qt.ApplicationAttribute.AA_DontUseNativeDialogs),   # the keeper sees Qt's
                   ('application', sys.argv[:1]), ('style', 'Fusion'), ('sheet', player.STYLE),
                   ('off the desktop', made)]


def said(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


DREW = '[vo/gpu-next-lavc] The picture 1920x1080 at 0,0 of the 1920x1080 file'


def test_the_job_holds_the_viewers_settings_with_the_files_display(tmp_path):
    film = tmp_path / 'a.mkv'
    film.write_bytes(b'film')
    # the open video as the player would save it now: 431 s in, its track, subtitles and its own choices
    own = {'picture': {'post': {'debandStrength': 'Off'}}, 'edition': 1, 'audio_offset': 0.12,
           'view': {'mode': 'crop-2.39', 'aspect': '16:9', 'crop': '3840x1608+0+276'}, 'secondary_sid': 3}
    record = ((str(film), 431.0, 6000.0),
              {'aid': 2, 'sid': 4, 'external_subs': ['C:\\films\\a.srt'], 'sid_external': None, 'extras': own})
    viewer = ini_store(tmp_path / 'viewer.ini')
    for key, value in (('picture/sharpen', 'on'), ('display/refresh_match', 'on'), ('display/hdr_switch', 'on'),
                       ('display/mode', 'auto'), ('view/auto_crop', True), ('previews/mode', 'on'),
                       ('queue/items', 'x.mkv')):
        viewer.setValue(key, value)
    presets = ini_store(tmp_path / 'viewer-presets.ini')
    presets.setValue('presets/mine', 'a')
    folder = tmp_path / 'job'
    folder.mkdir()
    path = J.prepare(folder, viewer, {'presets.ini': presets}, dict(JOB, kind='hdr', peak=1500), record)
    assert json.loads(path.read_text(encoding='utf-8')) == dict(JOB, kind='hdr', peak=1500)
    # the planning player's library: the video opens there as the viewer's player would open it, from its start,
    # with its own choices, track, edition and subtitle files, the view a file's, and no subtitles shown
    entry = Library(folder / J.LIBRARY).entry(film)
    assert (entry.position, entry.aid, entry.sid, entry.sid_external, entry.external_subs) == (
        0.0, 2, SUBS_OFF, None, ['C:\\films\\a.srt'])
    assert entry.extras == F.file_extras(own) and entry.extras['picture'] == own['picture']
    assert entry.extras['view'] == {'mode': 'fit', 'aspect': '16:9'}
    local = ini_store(folder / 'local.ini')
    assert local.value('picture/sharpen') == 'on'                           # the viewer's choices
    assert local.value('display/refresh_match') == 'off' and local.value('display/hdr_switch') == 'off'
    assert local.value('view/auto_crop') in (False, 'false') and local.value('previews/mode') == 'off'
    assert not local.value('queue/items')
    setup = D.load_display({key: local.value(f'display/{key}') for key in D.dump_display(D.DisplaySetup())})
    assert setup == F.file_setup(D.DisplaySetup(), 'hdr', 1500)             # the display is the file
    assert ini_store(folder / 'presets.ini').value('presets/mine') == 'a'
    # nothing of the viewer's is written
    assert viewer.value('display/refresh_match') == 'on' and viewer.value('queue/items') == 'x.mkv'
    # the subtitle track the copy draws into its picture is the one the planning player shows: a track of the
    # video by its id, one of a subtitle file by that file
    for drawn, shown in (({'id': 4, 'file': '', 'src': 4, 'codec': 'subrip'}, (4, None)),
                         ({'id': 5, 'file': 'C:\\films\\a.srt', 'src': 1, 'codec': 'subrip'},
                          (None, 'C:\\films\\a.srt'))):
        again = tmp_path / f"job-{drawn['id']}"
        again.mkdir()
        J.prepare(again, viewer, {}, dict(JOB, drawn=drawn), record)
        entry = Library(again / J.LIBRARY).entry(film)
        assert (entry.sid, entry.sid_external) == shown


def yours(*states):
    """Your shaders as the player's model has them: (name, on, waiting) each."""
    return types.SimpleNamespace(states=[types.SimpleNamespace(
        entry=types.SimpleNamespace(name=name), wanted=on, waiting=waiting) for name, on, waiting in states])


# one of Your shaders runs, and one the viewer switched off never will
WHOLE = {'tier_steps': [], 'motion_slow': None, 'motion_fit': None, 'preparing': lambda: [],
         'picture_rate': lambda: types.SimpleNamespace(settled=True), 'double_awaited': lambda: '',
         'your_shaders': yours(('Tint', True, False), ('Grain', False, True))}
UNSETTLED = {'picture_rate': lambda: types.SimpleNamespace(settled=False)}
READ = {'your_shaders': yours(('Tint', True, True), ('Grain', False, True), ('Glow', True, True))}
DOUBLE = {'double_awaited': lambda: "Double's shader being written"}


def planner(**window):
    """A Planner on a stand-in for its player: only what read()'s and settled()'s first questions ask."""
    made = J.Planner.__new__(J.Planner)
    made.window, made.job, made.stop = types.SimpleNamespace(**{**WHOLE, **window}), JOB, J.Stop(None)
    made.app = types.SimpleNamespace(processEvents=lambda: None)
    return made


def test_a_planning_player_that_gave_up_or_holds_back_a_part_of_the_picture_ends_the_copy():
    # read()'s first questions, before anything is asked of mpv: the player's own record of what it left out
    for left_out, why in (({'tier_steps': ['restore']}, 'gave up a step'), ({'motion_slow': 2}, 'gave up a step'),
                          ({'motion_fit': 1}, 'gave up a step'),
                          ({'preparing': lambda: ['Restore', 'Deband']}, 'left out Restore, Deband until prepared'),
                          (UNSETTLED, r"still waited: the video's picture rate was not settled \(Deinterlacing"),
                          (READ, 'still waited: Your shaders: Tint, Glow not ready$'),
                          (DOUBLE, "still waited: Double's shader being written")):
        with pytest.raises(J.Failed, match=why):
            planner(**left_out).read((1920, 1080))


def test_the_plan_is_read_only_once_the_player_has_nothing_of_the_picture_pending(monkeypatch):
    # Deinterlacing's check still runs, or a doubler's shader is being written (another picture stands in): the
    # picture sent holds still meanwhile, and is not the one the video gets
    monkeypatch.setattr(J, 'SETTLE_S', 0.0)
    sent, asked = (['a.glsl'], {}), []

    def rate():
        asked.append(len(asked))
        return types.SimpleNamespace(settled=len(asked) > 40)
    waiting = planner(picture_rate=rate, picture_sent=lambda: sent, output_trc=lambda: 'sdr',
                      backend=types.SimpleNamespace(failed=False))
    waiting.settled()
    assert len(asked) > 40                              # not at the first still picture: when the rate settled
    monkeypatch.setattr(J, 'SETTLE_LIMIT_S', 0.2)
    for never, why in ((UNSETTLED, "still waited: the video's picture rate"), (DOUBLE, "still waited: Double's"),
                       (READ, 'still waited: Your shaders: Tint, Glow not ready')):
        stuck = planner(picture_sent=lambda: sent, output_trc=lambda: 'sdr',
                        backend=types.SimpleNamespace(failed=False), **never)
        with pytest.raises(J.Failed, match=why):
            stuck.settled()
    still = planner(picture_sent=lambda: None, output_trc=lambda: 'sdr', backend=types.SimpleNamespace(failed=False))
    with pytest.raises(J.Failed, match='did not hold still'):
        still.settled()
    # nor while the output's signal is not the file's (an SDR file's is not PQ)
    other = planner(picture_sent=lambda: sent, output_trc=lambda: 'pq', backend=types.SimpleNamespace(failed=False))
    with pytest.raises(J.Failed, match='did not hold still'):
        other.settled()


# ------------------------------------------------------------------ the planning player's steps, on stand-ins
def test_the_copys_process_has_no_hand_on_the_desktop(monkeypatch, tmp_path):
    from luxacris import local_hdr, local_refresh, local_shell, offscreen
    for module, name in ((local_hdr, 'SYSTEM'), (local_refresh, 'SYSTEM'), (local_shell, 'SMTC_ENABLED'),
                         (local_shell, 'JUMPLIST_ENABLED')):
        monkeypatch.setattr(module, name, object())         # a player's own: put back after this test
    seen = {}
    signal = types.SimpleNamespace(connect=lambda slot: None)

    class Window:
        def __init__(self, settings, library):
            # what the player finds when it starts: no handle on Windows HDR or the display's modes to restore
            seen.update(hdr=local_hdr.SYSTEM, modes=local_refresh.SYSTEM, library=Path(library.path).name,
                        shell=(local_shell.SMTC_ENABLED, local_shell.JUMPLIST_ENABLED))
            self.backend = types.SimpleNamespace(error=signal, event=signal)

        def show(self):
            seen['shown'] = seen.get('parked')

    class Display:
        file_kind = None
    monkeypatch.setattr(J, 'planning_classes', lambda: (Window, Display))
    monkeypatch.setattr(offscreen, 'park_all', lambda window: seen.update(parked=True))
    J.Planner(None, dict(JOB, kind='hdr'), tmp_path, J.Stop(None))
    assert seen == {'hdr': None, 'modes': None, 'shell': (False, False), 'library': J.LIBRARY, 'parked': True,
                    'shown': True}                          # and its window off the screen before it is shown
    assert Display.file_kind == 'hdr'


class Opened:
    """The planning player as open() uses it; `told` is what it was told, in order."""

    def __init__(self, api='vulkan', kind='sdr'):
        self.told, self.loaded, self.video_params, self.paused = [], False, {}, False
        self.backend = types.SimpleNamespace(connected=True, failed=False, set=self.set)
        self.display = types.SimpleNamespace(kind=lambda: kind)
        self.render_api = lambda: api

    def set(self, name, value):
        self.told.append((name, value))
        self.paused = value

    def open_path(self, path, start):
        self.told.append(('open', path, start))
        self.loaded, self.video_params = True, {'w': 1920}

    def set_picture(self, values):
        self.told.append(('picture', values))


def view_is(monkeypatch, mode='fit', zoom=0.0, crop=''):
    from luxacris import local_view
    monkeypatch.setattr(local_view, 'feature_of', lambda window: types.SimpleNamespace(mode=mode, zoom=zoom, crop=crop))


def restored_is(monkeypatch, choices):
    """What the planning player's video got of its own picture choices as it opened (local_film)."""
    from luxacris import local_film
    monkeypatch.setattr(local_film, 'feature_of', lambda window: types.SimpleNamespace(restored=choices))


def opening(**window):
    made = planner()
    made.window = Opened(**window)
    return made


def test_the_planning_player_opens_the_jobs_video_and_then_keeps_every_choice(monkeypatch):
    view_is(monkeypatch)
    restored_is(monkeypatch, {'post': {'brightness': 5}})
    made = opening()
    made.open()
    # Fit to this GPU is Keep my choices only after the video's own choices were set as it opened (it is one)
    assert made.window.told == [('open', JOB['source'], 0), ('pause', True),
                                ('picture', {'gpuFit': 'Keep my choices'})]
    refused = opening(api='d3d11')                  # another renderer: not opened at all
    with pytest.raises(J.Failed, match='written with Vulkan'):
        refused.open()
    assert refused.window.told == []
    # a video that opened without the picture choices the job holds for it (its file changed since the player
    # wrote the job, so the library did not know it): the copy ends there
    restored_is(monkeypatch, {})
    changed = opening()
    with pytest.raises(J.Failed, match='^the video file changed while its copy was prepared$'):
        changed.open()
    assert changed.window.told == [('open', JOB['source'], 0)]
    restored_is(monkeypatch, {'post': {'brightness': 5}})
    other = opening(kind='hdr')
    with pytest.raises(J.Failed, match='^the video reads as HDR here, not as SDR$'):
        other.open()
    view_is(monkeypatch, mode='crop-2.39')
    with pytest.raises(J.Failed, match='the picture size of the copy is not Fit'):
        opening().open()


SHADERS = ['C:\\s\\one.glsl', 'C:\\s\\two.glsl']
MPV_DEFAULTS = {'glsl-shaders': [], 'brightness': 0, 'contrast': 0, 'sub-scale': 1.0}


TRACKS = [{'id': 1, 'type': 'video', 'codec': 'hevc'},
          {'id': 2, 'type': 'audio', 'codec': 'ac3', 'src-id': 2, 'demux-channel-count': 6},
          {'id': 3, 'type': 'audio', 'codec': 'dts', 'src-id': 3, 'demux-channel-count': 8, 'lang': 'ger',
           'demux-channels': 'unknown8'},       # not decoded: mpv names it by its channels alone
          {'id': 1, 'type': 'sub', 'codec': 'subrip', 'src-id': 4, 'lang': 'eng'},
          {'id': 2, 'type': 'sub', 'codec': 'subrip', 'external': True, 'external-filename': 'C:\\films\\a.srt',
           'src-id': 0}]


PLAYED = {2: '5.1(side)', 3: '7.1', 4: '2.1'}       # the speakers mpv names of a sound track it plays


def reading(monkeypatch, held=(SHADERS,), editions=None, **window):
    """A Planner on a settled player that set SHADERS, with mpv holding `held` as its shaders at each asking (the
    last one from then on) and `editions` as its edition properties (and the others it asks of the video); the
    video's tracks TRACKS. file_copy.file_options is replaced: `asked` holds what read() handed it."""
    held = list(held)
    sent = (C.ShaderChain(SHADERS, ['denoise', 'sharpen']), {})
    made = planner(picture_sent=lambda: sent, filtered_fps=lambda: 24.0, video_params={'rotate': 90},
                   backend=types.SimpleNamespace(mpv_path='mpv.exe'),
                   motion_auto=False, _motion_level=lambda: 'smooth', display_setup=lambda: D.DisplaySetup(),
                   file_audio_offset=lambda: 0.25, motion_cap=lambda: 30.0, media_tracks=TRACKS,
                   display=types.SimpleNamespace(options=('target-colorspace-hint-mode',)),
                   **{'current_audio_track': lambda: {'id': 2},
                      'subtitles': types.SimpleNamespace(currentData=lambda: 'no'), **window})
    made.pauses, made.asked, made.sized, made.heard = [], [], lambda: True, []
    made.pause = made.pauses.append

    def hear(mpv, source, track, edition=None):         # a helper mpv plays the track: its speakers as mpv names them
        made.heard.append((mpv, source, track['id'], edition))
        return {**track, 'demux-channels': PLAYED.get(track['id'], '')}
    monkeypatch.setattr(J, 'hear', hear)

    def ask_all(names):
        out = {}
        for name in names:
            if name == 'options':
                out[name] = ['glsl-shaders', 'brightness', 'contrast', 'volume', 'sub-scale']
            elif name.startswith('option-info/'):
                out[name] = {'default-value': MPV_DEFAULTS[name.partition('/')[2]]}     # only the picture's are asked
            elif name == 'options/glsl-shaders':
                out[name] = held.pop(0) if len(held) > 1 else held[0]
            elif name.startswith('options/'):
                out[name] = {'brightness': 5, 'contrast': 0, 'sub-scale': 1.2}[name.partition('/')[2]]
            elif name == 'osd-dimensions':
                out[name] = {'w': 1920, 'h': 1080, 'ml': 240, 'mr': 240, 'mt': 0, 'mb': 0}
            elif name in (editions or {}):
                out[name] = editions[name]
            elif name == 'sub-delay':
                out[name] = 0.5 + 0.042          # the viewer's and the planning player's own Motion lag
            elif name == 'demuxer-start-time':
                out[name] = 10.0
        return out
    made.ask_all = ask_all

    def file_options(*args, **more):
        made.asked.append((args, more))
        return PLAN
    monkeypatch.setattr(F, 'file_options', file_options)
    return made


def test_the_plan_is_read_from_the_settled_player_with_the_viewers_offset_cap_and_tracks(monkeypatch):
    view_is(monkeypatch)
    made = reading(monkeypatch)
    made.job = dict(JOB, sound=[{'id': 2, 'how': 'keep', 'codec': 'ac3', 'file': ''},
                                {'id': 3, 'how': 'flac', 'codec': 'dts', 'file': '', 'layout': 'stereo'}],
                    subtitles=[{'id': 1, 'how': 'keep', 'codec': 'subrip', 'file': '', 'src': 4},
                               {'id': 2, 'how': 'keep', 'codec': 'subrip', 'file': 'C:\\FILMS\\a.srt', 'src': 0}],
                    sub_delay=0.5)
    found = made.read((1920, 1080))
    assert (found.plan, found.picture, found.edition) == (PLAN, (1440, 1080), None)
    assert made.heard == [('mpv.exe', JOB['source'], 3, None)]       # the speakers of the track written, read
    # the tracks chosen, by the planning player's ids: the one playing the default, a subtitle file's by its file;
    # each moved as the player moves it: sound by the plan's delay, subtitles by the viewer's subtitle delay (not
    # the planning mpv's, which holds its own Motion's lag) and the file's lag; on the player's timeline, which
    # starts at the source's start (10 s): a track taken from the video's file moved back by it; a sound track
    # written by mpv in the layout chosen
    assert found.tracks == [KEPT._replace(select='i:2', default=True, offset=-10.0),
                            T.Track('audio', 3, 'flac', JOB['source'], 'i:3', lang='ger', default=False,
                                    codec='flac', channels=2, layout='stereo'),
                            T.Track('sub', 1, 'keep', JOB['source'], 'i:4', lang='eng', codec='subrip', offset=-9.5),
                            T.Track('sub', 2, 'keep', 'C:\\films\\a.srt', 'i:0', external=True, codec='subrip',
                                    offset=0.5)]
    # with Motion's picture trailing the clock, every track moves by its lag, once
    lagged = reading(monkeypatch)
    lagged.job = made.job
    monkeypatch.setattr(F, 'file_options', lambda *args, **more: PLAN._replace(lag=0.125,
                                                                                options={F.DELAY: 0.375}))
    assert [t.offset for t in lagged.read((1920, 1080)).tracks] == [-9.625, 0.375, -9.375, 0.625]
    monkeypatch.setattr(F, 'file_options', lambda *args, **more: (made.asked.append((args, more)), PLAN)[1])
    (held, chain, video, setup, level, picture), more = made.asked[0]
    assert held == {'glsl-shaders': SHADERS, 'brightness': 5}       # mpv's options away from its defaults
    assert list(chain) == SHADERS and video == F.Video(24.0, 'sdr', 90) and setup == D.DisplaySetup()
    assert (level, picture) == ('smooth', (1440, 1080))
    # the film's own sound offset and the viewer's Pictures per second cap are the player's own answers
    assert more == {'peak': 1000, 'rate': None, 'audio_offset': 0.25, 'build': ('target-colorspace-hint-mode',),
                    'cap': 30.0, 'drawn': None, 'subtitle_files': (), 'sub_delay': 0.5}
    assert made.pauses == []
    # a video without sound; one edition is no choice of editions, one of several is this video's
    silent = reading(monkeypatch, current_audio_track=lambda: None,
                     editions={'edition-list': [{'id': 0}], 'current-edition': 0})
    assert silent.read((1920, 1080)).edition is None
    several = reading(monkeypatch, editions={'edition-list': [{'id': 0}, {'id': 1}], 'current-edition': 1})
    assert several.read((1920, 1080)).edition == 1


def test_a_subtitle_track_drawn_is_the_one_the_planning_player_shows_with_its_style(monkeypatch):
    view_is(monkeypatch)
    made = reading(monkeypatch, subtitles=types.SimpleNamespace(currentData=lambda: 1))
    made.job = dict(JOB, sound=[], drawn={'id': 1, 'file': '', 'src': 4, 'codec': 'subrip'}, sub_delay=-0.3)
    made.read((1920, 1080))
    (held, *_), more = made.asked[0]
    assert held == {'glsl-shaders': SHADERS, 'brightness': 5, 'sub-scale': 1.2}    # its style is the player's
    assert (more['drawn'], more['subtitle_files'], more['sub_delay']) == (1, ['C:\\films\\a.srt'], -0.3)
    # a track of a subtitle file plays on the player's timeline as the writing mpv's does: the viewer's delay alone
    external = reading(monkeypatch, subtitles=types.SimpleNamespace(currentData=lambda: 2))
    external.job = dict(made.job, drawn={'id': 9, 'file': 'C:\\films\\a.srt', 'src': 0, 'codec': 'subrip'},
                        subtitles=[{'id': 1, 'how': 'keep', 'codec': 'subrip', 'file': '', 'src': 4},
                                   {'id': 2, 'how': 'srt', 'codec': 'subrip', 'file': 'C:\\FILMS\\a.srt', 'src': 0}])
    tracks = external.read((1920, 1080)).tracks
    assert (external.asked[0][1]['drawn'], external.asked[0][1]['sub_delay']) == (2, -0.3)
    # the file's tracks know the drawn one: none of them is the default, its own copy is not forced either
    assert [(t.id, t.default, t.drawn) for t in tracks] == [(1, False, False), (2, False, True)]
    other = reading(monkeypatch, subtitles=types.SimpleNamespace(currentData=lambda: 2))
    other.job = made.job
    with pytest.raises(J.Failed, match='not shown by the planning player'):
        other.read((1920, 1080))


def test_a_track_the_planning_player_does_not_have_or_cannot_take_ends_the_copy(monkeypatch):
    view_is(monkeypatch)
    for wanted, why in (({'id': 2, 'how': 'keep', 'codec': 'dts', 'file': ''}, 'a track chosen is not in it'),
                        # a layout the player does not play the track in as the copy reads it (5.1(side))
                        ({'id': 2, 'how': 'aac', 'codec': 'ac3', 'file': '', 'layout': '7.1'},
                         '^sound track 2 is not one the player plays in 7.1, the layout chosen for it$'),
                        ({'id': 2, 'how': 'keep', 'codec': 'subrip', 'file': 'C:\\films\\b.srt', 'src': 0},
                         'the subtitle file b.srt was not opened with the video')):
        made = reading(monkeypatch)
        made.job = dict(JOB, sound=[wanted] if 'b.srt' not in why else [], subtitles=[wanted] if 'b.srt' in why else [])
        with pytest.raises(J.Failed, match=why):
            made.read((1920, 1080))
    # a video played as parts joined together: nothing of it is kept as it is
    joined = reading(monkeypatch, editions={'current-demuxer': T.TIMELINE})
    with pytest.raises(J.Failed, match='joined together'):
        joined.read((1920, 1080))


def test_each_sound_track_written_is_planned_on_its_speakers_as_mpv_plays_it_whatever_the_menu_knew(monkeypatch):
    """A track list names a track mpv has not played by its channels alone (unknown6, unknown3): the copy reads its
    speakers as mpv plays it (hear), in the edition played, and plans the viewer's choice on them (none: the
    format's own pick; a layout), as the copy before the speaker layout was chosen planned it."""
    view_is(monkeypatch)
    made = reading(monkeypatch)
    made.window.media_tracks = [TRACKS[0], {**TRACKS[1], 'demux-channels': 'unknown6'},
                                {'id': 4, 'type': 'audio', 'codec': 'ac3', 'src-id': 5, 'demux-channel-count': 3,
                                 'demux-channels': 'unknown3'}]
    made.job = dict(JOB, sound=[{'id': 2, 'how': 'aac', 'codec': 'ac3', 'file': ''},
                                {'id': 4, 'how': 'flac', 'codec': 'ac3', 'file': '', 'layout': 'stereo'}],
                    subtitles=[])
    tracks = made.read((1920, 1080)).tracks
    assert [(t.id, t.how, t.layout, t.channels) for t in tracks] == [(2, 'aac', '5.1(side)', 6),
                                                                      (4, 'flac', 'stereo', 2)]
    assert made.heard == [('mpv.exe', JOB['source'], 2, None), ('mpv.exe', JOB['source'], 4, None)]
    # an edition of parts: nothing of it kept as it is, each track FLAC with no choice, read in the edition played
    joined = reading(monkeypatch, editions={'current-demuxer': T.TIMELINE, 'edition-list': [{}, {}],
                                            'current-edition': 1})
    joined.window.media_tracks = made.window.media_tracks
    joined.job = dict(JOB, sound=[{'id': 2, 'how': 'flac', 'codec': 'ac3', 'file': ''},
                                  {'id': 4, 'how': 'flac', 'codec': 'ac3', 'file': ''}], subtitles=[])
    found = joined.read((1920, 1080))
    assert found.edition == 1 and [t.layout for t in found.tracks] == ['5.1(side)', '2.1']
    assert [edition for *_, edition in joined.heard] == [1, 1]
    # a track mpv names no speakers of, even played: written as mpv plays it, with its channels; a layout chosen
    # for it cannot be taken
    monkeypatch.delitem(PLAYED, 4)
    with pytest.raises(J.Failed, match='^sound track 4 is not one the player plays in Stereo, the layout chosen'):
        made.read((1920, 1080))
    made.job = dict(made.job, sound=[made.job['sound'][0], {'id': 4, 'how': 'flac', 'codec': 'ac3', 'file': ''}])
    assert [(t.id, t.layout, t.channels) for t in made.read((1920, 1080)).tracks][1] == (4, 'auto', 3)


def test_a_sound_tracks_speakers_are_read_where_its_track_list_names_them_by_its_channels_alone():
    """hear: a track named by its speakers as it is (no helper run); another played by a helper mpv
    (file_tracks.hear_command), its speakers as that names them."""
    named = {'id': 2, 'type': 'audio', 'demux-channels': '5.1(side)'}
    assert J.hear('mpv.exe', 'a.mkv', named, run=lambda *a, **k: pytest.fail('a helper mpv was started')) is named
    helper = Mpv(out=['COPYTRACKS [{"id":2,"type":"audio","demux-channels":"2.1"}]'])
    heard = J.hear('mpv.exe', 'a.mkv', {**named, 'demux-channels': 'unknown3'}, 1, run=helper)
    assert helper.arguments == T.hear_command('mpv.exe', 'a.mkv', 2, 1) and heard['demux-channels'] == '2.1'
    assert J.hear('mpv.exe', 'a.mkv', {'id': 2, 'type': 'audio'}, run=Mpv(out=['nothing']))['demux-channels'] == ''


def test_options_from_a_chain_the_player_has_replaced_are_not_the_files(monkeypatch):
    view_is(monkeypatch)
    # mpv still holds the shaders of the picture before: read again once the player's picture held still
    made = reading(monkeypatch, held=(['C:\\s\\before.glsl'], SHADERS))
    made.read((1920, 1080))
    assert made.pauses == [J.SETTLE_S] and made.asked[0][0][0]['glsl-shaders'] == SHADERS
    never = reading(monkeypatch, held=(['C:\\s\\before.glsl'],))
    with pytest.raises(J.Failed, match="the planning player's picture did not hold still"):
        never.read((1920, 1080))
    assert len(never.pauses) == 5 and never.asked == []
    # the picture's size and the view are asked again at the reading
    lost = reading(monkeypatch)
    lost.sized = lambda: False
    with pytest.raises(J.Failed, match="the picture lost the file's size"):
        lost.read((1920, 1080))
    view_is(monkeypatch, zoom=0.5)
    with pytest.raises(J.Failed, match='the picture size of the copy is not Fit'):
        reading(monkeypatch).read((1920, 1080))


def test_the_files_size_is_of_the_picture_as_it_is_shown_turned(monkeypatch):
    out = {'dw': 1920, 'dh': 1080, 'rotate': 90}
    made = planner(video=types.SimpleNamespace(winId=lambda: 0))
    made.job = dict(JOB, size='1080p')
    made.ask = lambda name: out if name == 'video-out-params' else {'w': 608, 'h': 1080}
    made.wait = lambda condition, seconds, what: condition() or pytest.fail(what)
    assert made.size() == F.file_size((1080, 1920), '1080p') == (608, 1080)
    out['rotate'] = 0
    made.ask = lambda name: out if name == 'video-out-params' else {'w': 1920, 'h': 1080}
    assert made.size() == (1920, 1080)


def test_the_players_word_ends_mpv_and_the_copy_while_it_plans_or_writes(capsys, tmp_path):
    # the word on stdin: the writing program ended at once, the copy ends as one that failed (its part and pieces
    # removed by run)
    stop, mpv = J.Stop(None), Mpv(out=[DREW, 'copy 1.000000 20.000000 '])
    stop.watch(mpv)
    assert not mpv.killed and not stop.asked.is_set()
    stop.listen(['', 'something else\n'])              # the player closed, or said another thing: nothing asked
    assert not mpv.killed and not stop.asked.is_set()

    class Closed:
        def __iter__(self):
            raise ValueError('I/O operation on closed file')
    stop.listen(Closed())                               # no input to read at all: nothing asked, and no error
    assert not mpv.killed and not stop.asked.is_set()
    stop.listen(['stop\n', 'never read\n'])
    assert mpv.killed and stop.asked.is_set()
    started = Mpv(out=[DREW, 'copy 1.000000 20.000000 '])
    with pytest.raises(J.Failed, match='^it was cancelled$'):
        write(tmp_path, started, stop=stop)             # asked before mpv started: ended as soon as it has
    assert started.killed
    # and so is each program after the picture: a sound track's mpv, ffmpeg putting the file together
    for kind in ('sound', 'join'):
        asked, later = J.Stop(None), Mpv()
        programs = Programs(Mpv(out=[DREW]), **{kind: later})
        programs.made['picture'] = Mpv(out=[DREW])
        original = programs.__call__

        def stopping(arguments, kind=kind, asked=asked, original=original, programs=programs, **more):
            if programs.kind(arguments) == kind:
                asked.listen(['stop\n'])
            return original(arguments, **more)
        programs.__call__ = stopping
        with pytest.raises(J.Failed, match='^it was cancelled$'):
            J.write('mpv.exe', JOB, READING._replace(tracks=[FLAC]), (1920, 1080), tmp_path / 'mpv.log',
                    run=lambda arguments, programs=programs, **more: programs.__call__(arguments, **more), stop=asked)
        assert later.killed, kind
    late = Mpv(out=[DREW])
    stop.watch(late)
    assert late.killed
    # while it plans: the planning player's next wait finds the word
    waiting = planner(backend=types.SimpleNamespace(failed=False))
    waiting.stop = stop
    with pytest.raises(J.Failed, match='^it was cancelled$'):
        waiting.wait(lambda: False, 5, 'never')
    # a copy nobody stopped is not one that was
    write(tmp_path, Mpv(out=[DREW]), stop=J.Stop(None))


def write(tmp_path, mpv, text='', reading=READING, **more):
    """write() with `mpv` the picture's, the other programs as they go when the file is whole (Programs)."""
    (tmp_path / 'mpv.log').write_text(text, encoding='utf-8')
    job = dict(JOB, target=str(tmp_path / 'out' / 'a.mkv'))
    programs = more.pop('programs', None) or Programs(mpv)
    J.write('mpv.exe', job, reading, (1920, 1080), tmp_path / 'mpv.log', run=programs, **more)
    return programs


class Planned:
    """The planning player as run() uses it, with its plan ready."""
    window = types.SimpleNamespace(backend=types.SimpleNamespace(mpv_path='mpv.exe'))

    def __init__(self, app, job, folder, stop):
        assert app == 'the application'         # its process's own, made first (no_job's stand-in)

    def open(self):
        pass

    def size(self):
        return 1920, 1080

    def settled(self):
        pass

    def read(self, size):
        return READING._replace(edition=1)

    def close(self):
        pass


def test_the_file_takes_its_name_only_when_whole_and_its_part_goes_at_every_other_end(capsys, monkeypatch, tmp_path):
    target = tmp_path / 'film.mkv'
    target.write_bytes(b'an older file of that name')
    job = tmp_path / 'job.json'
    job.write_text(json.dumps(dict(JOB, target=str(target))), encoding='utf-8')
    monkeypatch.setattr(J, 'Planner', Planned)
    calls = []

    def fails(mpv, job, reading, size, mpv_log, stop, log):
        calls.append((reading, size))
        J.part_file(job['target']).write_bytes(b'half')         # the copy's own (claim made them)
        (J.pieces_folder(job['target']) / 'picture.mkv').write_bytes(b'half')
        raise J.Failed('the video renderer ended with 3: no reason given')
    monkeypatch.setattr(T, 'ffmpeg_path', lambda mpv: Path(__file__))     # a build with its ffmpeg program
    monkeypatch.setattr(J, 'write', fails)
    assert J.run(job) == 1
    assert said(capsys) == [{'stage': 'preparing'},
                            {'stage': 'failed', 'why': 'the video renderer ended with 3: no reason given'}]
    assert not J.part_file(target).exists() and target.read_bytes() == b'an older file of that name'
    assert not J.pieces_folder(target).exists()
    assert calls == [(READING._replace(edition=1), (1920, 1080))]     # what the planning player plays
    def whole(mpv, job, *rest, **more):
        J.part_file(job['target']).write_bytes(b'whole')
    monkeypatch.setattr(J, 'write', whole)
    assert J.run(job) == 0
    assert said(capsys) == [{'stage': 'preparing'}, {'stage': 'done'}]
    assert not J.part_file(target).exists() and target.read_bytes() == b'whole'
    assert not J.pieces_folder(target).exists()                     # the pieces go once the file is whole
    # a build without its ffmpeg program writes nothing
    monkeypatch.setattr(T, 'ffmpeg_path', lambda mpv: tmp_path / 'no-ffmpeg.exe')
    assert J.run(job) == 1
    assert said(capsys)[-1] == {'stage': 'failed', 'why': 'this mpv build has no ffmpeg program beside it '
                                                          '(no-ffmpeg.exe)'}
    assert target.read_bytes() == b'whole'
    monkeypatch.setattr(T, 'ffmpeg_path', lambda mpv: Path(__file__))
    # anything else that stops it is said in words, and the part goes too

    def breaks(mpv, job, *rest, **more):
        J.part_file(job['target']).write_bytes(b'half')
        raise RuntimeError('no such thing')
    monkeypatch.setattr(J, 'write', breaks)
    assert J.run(job) == 1
    assert said(capsys)[-1] == {'stage': 'failed', 'why': 'the copy stopped: RuntimeError: no such thing'}
    assert not J.part_file(target).exists() and target.read_bytes() == b'whole'


def test_a_copy_removes_only_what_it_made_and_makes_nothing_where_something_is_there(capsys, monkeypatch, tmp_path):
    """A part file or a pieces folder of that name it did not make (another copy's, or one left behind) is never
    removed or written in: the copy ends with what is in the way. One whose planning fails removes nothing."""
    target = tmp_path / 'film.mkv'
    job = tmp_path / 'job' / 'job.json'
    job.parent.mkdir()
    job.write_text(json.dumps(dict(JOB, target=str(target))), encoding='utf-8')
    monkeypatch.setattr(J, 'Planner', Planned)
    monkeypatch.setattr(T, 'ffmpeg_path', lambda mpv: Path(__file__))
    monkeypatch.setattr(J, 'write', lambda *args, **more: pytest.fail('nothing is written beside what is there'))
    J.part_file(target).write_bytes(b"another copy's")
    assert J.run(job) == 1
    assert said(capsys)[-1]['why'] == ('film.mkv.part is in the way beside it: another copy writes to that file, '
                                       'or left it')
    assert J.part_file(target).read_bytes() == b"another copy's" and not J.pieces_folder(target).exists()
    assert J.made(job.parent) == []         # the pieces folder it made and removed: a later one is another's
    J.part_file(target).unlink()
    J.pieces_folder(target).mkdir()
    (J.pieces_folder(target) / 'sound-1.mka').write_bytes(b"another copy's")
    assert J.run(job) == 1 and said(capsys)[-1]['why'].startswith('film.mkv.pieces is in the way')
    assert (J.pieces_folder(target) / 'sound-1.mka').exists() and not J.part_file(target).exists()

    class Fails(Planned):
        def read(self, size):
            raise J.Failed('the video did not open')
    monkeypatch.setattr(J, 'Planner', Fails)
    J.part_file(target).write_bytes(b"another copy's")
    assert J.run(job) == 1 and said(capsys)[-1]['why'] == 'the video did not open'
    assert J.part_file(target).exists() and (J.pieces_folder(target) / 'sound-1.mka').exists()


def test_what_a_copy_made_is_said_in_its_jobs_folder_as_it_makes_it(tmp_path):
    folder, target = tmp_path / 'job', tmp_path / 'film.mkv'
    folder.mkdir()
    assert J.made(folder) == []                         # nothing made: nothing to remove
    made = J.claim(folder, target)
    assert made == J.made(folder) == [J.pieces_folder(target), J.part_file(target)]
    assert J.part_file(target).is_file() and J.pieces_folder(target).is_dir()
    # only the names a copy makes: anything else a record might name is not a copy's
    (folder / J.MADE).write_text(json.dumps([str(tmp_path), str(target), 3, str(J.part_file(target))]))
    assert J.made(folder) == [J.part_file(target)]
    J.unmake(made)
    assert not J.part_file(target).exists() and not J.pieces_folder(target).exists()


def test_the_file_takes_its_name_at_one_point_the_word_to_stop_also_takes(tmp_path):
    """The word that comes before the name keeps the file of that name as it was (also while the file is read
    back); one after it finds the copy saved."""
    target, part = tmp_path / 'a.mkv', tmp_path / 'a.mkv.part'
    target.write_bytes(b'old')
    part.write_bytes(b'new')
    stop = J.Stop(None)
    stop.listen(['stop\n'])
    with pytest.raises(J.Failed, match='^it was cancelled$'):
        stop.commit(part, target)
    assert target.read_bytes() == b'old' and part.read_bytes() == b'new'
    J.Stop(None).commit(part, target)
    assert target.read_bytes() == b'new' and not part.exists()


def test_a_whole_file_is_mpvs_0_the_planned_rectangle_and_no_shader_off(capsys, tmp_path):
    # the picture alone, on the player's timeline (its first time 10 s: progress from there), then the file put
    # together and read back
    mpv = Mpv(out=[DREW, 'copy 10.000000 20.000000 ', 'copy 20.000000 20.000000 ',
                   'copy 30.000000 20.000000 '],
              err=['x265 [info]: frame I:      1, Avg QP:27.17  kb/s: 1944.96'])
    said_too = []
    programs = write(tmp_path, mpv, log=said_too.append)
    # an encoder's own lines come apart from mpv's: none is read as progress or as a stopped shader
    assert sorted(said_too) == sorted([DREW, 'x265 [info]: frame I:      1, Avg QP:27.17  kb/s: 1944.96'])
    pieces = tmp_path / 'out' / 'a.mkv.pieces'
    assert f"--log-file={tmp_path / 'mpv.log'}" in mpv.arguments
    assert mpv.arguments[:2] == ['mpv.exe', JOB['source']] and f"--o={pieces / 'picture.mkv'}" in mpv.arguments
    assert '--audio=no' in mpv.arguments and not [a for a in mpv.arguments if a.startswith('--edition')]
    assert mpv.arguments[-3 - len(T.PIECE):-3] == list(T.PIECE)     # its times the player's, as each piece's
    assert '--gpu-shader-cache=yes' in mpv.arguments and f'--term-status-msg={J.STATUS}' in mpv.arguments
    assert f'--msg-level={J.MESSAGES}' in mpv.arguments and 'statusline=status' in J.MESSAGES
    # no sound track to write: ffmpeg reads the picture's first time (here 0) and puts the picture and the track
    # kept together, moved back by it
    assert [kind for kind, _ in programs.ran] == ['picture', 'first', 'join', 'back', 'picture back']
    assert programs.ran[1][1] == T.first_time_command(Path('ffmpeg.exe'), pieces / 'picture.mkv')
    join = programs.ran[2][1]
    assert join == T.join_command(Path('ffmpeg.exe'), pieces / 'picture.mkv', {}, [KEPT], 0.0,
                                  tmp_path / 'out' / 'a.mkv.part')
    assert [arguments[-1] for kind, arguments in programs.ran[3:]] == [str(tmp_path / 'out' / 'a.mkv.part'),
                                                                       str(pieces / 'picture.mkv')]
    assert said(capsys) == [*({'stage': 'writing', 'step': 'picture', 'position': p, 'duration': 20.0,
                               'size': [1920, 1080], 'motion': ''} for p in (0.0, 10.0, 20.0)),
                            {'stage': 'writing', 'step': 'join', 'position': 0.0, 'duration': 20.0}]
    # a sound track in another format is written by mpv alone, then put together; the edition is the one played
    sound = Mpv(out=['copy 10.5 20.0 ', 'copy 11.0 20.0 '])
    # a source whose picture starts at 10 s on its own timeline: the file is moved back by that
    programs = write(tmp_path, Mpv(out=[DREW]), reading=READING._replace(tracks=[KEPT, FLAC], edition=1),
                     programs=Programs(Mpv(out=[DREW]), sound=sound, first=FIRST.replace('-82,          0,',
                                                                                         '9918,      10000,'),
                                       picture_back=PICTURE_BACK.replace('20.0', '30.0'),
                                       back=BACK.replace(']\n', ', {"type": "audio", "codec": "flac", '
                                                                 '"demux-channel-count": 2}]\n')))
    assert [kind for kind, _ in programs.ran] == ['picture', 'first', 'sound', 'piece back', 'join', 'back',
                                                  'picture back']
    assert programs.ran[3][1][-1] == str(pieces / 'sound-3.mka')          # each piece read back as mpv wrote it
    assert '--edition=1' in programs.ran[0][1]
    assert sound.arguments[:-3] == T.sound_command('mpv.exe', JOB['source'], pieces / 'sound-3.mka', FLAC, 10.0, 1)
    messages = said(capsys)
    sounds = [m for m in messages if m.get('step') == 'sound']
    # the step is said as it starts (before mpv's first status line), then its progress from the source's start
    assert [(m['position'], m['duration']) for m in sounds] == [(0.0, None), (0.0, 20.0), (0.5, 20.0)]
    assert sounds[0] == {'stage': 'writing', 'step': 'sound', 'track': 1, 'of': 1, 'position': 0.0, 'duration': None}
    assert programs.ran[4][1] == T.join_command(Path('ffmpeg.exe'), pieces / 'picture.mkv',
                                                {3: pieces / 'sound-3.mka'}, [KEPT, FLAC], 10.0,
                                                tmp_path / 'out' / 'a.mkv.part')


def test_a_file_put_together_is_whole_only_when_ffmpeg_ends_with_0_and_it_reads_back_as_planned(capsys, tmp_path):
    for programs, why in (
            (Programs(Mpv(out=[DREW]), join=Mpv(err=['Could not write header (incorrect codec parameters ?)'],
                                                code=1)),
             r'^the file was not put together: ffmpeg ended with 1: Could not write header'),
            (Programs(Mpv(out=[DREW]), back=BACK.replace('"ac3"', '"eac3"')),
             r'^the file written is not the one planned: its track 2 is eac3 audio, not ac3 audio$'),
            (Programs(Mpv(out=[DREW]), back='nothing read'), '^the file written could not be read back$'),
            (Programs(Mpv(out=[DREW]), first='nothing read'), '^the picture written could not be read back$'),
            (Programs(Mpv(out=[DREW]), back=BACK.replace('COPYLENGTH 20.0', 'COPYLENGTH 12.0')),
             r"^the file written is not the one planned: it is 12.000 s long, shorter than its picture's 20.000 s$"),
            (Programs(Mpv(out=[DREW]), sound=Mpv(code=2)),
             r'^sound track 1 of 1 was not written: mpv ended with 2: no reason given$'),
            # a piece in another layout than planned, or none read back
            (Programs(Mpv(out=[DREW]), piece_back=PIECE_BACK.replace('"stereo"', '"5.1"')),
             r'^sound track 1 of 1 was not written as planned: it is 5.1, not Stereo$'),
            (Programs(Mpv(out=[DREW]), piece_back='nothing read'),
             r'^sound track 1 of 1 was not written as planned: it could not be read back$'),
            # the build ends a run whose sound encoder does not open at once, its words on stdout, its log short
            (Programs(Mpv(out=[DREW]), sound=Mpv(out=REFUSED_SOUND, code=2)),
             r'^sound track 1 of 1 was not written: the encoder of FLAC did not start for this track in Stereo: choose '
             r'another '
             r"format for it \(its own words are in the copy's Playback log\)$"),
    ):
        reading = READING._replace(tracks=[FLAC._replace(layout='stereo')]) if 'sound track' in why else READING
        if 'sound track' in why:
            programs.made['back'] = Mpv(out=BACK.replace('"ac3", "demux-channel-count": 6',
                                                         '"flac", "demux-channel-count": 2').splitlines())
        with pytest.raises(J.Failed, match=why):
            write(tmp_path, None, reading=reading, programs=programs)
    # each piece is read back: the second of two in another layout than planned
    second = FLAC._replace(id=4, layout='5.1', channels=6)
    programs = Programs(Mpv(out=[DREW]), piece_back={'sound-3.mka': PIECE_BACK,
                                                     'sound-4.mka': PIECE_BACK.replace('"stereo"', '"7.1"')})
    with pytest.raises(J.Failed, match=r'^sound track 2 of 2 was not written as planned: it is 7.1, not 5.1$'):
        write(tmp_path, None, reading=READING._replace(tracks=[FLAC._replace(layout='stereo'), second]),
              programs=programs)
    assert [arguments[-1] for kind, arguments in programs.ran if kind == 'piece back'] == [
        str(tmp_path / 'out' / 'a.mkv.pieces' / f'sound-{n}.mka') for n in (3, 4)]
    # the join's progress is said as the file's time written
    write(tmp_path, None, programs=Programs(Mpv(out=[DREW, 'copy 1.0 20.0 ']),
                                            join=Mpv(out=['frame=0', 'out_time_us=5000000', 'progress=end'])))
    assert said(capsys)[-1] == {'stage': 'writing', 'step': 'join', 'position': 5.0, 'duration': 20.0}


def test_a_sound_encoder_that_does_not_start_is_said_in_the_viewers_words(tmp_path):
    """Which format, for which track and layout, and what can be tried; any other failure by mpv's first error in
    its log, else by what it said last."""
    track = FLAC._replace(how='ac3', layout='5.1', channels=6)
    assert J.sound_failed(track, 2, 3, J.Ran(2, None, '', None, tuple(REFUSED_SOUND)), tmp_path / 'no.log') == (
        'sound track 2 of 3 was not written: the encoder of Dolby Digital did not start for this track in 5.1: choose '
        "another format for it (its own words are in the copy's Playback log)")
    other = J.Ran(2, None, '', None, ('[cplayer] the first', '[cplayer] the last'))
    assert J.sound_failed(track, 1, 1, other, tmp_path / 'no.log') == \
        'sound track 1 of 1 was not written: mpv ended with 2: [cplayer] the last'
    (tmp_path / 'mpv.log').write_text(LOG, encoding='utf-8')
    assert J.sound_failed(track, 1, 1, other, tmp_path / 'mpv.log') == \
        "sound track 1 of 1 was not written: mpv ended with 2: codec 'no-such' not found (encode)"
    # the picture's encoder alike, where only what mpv said holds its refusal
    said = J.picture_failed(JOB, (1920, 1080), J.Ran(2, None, '', None, tuple(REFUSED_SOUND)), tmp_path / 'no.log')
    assert said.startswith('the encoder x265 did not start for a picture of 1920 × 1080')


def test_progress_is_said_no_more_often_than_its_interval(capsys, monkeypatch, tmp_path):
    """Each program's first progress line is said at once, whatever the clock reads: the interval here is longer than
    any machine's clock has run, as the shipped one is on a machine started a moment ago."""
    monkeypatch.setattr(J, 'PROGRESS_S', float('inf'))
    write(tmp_path, None, programs=Programs(
        Mpv(out=[DREW, 'copy 0.000000 20.000000 ', 'copy 10.000000 20.000000 ', 'copy 20.000000 20.000000 ']),
        join=Mpv(out=['out_time_us=5000000', 'out_time_us=10000000', 'out_time_us=20000000', 'progress=end'])))
    assert [(m['step'], m['position']) for m in said(capsys)] == [('picture', 0.0), ('join', 0.0), ('join', 5.0)]


def test_a_video_of_no_known_length_says_the_time_written(capsys, tmp_path):
    write(tmp_path, Mpv(out=[DREW, 'copy 0.000000 (unavailable) ', 'copy 4.000000 (unavailable) ']))
    assert said(capsys)[1] == {'stage': 'writing', 'step': 'picture', 'position': 4.0, 'duration': None,
                               'size': [1920, 1080], 'motion': ''}


LOG = '''[   0.004][v][cplayer] mpv v0.41.0
[   0.120][w][ffmpeg] flac: encoding as 24 bits-per-sample, more is considered experimental
[   0.311][e][encode] codec 'no-such' not found
[   0.312][f][cplayer] Could not open video_out
'''


def test_a_file_is_not_whole_when_mpv_fails_draws_elsewhere_or_a_shader_stops(capsys, tmp_path):
    # mpv's reason is its first error, read from its log: not a warning before it, not what followed from it
    with pytest.raises(J.Failed, match=r"ended with 3: codec 'no-such' not found \(encode\)$"):
        write(tmp_path, Mpv(out=[DREW, 'flac: encoding as 24 bits-per-sample', "codec 'no-such' not found"], code=3),
              LOG)
    # a run that ends at once leaves its log short: what mpv said last, on whichever stream it came
    with pytest.raises(J.Failed, match=r'ended with 2: \[vo/gpu-next-lavc\] Could not draw it$'):
        write(tmp_path, Mpv(out=[DREW, '[vo/gpu-next-lavc] Could not draw it'], code=2), LOG.split('[   0.311]')[0])
    with pytest.raises(J.Failed, match=r'ended with 2: \[ffmpeg\] its own last words$'):
        write(tmp_path, Mpv(err=['[ffmpeg] its own last words'], code=2), LOG.split('[   0.311]')[0])
    assert J.reason(tmp_path / 'no-such.log') == ''                         # no log: no reason, nothing raised
    with pytest.raises(J.Failed, match=r'drawn at \(1920, 804\), not at \(1920, 1080\)'):
        write(tmp_path, Mpv(out=[DREW.replace('The picture 1920x1080', 'The picture 1920x804')]))
    with pytest.raises(J.Failed, match='drawn at None'):                    # the output never said where it drew
        write(tmp_path, Mpv(out=['copy 1.0 20.0 ']))
    capsys.readouterr()
    stopped = Mpv(out=[DREW, 'copy 1.000000 20.000000 ', 'copy 2.000000 20.000000 C:\\s\\one.glsl',
                       'copy 3.000000 20.000000 C:\\s\\one.glsl'])
    with pytest.raises(J.Failed, match=r'a shader stopped while the copy was written: C:\\s\\one.glsl'):
        write(tmp_path, stopped)
    assert stopped.killed and [m['position'] for m in said(capsys)] == [0.0]    # ended at once, nothing more said


# What mpv's log holds where the encoder does not start (recorded on build 20261212: x265 given a preset it does
# not know); a GPU maker's encoder that refuses a picture leaves the same last line
REFUSED = '''[   0.011][w][cplayer] client removed during hook handling
[   0.206][e][ffmpeg] libx265: Error setting preset/tune no-such-preset/(null).
[   0.206][f][vo/gpu-next-lavc] Could not initialize encoder.
'''
# What a sound-only run said on stdout where its encoder did not open (recorded on build 20261215: the Opus audio
# codec's encoder given a 5.1(side) track); the run ends at once and its log file holds none of it
REFUSED_SOUND = ['[ffmpeg] libopus: Invalid channel layout 5.1(side) for specified mapping family -1.',
                 '[ao/lavc] Could not initialize encoder.',
                 '[ao/lavc] The sound cannot be encoded as asked: a file asked with sound is not written without it',
                 "[ao] Failed to initialize audio driver 'lavc'", 'Could not open/initialize audio device -> no sound.']


# AMD's encoder, refused a picture outside the sizes it takes on the GPU, names them (the build's ffmpeg-0004; the
# line recorded on an RX 9070 XT, with the lines that follow it)
SIZES = '''[   0.198][e][ffmpeg] hevc_amf: The encoder takes pictures of 384x128 to 8192x4352 on this GPU, not 352x288
[   0.198][e][ffmpeg] hevc_amf: encoder->Init() failed with error 5
[   0.199][f][vo/gpu-next-lavc] Could not initialize encoder.
'''


def test_an_encoder_that_names_the_sizes_it_takes_is_said_with_them(tmp_path):
    (tmp_path / 'mpv.log').write_text(SIZES, encoding='utf-8')
    said = J.picture_failed(dict(JOB, encoder='amf'), (352, 288), J.Ran(2, None, '', None), tmp_path / 'mpv.log')
    assert said == ('the encoder AMD GPU takes pictures of 384 × 128 to 8192 × 4352 on this GPU, not 352 × 288: '
                    "choose a size inside them, or the encoder x265 (its own words are in the copy's Playback log)")
    # without the encoder's refusal the line is no refusal: mpv's first error, as for any other
    (tmp_path / 'mpv.log').write_text(SIZES.splitlines(keepends=True)[0], encoding='utf-8')
    assert J.picture_failed(dict(JOB, encoder='amf'), (352, 288), J.Ran(2, None, '', None), tmp_path / 'mpv.log') == (
        'the video renderer ended with 2: hevc_amf: The encoder takes pictures of 384x128 to 8192x4352 on this GPU, '
        'not 352x288 (ffmpeg)')


@pytest.mark.parametrize('encoder, rate, words', [
    ('x265', None, "the encoder x265 did not start for a picture of 1920 × 1080 at the video's frame rate: try "
                   "another size (its own words are in the copy's Playback log)"),
    ('amf', 59.94, 'the encoder AMD GPU did not start for a picture of 1920 × 1080 at 59.94 fps: try another size, '
                   "or the encoder x265 (its own words are in the copy's Playback log)")])
def test_an_encoder_that_does_not_start_is_said_in_the_viewers_words(tmp_path, encoder, rate, words):
    """Which encoder, for which picture, and what can be tried; the encoder's own words stay in the log. Any
    other failure is said by mpv's first error, as before."""
    (tmp_path / 'mpv.log').write_text(REFUSED, encoding='utf-8')
    job = dict(JOB, encoder=encoder, rate=rate, target=str(tmp_path / 'a.mkv'))
    with pytest.raises(J.Failed) as failed:
        J.write('mpv.exe', job, READING, (1920, 1080), tmp_path / 'mpv.log', run=Programs(Mpv(out=[DREW], code=2)))
    assert str(failed.value) == words
    assert J.picture_failed(job, (1920, 1080), J.Ran(2, None, '', None), tmp_path / 'no.log') == \
        'the video renderer ended with 2: no reason given'
    (tmp_path / 'other.log').write_text(LOG, encoding='utf-8')
    assert J.picture_failed(job, (1920, 1080), J.Ran(3, None, '', None), tmp_path / 'other.log') == \
        "the video renderer ended with 3: codec 'no-such' not found (encode)"


def test_a_drive_with_no_room_left_is_said(monkeypatch, tmp_path):
    import shutil
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: types.SimpleNamespace(free=J.FULL - 1))
    assert J.full(tmp_path / 'a.mkv') == (f'the drive of {tmp_path} is full: a copy needs room for about twice its '
                                          'size there until it is put together')
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: types.SimpleNamespace(free=J.FULL))
    assert J.full(tmp_path / 'a.mkv') == ''


def test_a_build_whose_output_does_not_serve_the_property_gives_no_verdict_on_shaders(capsys, tmp_path):
    write(tmp_path, Mpv(out=[DREW, 'copy 1.000000 20.000000 (unavailable)']))
    assert [(m['step'], m['position']) for m in said(capsys)] == [('picture', 0.0), ('join', 0.0)]


def test_the_copy_is_written_beside_its_name_and_only_that_is_removed(tmp_path):
    target = tmp_path / 'film.mkv'
    target.write_bytes(b'the file of that name')
    part = J.part_file(target)
    assert part == tmp_path / 'film.mkv.part'
    part.write_bytes(b'half')
    J.remove(part)
    J.remove(part)                                                          # gone already: nothing to say
    assert not part.exists() and target.read_bytes() == b'the file of that name'


def test_messages_are_one_json_object_a_line(capsys):
    J.say('preparing')
    J.say('failed', why='the video did not open')
    assert said(capsys) == [{'stage': 'preparing'},
                            {'stage': 'failed', 'why': 'the video did not open'}]
