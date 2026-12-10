# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The local player's control channel (local_control, docs/dev/control.md): menu rows read and set
through the player's own menu (a greyed row stays greyed and says why), changes refused while
something owns the window, the switch, and the pipe's rule (this user, this session)."""
import json
import os
import threading
import time
import uuid

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from luxacris import local_control, local_instance, local_pipes, ytdlp
from luxacris.local_control import Control
from luxacris.local_instance import CONTROL_OFF, LocalInstance
from luxacris.local_pipes import PipeRefused
from luxacris.offscreen import park
from test_local_player import load, make_window, media, no_display_probe, qapp  # noqa: F401
from test_local_pipes import Squatter, unique


@pytest.fixture
def playing(tmp_path, monkeypatch, media):
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    load(window, fake, files['Ep 1.mkv'])
    yield window, fake, Control(window), files
    window.close()


def row(answer, title):
    return next(r for r in answer['rows'] if r['title'] == title)


def test_the_switch_is_the_argument_or_the_environment(monkeypatch):
    assert not local_control.switched_on(False, {})
    assert local_control.switched_on(True, {})
    assert local_control.switched_on(False, {'LUXACRIS_CONTROL': '1'})
    assert not local_control.switched_on(False, {'LUXACRIS_CONTROL': 'yes'})
    from luxacris.local_app import parse_arguments
    args = parse_arguments(['--control', '--tour', 'eye.json', 'a.mkv'])
    assert args.control and args.tour == 'eye.json' and args.paths == ['a.mkv']
    assert not parse_arguments([]).control


def test_a_page_reads_as_the_menu_draws_it(playing):
    window, _fake, control, _files = playing
    post = control.handle({'cmd': 'menu', 'page': 'post'})
    assert post['ok'] and post['title'] == 'Post-processing'
    debanding = row(post, 'Debanding')
    assert debanding['kind'] == 'switch' and debanding['on'] == window.deband.isChecked()
    assert debanding['options'] == 'deband'
    motion = row(post, 'Motion')          # a switch, its modes on its page
    assert motion['kind'] == 'switch' and motion['on'] == (window.motion.currentText() != 'Off')
    assert motion['options'] == 'motion'
    pages = control.handle({'cmd': 'pages'})
    assert {'page': 'post', 'title': 'Post-processing', 'parent': None} in pages['pages']
    assert pages['blocks'][:2] == ['audio', 'subtitles']
    # One page at a time: a read of every page draws them all (seconds), longer than a client waits.
    assert control.handle({'cmd': 'menu'}) == {
        'ok': False, 'error': '"page" names the page to read (the command "pages" lists them)'}
    assert control.handle({'cmd': 'menu', 'page': 'nowhere'}) == {
        'ok': False, 'error': "no menu page 'nowhere' (the command \"pages\" lists them)"}


def test_a_set_is_the_menus_click_and_answers_with_the_row_drawn_after(playing):
    window, _fake, control, _files = playing
    before = window.deband.isChecked()
    answer = control.handle({'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': not before})
    assert answer['ok'] and answer['clicked'], answer
    assert window.deband.isChecked() is (not before)
    assert answer['row']['on'] is (not before)
    again = control.handle({'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': not before})
    assert again['ok'] and not again['clicked']          # already so: nothing clicked
    # A link row sets a choice on the page it opens, by that page's own row.
    strength = control.handle({'cmd': 'menu', 'page': 'deband'})
    choice = next(r for r in strength['rows'] if r['kind'] == 'choice' and not r['marked'])
    picked = control.handle({'cmd': 'set', 'page': 'deband', 'row': choice['title']})
    assert picked['ok'] and picked['row']['marked'], picked
    assert not control.handle({'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': 'on'})['ok']
    assert 'no row' in control.handle({'cmd': 'set', 'page': 'post', 'row': 'Nothing'})['error']


