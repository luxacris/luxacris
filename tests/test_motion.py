# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Motion (luxacris/motion.py): the generated shader and the options the player sets live."""
import ast
import re
from pathlib import Path

import pytest
from PySide6.QtTest import QTest


from luxacris import motion
from luxacris.shader_write import SPDX_TAG, passes, read_header
from shader_words import GLSL_WORDS, MPV_WORDS, code_names
from test_local_player import media  # noqa: F401  (a fixture)


def rate_steps(window):
    """Pictures per second's steps (the Motion page's slider), highest first."""
    from luxacris.player_ui import picture_rows
    slider = next((r for r in picture_rows(window, 'motion') if r['kind'] == 'slider'), None)
    return list(reversed(slider['steps'])) if slider else []


def test_generated_shader_header_and_no_other_comment():
    text = motion.generate(1920, 1080)
    assert text.startswith('// Lux Acris Motion\n'
                           f'// {SPDX_TAG} GPL-3.0-only\n'
                           '// Copyright 2026 The Lux Acris authors\n'
                           '// Source code: Lux Acris, see its LuxAcris-SOURCE-OFFER.txt\n'
                           '// LuxAcris-Hook-Interface: 1\n')
    assert read_header(text)['Plugin-Version'] == str(motion.VERSION)
    comments = [line for line in text.splitlines() if '//' in line and not line.startswith('//!')]
    assert comments == [line for line in text[:text.index('//!')].splitlines() if line]
    assert '/*' not in text and '@' not in text


def test_the_passes_are_pinned():
    # The digests of the generated passes (shader_write.passes): a deliberate change updates them.
    import hashlib
    texts = {'sdr': motion.generate(1920, 1080), 'pq': motion.generate(1280, 720, 'pq')}
    assert {k: hashlib.sha256(passes(t).encode()).hexdigest()[:16] for k, t in texts.items()} == {
        'sdr': '84daebd31fedc02a', 'pq': 'a2992900771db8fa'}
    # the shader for fewer pictures a second than the display's rate (pictures per second, motion_rate)
    texts = {'sdr': motion.generate(1920, 1080, stepped=True), 'pq': motion.generate(1280, 720, 'pq', stepped=True)}
    assert {k: hashlib.sha256(passes(t).encode()).hexdigest()[:16] for k, t in texts.items()} == {
        'sdr': '5232e92b9d745604', 'pq': '73989d940862fe37'}


@pytest.mark.parametrize('w, h', [(16, 16), (1919, 1079), (2561, 1601), (3840, 2160), (7680, 4320)])
def test_compute_limits_and_synchronization_across_motion_forms(w, h):
    for form in (0, motion.LIGHTER, motion.FULL, motion.OVER2, motion.OVER3):
        if form and not motion.has_form(w, h, form):
            continue
        for stepped in ((False,) if form else (False, True)):
            shader = motion.generate(w, h, 'pq', stepped=stepped, faster=form)
            assert '@' not in shader
            blocks = shader.split('//!HOOK OUTPUT\n')[1:]
            assert blocks
            for block in blocks:
                spec, = re.findall(r'^//!COMPUTE (.+)$', block, re.M)
                dims = list(map(int, spec.split()))
                assert block.count('//!BIND NEXT') <= 1
                assert len(dims) in (2, 4) and min(dims) > 0 and dims[-2] * dims[-1] <= 256
                body = block.split('void hook() {', 1)[1]
                if 'barrier();' in body:
                    assert 'return;' not in body[:body.rindex('barrier();')]


@pytest.mark.parametrize('stepped, form, expected', [
    (False, 0, '8856ccfcf19738f1'),
    (True, 0, 'db57fcfaa2820c30'),
    (False, motion.LIGHTER, '387c5b40a87906bb'),
    (False, motion.FULL, '230f543c265dbbe9'),
    (False, motion.OVER2, 'b818203bb39043fc'),
    (False, motion.OVER3, '5fd10e0d00b2664e'),
])
def test_the_4k_pq_passes_are_pinned(stepped, form, expected):
    import hashlib
    text = motion.generate(3840, 2160, 'pq', stepped=stepped, faster=form)
    assert hashlib.sha256(passes(text).encode()).hexdigest()[:16] == expected


def test_the_stepped_shader_adds_only_its_step(tmp_path):
    """A cap below the display rate uses the stepped shader with one more option."""
    plain, stepped = motion.generate(1920, 1080), motion.generate(1920, 1080, stepped=True)
    params = re.findall(r'^//!PARAM (\S+)$', stepped, re.M)
    assert sorted(params) == sorted(['PTS', 'frame_resets', *motion.shader_opts('smooth', 120.0, 24.0, step=2)])
    assert 'motion_step' not in plain
    assert len(re.findall(r'^//!HOOK ', stepped, re.M)) == len(re.findall(r'^//!HOOK ', plain, re.M))
    assert '@' not in stepped and '/*' not in stepped
    assert 'motion_step' not in motion.shader_opts('smooth', 120.0, 24.0, step=1)
    path = motion.shader_file(1920, 1080, 'sdr', tmp_path, stepped=True)
    assert re.fullmatch(r'motion-1920x1080-sdr-s-[0-9a-f]{12}\.glsl', path.name) and path.read_text() == stepped
    from luxacris.plugin_shaders import SHADER_NAMES
    assert SHADER_NAMES['motion'].search(str(path))


@pytest.mark.parametrize('hz, fps, rates', [
    (120.0, 23.976, [120, 60, 40]), (120.0, 24.0, [120, 60, 40]), (120.0, 25.0, [120, 60, 40]),
    (120.0, 29.97, [120, 60]), (120.0, 30.0, [120, 60]), (120.0, 50.0, [120]), (120.0, 59.94, [120]),
    (120.0, 60.0, [120]), (60.0, 23.976, [60]), (60.0, 50.0, []), (60.0, 60.0, []), (144.0, 23.976, [144, 72, 48, 36]),
    (119.88, 23.976, [119.88, 59.94, 39.96]), (None, 24.0, []), (120.0, None, [])])
def test_pictures_per_second_steps(hz, fps, rates):
    from luxacris import motion_rate
    steps = motion_rate.steps(hz, fps)
    assert [s.rate for s in steps] == pytest.approx(rates)
    assert all(s.rate * s.every == pytest.approx(hz) and s.ratio >= motion_rate.MIN_RATIO for s in steps)


def test_a_saved_cap_takes_the_highest_step_at_or_below_it():
    from luxacris import motion_rate
    steps = motion_rate.steps(120.0, 23.976)
    rate = lambda cap: getattr(motion_rate.resolve(steps, cap), 'rate', None)  # noqa: E731
    assert rate(None) == rate(0) == 120 and rate(1000) == 120 and rate(119) == 60 and rate(60) == 60
    assert rate(59.94) == 60 and rate(45) == 40 and rate(40) == 40 and rate(39.96) == 40 and rate(30) is None
    assert motion_rate.resolve([], 60) is None
    assert motion_rate.resolve(motion_rate.steps(119.88, 23.976), 60).rate == pytest.approx(59.94)
    assert [motion_rate.label(s) for s in steps] == ['120 fps · 5×', '60 fps · 2.5×', '40 fps · 1.7×']
    assert motion_rate.label(motion_rate.steps(119.88, 23.976)[1]) == '59.94 fps · 2.5×'
    assert [motion_rate.read_cap(v) for v in (None, '', 'x', 0, '60', 60.0, 0.5, 5000)] == [
        None, None, None, None, 60.0, 60.0, None, None]
    assert motion_rate.cap_text(None) == "Up to the display's rate" and motion_rate.cap_text(60.0) == 'Up to 60 fps'


