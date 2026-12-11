# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A processed copy's own process (luxacris.file_copy_job) without mpv: the job the player prepares, and how the
writing reads mpv and decides that a file is whole. The planning player and real writing:
tests/test_file_copy_mpv.py."""
import json
from pathlib import Path
import types

import pytest

from luxacris import config as C, display_output as D, file_copy as F, file_copy_job as J
from luxacris.local_library import Library
from luxacris.settings_check import ini_store

PLAN = F.Plan({'glsl-shaders': ['C:\\s\\one.glsl'], 'target-trc': 'bt.1886'}, 0.0, '')
JOB = {'source': 'C:\\films\\a.mkv', 'target': 'C:\\out\\a.mkv', 'kind': 'sdr', 'peak': 1000, 'rate': None,
       'size': '1080p', 'encoder': 'x265'}


class Mpv:
    """mpv as write() runs it: the lines it prints, its exit code."""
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
    # with its own choices, track and edition, the view a file's, and no subtitles
    entry = Library(folder / J.LIBRARY).entry(film)
    assert (entry.position, entry.aid, entry.sid, entry.external_subs) == (0.0, 2, None, [])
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
MPV_DEFAULTS = {'glsl-shaders': [], 'brightness': 0, 'contrast': 0}


def reading(monkeypatch, held=(SHADERS,), editions=None, **window):
    """A Planner on a settled player that set SHADERS, with mpv holding `held` as its shaders at each asking (the
    last one from then on) and `editions` as its edition properties; file_copy.file_options is replaced: `asked`
    holds what read() handed it."""
    held = list(held)
    sent = (C.ShaderChain(SHADERS, ['denoise', 'sharpen']), {})
    made = planner(picture_sent=lambda: sent, filtered_fps=lambda: 24.0, video_params={'rotate': 90},
                   motion_auto=False, _motion_level=lambda: 'smooth', display_setup=lambda: D.DisplaySetup(),
                   file_audio_offset=lambda: 0.25, motion_cap=lambda: 30.0,
                   display=types.SimpleNamespace(options=('target-colorspace-hint-mode',)),
                   **{'current_audio_track': lambda: {'id': 2}, **window})
    made.pauses, made.asked, made.sized = [], [], lambda: True
    made.pause = made.pauses.append

    def ask_all(names):
        out = {}
        for name in names:
            if name == 'options':
                out[name] = ['glsl-shaders', 'brightness', 'contrast', 'volume']
            elif name.startswith('option-info/'):
                out[name] = {'default-value': MPV_DEFAULTS[name.partition('/')[2]]}     # only the picture's are asked
            elif name == 'options/glsl-shaders':
                out[name] = held.pop(0) if len(held) > 1 else held[0]
            elif name.startswith('options/'):
                out[name] = {'brightness': 5, 'contrast': 0}[name.partition('/')[2]]
            elif name == 'osd-dimensions':
                out[name] = {'w': 1920, 'h': 1080, 'ml': 240, 'mr': 240, 'mt': 0, 'mb': 0}
            elif name in (editions or {}):
                out[name] = editions[name]
        return out
    made.ask_all = ask_all

    def file_options(*args, **more):
        made.asked.append((args, more))
        return PLAN
    monkeypatch.setattr(F, 'file_options', file_options)
    return made


def test_the_plan_is_read_from_the_settled_player_with_the_viewers_offset_cap_and_track(monkeypatch):
    view_is(monkeypatch)
    made = reading(monkeypatch)
    assert made.read((1920, 1080)) == (PLAN, (1440, 1080), 2, None)
    (held, chain, video, setup, level, picture), more = made.asked[0]
    assert held == {'glsl-shaders': SHADERS, 'brightness': 5}       # mpv's options away from its defaults
    assert list(chain) == SHADERS and video == F.Video(24.0, 'sdr', 90) and setup == D.DisplaySetup()
    assert (level, picture) == ('smooth', (1440, 1080))
    # the film's own sound offset and the viewer's Pictures per second cap are the player's own answers
    assert more == {'peak': 1000, 'rate': None, 'audio_offset': 0.25, 'build': ('target-colorspace-hint-mode',),
                    'cap': 30.0}
    assert made.pauses == []
    # a video without sound; one edition is no choice of editions, one of several is this video's
    silent = reading(monkeypatch, current_audio_track=lambda: None,
                     editions={'edition-list': [{'id': 0}], 'current-edition': 0})
    assert silent.read((1920, 1080))[2:] == (None, None)
    several = reading(monkeypatch, editions={'edition-list': [{'id': 0}, {'id': 1}], 'current-edition': 1})
    assert several.read((1920, 1080))[3] == 1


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
    # the word on stdin: the writing mpv ended at once, the copy ends as one that failed (its part removed by run)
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


def write(tmp_path, mpv, text='', **more):
    (tmp_path / 'mpv.log').write_text(text, encoding='utf-8')
    return J.write('mpv.exe', JOB, PLAN, (1920, 1080), (1920, 1080), tmp_path / 'mpv.log', run=mpv, **more)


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
        return PLAN, (1920, 1080), 2, 1

    def close(self):
        pass


def test_the_file_takes_its_name_only_when_whole_and_its_part_goes_at_every_other_end(capsys, monkeypatch, tmp_path):
    target = tmp_path / 'film.mkv'
    target.write_bytes(b'an older file of that name')
    job = tmp_path / 'job.json'
    job.write_text(json.dumps(dict(JOB, target=str(target))), encoding='utf-8')
    monkeypatch.setattr(J, 'Planner', Planned)
    calls = []

    def fails(mpv, job, plan, size, picture, mpv_log, track, edition, stop, log):
        calls.append((track, edition, plan, size, picture))
        J.part_file(job['target']).write_bytes(b'half')
        raise J.Failed('the video renderer ended with 3: no reason given')
    monkeypatch.setattr(J, 'write', fails)
    assert J.run(job) == 1
    assert said(capsys) == [{'stage': 'preparing'},
                            {'stage': 'failed', 'why': 'the video renderer ended with 3: no reason given'}]
    assert not J.part_file(target).exists() and target.read_bytes() == b'an older file of that name'
    assert calls == [(2, 1, PLAN, (1920, 1080), (1920, 1080))]       # the track and edition the planning player plays
    monkeypatch.setattr(J, 'write', lambda mpv, job, *rest, **more: J.part_file(job['target']).write_bytes(b'whole'))
    assert J.run(job) == 0
    assert said(capsys) == [{'stage': 'preparing'}, {'stage': 'done'}]
    assert not J.part_file(target).exists() and target.read_bytes() == b'whole'
    # anything else that stops it is said in words, and the part goes too

    def breaks(mpv, job, *rest, **more):
        J.part_file(job['target']).write_bytes(b'half')
        raise RuntimeError('no such thing')
    monkeypatch.setattr(J, 'write', breaks)
    assert J.run(job) == 1
    assert said(capsys)[-1] == {'stage': 'failed', 'why': 'the copy stopped: RuntimeError: no such thing'}
    assert not J.part_file(target).exists() and target.read_bytes() == b'whole'


def test_a_whole_file_is_mpvs_0_the_planned_rectangle_and_no_shader_off(capsys, tmp_path):
    mpv = Mpv(out=[DREW, 'copy 0.000000 20.000000 ', 'copy 10.000000 20.000000 ', 'copy 20.000000 20.000000 '],
              err=['x265 [info]: frame I:      1, Avg QP:27.17  kb/s: 1944.96'])
    said_too = []
    write(tmp_path, mpv, log=said_too.append)
    # an encoder's own lines come apart from mpv's: none is read as progress or as a stopped shader
    assert sorted(said_too) == sorted([DREW, 'x265 [info]: frame I:      1, Avg QP:27.17  kb/s: 1944.96'])
    assert f"--log-file={tmp_path / 'mpv.log'}" in mpv.arguments
    assert mpv.arguments[:2] == ['mpv.exe', JOB['source']] and '--o=C:\\out\\a.mkv.part' in mpv.arguments
    assert '--audio=no' in mpv.arguments and not [a for a in mpv.arguments if a.startswith('--edition')]
    other = Mpv(out=[DREW])
    write(tmp_path, other, track=3, edition=1)          # the sound track and edition the planning player plays
    assert '--aid=3' in other.arguments and '--edition=1' in other.arguments
    assert '--gpu-shader-cache=yes' in mpv.arguments and f'--term-status-msg={J.STATUS}' in mpv.arguments
    assert f'--msg-level={J.MESSAGES}' in mpv.arguments and 'statusline=status' in J.MESSAGES
    assert said(capsys) == [{'stage': 'writing', 'position': p, 'duration': 20.0, 'size': [1920, 1080], 'motion': ''}
                            for p in (0.0, 10.0, 20.0)]


def test_progress_is_said_no_more_often_than_its_interval(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(J, 'PROGRESS_S', 3600.0)
    write(tmp_path, Mpv(out=[DREW, 'copy 0.000000 20.000000 ', 'copy 10.000000 20.000000 ',
                             'copy 20.000000 20.000000 ']))
    assert [m['position'] for m in said(capsys)] == [0.0]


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
    with pytest.raises(J.Failed, match='ended with 2: no reason given'):
        write(tmp_path, Mpv(out=[DREW], code=2), LOG.split('[   0.311]')[0])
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
    assert stopped.killed and [m['position'] for m in said(capsys)] == [1.0]    # ended at once, nothing more said


def test_a_build_whose_output_does_not_serve_the_property_gives_no_verdict_on_shaders(capsys, tmp_path):
    write(tmp_path, Mpv(out=[DREW, 'copy 1.000000 20.000000 (unavailable)']))
    assert [m['position'] for m in said(capsys)] == [1.0]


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