def test_a_greyed_row_is_refused_with_the_reason_it_shows(playing):
    window, _fake, control, _files = playing
    on = control.handle({'cmd': 'set', 'page': 'audio', 'row': 'Encode to Dolby Digital', 'value': True})
    assert on['ok'] and on['row']['on'], on
    exclusive = row(control.handle({'cmd': 'menu', 'page': 'audio'}), 'Exclusive mode')
    assert exclusive['enabled'] is False and exclusive['on'] is True
    assert exclusive['reason'].startswith('Required by the Dolby Digital encoding')
    refused = control.handle({'cmd': 'set', 'page': 'audio', 'row': 'Exclusive mode', 'value': False})
    assert refused == {'ok': False, 'error': 'Exclusive mode is greyed: ' + exclusive['reason']}
    assert window.audio_setup().exclusive_mode            # greyed stays greyed: nothing changed
    assert row(control.handle({'cmd': 'menu', 'page': 'audio'}), 'Exclusive mode')['on'] is True


def feature(window, method):
    return next(f for f in window.features if hasattr(f, method))


def refused_unclicked(control, page, title, opens):
    found = row(control.handle({'cmd': 'menu', 'page': page}), title)
    assert found['opens'] == opens and found['enabled'], found
    answer = control.handle({'cmd': 'set', 'page': page, 'row': title})
    assert answer == {'ok': False, 'error': f'{title} {opens}, {local_control.NOT_DONE}'}


def test_rows_that_open_a_dialog_another_program_or_the_network_are_never_clicked(playing, monkeypatch):
    window, _fake, control, _files = playing
    from luxacris import deno_runtime, release_check, ytdlp
    clicked = []
    downloads = feature(window, 'download_deno')
    view = feature(window, 'open_screenshot_folder')
    monkeypatch.setattr(downloads, 'edit_extra', lambda *_: clicked.append('extra arguments'))
    monkeypatch.setattr(downloads, 'download_deno', lambda *_: clicked.append('deno'))
    monkeypatch.setattr(view, 'open_screenshot_folder', lambda *_: clicked.append('explorer'))
    monkeypatch.setattr(release_check, 'open_page', lambda *_: clicked.append('browser'))
    monkeypatch.setattr(window, 'open_subtitle', lambda *_: clicked.append('subtitles'))
    # A newer release is known, and the Deno the player downloaded is older than the one it pins.
    monkeypatch.setattr(release_check, 'off_reason', lambda **_: '')
    monkeypatch.setattr(release_check, 'enabled', lambda *_: True)
    monkeypatch.setattr(release_check, 'newer', lambda *_: ('v99.0', 'https://example.invalid/release'))
    monkeypatch.setattr(ytdlp, 'installed', lambda: True)
    monkeypatch.setattr(ytdlp, 'deno', lambda: ytdlp.Copy('deno', r'C:\nowhere\deno.exe', 'downloaded', '0.1'))
    monkeypatch.setattr(deno_runtime, 'update_due', lambda: True)
    refused_unclicked(control, 'addresses', 'Extra arguments', 'opens a dialog')        # QInputDialog
    refused_unclicked(control, 'screenshots', 'Open', 'opens Explorer')
    refused_unclicked(control, 'versions', 'Download', 'opens the web browser')
    refused_unclicked(control, 'ytdlp', 'Update Deno', 'starts a download')
    refused_unclicked(control, 'ytdlp', 'Check for updates', 'reaches the network')
    loads = next(r['title'] for r in control.handle({'cmd': 'menu', 'page': 'subtitles'})['rows']
                 if r['title'].startswith('Load subtitles'))
    refused_unclicked(control, 'subtitles', loads, 'opens a dialog')
    assert clicked == []
    # A switch whose options are a window: the switch is set, its options are no page of the menu.
    rescale = row(control.handle({'cmd': 'menu', 'page': 'post'}), 'Rescale')
    assert rescale['options_opens'] == 'opens a window' and 'options' not in rescale
    pipeline = control.handle({'cmd': 'set', 'page': 'pipeline', 'row': 'Auto'})
    assert pipeline == {'ok': False, 'error': "the page 'pipeline' is not open to the user now: the page 'post' "
                                              "has no row to 'pipeline' now"}
    shaders = control.handle({'cmd': 'set', 'page': 'shaders', 'row': 'Auto'})
    assert shaders == {'ok': False, 'error': "the page 'shaders' is not open to the user now: Your shaders on the "
                                             "page 'post': it opens a window, not this page"}