def test_shader_runs_only_at_its_output_size_and_names_its_passes():
    from luxacris.user_shaders import evaluate_rpn
    text = motion.generate(1280, 720, 'pq')
    blocks = text.split('//!HOOK ')[1:]
    whens = [re.search(r'^//!WHEN (.*)$', block, re.M) for block in blocks]
    assert blocks and all(whens)

    def runs(w, h):
        return [bool(evaluate_rpn(when.group(1), {'HOOKED': (w, h), 'OUTPUT': (w, h)})) for when in whens]
    assert all(runs(1280, 720)) and not any(runs(1280, 721)) and not any(runs(1920, 1080))
    descs = re.findall(r'^//!DESC (.*)$', text, re.M)
    assert descs == [f'luxacris motion {i}' for i in range(1, len(blocks) + 1)]
    names = set(re.findall(r'^//!(?:SAVE|BUFFER|TEXTURE) (\S+)$', text, re.M))
    assert names and all(name.startswith('MOTION_') for name in names), names
    params = re.findall(r'^//!PARAM (\S+)$', text, re.M)
    assert params == ['PTS', 'frame_resets', *motion.shader_opts('smooth', 120.0, 24.0)]


def test_shader_text_is_deterministic_and_per_size(tmp_path):
    assert motion.generate(1920, 1080) == motion.generate(1920, 1080)
    assert motion.generate(1920, 1080) != motion.generate(1920, 1081)
    assert motion.generate(3840, 2160, 'pq') != motion.generate(3840, 2160, 'sdr')
    path = motion.shader_file(1920, 1080, 'sdr', tmp_path)
    assert re.fullmatch(r'motion-1920x1080-sdr-[0-9a-f]{12}\.glsl', path.name)
    assert path.read_text() == motion.generate(1920, 1080)
    assert motion.shader_file(1920, 1080, 'sdr', tmp_path) == path


@pytest.mark.parametrize('size, ok', [((16, 16), True), ((7680, 4320), True), ((15, 100), False),
                                      ((7681, 4320), False), ((1920, 4321), False)])
def test_supported_sizes(size, ok):
    assert motion.size_supported(*size) is ok
    if not ok:
        with pytest.raises(ValueError):
            motion.generate(*size)


def test_an_unknown_level_or_transfer_is_refused_and_a_zero_speed_does_not_raise():
    """What the generator does not know it refuses (the player turns Motion off with the reason), never a
    level or transfer in its place."""
    for level in ('off', 'Smooth', ''):
        with pytest.raises(ValueError):
            motion.shader_opts(level, 120.0, 24.0)
    with pytest.raises(ValueError, match='output transfer bt.1886 not supported'):
        motion.generate(1920, 1080, 'bt.1886')
    assert float(motion.shader_opts('smooth', 120.0, 24.0, speed=0)['motion_r']) > 1
    assert motion.vsyncs_per_frame(120.0, 24.0, speed=0) > 1


def test_options_follow_the_rates_and_the_level():
    opts = motion.shader_opts('even', 120.0, 24.0)
    assert opts == {'motion_r': '5.0', 'motion_dur': repr(1 / 24), 'motion_level': str(motion.LEVEL_IDS['even']),
                    'motion_pause': '0', 'motion_t': '-1.0'}
    assert motion.shader_opts('smooth', 60.0, 24.0, speed=2.0)['motion_r'] == '1.25'
    levels = {level: motion.shader_opts(level, 60.0, 30.0)['motion_level'] for level in motion.LEVEL_IDS}
    assert len(set(levels.values())) == len(levels) == 3                     # each level its own value
    assert motion.shader_opts('partial', 60.0, 30.0, pause=True)['motion_pause'] == '1'
    with pytest.raises(TypeError):         # the options after the speed by name: no value binds to another
        motion.shader_opts('partial', 60.0, 30.0, 1.0, True)
    assert motion.shader_opts('smooth', 50.0, 60.0)['motion_r'] == '1.0'     # a display slower than the film
    assert motion.lag(24.0) == pytest.approx(1 / 24) and motion.lag(24.0, 2.0) == pytest.approx(1 / 48)
    assert motion.lag(0) == 0.0


@pytest.mark.parametrize('level, hz, fps, new', [
    ('smooth', 120.0, 24.0, True), ('partial', 120.0, 24.0, True), ('even', 120.0, 24.0, False),
    ('even', 60.0, 24.0, True), ('even', 120.0, 25.0, True), ('even', 144.0, 60.0, True),
    ('smooth', 60.0, 60.0, False), ('smooth', 59.94, 60.0, False), ('even', 60.0, 30.0, False)])
def test_which_levels_show_new_pictures(level, hz, fps, new):
    assert motion.has_new_pictures(level, hz, fps) is new


# The generated pass names are neutral (docs/dev/names.md, Shader pass names): every name in the generated shader
# is a short token, a texture MOTION_X<n>, a word of GLSL's or mpv's vocabulary (shader_words), the
# options the player sets, or the header's.
_TOKEN = re.compile(r'[A-Za-z]{1,2}\d*|MOTION_X\d+(_raw)?')
_GLSL_WORDS = GLSL_WORDS
_MPV_WORDS = MPV_WORDS | {'PTS', 'frame_resets'}      # mpv's parameters
_HEADER_WORDS = set('Lux Acris Motion SPDX License Identifier GPL later luxacris motion Copyright The Lux Acris authors Source code see its LuxAcris SOURCE OFFER txt only'.split())
# The generator's own Python names: its interface, Python and library names, and plain words.
_GENERATOR_WORDS = set('''
    made made_for signal version with_header
    LEVELS LEVEL_IDS LICENCE MAX_SIZE PREFIX VERSION Path ValueError _ __all__ _div_up _fill _name _pass
    abs functools lru_cache maxsize shader_name add append binds body common comps compute dict digest directory display_fps encode
    exist_ok float fps gate generate get has_new_pictures hashlib head height hexdigest index int
    is_file isinstance items join lag level lines max mkdir out pack parent parents path pause phase
    range replace repr round save shader_file shader_opts size size_supported speed str strip struct
    step stepped text tok tokens trc tuple unpack vsyncs_per_frame width write_once
    FASTER FULL LIGHTER SOURCE_MAX count enumerate faster faster_runs frames_per_refresh update
    OVER OVER2 OVER3 faster_form has_form
    motion_f
'''.split())


@pytest.mark.parametrize('size', [(1920, 1080, 'sdr'), (3840, 2160, 'pq'), (640, 360, 'hlg')])
def test_shader_names_are_neutral_tokens(size):
    text = motion.generate(*size)
    words = _GLSL_WORDS | _MPV_WORDS | _HEADER_WORDS | set(motion.shader_opts('smooth', 120.0, 24.0))
    # the passes and the title and licence lines (the interface header: test_hook_interface.py)
    names = code_names(passes(text) + '\n'.join(text.splitlines()[:2]))
    assert sorted(n for n in names if not _TOKEN.fullmatch(n) and n not in words) == []


def test_generator_names_and_comments_say_nothing():
    import io
    import tokenize
    source = (Path(motion.__file__)).read_text(encoding='utf-8')
    tree = ast.parse(source)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name)
    token = re.compile(r'[A-Za-z]{1,2}\d*(_\d+)?|[A-Za-z]{1,3}\d+(_\d+)?|_[A-Za-z]{1,2}\d*')
    assert sorted(n for n in names if not token.fullmatch(n) and n not in _GENERATOR_WORDS) == []
    comments = [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type == tokenize.COMMENT]
    assert comments == [f'# {SPDX_TAG} GPL-3.0-only',
                        '# Copyright 2026 The Lux Acris authors']


# ------------------------------------------------------------------ the players
SDR_1080 = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
FULL_1080 = {'w': 1920, 'h': 1080, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}


def youtube_player(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris import app as player
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    monkeypatch.setattr('luxacris.player_shaders.SHADER_CACHE', tmp_path / 'shaders')
    settings = QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat)
    settings.setValue('display/refresh_sync', 'audio')    # Motion takes the clock only while it needs it
    window = player.PlayerWindow(settings=settings)
    from types import SimpleNamespace
    window.attached_overlay = SimpleNamespace(mode='attached', visible=True, close=lambda: None)
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    monkeypatch.setattr(window.backend, 'command', lambda *args: None)
    window.location_changed()    # tell the window the page now owns playback
    return window, props, settings


def playing(window, hz=120.0, fps=23.976):
    window.video_params = dict(SDR_1080)
    window.osd_dimensions = dict(FULL_1080)
    window.display_fps = hz
    window.video_fps = fps
    window.loaded = True
    window.apply_picture()


def test_motion_runs_only_where_it_has_pictures_to_show_and_says_why(tmp_path, monkeypatch):
    from conftest import effects
    from luxacris.app import PlayerWindow
    window, props, settings = youtube_player(tmp_path, monkeypatch)

    def shaders():
        return [Path(s).name for s in effects(props['glsl-shaders'])]

    def ours():
        return [s for s in shaders() if s.startswith('motion-')]

    try:
        playing(window)
        assert window.motion.currentText() == 'Off' and not ours()
        assert window._sent_video_sync == 'audio' and window.picture_values()['motion'] == 'Off'
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        assert ours() == [Path(motion.shader_file(1920, 1080, 'sdr', tmp_path / 'shaders')).name]
        assert props['video-sync'] == 'display-resample'
        opts = props['glsl-shader-opts']
        assert opts['motion_level'] == str(motion.LEVEL_IDS['smooth'])
        assert float(opts['motion_r']) == pytest.approx(120 / 23.976)
        lag = round(1 / 23.976, 3)
        assert props['audio-delay'] == lag and props['sub-delay'] == lag     # sound and subtitles follow
        assert window.picture_values()['motion'] == 'Smooth · 120 fps'
        assert 'Motion' in window.picture_summary().split(' · ')
        assert 'Motion: Smooth · 120 fps · 5× · 23.976 fps on 120 Hz' in window.processing_lines()
        assert 'Now: Smooth · 120 fps · 5× · 23.976 fps on 120 Hz' in window.motion.toolTip()
        # before Sharpen in the chain (config.PIPELINE)
        names = shaders()
        assert names.index(ours()[0]) < next(i for i, s in enumerate(names) if 'sharpen' in s)
        # a seek: Motion starts afresh at mpv's own reset (frame_resets), nothing to send; a pause shows mpv's frame
        window._event({'event': 'playback-restart'})
        assert props['glsl-shader-opts'] == opts
        window._event({'event': 'property-change', 'name': 'pause', 'data': True})
        assert props['glsl-shader-opts']['motion_pause'] == '1'
        window._event({'event': 'property-change', 'name': 'pause', 'data': False})
        # Remove judder at a whole multiple: nothing to even out; the viewer's sync comes back
        window.set_picture({'motion': 'Remove judder'})
        assert not ours() and window.motion_status == 'Not needed · every frame is already shown for the same time'
        assert window.picture_values()['motion'] == 'Not needed' and props['video-sync'] == 'audio'
        assert props['audio-delay'] == 0.0 and props['sub-delay'] == 0.0
        playing(window, hz=60.0)
        assert ours() and props['glsl-shader-opts']['motion_level'] == str(motion.LEVEL_IDS['even'])
        # a display no faster than the video
        playing(window, hz=24.0)
        assert not ours() and window.motion_status == 'Not needed · the display is not faster than the video'
        # unknown rates, linear-light output
        playing(window, hz=None)
        assert not ours() and window.motion_status == 'Off · display rate unknown'
        playing(window, fps=None)
        assert not ours() and window.motion_status == 'Off · video rate unknown'
        window.display.target_seen({'gamma': 'linear'})
        window.display.target = window.display.signal_report[0]  # mpv reports a linear-light output
        playing(window)
        assert not ours() and window.picture_values()['motion'] == 'Off · linear-light output'
        window.display.target_seen({'gamma': 'bt.1886', 'primaries': 'bt.709'})
        window.display.target = window.display.signal_report[0]
        # mpv not syncing to the display (judged after it settled): off and said
        window.set_picture({'motion': 'Partial'})
        assert ours()
        window._motion_sync_after = 0.0
        window._motion_sync_reply(False)
        assert not ours() and window.picture_values()['motion'] == 'Off · display sync not active'
        assert props['video-sync'] == 'display-resample'          # still asked for
        window._motion_sync_reply(True)
        assert ours() and props['glsl-shader-opts']['motion_level'] == str(motion.LEVEL_IDS['partial'])
        # bitstreamed sound: frames timed to the display without resampling
        monkeypatch.setattr(window, 'audio_bitstreamed', lambda: True)
        window.apply_picture()
        assert props['video-sync'] == 'display-vdrop'
        monkeypatch.setattr(window, 'audio_bitstreamed', lambda: False)
        # a GPU failure naming Motion: off for the rest of the file, never a stand-in
        window._diagnostic('[vo/gpu-next/libplacebo] Failed compiling shader: luxacris motion 4')
        assert window.motion_failed and not ours()
        assert window.picture_values()['motion'] == 'Off · failed on this GPU'
        window._event({'event': 'start-file'})
        assert not window.motion_failed
        playing(window)
        assert ours()
        # an output size it cannot be made for, the size not known yet, Compare
        window.osd_dimensions = {'w': 8000, 'h': 4500, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        window.apply_picture()
        assert not ours() and window.motion_status == 'Off · output size not supported'
        window.osd_dimensions = None
        window.apply_picture()
        assert not ours() and window.picture_values()['motion'] == 'Off · …'
        window.osd_dimensions = dict(FULL_1080)
        window._scaling_changed()
        assert ours()
        window.compare.click()
        assert not ours() and props['video-sync'] == 'audio' and props['audio-delay'] == 0.0
        window.compare.click()
        assert ours()
    finally:
        window.close()
    restored = PlayerWindow(settings=settings)
    try:
        assert restored.motion.currentText() == 'Partial'
    finally:
        restored.close()


def test_motion_page_lists_the_levels_and_the_browser_may_set_them(tmp_path, monkeypatch):
    from luxacris.browser_protocol import validate_picture
    from luxacris.player_ui import MOTION_TIP, picture_rows
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    tip = MOTION_TIP + ' Auto by default.'
    try:
        window.set_picture({'motion': 'Off'})
        playing(window)
        post = picture_rows(window, 'post')
        titles = [r.get('title') for r in post]
        assert titles.index('Rescale') < titles.index('Motion') < titles.index('Sharpening')
        # With Off chosen the switch turns the kept mode on again.
        motion = next(r for r in post if r.get('title') == 'Motion')
        assert (motion['kind'], motion['value'], motion['checked'], motion['page']) == ('toggle', '', False, 'motion')
        assert motion['change'] == {'motion': 'Remove judder'} and motion['tip'] == tip
        rows = picture_rows(window, 'motion')
        assert [r['title'] for r in rows if r['kind'] == 'choice'] == ['Auto', 'Remove judder', 'Partial', 'Smooth']
        assert [r['title'] for r in rows if r['kind'] == 'choice' and r['checked']] == ['Remove judder']
        # (nothing judders at this video's rate on this display: the kept mode says it is not needed here)
        assert {'kind': 'section', 'text': 'Off: nothing runs. Turned on, it uses Remove judder, not needed for '
                                           'this video.'} in rows
        assert rows[-1] == {'kind': 'section', 'text': tip}
        window.set_picture(next(r for r in rows if r.get('title') == 'Smooth')['change'])
        rows = picture_rows(window, 'motion')
        assert {'kind': 'section', 'text': 'Smooth · 120 fps · 5× · 23.976 fps on 120 Hz'} in rows
        motion = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert motion['checked'] and motion['change'] == {'motion': 'Off'}
        # Off keeps Smooth ticked, with its slider, and runs nothing; on puts it back
        window.set_picture(motion['change'])
        assert window.motion.currentText() == 'Off' and not window.motion_running
        rows = picture_rows(window, 'motion')
        assert [r['title'] for r in rows if r['kind'] == 'choice' and r['checked']] == ['Smooth']
        assert any(r['kind'] == 'slider' for r in rows)
        assert {'kind': 'section', 'text': 'Off: nothing runs. Turned on, it uses Smooth.'} in rows
        motion = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert not motion['checked'] and motion['change'] == {'motion': 'Smooth'}
        window.set_picture(motion['change'])
        assert window.motion.currentText() == 'Smooth' and window.motion_running
        assert validate_picture({'motion': 'Smooth'}) == {'motion': 'Smooth'}
        with pytest.raises(ValueError):
            validate_picture({'motion': 'Fast'})
    finally:
        window.close()


def test_motion_s_switch_saves_its_mode_and_reads_older_settings(tmp_path, monkeypatch):
    """The mode kept while Motion is off is saved as motionMode (its stored key) and read back; settings saved
    before the switch have no motionMode: a mode then on is the kept one, else Remove judder."""
    from luxacris.app import PlayerWindow
    from luxacris.player_ui import picture_rows
    window, props, settings = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Partial'})
        window.set_picture({'motion': 'Off'})
        assert window.motion_mode == 'Partial'
    finally:
        window.close()
    assert settings.value('motionMode') == 'partial'

    def restarted(**saved):
        for key in ('motion', 'motionMode'):
            settings.remove(key)
        for key, value in saved.items():
            settings.setValue(key, value)
        settings.remove('presets')      # the saved choices, not a preset's, as before presets were kept
        window = PlayerWindow(settings=settings)
        try:
            post = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
            return window.motion.currentText(), window.motion_mode, post['change']
        finally:
            window.close()

    assert restarted(motion='off', motionMode='partial') == ('Off', 'Partial', {'motion': 'Partial'})
    assert restarted(motion='smooth') == ('Smooth', 'Smooth', {'motion': 'Off'})
    assert restarted(motion='off') == ('Off', 'Remove judder', {'motion': 'Remove judder'})
    assert restarted(motion='off', motionMode='fast') == ('Off', 'Remove judder', {'motion': 'Remove judder'})
    # a mode on at the start wins over a kept one saved beside it
    assert restarted(motion='even', motionMode='smooth') == ('Remove judder', 'Remove judder', {'motion': 'Off'})


def test_pictures_per_second_is_a_saved_cap_each_video_resolves(tmp_path, monkeypatch):
    from luxacris.app import PlayerWindow
    from luxacris.browser_protocol import validate_picture
    from luxacris.player_ui import MENU_PAGES, MOTION_RATE_TIP, PAGE_TITLES, PARENT_PAGES, picture_rows
    window, props, settings = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth'})
        page = picture_rows(window, 'motion')
        index = next(i for i, r in enumerate(page) if r.get('title') == 'Pictures per second')
        slider = page[index]
        assert {k: v for k, v in slider.items() if k != 'steps'} == {
            'kind': 'slider', 'title': 'Pictures per second', 'value': '120 fps · 5×', 'tip': MOTION_RATE_TIP}
        assert page[index + 1] == {'kind': 'section', 'text': window.motion_menu()['rateLine']}
        assert 'motion_rate' not in PAGE_TITLES and 'motion_rate' not in PARENT_PAGES
        assert 'motion_rate' not in MENU_PAGES
        assert [(r['label'], r['title'], r['checked'], r['change']) for r in slider['steps']] == [
            ('40', '40 fps · 1.7×', False, {'motionRate': 40.0}), ('60', '60 fps · 2.5×', False, {'motionRate': 60.0}),
            ('120', '120 fps · 5×', True, {'motionRate': 120.0})]
        rows = rate_steps(window)
        window.set_picture(rows[1]['change'])
        assert float(settings.value('motionRate')) == 60.0 and window.motion_runs.step.every == 2
        assert window.motion_status == 'Smooth · 60 fps · 2.5× · 23.976 fps on 120 Hz'
        assert window.picture_values()['motion'] == 'Smooth · 60 fps'
        assert props['glsl-shader-opts']['motion_step'] == '2'
        # Partial offers the same steps; the cap holds for each video: 30p takes 60, 50p turns off
        window.set_picture({'motion': 'Partial'})
        assert window.motion_runs.level == 'partial' and window.motion_runs.step.rate == 60.0
        playing(window, fps=29.97)
        assert window.motion_runs.step.rate == 60.0
        playing(window, fps=50.0)
        assert not window.motion_running
        assert window.motion_status == "Off · capped at 60 fps, below this video's lowest step (120 fps)"
        assert window.picture_values()['motion'] == 'Off · capped at 60 fps'
        assert next(r for r in picture_rows(window, 'motion')
                    if r.get('title') == 'Pictures per second')['value'] == 'Off · capped at 60 fps'
        # on a 60 Hz display, 50p has no step at all: Partial and Smooth cannot help, greyed with the reason
        playing(window, hz=60.0, fps=50.0)
        assert window.motion_status == "Not needed · the display is not 1.5 times the video's rate"
        modes = {r['title']: r for r in picture_rows(window, 'motion') if r['kind'] == 'choice'}
        assert modes['Smooth'].get('enabled') is False and modes['Partial']['value'] == 'Display under 1.5× the video'
        assert modes['Partial']['tip'] == "Not needed: the display is not 1.5 times the video's rate"
        assert 'Off' not in modes and 'enabled' not in modes['Remove judder']
        # 24p on 120 Hz: nothing judders, so Remove judder cannot help
        playing(window, hz=120.0, fps=23.976)
        modes = {r['title']: r for r in picture_rows(window, 'motion') if r['kind'] == 'choice'}
        assert modes['Remove judder']['tip'] == 'Not needed: every frame is already shown for the same time'
        assert 'enabled' not in modes['Smooth']
        # off with Remove judder kept here: the kept line says it is not needed (the switch turns it on all the same)
        window.set_picture({'motion': 'Remove judder'})
        window.set_picture({'motion': 'Off'})
        assert {'kind': 'section', 'text': 'Off: nothing runs. Turned on, it uses Remove judder, not needed for '
                                           'this video.'} in picture_rows(window, 'motion')
        window.set_picture({'motion': 'Partial'})
        window.set_picture({'motion': 'Off'})
        assert {'kind': 'section', 'text': 'Off: nothing runs. Turned on, it uses Partial.'} in picture_rows(window, 'motion')
        window.set_picture({'motion': 'Partial'})
        window.set_picture({'motionRate': 0})
        assert settings.value('motionRate') is None and window.motion_runs.step.rate == 120.0
        # the top step is saved as its rate too: on a faster display the video keeps 120 or below
        rows = rate_steps(window)
        window.set_picture(rows[0]['change'])
        assert float(settings.value('motionRate')) == 120.0
        playing(window, hz=144.0, fps=23.976)
        assert window.motion_runs.step.rate == 72.0
        playing(window, hz=120.0, fps=23.976)
        assert validate_picture({'motionRate': 60.0}) == {'motionRate': 60.0}
        assert validate_picture({'motionRate': 0}) == {'motionRate': 0}
        for bad in (True, -1, 0.5, 5000, 'x', float('nan')):
            with pytest.raises(ValueError):
                validate_picture({'motionRate': bad})
        window.set_picture({'motionRate': 40})
    finally:
        window.close()
    restored = PlayerWindow(settings=settings)
    try:
        assert restored.motion_cap() == 40.0
    finally:
        restored.close()


def test_local_player_sync_row_says_motion_syncs(tmp_path, monkeypatch, media):
    from luxacris import local_audio_extras
    from luxacris.local_refresh import RefreshRateFeature
    from test_local_player import load, make_window
    monkeypatch.setattr(local_audio_extras, 'default_output_device', lambda: 'auto')
    # the viewer turned Sync to the display off (on by default)
    window, fake = make_window(tmp_path, monkeypatch, settings={'display/refresh_sync': 'audio'})
    sync = next(f for f in window.features if isinstance(f, RefreshRateFeature))
    try:
        load(window, fake, media[1]['Ep 1.mkv'])
        window.video_params = dict(SDR_1080)
        window.osd_dimensions = dict(FULL_1080)
        window.display_fps, window.video_fps = 120.0, 23.976
        fake.clear()
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        assert ('video-sync', 'display-resample') in fake.sets()
        assert sync.sync == 'audio' and sync.sync_value() == 'On · for Motion'
        lag = round(1 / 23.976, 3)
        assert ('audio-delay', round(window.user_audio_delay() + lag, 3)) in fake.sets()
        assert not any(line.startswith('Audio delay') for line in window.info_tail())    # the viewer's own: none
        window._event({'event': 'property-change', 'name': 'audio-params', 'data': {'format': 'spdif-ac3'}})
        window._event({'event': 'property-change', 'name': 'audio-out-params', 'data': {'format': 'spdif-ac3'}})
        assert ('video-sync', 'display-vdrop') in fake.sets()
        assert sync.sync_value() == 'On · for Motion, no resampling (bitstreaming)'
        window.audio_state['audio-out-params'] = {'format': 'floatp'}
        window._update_audio_status()
        # the viewer turns Sync to the display on while Motion runs: Motion's sync stays, and the
        # viewer's choice is kept for when Motion is off
        fake.clear()
        sync.set_sync('display-resample')
        assert sync.sync == 'display-resample' and sync.sync_value() == 'On · for Motion'
        assert not any(key == 'video-sync' for key, _ in fake.sets())     # already display-resample
        fake.clear()
        window.set_picture({'motion': 'Off'})
        assert window._sent_video_sync == 'display-resample' and ('video-sync', 'audio') not in fake.sets()
        assert ('audio-delay', round(window.user_audio_delay(), 3)) in fake.sets()     # the lag is gone
        assert ('sub-delay', round(window.sub_delay.value(), 3)) in fake.sets()
        assert sync.sync_value() != 'On · for Motion'
        # the viewer's own sync stays theirs while Motion is off
        fake.clear()
        sync.set_sync('audio')
        assert fake.sets()[-1] == ('video-sync', 'audio') and sync.sync_value() == 'Off'
    finally:
        window.settings_menu.hide()
        window.close()


def test_motion_asks_for_display_sync_only_while_it_runs_or_may_run(tmp_path, monkeypatch):
    import time
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        assert window.motion_running and props['video-sync'] == 'display-resample'
        for case in ('hz', 'fps', 'linear', 'size', 'still', 'failed'):
            if case == 'hz':
                playing(window, hz=None)
            elif case == 'fps':
                playing(window, fps=None)
            elif case == 'linear':
                window.display.target_seen({'gamma': 'linear'})
                window.display.target = window.display.signal_report[0]
                playing(window)
                window.display.target_seen({'gamma': 'bt.1886', 'primaries': 'bt.709'})
                window.display.target = window.display.signal_report[0]
            elif case == 'size':
                window.osd_dimensions = {'w': 8000, 'h': 4500, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
                window.apply_picture()
            elif case == 'still':
                playing(window, fps=1.0)
            else:
                window.motion_failed = True
                window.apply_picture()
                window.motion_failed = False
            # off with its reason: mpv's sync is the viewer's again, delays as they were
            assert not window.motion_running and window.motion_status.startswith('Off · '), case
            assert window.motion_sync_mode() is None and props['video-sync'] == 'audio', case
            assert props['audio-delay'] == 0.0 and props['sub-delay'] == 0.0, case
            playing(window)
            assert window.motion_running and props['video-sync'] == 'display-resample', case
        # the picture size not known yet: it may run, so sync is asked for
        window.osd_dimensions = None
        window.apply_picture()
        assert window.motion_status == 'Off · waiting for the picture size'
        assert props['video-sync'] == 'display-resample'
        playing(window)
        # mpv's reports while it settles are no verdict; a new display rate settles again
        window._motion_restart()
        window._motion_sync_reply(False)
        assert window.motion_running and window.motion_sync_active is None
        window._motion_sync_after = 0.0
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 119.88})
        assert window._motion_sync_after > time.monotonic()
        window._motion_sync_reply(False)
        assert window.motion_sync_active is None
    finally:
        window.close()