def test_your_own_copy_asks_for_its_file_until_one_is_there(playing, tmp_path, monkeypatch):
    window, _fake, control, _files = playing
    copies = feature(window, 'choose_own')
    asked = []
    monkeypatch.setattr(copies, 'ask_file', lambda: asked.append('file dialog') or '')
    ytdlp.choose(copies.source, '')                         # none chosen: picking it asks for the file
    refused_unclicked(control, 'ytdlp', 'Your own copy', 'opens a dialog')
    ytdlp.choose(copies.source, str(tmp_path / 'gone' / 'yt-dlp.exe'))     # the chosen one is gone: the same
    refused_unclicked(control, 'ytdlp', 'Your own copy', 'opens a dialog')
    assert asked == [] and copies.source != 'own'
    own = tmp_path / 'yt-dlp.exe'
    own.write_bytes(b'MZ')
    ytdlp.choose(copies.source, str(own))                   # a copy that is there: a plain choice
    assert 'opens' not in row(control.handle({'cmd': 'menu', 'page': 'ytdlp'}), 'Your own copy')
    answer = control.handle({'cmd': 'set', 'page': 'ytdlp', 'row': 'Your own copy'})
    assert answer['ok'] and answer['row']['marked'], answer
    assert copies.source == 'own' and asked == []


def test_a_page_the_user_cannot_reach_now_is_not_set(playing):
    _window, _fake, control, _files = playing
    # The browser player's Quality page, and More languages while the video has none.
    assert control.handle({'cmd': 'set', 'page': 'quality', 'row': 'Auto'}) == {
        'ok': False, 'error': "the page 'quality' is not open to the user now: no row of the menu leads to the "
                              "page 'quality'"}
    more = control.handle({'cmd': 'set', 'page': 'subtitle_more', 'row': 'German'})
    assert more == {'ok': False, 'error': "the page 'subtitle_more' is not open to the user now: the page "
                                          "'subtitles' has no row to 'subtitle_more' now"}
    # Motion's rate shows only while Partial or Smooth is ticked (on, or kept while off); here Motion is off
    # with Remove judder kept: no slider on the page, a set is refused.
    motion_page = control.handle({'cmd': 'menu', 'page': 'motion'})
    assert 'unreachable' not in motion_page and not [r for r in motion_page['rows'] if r['kind'] == 'slider']
    assert not control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '60 fps'})['ok']


def test_a_step_slider_is_read_with_its_steps_and_set_by_a_step(playing):
    window, fake, control, _files = playing
    window.display_fps, window.video_fps = 120.0, 23.976
    window.motion_display_hz = lambda: 120.0
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'nv12', 'gamma': 'bt.1886', 'primaries': 'bt.709',
                           'colormatrix': 'bt.709'}
    window.set_picture({'motion': 'Smooth'})
    page = control.handle({'cmd': 'menu', 'page': 'motion'})
    slider = next(r for r in page['rows'] if r['kind'] == 'slider')
    assert slider == {'title': 'Pictures per second', 'kind': 'slider', 'value': slider['value'], 'enabled': True,
                      'steps': [{'title': '40 fps · 1.7×', 'label': '40', 'marked': False, 'enabled': True},
                                {'title': '60 fps · 2.5×', 'label': '60', 'marked': False, 'enabled': True},
                                {'title': '120 fps · 5×', 'label': '120', 'marked': True, 'enabled': True}]}
    bad = control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '50 fps'})
    assert not bad['ok'] and bad['error'].startswith('Pictures per second is a slider: "value" is one of its steps')
    done = control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '60 fps · 2.5×'})
    assert done['ok'] and done['clicked'] and float(window.settings.value('motionRate')) == 60.0
    assert [s['title'] for s in done['row']['steps'] if s['marked']] == ['60 fps · 2.5×']
    again = control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '60 fps · 2.5×'})
    assert again['ok'] and not again['clicked']
    by_label = control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '120'})
    assert by_label['ok'] and by_label['clicked'] and float(window.settings.value('motionRate')) == 120.0
    assert [s['title'] for s in by_label['row']['steps'] if s['marked']] == ['120 fps · 5×']
    unknown = control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '50'})
    assert not unknown['ok'] and "or its label ('40', '60', '120')" in unknown['error']