def counting(window):
    """mpv's refresh reports count from now on (the averaging window after a change has passed)."""
    window._motion_rate_after = 0.0
    window._motion_sync_after = 0.0


def poll(window, refreshes, late=True, paced=1.0):
    """One poll as mpv answers it: vsync-ratio (mpv pacing the frames for `paced` of the display's rate), the
    delayed-frame count (risen when late), then estimated-display-fps."""
    window._motion_ratio_reply(paced * window.display_fps / (window.filtered_fps() * window.speed.value()))
    count = (window._motion_delayed or 0) + (3 if late else 0)
    if window._motion_delayed is None:
        window._motion_delayed_reply(0)
    window._motion_delayed_reply(count)
    window._motion_rate_reply(refreshes)


def too_slow(window):
    """MOTION_SLOW_POLLS polls in a row with too few refreshes and late frames (the last one gives the verdict)."""
    counting(window)
    for _ in range(window.MOTION_SLOW_POLLS - 1):
        poll(window, 0.76 * window.display_fps)
    assert window.motion_running
    poll(window, 0.76 * window.display_fps)


def test_a_gpu_that_cannot_keep_up_steps_motion_down_then_off_and_says_so(tmp_path, monkeypatch):
    from conftest import effects
    from luxacris.player_ui import picture_rows
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    notes = []
    monkeypatch.setattr(window, '_diagnostic', lambda text: notes.append(text))

    def stepped():
        return [Path(s).name for s in effects(props['glsl-shaders']) if Path(s).name.startswith('motion-')]

    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        assert 'motion_step' not in props['glsl-shader-opts'] and '-s-' not in stepped()[0]
        too_slow(window)
        # the next step down, 60 fps: a picture every 2 refreshes
        assert window.motion_running and window.motion_slow == (1920, 1080, 'smooth', 120.0, 120.0)
        assert window.motion_status == ('Smooth · 60 fps · 2.5× · 23.976 fps on 120 Hz '
                                        '(120 fps too slow on this GPU)')
        assert window.picture_values()['motion'] == 'Smooth · 60 fps (120 fps too slow on this GPU)'
        assert props['glsl-shader-opts']['motion_step'] == '2' and '-sdr-s-' in stepped()[0]
        assert notes[-1] == ('Motion: mpv showed 91.2 of 120 refreshes a second and late frames at 1920x1080 for 8 s '
                             'with Smooth at 120 fps, 60 fps from now')
        rows = rate_steps(window)
        assert [(r['title'], r['checked'], r.get('enabled', True)) for r in rows] == [
            ('120 fps · 5×', True, False), ('60 fps · 2.5×', False, True), ('40 fps · 1.7×', False, True)]
        assert rows[0]['tip'] == 'Too slow on this GPU at this size'
        too_slow(window)
        assert window.motion_running and props['glsl-shader-opts']['motion_step'] == '3'
        assert window.motion_status == 'Smooth · 40 fps · 1.7× · 23.976 fps on 120 Hz (60 fps too slow on this GPU)'
        too_slow(window)
        # then Remove judder in its place, which has nothing to do on 120 Hz
        assert not window.motion_running and window.motion_slow[4] == 40.0
        assert window.motion_status == ('Not needed · every frame is already shown for the same time '
                                        '(Smooth too slow on this GPU)')
        assert window.picture_values()['motion'] == 'Not needed (Smooth too slow on this GPU)'
        # mpv is read on under display sync until the check decides (its estimate stands still without it)
        assert props['video-sync'] == 'display-resample' and window._motion_check is not None
        assert props['audio-delay'] == 0.0
        # on 60 Hz: 60 fps, then Remove judder in its place, then off
        window._event({'event': 'start-file'})
        playing(window, hz=60.0)
        assert window.motion_running and 'motion_step' not in props['glsl-shader-opts']
        too_slow(window)
        assert window.motion_running and window.motion_status == ('Remove judder · 23.976 fps on 60 Hz '
                                                                  '(Smooth too slow on this GPU)')
        assert window.picture_values()['motion'] == 'Remove judder (Smooth too slow on this GPU)'
        assert props['glsl-shader-opts']['motion_level'] == str(motion.LEVEL_IDS['even'])
        assert notes[-1].endswith('with Smooth at 60 fps, Remove judder in its place')
        too_slow(window)
        assert not window.motion_running and window.motion_status == 'Off · too slow on this GPU at this size'
        assert window.picture_values()['motion'] == 'Off · too slow on this GPU'
        assert props['video-sync'] == 'display-resample' and window._motion_check is not None
        counting(window)
        for _ in range(window.MOTION_CHECK_POLLS):
            poll(window, window.display_fps, late=False)          # the display's rate without Motion: it stays
        assert props['video-sync'] == 'audio' and props['audio-delay'] == 0.0
        assert 'Motion: Off · too slow on this GPU at this size' in window.processing_lines()
        assert notes[-1].endswith('with Remove judder, off for this size')
        # another output size may keep up; so may the next file
        window.osd_dimensions = {'w': 1280, 'h': 720, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
        window.apply_picture()
        assert window.motion_running
        window.motion_slow = (1280, 720, 'smooth', 60.0, 'even')
        window.apply_picture()
        assert not window.motion_running
        window._event({'event': 'start-file'})
        playing(window)
        assert window.motion_running
    finally:
        window.close()


def test_frames_paced_by_mpvs_estimate_count_as_late_ones(tmp_path, monkeypatch):
    """Measured on Vulkan: once mpv's last refreshes are steady in a shortfall it paces the frames by its own
    estimate and no frame counts as late any more. Pacing by that estimate (within MOTION_PACED_MATCH) counts as late
    frames do; pacing at the display's rate (a stall, an older event in mpv's mean) or further below the estimate
    than the match (a stall's recovery before it passes the estimate) does not, at any speed."""
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    notes = []
    monkeypatch.setattr(window, '_diagnostic', lambda text: notes.append(text))
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth'})
        counting(window)
        for _ in range(2 * window.MOTION_SLOW_POLLS):          # mpv's mean low, frames paced at the display's rate
            poll(window, 0.76 * window.display_fps, late=False)
        for _ in range(2 * window.MOTION_SLOW_POLLS):          # paced low while mpv shows every refresh
            poll(window, 0.99 * window.display_fps, late=False, paced=0.76)
        for _ in range(2 * window.MOTION_SLOW_POLLS):          # paced below mpv's estimate, out of the match
            poll(window, 0.76 * window.display_fps, late=False, paced=0.7)
        window._motion_ratio_reply(0.76 * window.display_fps / window.filtered_fps())
        window._motion_ratio_reply(True)                         # no reading
        assert window._motion_ratio is None
        window._motion_ratio_reply(0.76 * window.display_fps / window.filtered_fps())
        window._motion_ratio_reply(None)                         # vsync-ratio unavailable (no display sync)
        assert window._motion_ratio is None
        for _ in range(2 * window.MOTION_SLOW_POLLS):
            window._motion_delayed_reply(window._motion_delayed)
            window._motion_rate_reply(0.76 * window.display_fps)
        poll(window, None)
        assert window.motion_running and window.motion_slow is None
        window.speed.setValue(1.25)                              # at the display's rate at 1.25x too
        counting(window)
        for _ in range(2 * window.MOTION_SLOW_POLLS):
            poll(window, 0.76 * window.display_fps, late=False)
        assert window.motion_running and window.motion_slow is None
        window.speed.setValue(1.0)
        counting(window)
        for i in range(window.MOTION_SLOW_POLLS):              # late at first, then paced by mpv's estimate,
            poll(window, 0.76 * window.display_fps, late=i < 2,  # within 2 % of it as measured
                 paced=1.0 if i < 2 else (0.76 if i % 2 else 0.745))
        assert window.motion_running and window.motion_slow == (1920, 1080, 'smooth', 120.0, 120.0)
        assert notes[-1] == ('Motion: mpv showed 91.2 of 120 refreshes a second and frames paced to them at '
                             '1920x1080 for 8 s with Smooth at 120 fps, 60 fps from now')
    finally:
        window.close()


def test_pacing_by_mpvs_estimate_counts_at_another_speed(tmp_path, monkeypatch):
    """At 1.25x mpv paces 1.25 times the video's frames a second: vsync-ratio x the rate x the speed."""
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth'})
        window.speed.setValue(1.25)
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.76 * window.display_fps, late=False, paced=0.76)
        assert window.motion_slow is not None
    finally:
        window.close()