def test_a_slider_step_set_by_its_label_holds_when_the_speed_changes_its_title(playing):
    # the title carries the ratio to the video's rate, which the playback speed changes; the label does not
    window, fake, control, _files = playing
    window.display_fps, window.video_fps = 120.0, 23.976
    window.motion_display_hz = lambda: 120.0
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'nv12', 'gamma': 'bt.1886', 'primaries': 'bt.709',
                           'colormatrix': 'bt.709'}
    window.set_picture({'motion': 'Smooth'})
    window.speed.value = lambda: 2.5
    page = control.handle({'cmd': 'menu', 'page': 'motion'})
    slider = next(r for r in page['rows'] if r['kind'] == 'slider')
    assert [(s['title'], s['label']) for s in slider['steps']] == [('120 fps · 2×', '120')]
    old = control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '120 fps · 5×'})
    assert not old['ok']
    done = control.handle({'cmd': 'set', 'page': 'motion', 'row': 'Pictures per second', 'value': '120'})
    assert done['ok'] and [s['title'] for s in done['row']['steps'] if s['marked']] == ['120 fps · 2×']

def test_changes_are_refused_while_a_modal_window_or_the_preparation_screen_owns_the_player(playing, monkeypatch):
    window, fake, control, _files = playing
    dialog = QDialog(window)
    dialog.setWindowTitle('Keyboard shortcuts')
    dialog.setModal(True)
    park(dialog)
    dialog.show()
    try:
        assert control.busy() == 'a window owns the player (Keyboard shortcuts)'
        before = window.deband.isChecked()
        answer = control.handle({'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': not before})
        assert answer == {'ok': False, 'error': 'a window owns the player (Keyboard shortcuts)'}
        assert window.deband.isChecked() is before
        fake.clear()
        for command in ({'cmd': 'seek', 'time': 30}, {'cmd': 'pause'}, {'cmd': 'compare'},
                        {'cmd': 'speed', 'value': 2}, {'cmd': 'window', 'size': 0.5}):
            assert not control.handle(command)['ok']
        assert not fake.calls                                 # nothing reached mpv
        assert control.handle({'cmd': 'state'})['busy']      # reading still answers
    finally:
        dialog.close()
    monkeypatch.setattr(type(window), 'video_covered', property(lambda self: True))
    answer = control.handle({'cmd': 'seek', 'time': 30})
    assert answer == {'ok': False, 'error': 'the preparation screen owns the window (preparing for this GPU)'}


def test_seek_pause_play_compare_and_state_take_the_players_own_paths(playing):
    window, fake, control, files = playing
    fake.clear()
    assert control.handle({'cmd': 'seek', 'time': '1:30'}) == {'ok': True, 'seeking': 90.0}
    assert ('seek', 90.0, 'absolute+exact') in fake.calls
    assert not control.handle({'cmd': 'seek', 'time': 5000})['ok']      # after the end
    assert not control.handle({'cmd': 'seek', 'time': 'soon'})['ok']
    assert control.handle({'cmd': 'pause'})['ok']
    assert ('set_property', 'pause', True) in fake.calls
    on = control.handle({'cmd': 'compare', 'on': True})
    assert on == {'ok': True, 'compare': True} and window.compare.isChecked()
    assert control.handle({'cmd': 'compare', 'on': True}) == {'ok': True, 'compare': True}
    assert control.handle({'cmd': 'compare'}) == {'ok': True, 'compare': False}
    state = control.handle({'cmd': 'state'})
    assert state['ok'] and state['file'] == str(files['Ep 1.mkv']) and state['duration'] == 1000.0
    assert state['motion']['row']['title'] == 'Motion' and state['refresh_rate']['title'] == 'Refresh rate'
    assert set(state) >= {'renderer', 'display_rate', 'fit', 'time', 'paused', 'compare'}
    assert state['error'] == '' and state['busy'] == ''
    assert control.handle({'cmd': 'open', 'path': str(files['Ep 2.mkv']), 'time': 30}) == {
        'ok': True, 'opening': str(files['Ep 2.mkv'])}
    assert control.handle({'cmd': 'open'}) == {'ok': False, 'error': '"path" names a file: it is blank'}
    assert control.handle({'cmd': 'mpv', 'args': ['quit']})['error'] == "unknown command 'mpv'"