def test_pacing_by_mpvs_estimate_counts_on_deinterlaced_video_and_below_a_lowered_line(tmp_path, monkeypatch):
    """mpv paces the frames its filters hand on: twice the container's rate while it deinterlaces (filtered_fps).
    Where the shortfall is there without Motion (the line lowered to MOTION_SLOW_SHARE of what mpv showed then),
    pacing by the estimate counts only below that line."""
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        window.deinterlace_active = True
        playing(window, fps=29.97)
        window.set_picture({'motion': 'Smooth'})
        assert window.filtered_fps() == 59.94 and window.motion_running
        where = window._motion_where()
        window._motion_shown[where] = 0.6
        counting(window)
        for _ in range(2 * window.MOTION_SLOW_POLLS):          # paced by the estimate, above the lowered line
            poll(window, 0.56 * window.display_fps, late=False, paced=0.56)
        assert window.motion_slow is None
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 0.5 * window.display_fps, late=False, paced=0.5)
        assert window.motion_slow is not None
    finally:
        window.close()


def test_steps_that_end_with_motion_off_and_no_more_refreshes_are_undone(tmp_path, monkeypatch):
    """Smooth stepped down to 60 and 40 fps, then off (Not needed on 120 Hz): mpv read on with Motion off shows no
    more refreshes than with Smooth at 120 fps, so the shortfall is not Motion's and every step goes back. The
    rule's line there is MOTION_SLOW_SHARE of what mpv showed with Motion off."""
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    notes = []
    monkeypatch.setattr(window, '_diagnostic', lambda text: notes.append(text))
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth'})
        for _ in range(3):
            too_slow(window)
        assert not window.motion_running and window.motion_slow[4] == 40.0 and window._motion_check is not None
        counting(window)
        for _ in range(window.MOTION_CHECK_POLLS):
            poll(window, 0.78 * window.display_fps, late=False)
        assert window.motion_running and window.motion_slow is None and 'motion_step' not in props['glsl-shader-opts']
        assert window.motion_status == 'Smooth · 120 fps · 5× · 23.976 fps on 120 Hz'
        assert notes[-1] == ('Motion: mpv showed 91.2 of 120 refreshes a second with Smooth and 93.6 with Motion '
                             'off at 1920x1080: the shortfall is there without Motion, Smooth again')
        counting(window)
        for _ in range(2 * window.MOTION_SLOW_POLLS):
            poll(window, 0.76 * window.display_fps)
        assert window.motion_running and window.motion_slow is None
    finally:
        window.close()