def test_speed_and_the_window_size_are_set_as_the_user_sets_them(playing, monkeypatch):
    window, _fake, control, _files = playing
    assert control.handle({'cmd': 'speed', 'value': 2.5}) == {'ok': True, 'speed': 2.5}
    assert window.speed.value() == 2.5 and control.handle({'cmd': 'state'})['speed'] == 2.5
    assert control.handle({'cmd': 'speed', 'value': 5}) == {
        'ok': False, 'error': '5 is outside Playback speed (0.25 to 4)'}
    assert not control.handle({'cmd': 'speed', 'value': '2'})['ok']
    assert not control.handle({'cmd': 'speed', 'value': True})['ok']
    assert window.speed.value() == 2.5
    moves, maximized, normal = [], [], []
    monkeypatch.setattr(window, 'move', lambda *place: moves.append(place))     # the test window stays off-screen
    monkeypatch.setattr(window, 'showMaximized', lambda: maximized.append(True))
    monkeypatch.setattr(window, 'showNormal', lambda: normal.append(True))
    area = window.screen().availableGeometry()
    frame = window.frameGeometry()
    extra_w, extra_h = frame.width() - window.width(), frame.height() - window.height()
    low = window.minimumSize()
    for size in (1, 0.5, 0.25):
        answer = control.handle({'cmd': 'window', 'size': size})
        assert answer['ok'] and answer['window'] == control.handle({'cmd': 'state'})['window']
        # that fraction of the screen, frame included, or the window's minimum size
        assert window.width() == max(round(area.width() * size) - extra_w, low.width())
        assert window.height() == max(round(area.height() * size) - extra_h, low.height())
        x, y = moves[-1]                              # the whole frame brought onto its screen
        assert area.x() <= x and x + window.width() + extra_w <= area.x() + area.width()
        assert area.y() <= y and y + window.height() + extra_h <= area.y() + area.height()
    assert control.handle({'cmd': 'window', 'size': 'maximized'})['ok'] and maximized == [True]
    monkeypatch.setattr(window, 'isMaximized', lambda: True)
    assert control.handle({'cmd': 'window', 'size': 0.5})['ok'] and normal == [True]    # out of maximized first
    for size in (0.1, 2, 'big', None, True):
        assert control.handle({'cmd': 'window', 'size': size})['error'] == (
            '"size" is "maximized" or a fraction of the screen from 0.25 to 1')
    monkeypatch.setattr(window, 'isFullScreen', lambda: True)
    assert control.handle({'cmd': 'window', 'size': 1}) == {'ok': False, 'error': 'the player is in full screen'}
    assert control.handle({'cmd': 'state'})['subtitles'] == window.subtitle_value()


def test_reads_and_sets_leave_the_users_open_sheet_as_it_is(playing, monkeypatch):
    window, _fake, control, _files = playing
    menu = window.settings_menu
    park(menu)
    menu.open_block('audio')
    try:
        menu.focus_row(1)
        focus = menu._focused_title()
        body = menu.body
        for command in ({'cmd': 'menu', 'page': 'post'}, {'cmd': 'state'}, {'cmd': 'pages'}):
            assert control.handle(command)['ok']
        assert menu.page == 'audio' and menu.body is body          # not drawn again: focus and scroll stay
        assert menu._focused_title() == focus
        # A set draws the user's page again for the values it changed, on the row it had in focus.
        before = window.deband.isChecked()
        assert control.handle({'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': not before})['ok']
        assert menu.page == 'audio' and menu.body is not body and menu._focused_title() == focus
        # While a value is typed in it (Playback speed), not even then.
        body = menu.body
        monkeypatch.setattr(menu, 'editing', lambda: True)
        assert control.handle({'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': before})['ok']
        assert menu.body is body and window.deband.isChecked() is before
    finally:
        menu.hide()


def test_open_takes_a_full_path_on_this_pc_and_a_time_takes_no_negative_part(playing):
    window, _fake, control, _files = playing
    cases = {'': 'it is blank', '   ': 'it is blank',
             'clips/a.mkv': 'is not a full path', 'C:a.mkv': 'is not a full path', '\\clips\\a.mkv': 'is not a full path',
             '\\\\server\\share\\a.mkv': 'is a network or device path', '//server/share/a.mkv': 'network or device',
             '\\\\?\\UNC\\server\\share\\a.mkv': 'network or device', '\\\\.\\pipe\\x': 'network or device',
             'https://example.invalid/a.mkv': 'is a web address'}
    for path, why in cases.items():
        answer = control.handle({'cmd': 'open', 'path': path})
        assert not answer['ok'] and why in answer['error'], (path, answer)
    assert window.opening() is None                     # nothing was opened
    remote = local_control.path_problem('Z:\\clips\\a.mkv', drive_type=local_control.DRIVE_REMOTE)
    assert remote == 'Z:\\clips\\a.mkv is on a network drive: the control channel opens files on this PC only'
    assert local_control.path_problem('\\\\?\\C:\\clips\\a.mkv', drive_type=3) == ''
    for time_text in ('1:-30', '-5', '-0:10'):
        with pytest.raises(local_control.Refused, match='a time is not negative'):
            local_control.seconds_of(time_text)
    assert local_control.seconds_of('1:02:03') == 3723.0


def test_the_control_line_says_when_this_window_does_not_serve_the_pipe():
    from types import SimpleNamespace
    from luxacris.local_app import control_refusal
    listening = SimpleNamespace(isListening=lambda: True)
    assert control_refusal(SimpleNamespace(server=listening, refusal='')) == ''
    held = SimpleNamespace(server=None, refusal=local_pipes.HELD_BY['own'])
    assert control_refusal(held) == 'another window of this player serves it'
    assert control_refusal(SimpleNamespace(server=None, refusal='')) == 'this window does not serve the pipe'

# ------------------------------------------------------------ the pipe
def ask(name, line, timeout=5.0, check=True):
    """Send ``line`` from another thread (the server answers on this one) and return the reply."""
    out = {}

    def client():
        # A plain Win32 client (no Qt in this thread): the pipe as a file.
        import msvcrt
        with open(local_pipes.PIPE_PREFIX + name, 'r+b', buffering=0) as pipe:
            if check:
                problem = local_pipes.handle_problem(msvcrt.get_osfhandle(pipe.fileno()))
                if problem:
                    out['error'] = problem
                    return
            pipe.write(line)
            data = bytearray()
            while b'\n' not in data:
                part = pipe.read(65536)
                if not part:
                    break
                data += part
            out['reply'] = bytes(data)

    thread = threading.Thread(target=client, daemon=True)
    thread.start()
    deadline = time.monotonic() + timeout + 1
    while thread.is_alive() and time.monotonic() < deadline:
        QTest.qWait(10)
    thread.join(1)
    assert not thread.is_alive()
    return out


def control_line(command):
    return (json.dumps({'id': uuid.uuid4().hex, 'control': command}) + '\n').encode()


@pytest.fixture
def served(playing):
    window, _fake, control, _files = playing
    instance = LocalInstance(name=unique('local'))
    assert instance.listen(), instance.refusal
    opened = []
    instance.opened.connect(opened.append)
    yield instance, control, opened
    instance.close()


@pytest.mark.skipif(os.name != 'nt', reason='Windows named pipes')
def test_the_channel_answers_on_the_hand_off_pipe_only_with_the_switch(served):
    instance, control, opened = served
    off = ask(instance.name, control_line({'cmd': 'state'}))
    assert json.loads(off['reply']) == {'ok': False, 'error': CONTROL_OFF}
    instance.control = control.handle
    two = control_line({'cmd': 'state'}) + control_line({'cmd': 'menu', 'page': 'post'})
    out = ask(instance.name, two)
    first = json.loads(out['reply'].split(b'\n', 1)[0])
    assert first['ok'] and first['duration'] == 1000.0
    # The hand-off itself is unchanged on the same pipe.
    hand_off = ask(instance.name, local_instance.payload(['C:/a.mkv'], 'x1'))
    assert hand_off['reply'] == local_instance.ACK and opened == [['C:/a.mkv']]