def test_a_single_stall_never_turns_motion_off(tmp_path, monkeypatch):
    # measured: after a stall of 1 s, and of 4 s, mpv's mean stays low for about
    # 8 s while its delayed-frame count rises only during the stall (at most 5 polls in a row)
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        counting(window)
        for late in ((True,) + (False,) * 8, (True,) * 5 + (False,) * 8):
            for rose in late:
                poll(window, 87.0, late=rose)
        for _ in range(20):                       # the mean low, nothing late: an older event
            poll(window, 80.0, late=False)
        for _ in range(20):                       # late frames while mpv shows every refresh
            poll(window, 119.9)
        poll(window, None)
        assert window.motion_running and window.motion_slow is None
    finally:
        window.close()


def frozen_clock(monkeypatch, start=1000.0):
    """luxacris.app's time.monotonic, set by hand."""
    from luxacris import app as player
    clock = [start]
    monkeypatch.setattr(player.time, 'monotonic', lambda: clock[0])
    return clock


def reads_wait_from(window, now, hz):
    return window._motion_rate_after == now + window.MOTION_SETTLE_S + window.MOTION_VSYNC_SAMPLES / hz


def test_a_display_rate_change_while_motion_runs_restarts_the_reads(tmp_path, monkeypatch):
    # 120 -> 144 Hz keeps display-resample: only the rate change itself restarts the window
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        clock = frozen_clock(monkeypatch)
        counting(window)
        sync = window._sent_video_sync
        for _ in range(window.MOTION_SLOW_POLLS - 1):
            poll(window, 80.0)
        assert len(window._motion_late) == window.MOTION_SLOW_POLLS - 1
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 144.0})
        window.apply_picture()
        assert window.motion_running and window._sent_video_sync == sync == 'display-resample'
        assert reads_wait_from(window, clock[0], 144.0) and window._motion_late == []
        for _ in range(3 * window.MOTION_SLOW_POLLS):       # inside the window: never counted
            clock[0] += 1.0 if clock[0] + 1.0 < window._motion_rate_after else 0.0
            poll(window, 80.0)
        assert window.motion_running and window._motion_late == []
    finally:
        window.close()


def test_motion_starting_restarts_the_reads(tmp_path, monkeypatch):
    # off for display sync alone keeps display-resample: Motion starting again changes no sync
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        window.motion_sync_active = False
        window.apply_picture()
        assert not window.motion_running and window._sent_video_sync == 'display-resample'
        clock = frozen_clock(monkeypatch)
        counting(window)
        clock[0] += 5.0
        window.motion_sync_active = True
        window.apply_picture()
        assert window.motion_running and window._sent_video_sync == 'display-resample'
        assert reads_wait_from(window, clock[0], 120.0)
        for _ in range(3 * window.MOTION_SLOW_POLLS):
            poll(window, 30.0)
        assert window.motion_running and window._motion_late == []
    finally:
        window.close()


def test_another_level_or_output_size_while_motion_runs_restarts_the_reads(tmp_path, monkeypatch):
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        clock = frozen_clock(monkeypatch)
        for change in (lambda: window.set_picture({'motion': 'Partial'}),
                       lambda: (setattr(window, 'osd_dimensions',
                                        {'w': 1280, 'h': 720, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}),
                                window.apply_picture())):
            counting(window)
            for _ in range(3):
                poll(window, 80.0)
            assert len(window._motion_late) == 3
            clock[0] += 5.0
            change()
            assert window.motion_running and reads_wait_from(window, clock[0], 120.0)
            assert window._motion_late == [] and window._motion_delayed is None
        # the same level and size again: the reads go on
        counting(window)
        poll(window, 80.0)
        window.apply_picture()
        assert window._motion_rate_after == 0.0 and len(window._motion_late) == 1
    finally:
        window.close()


def test_a_new_file_restarts_the_reads(tmp_path, monkeypatch):
    # the start-file handler itself (apply_picture held back: Motion's own start/stop reset aside)
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        clock = frozen_clock(monkeypatch)
        counting(window)
        for _ in range(3):
            poll(window, 80.0)
        clock[0] += 5.0
        monkeypatch.setattr(window, 'apply_picture', lambda *a, **k: None)
        window._event({'event': 'start-file'})
        assert reads_wait_from(window, clock[0], 120.0)
        assert window._motion_late == [] and window._motion_delayed is None
    finally:
        window.close()


def test_the_too_slow_verdict_ends_with_the_level_the_display_rate_or_motion_stopping(tmp_path, monkeypatch):
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 80.0)
        assert window.motion_slow == (1920, 1080, 'smooth', 120.0, 120.0) and window.motion_runs.step.rate == 60.0
        window.set_picture({'motion': 'Partial'})
        assert window.motion_running and window.motion_slow is None and window.motion_runs.step.rate == 120.0
        counting(window)
        for _ in range(window.MOTION_SLOW_POLLS):
            poll(window, 80.0)
        assert window.motion_slow[4] == 120.0 and window.motion_runs.step.rate == 60.0
        window._event({'event': 'property-change', 'name': 'display-fps', 'data': 144.0})
        window.apply_picture()
        assert window.motion_running and window.motion_slow is None
        # Motion stops without a sync change: the polls so far are forgotten
        counting(window)
        for _ in range(3):
            poll(window, 100.0)
        assert len(window._motion_late) == 3
        window.set_picture({'motion': 'Off'})
        assert window._motion_late == []
    finally:
        window.close()


def test_every_stage_has_its_render_phase_and_motion_renders_between_scaling_and_sharpen():
    from luxacris.app import RENDER_PHASE, SHADER_NAMES, STAGE_KINDS
    from luxacris.config import PIPELINE
    assert set(STAGE_KINDS.values()) <= set(RENDER_PHASE) and set(STAGE_KINDS.values()) <= set(SHADER_NAMES)
    order = [STAGE_KINDS[s] for s in PIPELINE if s in STAGE_KINDS]
    assert [RENDER_PHASE[k] for k in order] == sorted(RENDER_PHASE[k] for k in order)
    assert RENDER_PHASE['downscale'] < RENDER_PHASE['motion'] < RENDER_PHASE['sharpen']


def test_a_full_pass_list_judges_motion_by_what_renders_after_it(tmp_path, monkeypatch):
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window)
        window.set_picture({'motion': 'Smooth', 'sharpener': 'Medium'})
        assert 'motion' in window._hook_pending()
        cap = window.VO_PASSES_MAX

        def frames(passes):
            window._hook_sig = ()
            for n in range(window.HOOK_CHECK_TRIES + 1):
                window._hooks_ran({'fresh': passes + [{'desc': 'scale', 'samples': [n]}]})

        planes = [{'desc': 'PMP C 1', 'samples': [i]} for i in range(cap - 1)]
        frames(planes)                       # 64 passes cut off before Motion's: no verdict
        assert 'motion' not in window.hook_idle and window.motion_running
        frames(planes[:-1] + [{'desc': 'luxacris motion 1', 'samples': [0]}])     # listed: it runs
        assert 'motion' not in window.hook_idle and 'motion' not in window._hook_pending()
        window._hook_seen.clear()
        window._hook_misses = 0
        window.sharpen_at = 'CONVERTED'      # Sharpen once a frame renders before Motion: it proves nothing of it
        frames(planes[:-1] + [{'desc': 'luxacris sharpen', 'samples': [0]}])
        assert 'motion' not in window.hook_idle and window.motion_running
        window.sharpen_at = 'OUTPUT'
        window._hook_full = 0                # those cut-off reads left Motion unverified at this size: judged anew
        window._hook_unverified.clear()
        window._hook_misses = 0
        frames(planes[:-1] + [{'desc': 'luxacris sharpen', 'samples': [0]}])   # Sharpen renders after it
        assert 'motion' in window.hook_idle and not window.motion_running
        assert window.picture_values()['motion'] == 'Off · did not run'
    finally:
        window.close()


def test_motion_works_at_the_rate_after_deinterlacing(tmp_path, monkeypatch):
    """While mpv deinterlaces it hands the renderer one frame per field: Motion's rate, status, timing and
    lag follow that rate, not the container's (a 25 fps video flagged interlaced read
    "25 fps" while mpv rendered 50 frames a second)."""
    from PySide6.QtWidgets import QApplication
    window, props, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window, hz=120.0, fps=25.0)
        window.set_picture({'motion': 'Smooth'})
        assert window.motion_status == 'Smooth · 120 fps · 4.8× · 25 fps on 120 Hz'
        assert float(props['glsl-shader-opts']['motion_r']) == pytest.approx(120 / 25)
        window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': True})
        QApplication.processEvents()
        assert window.motion_status == 'Smooth · 120 fps · 2.4× · 50 fps on 120 Hz'
        assert float(props['glsl-shader-opts']['motion_r']) == pytest.approx(120 / 50)
        assert float(props['glsl-shader-opts']['motion_dur']) == pytest.approx(1 / 50, abs=1e-6)
        assert props['audio-delay'] == round(1 / 50, 3) and props['sub-delay'] == round(1 / 50, 3)
        # 29.97i on a 60 Hz display: 59.94 frames a second, so Remove judder has nothing to even out
        playing(window, hz=60.0, fps=29.97)
        window.set_picture({'motion': 'Remove judder'})
        assert window.motion_status == 'Not needed · the display is not faster than the video'
        window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': False})
        QApplication.processEvents()
        assert window.motion_status == 'Not needed · every frame is already shown for the same time'
        # back to unknown (mpv between files, no frame yet): the container's rate again
        window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': True})
        QApplication.processEvents()
        assert window.motion_status == 'Not needed · the display is not faster than the video'
        window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': None})
        QApplication.processEvents()
        assert window.deinterlace_active is None and window.filtered_fps() == pytest.approx(29.97)
        assert window.motion_status == 'Not needed · every frame is already shown for the same time'
    finally:
        window.close()