@pytest.mark.skipif(os.name != 'nt', reason='Windows named pipes')
def test_the_client_of_another_process_gets_the_players_answer(served, tmp_path):
    """local_control.request as the AI tools use it: another process, this user, this session."""
    import subprocess
    import sys
    instance, control, _opened = served
    instance.control = control.handle
    code = ('import json, sys; from luxacris import local_control; '
            'answer = local_control.request({"cmd": "menu", "page": "post"}, name=sys.argv[1]); '
            'open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(answer))')
    # Its answer goes to a file: a pipe's few KB would hold the child at its exit.
    process = subprocess.Popen([sys.executable, '-c', code, instance.name, str(tmp_path / 'answer.json')],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    deadline = time.monotonic() + 60
    while process.poll() is None and time.monotonic() < deadline:
        QTest.qWait(20)
    _out, err = process.communicate(timeout=5)
    assert process.returncode == 0, err.decode(errors='replace')
    answer = json.loads((tmp_path / 'answer.json').read_text(encoding='utf-8'))
    assert answer['ok'] and answer['page'] == 'post' and row(answer, 'Debanding')['kind'] == 'switch'


@pytest.mark.skipif(os.name != 'nt', reason='Windows named pipes')
def test_a_client_in_another_session_is_refused(served, monkeypatch):
    instance, control, _opened = served
    instance.control = control.handle
    sid, session = local_pipes.identity()
    monkeypatch.setattr(local_pipes, 'identity', lambda: (sid, session + 1))
    out = ask(instance.name, control_line({'cmd': 'state'}), check=False)
    answer = json.loads(out['reply'])
    assert answer == {'ok': False, 'error': 'the control channel answers only this user in this Windows '
                                            'session: it comes from another Windows session'}
    monkeypatch.setattr(local_pipes, 'identity', lambda: ('S-1-5-21-1-2-3-1001', session))
    answer = json.loads(ask(instance.name, control_line({'cmd': 'state'}), check=False)['reply'])
    assert answer['error'].endswith('another account sent it')


@pytest.mark.skipif(os.name != 'nt', reason='Windows named pipes')
def test_a_client_on_another_computer_is_refused(served, monkeypatch):
    import ctypes
    from ctypes import wintypes
    instance, control, _opened = served
    instance.control = control.handle
    # This computer's own client: Windows answers ERROR_PIPE_LOCAL (the channel answers it).
    assert json.loads(ask(instance.name, control_line({'cmd': 'pages'}))['reply'])['ok']

    class Kernel:
        """GetNamedPipeClientComputerNameW of a client on another computer, or of a local one."""

        def __init__(self, computer):
            self.computer = computer

        def GetNamedPipeClientComputerNameW(self, _handle, buffer, _size):
            if self.computer:
                buffer.value = self.computer
                return 1
            ctypes.set_last_error(local_pipes.ERROR_PIPE_LOCAL)
            return 0

    class Socket:
        def socketDescriptor(self):
            return 1234

    assert local_pipes._computer_problem(ctypes, wintypes, Kernel(''), 1234) == ''
    with monkeypatch.context() as patch:
        patch.setattr(local_pipes, '_api', lambda: (ctypes, wintypes, Kernel('OTHER-PC'), None))
        assert local_pipes.client_problem(Socket()) == 'it comes from another computer (OTHER-PC)'


@pytest.mark.skipif(os.name != 'nt', reason='Windows named pipes')
def test_the_client_sends_nothing_to_a_pipe_of_another_account(another_account):
    qapp()
    name = unique('local')
    squatter = Squatter(name)
    try:
        with pytest.raises(PipeRefused, match='another account owns it'):
            local_control.request({'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': False},
                                  name=name, timeout=1000)
        assert squatter.drain() == b''
    finally:
        squatter.close()
    with pytest.raises(ConnectionError, match='not running'):
        local_control.request({'cmd': 'state'}, name=unique('local'), timeout=200)


@pytest.fixture
def another_account(monkeypatch):
    sid, session = local_pipes.identity()
    monkeypatch.setattr(local_pipes, 'identity', lambda: ('S-1-5-21-1000000000-1000000000-1000000000-1001', session))


def test_the_state_says_motions_auto_as_the_menu_does(tmp_path, monkeypatch, media, shipped_display_defaults):
    """The remote's state carries Motion's row and page lines as the menu draws them: Auto, its level, and why."""
    from luxacris import local_refresh
    from test_refresh_rate import FakeModes, motion_running_at, pictures
    monkeypatch.setattr(local_refresh, 'SYSTEM', FakeModes(rates=(60,)))
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        pictures(window, fake, 23.976)
        QTest.qWait(1)
        motion_running_at(window, 60.0)
        state = Control(window).handle({'cmd': 'state'})['motion']
        assert state['row'] == {'title': 'Motion', 'value': 'Auto · Remove judder', 'checked': True}
        assert window.motion_default_line() in state['status']
        assert window.motion_default_line().startswith('Auto gives Remove judder here: this display has no mode at')
    finally:
        window.close()