def test_the_speed_is_in_the_rate_motion_works_at(tmp_path, monkeypatch):
    """24p at 1.25x is 30 fps: on 120 Hz Remove judder is not needed, and Partial's and
    Smooth's steps are those of a 30 fps video."""
    from luxacris.player_ui import picture_rows
    window, props, settings = youtube_player(tmp_path, monkeypatch)
    try:
        window.speed.setValue(1.25)
        playing(window, hz=120.0, fps=24.0)
        modes = {r['title']: r for r in picture_rows(window, 'motion') if r['kind'] == 'choice'}
        assert modes['Remove judder']['tip'] == 'Not needed: every frame is already shown for the same time'
        window.set_picture({'motion': 'Remove judder'})
        assert window.motion_status == 'Not needed · every frame is already shown for the same time'
        window.set_picture({'motion': 'Smooth'})
        rows = [r['title'] for r in rate_steps(window)]
        assert rows == ['120 fps · 4×', '60 fps · 2×']
        assert window.motion_status == 'Smooth · 120 fps · 4× · 30 fps on 120 Hz'
        window.speed.setValue(1.0)                       # the steps follow the speed during play
        QTest.qWait(1)
        rows = [r['title'] for r in rate_steps(window)]
        assert rows == ['120 fps · 5×', '60 fps · 2.5×', '40 fps · 1.7×']
    finally:
        window.close()


def test_browser_auto_follows_the_video_on_the_renderers_display(tmp_path, monkeypatch, shipped_display_defaults):
    from luxacris.player_ui import picture_rows
    from luxacris.preset_player import picture_values
    window, _, settings = youtube_player(tmp_path, monkeypatch)

    def report(prop, value):
        window._event({'event': 'property-change', 'name': prop, 'data': value})
        QTest.qWait(1)

    try:
        assert window.motion_auto and window.picture_values()['motion'] == 'Auto'
        assert any("Auto gives Remove judder where this display shows the video's frames for uneven times, else Off."
                   in row.get('text', '') for row in picture_rows(window, 'motion'))
        playing(window, hz=None, fps=None)
        assert window.picture_values()['motion'] == 'Auto · …'
        assert "Waiting for the video's frame rate." in window.motion_default_line()
        report('container-fps', 24)
        window._frame_deinterlace(window._file_serial, False)
        QTest.qWait(1)
        assert window.picture_values()['motion'] == 'Auto · off'
        assert 'the rate this display runs at is not known' in window.motion_default_line()
        for hz, uneven in [(60, {23.976, 24, 25, 50}), (120, {25, 50})]:
            report('display-fps', hz)
            for fps in (23.976, 24, 25, 29.97, 30, 50, 59.94, 60):
                report('container-fps', fps)
                runs = fps in uneven
                value = 'Remove judder' if runs else 'off'
                assert window.motion_running == runs
                assert window.picture_values()['motion'] == f'Auto · {value}'
                assert picture_values(window)['motion'] == 'Auto'
                rows = picture_rows(window, 'motion')
                auto = next(r for r in rows if r.get('title') == 'Auto')
                assert auto['checked'] and auto['value'] == value
                assert auto['tip'] == "Auto gives Remove judder where this display shows the video's frames for uneven times, else Off."
                why = (f'at {hz} Hz the frames of this {fps} fps video show for uneven times' if runs else
                       f"at {hz} Hz every frame of the video's {fps} fps already shows for the same time")
                assert any(why in r.get('text', '') for r in rows)
                assert any(line.startswith('Motion: Remove judder') for line in window.processing_lines()) == runs
        report('container-fps', 24)
        report('display-fps', 59.94)
        assert 'at 59.94 Hz' in window.motion_default_line()
        report('display-fps', 75)
        assert window.motion_status == 'Remove judder · 24 fps on 75 Hz'
        report('display-fps', None)
        assert not window.motion_running and 'the rate this display runs at is not known' in window.motion_default_line()
        report('display-fps', 60)
        assert window.motion_running
        window.speed.setValue(1.25)       # 30 fps on 60 Hz
        QTest.qWait(1)
        assert not window.motion_running and "video's 30 fps (24 fps at 1.25×)" in window.motion_default_line()
        window.speed.setValue(3.0)        # 72 fps on 60 Hz
        QTest.qWait(1)
        assert not window.motion_running and "display is not faster than the video's 72 fps (24 fps at 3×)" in window.motion_default_line()
    finally:
        window.close()
    assert not settings.contains('motion')       # this unedited Auto still follows each video


def test_a_browser_motion_choice_replaces_auto_until_auto_is_picked_again(tmp_path, monkeypatch, shipped_display_defaults):
    from luxacris.browser_protocol import validate_picture
    from luxacris.player_ui import picture_rows
    window, _, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window, hz=60.0)
        window._frame_deinterlace(window._file_serial, False)
        window.set_picture({'motion': 'Partial'})
        auto = next(r for r in picture_rows(window, 'motion') if r.get('title') == 'Auto')
        assert not auto['checked'] and validate_picture(auto['change']) == {'motion': 'Auto'}
        window.set_picture(auto['change'])
        assert window.motion_auto and window.motion_running and window._motion_level() == 'even'
        switch = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert switch['checked'] and switch['value'] == 'Auto · Remove judder'
        window.set_picture(switch['change'])
        window._event({'event': 'property-change', 'name': 'container-fps', 'data': 25})
        QTest.qWait(1)
        assert not window.motion_auto and not window.motion_running
        assert window.motion_default_line() == ''
        switch = next(r for r in picture_rows(window, 'post') if r.get('title') == 'Motion')
        assert not switch['checked'] and switch['change'] == {'motion': 'Partial'}
        window.set_picture(switch['change'])
        assert window.motion.currentText() == 'Partial' and window.motion_running
    finally:
        window.close()


def test_browser_auto_uses_the_settled_picture_rate(tmp_path, monkeypatch, shipped_display_defaults):
    window, _, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window, hz=120, fps=24)
        assert window.picture_values()['motion'] == 'Auto · …'
        # mpv has reported deinterlacing. Its first filtered frame confirms the same answer.
        window._event({'event': 'property-change', 'name': 'deinterlace-active', 'data': True})
        QTest.qWait(1)
        assert not window.motion_running
        window._frame_deinterlace(window._file_serial, True)   # 48 pictures a second on 120 Hz
        QTest.qWait(1)
        assert window.motion_running and '48 fps' in window.motion_default_line()
    finally:
        window.close()


def test_browser_auto_gives_off_for_an_unknown_or_estimated_rate(tmp_path, monkeypatch, shipped_display_defaults):
    window, _, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window, hz=60, fps=None)
        window._frame_deinterlace(window._file_serial, False)
        QTest.qWait(1)
        assert window.picture_values()['motion'] == 'Auto · off'
        assert "the video's frame rate is unknown or variable" in window.motion_default_line()
        window.fps_request = 101
        window._event({'request_id': 101, 'error': 'success', 'data': 24.0})
        QTest.qWait(1)
        assert window.picture_rate().estimated and window.picture_rate().fps == 24
        assert not window.motion_running and "the video's frame rate is unknown or variable" in window.motion_default_line()
    finally:
        window.close()


def confirm_slow_at_60(window):
    too_slow(window)
    counting(window)
    for _ in range(window.MOTION_CHECK_POLLS):
        poll(window, 60, late=False)
    assert not window.motion_running and window.picture_values()['motion'] == 'Auto · Off · too slow on this GPU'


def test_browser_auto_retries_after_the_display_rate_changes(tmp_path, monkeypatch, shipped_display_defaults):
    window, _, _ = youtube_player(tmp_path, monkeypatch)
    try:
        playing(window, hz=60, fps=24)
        window._frame_deinterlace(window._file_serial, False)
        QTest.qWait(1)
        confirm_slow_at_60(window)
        for hz, expected in ((120, 'Auto · off'), (60, 'Auto · Remove judder')):
            window._event({'event': 'property-change', 'name': 'display-fps', 'data': hz})
            QTest.qWait(1)
            assert window.picture_values()['motion'] == expected
        assert window.motion_running
    finally:
        window.close()
