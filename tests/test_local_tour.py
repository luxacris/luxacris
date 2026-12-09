# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The tour runner (local_tour, docs/dev/control.md): a card on the player, moved on by the viewer
alone (Next, Back, by key too), Flip before/after, and every answer in the results file."""
import json
import os
from pathlib import Path
import threading
import time

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFont, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from luxacris import local_control, local_refresh, local_tour, local_view, picture_status
from luxacris.local_tour import TourError, load_tour, results_path
from test_local_player import (AUDIO, listed, load, loadfile, make_window, media,  # noqa: F401
                               no_display_probe, qapp)
from test_local_view import screenshot_folder

K = Qt.Key
# The player's own manifest read (a thread per read): the routine tests read at once (conftest's keep_manifests_local),
# which a test of the read's wait puts back. Taken when this module is imported, before any test's patch.
from luxacris import manifests  # noqa: E402
READ_ASYNC = manifests.read_async


def write_tour(folder, steps, title='Eye check'):
    path = folder / 'eye check.json'
    path.write_text(json.dumps({'title': title, 'steps': steps}), encoding='utf-8')
    return path


STEPS = [
    {'title': 'Banding in the sky', 'look_for': 'smooth steps in the sky at the top',
     'actions': [{'cmd': 'open', 'path': 'Show/Ep 1.mkv'}, {'cmd': 'seek', 'time': 60},
                 {'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': True}, {'cmd': 'pause'}]},
    {'title': 'Without Debanding', 'look_for': 'the steps come back',
     'actions': [{'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': False}]},
    {'look_for': 'a row the menu does not have is said on the card',
     'actions': [{'cmd': 'set', 'page': 'post', 'row': 'No such row', 'value': True}]},
]


def results(runner):
    assert runner.wait_saved()          # written off the GUI thread
    return json.loads(runner.results_file.read_text(encoding='utf-8'))


def shown(label):
    """A label's text as it reads: without the zero-width breaks a note wraps at."""
    return label.text().replace(local_tour.ZERO_WIDTH, '')


def key_press(widget, key, repeat=False):
    """A press as Windows sends it; with ``repeat``, one of a held key's repeats."""
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, '', repeat))


def settle(runner, timeout=10):
    """The tour's commands ran, and its results write ended with its outcome delivered: a write that
    ended later, during the test, would set the card's save problem and place the card again."""
    deadline = time.monotonic() + timeout
    while runner.running and time.monotonic() < deadline:
        QTest.qWait(20)
    assert not runner.running, runner.waiting
    assert runner.wait_saved(timeout)
    QApplication.processEvents()          # the write's saved(), queued from its thread


@pytest.fixture
def touring(tmp_path, monkeypatch, media):
    folder, files = media
    folder_for_shots = screenshot_folder(tmp_path, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch, settings={'screenshot/folder': str(folder_for_shots)})
    # A menu can name Pictures. Taking a shot or opening its folder both call mkdir, even when it exists.
    pictures, mkdir = local_view.pictures_folder(), Path.mkdir

    def checked_mkdir(path, *args, **kwargs):
        if path == pictures:
            pytest.fail('A tour screenshot reached Pictures')
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'mkdir', checked_mkdir)
    tour = write_tour(tmp_path, STEPS)
    runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
    runner.start()
    # The step's open waits for its file: it loads (the fake mpv's events), then the rest runs.
    QTest.qWait(50)
    assert runner.running and runner.waiting == 'waiting for the video to load'
    load(window, fake, files['Ep 1.mkv'], open=False)
    settle(runner)
    yield window, fake, runner, files
    runner.close()
    window.close()


@pytest.fixture
def slow_writes(monkeypatch):
    """Each results write takes 0.2 s, as under load. -> the writes done."""
    write, done = local_tour.atomic_file.write_text, []

    def slow(*args, **kwargs):
        time.sleep(0.2)
        write(*args, **kwargs)
        done.append(args[0])
    monkeypatch.setattr(local_tour.atomic_file, 'write_text', slow)
    return done


def test_the_tour_can_read_the_default_screenshot_folder(touring):
    _, _, runner, _ = touring
    page = runner.control.handle({'cmd': 'menu', 'page': 'screenshots'})
    default = next(row for row in page['rows'] if row['title'] == 'Default')
    assert default['value'] == str(local_view.pictures_folder())


def test_a_settled_tour_leaves_the_card_to_the_test(slow_writes, touring):
    """Once settled, the tour's own results write has ended: a save problem the test sets stays."""
    window, _fake, runner, _files = touring
    assert slow_writes, 'the tour wrote its results slowly before it settled'
    runner.save_problem = 'the answers could not be saved: Access is denied'
    time.sleep(0.5)                 # a write still running would end here (not in qWait: it keeps the GIL)
    QApplication.processEvents()    # and its outcome would arrive
    assert runner.save_problem == 'the answers could not be saved: Access is denied'


@pytest.mark.parametrize('ending', ['finished', 'window closed'])
def test_the_speed_and_window_a_tour_set_go_back_when_it_closes(tmp_path, monkeypatch, ending):
    window, _fake = make_window(tmp_path, monkeypatch)
    restored = []
    # the test window is never shown and stays off-screen: what would move or show it is recorded instead
    monkeypatch.setattr(window, 'move', lambda *place: None)
    monkeypatch.setattr(window, 'restoreGeometry', lambda geometry: restored.append(bytes(geometry)) or True)
    before_speed, before_size = window.speed.value(), window.size()
    tour = write_tour(tmp_path, [{'look_for': 'faster, smaller',
                                  'actions': [{'cmd': 'speed', 'value': 2}, {'cmd': 'window', 'size': 0.5},
                                              {'cmd': 'speed', 'value': 3}]},
                                 {'look_for': 'the end', 'actions': [{'cmd': 'window', 'size': 0.75}]}])
    runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
    runner.start()
    settle(runner)
    assert window.speed.value() == 3 and window.size() != before_size
    saved, _full = runner._put_back['window']          # taken before the first window action
    assert saved != window.saveGeometry()
    runner.next()
    settle(runner)
    if ending == 'finished':
        runner.next()
        runner.next()                                  # Close on the last card
    else:
        window.close()
    assert runner.closed
    assert window.speed.value() == before_speed and restored == [bytes(saved)]
    if ending == 'window closed':
        assert float(window.settings.value('speed')) == before_speed      # saved as it was before the tour
    window.close()


def test_a_tour_file_is_checked_and_its_opens_resolve_beside_it(tmp_path):
    tour = load_tour(write_tour(tmp_path, STEPS))
    assert tour['title'] == 'Eye check' and len(tour['steps']) == 3
    assert tour['steps'][0]['actions'][0]['path'] == str((tmp_path / 'Show' / 'Ep 1.mkv').resolve())
    assert results_path(tmp_path / 'eye check.json') == (tmp_path / 'eye check.results.json').resolve()
    assert results_path(tmp_path / 'eye check.json', tmp_path / 'out.json') == (tmp_path / 'out.json').resolve()
    for steps, why in (([], 'no "steps"'), ([{'actions': []}], 'no "look_for"'),
                       ([{'look_for': 'x', 'actions': [{'cmd': 'quit'}]}], 'not one of')):
        with pytest.raises(TourError, match=why):
            load_tour(write_tour(tmp_path, steps))


def test_the_steps_commands_run_through_the_channel_and_wait_for_the_viewer(touring):
    window, fake, runner, files = touring
    assert ('seek', 60.0, 'absolute+exact') in fake.calls
    assert ('set_property', 'pause', True) in fake.calls
    assert window.deband.isChecked()
    view = runner.view()
    assert view['caption'] == 'Eye check · Step 1 of 3' and view['look'] == 'Look for: smooth steps in the sky at the top'
    assert view['problems'] == '' and not view['can_back']
    assert runner.card.look.text() == view['look'] and runner.card.next.text() == 'Next (Enter)'
    QTest.qWait(300)
    assert runner.index == 0                               # nothing moves the tour on by itself
    first = results(runner)['steps'][0]
    assert first['visits'] == 1 and [a['ok'] for a in first['actions']] == [True] * 4
    assert first['actions'][2]['row']['on'] is True


def test_a_compare_key_of_ctrl_and_a_symbol_flips(touring, monkeypatch):
    """Compare rebound to Ctrl + the German "#", whose key types the control character 0x1C with Ctrl (Qt
    names it "\\"): the tour reads the key as the player's filter does, and flips."""
    from luxacris import local_features
    from luxacris.local_keys import parse
    window, fake, runner, files = touring
    monkeypatch.setattr(local_features, 'layout_char', lambda vk, shift=False: '#' if (vk, shift) == (0xBF, False)
                        else '')
    window.keymap.assign('compare', parse('Ctrl+#'))
    QApplication.sendEvent(window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backslash,
                                             Qt.KeyboardModifier.ControlModifier, 0, 0xBF, 0, '\x1c'))
    assert window.compare.isChecked() and runner.card.showing.text() == 'Showing the original'


def test_next_back_flip_and_answers_by_key_are_recorded(touring):
    window, fake, runner, files = touring
    QTest.keyClick(window, K.Key_O)                        # OK
    assert results(runner)['steps'][0]['answer'] == 'ok'
    assert runner.card.answer.text() == 'Your answer: OK'
    QTest.keyClick(window, K.Key_B)                        # Flip: the player's Compare key
    assert window.compare.isChecked() and runner.card.showing.text() == 'Showing the original'
    QTest.keyClick(window, K.Key_B)
    assert not window.compare.isChecked()
    QTest.keyClick(window, K.Key_Return)                   # Next
    settle(runner)
    assert runner.index == 1 and not window.deband.isChecked()
    QTest.keyClick(window, K.Key_P)                        # Problem, with a note typed at the window
    QTest.keyClicks(window, 'steps lefT')
    QTest.keyClick(window, K.Key_Backspace)                # the note's Backspace, not Back
    QTest.keyClicks(window, 't')
    assert runner.note_text == 'steps left' and 'Note: steps left' in shown(runner.card.note)
    assert runner.index == 1
    QTest.keyClick(window, K.Key_Return)                   # keeps the note; does not move on
    second = results(runner)['steps'][1]
    assert (second['answer'], second['note'], second['compare']) == ('problem', 'steps left', False)
    assert runner.index == 1
    QTest.keyClick(window, K.Key_Backspace)                # Back: step 1 again, its commands again
    settle(runner)
    assert runner.index == 0 and window.deband.isChecked()
    saved = results(runner)
    assert saved['steps'][0]['visits'] == 2 and saved['steps'][0]['answer'] == 'ok'
    QTest.keyClick(window, K.Key_Return)
    settle(runner)
    QTest.keyClick(window, K.Key_Return)
    settle(runner)
    third = results(runner)['steps'][2]
    assert runner.index == 2 and third['actions'][0]['ok'] is False
    assert "no row 'No such row'" in runner.view()['problems']
    assert runner.card.next.text() == 'Finish (Enter)'
    QTest.keyClick(window, K.Key_Return)                   # Finish
    final = results(runner)
    assert final['finished'] and runner.view()['title'] == 'Tour finished'
    assert runner.view()['look'] == f'2 of 3 steps answered. The answers are in {runner.results_file.name}.'


@pytest.mark.parametrize('reloading', [False, True])
def test_back_to_an_open_with_a_time_seeks_the_file_that_plays(tmp_path, monkeypatch, media, reloading):
    """Back onto a step that opened the file that plays, from a time, then paused: a seek on it, no reopen
    (the reopen's load would start it playing after the pause), and the pause holds."""
    folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    steps = [{'look_for': 'paused at a minute',
              'actions': [{'cmd': 'open', 'path': 'Show/Ep 1.mkv', 'time': 60}, {'cmd': 'pause'}]},
             {'look_for': 'the same frame, Debanding off',
              'actions': [{'cmd': 'set', 'page': 'post', 'row': 'Debanding', 'value': False}]}]
    tour = write_tour(tmp_path, steps)
    runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
    try:
        runner.start()
        QTest.qWait(50)
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        runner.next()
        settle(runner)
        if reloading:
            window.open_source(resume=True)   # the same file has reloaded but its new track list is still due
            window._event({'event': 'start-file'})
            window._event({'event': 'file-loaded'})
        loads, seeks = len(fake.named('loadfile')), len(fake.named('seek'))
        runner.back()
        if reloading:
            assert len(fake.named('loadfile')) == loads
            window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        settle(runner)
        assert len(fake.named('loadfile')) == loads                  # not opened again
        assert fake.named('seek')[seeks:] == [('seek', 60.0, 'absolute+exact')]
        assert dict(fake.sets()).get('pause') is True and window.loading is False
        assert all(entry['ok'] for entry in results(runner)['steps'][0]['actions'])
    finally:
        runner.close()
        window.close()


def test_back_while_the_next_file_is_still_looked_at_opens_the_step_file_again(tmp_path, monkeypatch, media):
    """Back before the next step's file was looked at (the earlier file still plays): a seek would leave that
    open to load over it, so the step's file is opened again, which replaces the open being looked at."""
    from luxacris import local_open
    folder, files = media
    held, find = threading.Event(), local_open.find
    def slow(request, library):
        if Path(request.path).name == 'Ep 2.mkv':
            held.wait(10)
        return find(request, library)
    monkeypatch.setattr(local_open, 'find', slow)
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)        # the open is looked at off the GUI thread
    window, fake = make_window(tmp_path, monkeypatch)
    def looked_at():
        deadline = time.monotonic() + 5
        while window.opening() is not None and time.monotonic() < deadline:
            QTest.qWait(5)
    steps = [{'look_for': 'paused at a minute',
              'actions': [{'cmd': 'open', 'path': 'Show/Ep 1.mkv', 'time': 60}, {'cmd': 'pause'}]},
             {'look_for': 'the next file', 'actions': [{'cmd': 'open', 'path': 'Show/Ep 2.mkv'}]}]
    tour = write_tour(tmp_path, steps)
    runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
    try:
        runner.start()
        looked_at()
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        runner.next()
        QTest.qWait(50)
        assert window.opening() is not None and window.local_path == str(files['Ep 1.mkv'])
        seeks = len(fake.named('seek'))
        runner.back()
        held.set()
        looked_at()
        assert len(fake.named('seek')) == seeks                      # no seek on the file that is leaving
        assert Path(loadfile(fake)[1]).name == 'Ep 1.mkv'            # Ep 2's open was replaced
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert Path(loadfile(fake)[1]).name == 'Ep 1.mkv' and dict(fake.sets()).get('pause') is True
    finally:
        held.set()
        runner.close()
        window.close()


def test_the_card_shows_with_the_window_off_screen_and_never_focused(touring):
    from PySide6.QtWidgets import QApplication
    from luxacris.offscreen import on_screen
    window, fake, runner, files = touring
    assert not runner.card.isVisible()                    # the window is not shown yet: nor is the card
    window.show()                                         # off-screen (the tests' placement)
    QTest.qWait(20)
    card = runner.card
    assert card.isVisible() and not on_screen(card) and not on_screen(window)
    assert card.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert card.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert QApplication.activeWindow() is not card
    area = window.menu_area().mapToGlobal(window.menu_area().rect().topLeft())
    assert card.x() > area.x() and card.y() > area.y()     # inside the picture, below the status band
    window.hide()
    QTest.qWait(20)
    assert not card.isVisible()


def test_the_cards_buttons_and_esc_drop_a_note(touring):
    window, fake, runner, files = touring
    runner.card.flip.click()
    assert window.compare.isChecked()
    runner.card.bad.click()
    QTest.keyClicks(window, 'x')
    QTest.keyClick(window, K.Key_Escape)                   # drops the note: nothing recorded
    assert runner.note_text is None and results(runner)['steps'][0]['answer'] is None
    runner.card.ok.click()
    assert results(runner)['steps'][0]['answer'] == 'ok'
    assert results(runner)['steps'][0]['compare'] is True
    runner.card.next.click()
    settle(runner)
    assert runner.index == 1
    runner.card.back.click()
    settle(runner)
    assert runner.index == 0


def test_h_folds_the_card_to_its_first_line_and_a_new_step_opens_it(touring):
    window, fake, runner, files = touring
    window.show()                                         # off-screen (the tests' placement)
    QTest.qWait(20)
    card = runner.card
    assert card.caption.font().featureValue(QFont.Tag('tnum')) == 1      # its step count holds its width
    open_height = card.height()
    QTest.keyClick(window, K.Key_H)                        # Fold
    assert runner.view()['folded'] and card.fold.text() == 'Show the step (H)'
    hidden = (card.title, card.look, card.back, card.flip, card.ok, card.bad, card.next)
    assert all(w.isHidden() for w in hidden) and not card.caption.isHidden() and not card.fold.isHidden()
    assert card.height() < open_height * 0.75              # a line and a button (measured 110 of 188)
    QTest.keyClick(window, K.Key_O)                        # the answers' keys still work folded
    assert results(runner)['steps'][0]['answer'] == 'ok' and runner.folded
    assert not card.answer.isHidden()                      # and the answer shows
    runner.save_problem = 'the answers could not be saved: Access is denied'
    runner.render()
    assert not card.problem.isHidden()                     # and a problem
    runner.save_problem = ''
    runner.render()
    card.fold.click()                                      # Show the step: the card whole again
    assert not runner.folded and card.fold.text() == 'Fold (H)'
    assert not any(w.isHidden() for w in (card.title, card.look, card.ok, card.next))
    assert card.height() > open_height                     # and now with its answer
    QTest.keyClick(window, K.Key_H)
    QTest.keyClick(window, K.Key_P)                        # a note opens the card: it is typed there
    assert not runner.folded and not card.note.isHidden() and card.fold.isHidden()
    QTest.keyClick(window, K.Key_H)                        # H in a note types h
    card.fold.click()                                      # nor does the button fold it while typing
    assert runner.note_text == 'h' and not runner.folded
    QTest.keyClick(window, K.Key_Escape)
    windows_key(window, K.Key_H, Qt.KeyboardModifier.ControlModifier, '\x08')     # Ctrl+H: not the tour's
    assert not runner.folded
    QTest.keyClick(window, K.Key_H)
    QTest.keyClick(window, K.Key_Return)                   # Next: the new step's text is read first
    settle(runner)
    assert runner.index == 1 and not runner.folded and not card.look.isHidden()
    QTest.keyClick(window, K.Key_H)
    QTest.keyClick(window, K.Key_Backspace)                # Back opens it too
    settle(runner)
    assert runner.index == 0 and not runner.folded


def test_the_tour_finished_folded_shows_its_end(touring):
    window, _fake, runner, _files = touring
    for _ in range(2):
        QTest.keyClick(window, K.Key_Return)
        settle(runner)
    QTest.keyClick(window, K.Key_H)
    assert runner.folded
    QTest.keyClick(window, K.Key_Return)                   # Finish
    card = runner.card
    assert runner.finished and not runner.folded and runner.view()['title'] == 'Tour finished'
    assert not card.look.isHidden() and not card.next.isHidden() and card.fold.isHidden()
    QTest.keyClick(window, K.Key_H)                        # nothing to fold at the end
    assert not runner.folded


def test_a_long_compare_key_widens_the_card_to_its_buttons(touring, monkeypatch):
    window, _fake, runner, _files = touring
    held(runner, monkeypatch)
    monkeypatch.setattr(window, 'key_text', lambda name: 'Ctrl+Shift+B', raising=False)
    runner.render()
    card = runner.card
    for k in (1.0, 2.0):
        card.restyle(k)
        card.fit(3000, 2000, 1500)
        assert card.width() > round(local_tour.WIDTH * k)  # wider than 380 px at the scale (measured 429, 850)
        whole(card)


def test_an_open_that_fails_is_said_on_the_card_and_the_step_goes_on(tmp_path, monkeypatch, media):
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    tour = write_tour(tmp_path, [{'look_for': 'x', 'actions': [{'cmd': 'open', 'path': 'gone.mkv'},
                                                              {'cmd': 'compare', 'on': True},
                                                              {'cmd': 'open', 'path': 'Show/Ep 1.mkv'},
                                                              {'cmd': 'seek', 'time': 60}]}])
    runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
    try:
        runner.start()
        sent_file(fake, 'Ep 1.mkv')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        actions = results(runner)['steps'][0]['actions']
        assert [a['ok'] for a in actions] == [False, True, True, True], actions      # the open recorded once
        assert actions[0]['action'] == {'cmd': 'open', 'path': str((tmp_path / 'gone.mkv').resolve())}
        assert actions[0]['error'].startswith('the video did not open')
        assert 'open: the video did not open' in runner.view()['problems']
    finally:
        runner.close()
        window.close()


def test_a_tour_that_cannot_be_read_says_so_on_the_player(tmp_path, monkeypatch):
    window, _fake = make_window(tmp_path, monkeypatch)
    try:
        bad = tmp_path / 'broken.json'
        bad.write_text('{', encoding='utf-8')
        assert local_tour.start(window, bad) is None
        assert window.error_banner.message().startswith('The tour cannot run: the tour broken.json is not JSON')
    finally:
        window.close()


FINDS_NOTHING = {       # what the step opens, and the start of the player's text for it
    'a file that is gone': ('gone.mkv', 'File not found: {}'),
    'a folder with no video': ('empty', 'No video files in {}'),
    'a playlist that cannot be read': ('list.m3u8', 'Could not open the playlist list.m3u8: Access is denied'),
    'a playlist with no video': ('list.m3u8', 'No videos found from the playlist list.m3u8'),
    'a file that cannot be read': ('Ep 2.mkv', 'Cannot open {}: Access is denied')}


@pytest.mark.parametrize('kind', list(FINDS_NOTHING))
def test_an_open_that_fails_while_another_video_plays_is_said_at_once(tmp_path, monkeypatch, media, kind):
    """Ep 1 plays, and the step opens what has nothing to play: its open is recorded at once, failed with the
    player's text for it, and Ep 1 still plays."""
    from luxacris import local_open, local_queue
    _folder, files = media
    name, said = FINDS_NOTHING[kind]
    (tmp_path / 'empty').mkdir()
    (tmp_path / 'Ep 2.mkv').write_bytes(b'x' * 100)
    (tmp_path / 'list.m3u8').write_text(f"#EXTM3U\n{tmp_path / 'missing.mkv'}\n", encoding='utf-8')
    window, fake = make_window(tmp_path, monkeypatch)
    load(window, fake, files['Ep 1.mkv'])

    def refused(*args):
        raise PermissionError(13, 'Access is denied')
    if kind == 'a playlist that cannot be read':
        monkeypatch.setattr(local_queue, 'read_playlist', refused)
    elif kind == 'a file that cannot be read':
        monkeypatch.setattr(local_open, '_find', refused)
    tour = write_tour(tmp_path, [{'look_for': 'x', 'actions': [{'cmd': 'open', 'path': name},
                                                              {'cmd': 'compare', 'on': True}]}])
    runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
    try:
        started = time.monotonic()
        runner.start()
        settle(runner, timeout=5)        # the player's own error for this open, not the 60 s wait
        assert time.monotonic() - started < 5
        actions = results(runner)['steps'][0]['actions']
        assert [a['ok'] for a in actions] == [False, True], actions      # the open recorded once, with its outcome
        assert window.error_banner.message().startswith(said.format(tmp_path / name))
        assert actions[0]['error'] == f'the video did not open: {window.error_banner.message()}'
        assert window.loaded and window.local_path == str(files['Ep 1.mkv'])     # the video before still plays
    finally:
        runner.close()
        window.close()


def test_a_folder_opens_as_its_playlist_and_the_step_goes_on(tmp_path, monkeypatch, media):
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    tour = write_tour(tmp_path, [{'look_for': 'x', 'actions': [{'cmd': 'open', 'path': 'Show'},
                                                              {'cmd': 'compare', 'on': True}]}])
    runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
    try:
        runner.start()
        deadline = time.monotonic() + 5
        while loadfile(fake) is None and time.monotonic() < deadline:
            QTest.qWait(10)
        assert loadfile(fake)[1] == str(files['Ep 1.mkv'].resolve())      # the folder's first video
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner, timeout=5)
        actions = results(runner)['steps'][0]['actions']
        assert [a['ok'] for a in actions] == [True, True], actions
        assert window.compare.isChecked()
    finally:
        runner.close()
        window.close()


LOST = b'[vo/gpu-next/libplacebo] Device lost!\n'      # mpv lost its GPU device: the window restarts its renderer


STEP = [{'title': 'A minute in', 'look_for': 'the film plays from a minute in',
         'actions': [{'cmd': 'open', 'path': 'Show/Ep 1.mkv'}, {'cmd': 'seek', 'time': 60}, {'cmd': 'play'}]}]


PLAYS = [('loadfile', 'Ep 1.mkv'), ('seek', 60.0, 'absolute+exact'), ('set_property', 'pause', False)]


ALL_RAN = [('open', True, ''), ('seek', True, ''), ('play', True, '')]


class Channel(local_control.Control):
    """The tour's control channel as a fake that records every call the tour makes (busy, and each command with the
    player's answer) and hands it to the real one; ``before`` runs a test's change just before a command."""

    def __init__(self, window, before=None):
        super().__init__(window)
        self.calls = []
        self.before = dict(before or {})
        self._handling = False

    def busy(self):
        why = super().busy()
        if not self._handling:              # the command's own check (handle) is not a call of the tour's
            self.calls.append(('busy', why))
        return why

    def handle(self, command):
        change = self.before.pop(command['cmd'], None)
        if change is not None:
            change()
        self._handling = True
        try:
            answer = super().handle(command)
        finally:
            self._handling = False
        self.calls.append((command['cmd'], answer['ok'], answer.get('error', '')))
        return answer


def taken(*answers):
    """The channel's calls for commands each taken at once: the tour asks busy, then sends the command."""
    return [call for answer in answers for call in (('busy', ''), answer)]


def playback(fake):
    """What the fake mpv got that opens, seeks, pauses or plays, in order (the rest is the window's own)."""
    return [('loadfile', Path(c[1]).name) if c[0] == 'loadfile' else c for c in fake.calls
            if c[0] in ('loadfile', 'seek') or c[:2] == ('set_property', 'pause')]


def restarting_window(tmp_path, monkeypatch, connect=True):
    """A window whose renderer restarts as the player's does, at once (RESTART_DELAY_MS 0), the new mpv asked of a
    fake (the test calls window._ready() as its connection) -> (window, fake mpv, the restarts asked)."""
    from luxacris.backend import MpvBackend
    from luxacris.local_app import LocalPlayerWindow
    monkeypatch.setattr(LocalPlayerWindow, 'RESTART_DELAY_MS', 0)
    window, fake = make_window(tmp_path, monkeypatch, connect=connect)
    restarts = []

    def restart(self, start=None):
        restarts.append(getattr(start, '__name__', start))
        self.failed = self.closing = self._lost = False
        # a new mpv: nothing of the last one's files and playlist (MpvBackend._start_new)
        self.load_request = self.load_entry = self.current_entry = None
        self.expanded = set()
        self.generation += 1
    monkeypatch.setattr(MpvBackend, 'restart', restart)
    return window, fake, restarts


def touring_with(window, tmp_path, steps=STEP, before=None):
    tour = write_tour(tmp_path, steps)
    channel = Channel(window, before)
    return local_tour.TourRunner(window, load_tour(tour), results_path(tour), control=channel), channel


def wait_until(runner, why, timeout=5):
    """The step waits, and says why: ``why``."""
    deadline = time.monotonic() + timeout
    while runner.waiting != why and time.monotonic() < deadline:
        QTest.qWait(10)
    assert runner.running and runner.waiting == why, (runner.running, runner.waiting)


def sent(fake, timeout=5):
    """The open was looked at off the GUI thread and its file sent to mpv."""
    deadline = time.monotonic() + timeout
    while loadfile(fake) is None and time.monotonic() < deadline:
        QTest.qWait(5)
    assert loadfile(fake) is not None


def recorded(runner, step=0):
    """The step's results: (command, ok, error) for each action, in order."""
    return [(entry['action']['cmd'], entry['ok'], entry.get('error', ''))
            for entry in results(runner)['steps'][step]['actions']]


@pytest.fixture
def clock(monkeypatch):
    """The tour's clock, moved by the test alone: a wait runs out when the test says so."""
    now = [1000.0]
    monkeypatch.setattr(local_tour, '_monotonic', lambda: now[0])
    return now


@pytest.mark.parametrize('page, row, tracks, choice', [
    ('sub_track', 'German · SRT', AUDIO, ('sid', 2)),
    ('audio_track', 'Japanese · AC3 5.1', AUDIO, ('aid', 2)),
    ('sub_track', 'Off', [], ('sid', 'no')),
])
def test_an_open_waits_for_its_tracks_before_a_step_picks_one(tmp_path, monkeypatch, media, page, row, tracks, choice):
    window, fake = make_window(tmp_path, monkeypatch)
    steps = [{'look_for': 'the selected track',
              'actions': [{'cmd': 'open', 'path': 'Show/Ep 1.mkv'}, {'cmd': 'set', 'page': page, 'row': row}]}]
    runner, channel = touring_with(window, tmp_path, steps)
    try:
        runner.start()
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        runner._run(runner._token)    # a tour poll between the two mpv messages
        assert channel.calls == taken(('open', True, ''))
        window._event({'event': 'property-change', 'name': 'track-list', 'data': tracks})
        runner._run(runner._token)
        assert channel.calls == taken(('open', True, ''), ('set', True, ''))
        assert choice in fake.sets()
    finally:
        runner.close()
        window.close()


def test_a_step_waits_for_the_next_playlist_entrys_tracks(tmp_path, monkeypatch, media):
    window, fake = make_window(tmp_path, monkeypatch)
    steps = [{'actions': [{'cmd': 'set', 'page': 'sub_track', 'row': 'German · SRT'}], 'look_for': 'subtitles'}]
    runner, channel = touring_with(window, tmp_path, steps)
    try:
        window.open_stream('http://127.0.0.1/playlist')
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO[:2]})
        window._event({'event': 'start-file'})   # mpv advanced without another open from the window
        window._event({'event': 'file-loaded'})
        runner.start()
        assert channel.calls == []
        window._event({'event': 'property-change', 'name': 'track-list', 'data': AUDIO})
        runner._run(runner._token)
        assert channel.calls == taken(('set', True, ''))
        assert ('sid', 2) in fake.sets()
    finally:
        runner.close()
        window.close()


def test_an_open_held_until_the_renderer_has_started_is_waited_for(tmp_path, monkeypatch, media):
    """The step's open is looked at before mpv has connected, and the window holds it until
    the renderer is ready (initial_source). The step waits for the renderer, then for the file: the open is recorded
    once, OK, and the seek and play reach the video once it plays."""
    from luxacris.backend import MpvBackend
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    runner, channel = touring_with(window, tmp_path)
    try:
        runner.start()
        wait_until(runner, 'waiting for the video renderer to start')
        QTest.qWait(3 * local_tour.POLL_MS)                    # and keeps waiting
        assert runner.waiting == 'waiting for the video renderer to start'
        assert Path(window.initial_source).name == 'Ep 1.mkv' and not window.loading
        assert channel.calls == taken(('open', True, '')) and playback(fake) == []
        assert runner.view()['progress'] == 'Waiting for the video renderer to start…'
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()                                         # mpv connected: the window opens the file
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert channel.calls == taken(*ALL_RAN) and playback(fake) == PLAYS
        assert recorded(runner) == ALL_RAN and runner.view()['problems'] == ''
    finally:
        runner.close()
        window.close()


def test_a_renderer_start_that_comes_during_a_step_holds_its_next_commands(tmp_path, monkeypatch, media):
    """Nothing is under way when the step shows; another client's open, held until the renderer is ready, comes
    between its commands: the seek and play after it wait for the renderer and then the video, as for a start under
    way when the step showed, and reach the video once it plays (not refused while nothing plays)."""
    from luxacris.backend import MpvBackend
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    steps = [{'title': 'Faster', 'look_for': 'the film plays faster from a minute in',
              'actions': [{'cmd': 'speed', 'value': 1.5}, {'cmd': 'seek', 'time': 60}, {'cmd': 'play'}]}]
    runner, channel = touring_with(window, tmp_path, steps,
                                   before={'speed': lambda: window.open_path(files['Ep 1.mkv'])})
    try:
        runner.start()
        wait_until(runner, 'waiting for the video renderer to start')
        assert Path(window.initial_source).name == 'Ep 1.mkv'
        assert [call[0] for call in channel.calls if call[0] != 'busy'] == ['speed'] and playback(fake) == []
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert recorded(runner) == [('speed', True, ''), ('seek', True, ''), ('play', True, '')]
        assert playback(fake) == PLAYS
    finally:
        runner.close()
        window.close()


def test_an_open_held_for_a_renderer_that_fails_to_start_fails_at_once(tmp_path, monkeypatch, media, clock):
    """The renderer the open is held for fails to start (the window says why): the open fails with the player's
    error at once, not at the end of the wait (the clock stands still), and the step goes on as after any failed
    open."""
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    runner, channel = touring_with(window, tmp_path)
    try:
        runner.start()
        wait_until(runner, 'waiting for the video renderer to start')
        window.backend.failed = True
        window.backend.error.emit('mpv could not start')
        settle(runner)
        failed = ('open', False, 'the video did not open: mpv could not start')
        assert recorded(runner) == [failed, ('seek', False, 'no video is open'), ('play', False, 'no video is open')]
        assert channel.calls == taken(('open', True, ''), ('seek', False, 'no video is open'),
                                      ('play', False, 'no video is open'))
        assert playback(fake) == []
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('playing', [False, True], ids=['nothing plays', 'another video plays'])
def test_an_open_asked_while_a_renderer_restart_is_due_waits_it_out(tmp_path, monkeypatch, media, playing):
    """A renderer restart due before the step's open (the GPU device lost): the window holds the open for the new
    renderer, which opens it in place of the video it would have resumed. The step waits for the restart and then
    for the file; the seek and play reach the new renderer's video."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path)
    try:
        if playing:
            load(window, fake, files['Ep 2.mkv'])
        window.backend._lines('stderr', LOST)
        assert window.restart_pending and window.loading is playing
        fake.clear()
        runner.start()
        wait_until(runner, 'waiting for the video renderer to restart')
        QTest.qWait(3 * local_tour.POLL_MS)                    # the restart's new mpv is asked for; the step waits on
        assert runner.waiting == 'waiting for the video renderer to restart' and restarts == ['_start_backend']
        assert channel.calls == taken(('open', True, '')) and playback(fake) == []
        window._ready()                                         # the new mpv connected
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert channel.calls == taken(*ALL_RAN) and playback(fake) == PLAYS and restarts == ['_start_backend']
        assert recorded(runner) == ALL_RAN
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('when', ['looked at', 'loading', 'loaded by the old renderer'])
def test_a_renderer_restart_that_starts_while_the_open_waits_is_waited_out(tmp_path, monkeypatch, media, when):
    """The GPU device lost while the step's open waits: while it is looked at (the window holds it for the new
    renderer), while its file loads (the new renderer opens it again), or after the old renderer loaded it (the
    restart is due until the new one has: a seek then went to the renderer about to go, and the new one opened the
    file where it was before the seek). The seek and play reach the new renderer's video once it plays."""
    from luxacris import local_open
    from luxacris.app import PlayerWindow
    _folder, files = media
    held, find = threading.Event(), local_open.find

    def slow(request, library):
        held.wait(10)
        return find(request, library)
    if when == 'looked at':
        monkeypatch.setattr(local_open, 'find', slow)
        monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)     # the open is looked at off the GUI thread
    else:
        held.set()
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path)
    try:
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        assert (window.opening() is not None) is (when == 'looked at')
        window.backend._lines('stderr', LOST)
        if when == 'loaded by the old renderer':
            load(window, fake, files['Ep 1.mkv'], open=False)     # the old mpv's file-loaded, the restart still due
            assert window.loaded and window.restart_pending
        held.set()
        wait_until(runner, 'waiting for the video renderer to restart')
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.waiting == 'waiting for the video renderer to restart' and restarts == ['_start_backend']
        assert channel.calls == taken(('open', True, ''))
        assert playback(fake) == ([] if when == 'looked at' else [('loadfile', 'Ep 1.mkv')])
        fake.clear()
        window._ready()                                         # the new mpv connected: it opens the file
        sent(fake)
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert channel.calls == taken(*ALL_RAN) and playback(fake) == PLAYS and restarts == ['_start_backend']
        assert recorded(runner) == ALL_RAN
    finally:
        held.set()
        runner.close()
        window.close()


@pytest.mark.parametrize('when', ['before the open', 'after the old renderer loaded the file'])
def test_a_renderer_restart_that_never_ends_fails_the_open_and_the_actions_after_it(tmp_path, monkeypatch, media,
                                                                                    clock, when):
    """A restart that never ends (no new mpv connects), due before the step's open or after the renderer about to go
    loaded its file: at the open's limit, its one record says what it waited on (the file does not play), and the
    seek and play, which need the video, are not run."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path)
    try:
        if when == 'before the open':
            window.backend._lines('stderr', LOST)
            fake.clear()
        runner.start()
        if when != 'before the open':
            wait_until(runner, 'waiting for the video to load')
            window.backend._lines('stderr', LOST)
            load(window, fake, files['Ep 1.mkv'], open=False)     # the old mpv's file-loaded, the restart still due
        wait_until(runner, 'waiting for the video renderer to restart')
        clock[0] += local_tour.LOAD_SECONDS - 0.01
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.waiting == 'waiting for the video renderer to restart'      # not yet at the limit
        clock[0] += 0.01
        settle(runner)
        error = 'the video did not load in 60 s: the video renderer was still restarting'
        not_run = [('seek', False, f'not run: {error}'), ('play', False, f'not run: {error}')]
        assert recorded(runner) == [('open', False, error), *not_run] and stopped(runner) is False
        assert channel.calls == taken(('open', True, '')) and restarts == ['_start_backend']
        assert playback(fake) == ([] if when == 'before the open' else [('loadfile', 'Ep 1.mkv')])
        assert runner.view()['problems'].startswith(f'open: {error} · ') and runner.view()['progress'] == ''
    finally:
        runner.close()
        window.close()


def test_an_open_that_never_loads_leaves_the_actions_up_to_the_steps_next_open_not_run(tmp_path, monkeypatch, media,
                                                                                         clock):
    """No renderer start or restart: the step's Ep 1 is sent and never loads (a share or a stream that hangs). At the
    open's limit its record says so, and the seek after it, which would wait for the same load, is not run; the
    step's next open, Ep 2, goes on, and the seek after it reaches Ep 2."""
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, [{'look_for': 'Two files', 'actions': [
        {'cmd': 'open', 'path': 'Show/Ep 1.mkv'}, {'cmd': 'seek', 'time': 60},
        {'cmd': 'open', 'path': 'Show/Ep 2.mkv'}, {'cmd': 'seek', 'time': 60}]}])
    try:
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        clock[0] += local_tour.LOAD_SECONDS
        sent_file(fake, 'Ep 2.mkv')
        load(window, fake, files['Ep 2.mkv'], open=False)
        settle(runner)
        late = local_tour.NOT_LOADED
        assert recorded(runner) == [('open', False, late), ('seek', False, f'not run: {late}'), ('open', True, ''),
                                    ('seek', True, '')] and stopped(runner) is False
        assert playback(fake) == [('loadfile', 'Ep 1.mkv'), ('loadfile', 'Ep 2.mkv'), PLAYS[1]]
    finally:
        runner.close()
        window.close()


def test_a_step_shown_again_after_it_stopped_runs_anew(tmp_path, monkeypatch, media):
    """The viewer presses Close file while the step's open loads: the step stops. Once Ep 1 plays, the viewer shows
    the step again: it runs anew, and is no longer stopped."""
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path)
    try:
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        window.close_file()
        settle(runner)
        assert stopped(runner) is True
        load(window, fake, files['Ep 1.mkv'])
        runner.go(0)
        settle(runner)
        assert recorded(runner) == ALL_RAN and stopped(runner) is False
    finally:
        runner.close()
        window.close()


def test_an_open_that_ends_with_no_video_and_no_outcome_did_not_open(tmp_path, monkeypatch, media):
    """The step's open ends with nothing under way, no video and no outcome of its own (here its load is never sent):
    its record says the video did not open, not that it loaded."""
    from luxacris.player_source import SourceMixin
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, [{'look_for': 'x', 'actions': STEP[0]['actions'][:1]}])
    monkeypatch.setattr(SourceMixin, 'open_source', lambda *args, **kwargs: None)
    try:
        runner.start()
        settle(runner)
        assert recorded(runner) == [('open', False, local_tour.NOT_OPENED)] and not window.loaded
    finally:
        runner.close()
        window.close()


def test_a_step_without_a_renderer_restart_runs_as_before(tmp_path, monkeypatch, media):
    """No restart: the open waits for its file only, then the seek and play run, each recorded once."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path)
    try:
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        assert channel.calls == taken(('open', True, '')) and playback(fake) == [('loadfile', 'Ep 1.mkv')]
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert channel.calls == taken(*ALL_RAN) and playback(fake) == PLAYS and restarts == []
        assert recorded(runner) == ALL_RAN and results(runner)['steps'][0]['stopped'] is False
    finally:
        runner.close()
        window.close()


WITH_COMPARE = [{**STEP[0],
                  'actions': [STEP[0]['actions'][0], {'cmd': 'compare', 'on': True}, *STEP[0]['actions'][1:]]}]


def test_a_renderer_restart_between_a_steps_commands_is_waited_out(tmp_path, monkeypatch, media):
    """The GPU device lost after the step's open loaded (just before its Compare): the seek and play wait for the
    restart and for the video the new renderer opens again, and reach it."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, WITH_COMPARE,
                                   before={'compare': lambda: window.backend._lines('stderr', LOST)})
    try:
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        wait_until(runner, 'waiting for the video renderer to restart')
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.waiting == 'waiting for the video renderer to restart' and restarts == ['_start_backend']
        assert channel.calls == taken(('open', True, ''), ('compare', True, ''))
        assert playback(fake) == [('loadfile', 'Ep 1.mkv')]
        fake.clear()
        window._ready()                                         # the new renderer opens the video again
        wait_until(runner, 'waiting for the video to load')
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.waiting == 'waiting for the video to load'
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        ran = [ALL_RAN[0], ('compare', True, ''), *ALL_RAN[1:]]
        assert channel.calls == taken(*ran) and playback(fake) == PLAYS and restarts == ['_start_backend']
        assert recorded(runner) == ran
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('ends', [False, True], ids=['the restart never ends', 'the video never loads again'])
def test_a_wait_between_a_steps_commands_that_runs_out_stops_the_step(tmp_path, monkeypatch, media, clock, ends):
    """The restart that holds the step's seek never ends, or ends and the video it opens again never loads: at the
    limit (counted from the hold's start) the seek's record says what it waited on, and the play is not run."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, WITH_COMPARE,
                                   before={'compare': lambda: window.backend._lines('stderr', LOST)})
    try:
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        wait_until(runner, 'waiting for the video renderer to restart')
        clock[0] += local_tour.LOAD_SECONDS - 0.01
        if ends:
            window._ready()
            wait_until(runner, 'waiting for the video to load')
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.running                                   # not yet at the limit
        clock[0] += 0.01
        settle(runner)
        why = '' if ends else ': the video renderer was still restarting'
        error = f'not run: the video did not load in 60 s{why} (the step stopped here)'
        assert recorded(runner) == [ALL_RAN[0], ('compare', True, ''), ('seek', False, error)]
        assert results(runner)['steps'][0]['stopped'] is True
        assert channel.calls == taken(ALL_RAN[0], ('compare', True, '')) and restarts == ['_start_backend']
        assert playback(fake) == [('loadfile', 'Ep 1.mkv')] * (2 if ends else 1)
    finally:
        runner.close()
        window.close()


def test_next_during_a_renderer_wait_gives_the_next_step_a_wait_of_its_own(tmp_path, monkeypatch, media, clock):
    """Next while the step's seek waits out a restart: the next step's seek waits on, its limit counted from its own
    start, not from the earlier step's."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    steps = WITH_COMPARE + [{'look_for': 'half a minute in', 'actions': [{'cmd': 'seek', 'time': 30}]}]
    runner, channel = touring_with(window, tmp_path, steps,
                                   before={'compare': lambda: window.backend._lines('stderr', LOST)})
    try:
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        wait_until(runner, 'waiting for the video renderer to restart')
        clock[0] += local_tour.LOAD_SECONDS - 1
        runner.next()
        wait_until(runner, 'waiting for the video renderer to restart')
        clock[0] += 2                                          # past the first step's limit, within the next step's
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.index == 1 and runner.waiting == 'waiting for the video renderer to restart'
        window._ready()
        wait_until(runner, 'waiting for the video to load')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert recorded(runner, 1) == [('seek', True, '')] and restarts == ['_start_backend']
        assert channel.calls == taken(ALL_RAN[0], ('compare', True, ''), ('seek', True, ''))
        assert playback(fake) == [('loadfile', 'Ep 1.mkv'), ('loadfile', 'Ep 1.mkv'), ('seek', 30.0, 'absolute+exact')]
    finally:
        runner.close()
        window.close()


FROM_THE_COMMAND_LINE = [{'title': 'From the command line', 'look_for': 'the film plays from a minute in',
                          'actions': [{'cmd': 'seek', 'time': 60}, {'cmd': 'play'}]}]


SEEK_PLAY = [('seek', True, ''), ('play', True, '')]


INTRO = {'title': 'Before', 'look_for': 'the card', 'actions': []}


HALF = {'look_for': 'half a minute in', 'actions': [{'cmd': 'seek', 'time': 30}]}


def command_line(window, folder, files, what):
    """main(): the command line's video (a file, or its folder) opened before the tour starts."""
    window.open_paths([str(folder if what == 'a folder' else files['Ep 1.mkv'])])


def stopped(runner, step=0):
    """The step's ``stopped`` in the results file, its actions ended (``running`` false)."""
    record = results(runner)['steps'][step]
    assert record['running'] is False, record
    return record['stopped']


@pytest.mark.parametrize('what', ['a file looked at on its thread', 'a file looked at at once', 'a folder'])
@pytest.mark.parametrize('connected', [False, True], ids=['the renderer starting', 'the renderer there'])
def test_a_video_opened_before_the_tour_holds_its_first_step(tmp_path, monkeypatch, media, what, connected):
    """--tour <file> <video>: main opens the command line's video, then starts the tour. Step 1 has no open of its
    own: its seek and play wait for that video while it is looked at (on the open's own thread, as in the player, or
    at once, as in the other tests), its folder scanned, the renderer started and the file loaded, and reach it once
    it plays."""
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    folder, files = media
    monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', what == 'a file looked at on its thread')
    window, fake = make_window(tmp_path, monkeypatch, connect=connected)
    runner, channel = touring_with(window, tmp_path, FROM_THE_COMMAND_LINE)
    try:
        command_line(window, folder, files, what)
        runner.start()
        held_for_the_start = what == 'a file looked at at once' and not connected   # nothing else under way
        assert runner.running and runner.waiting == ('waiting for the video renderer to start' if held_for_the_start
                                                     else 'waiting for the video to load')
        if not connected:
            wait_until(runner, 'waiting for the video renderer to start')
            QTest.qWait(3 * local_tour.POLL_MS)
            assert runner.waiting == 'waiting for the video renderer to start'
            assert channel.calls == [] and playback(fake) == []
            monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
            window._ready()                                     # mpv connected: the window opens the held file
        sent(fake)
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.waiting == 'waiting for the video to load' and channel.calls == []
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert recorded(runner) == SEEK_PLAY and channel.calls == taken(*SEEK_PLAY) and playback(fake) == PLAYS
        assert stopped(runner) is False
    finally:
        runner.close()
        window.close()


RESTART_FAILS = ['the old renderer does not exit', 'the new renderer does not answer']


def restart_fails(window, monkeypatch, how):
    """The restart's mpv fails as the backend has it fail (MpvBackend._restart_stuck, _connect) -> the error shown."""
    from luxacris.backend import MpvBackend
    backend = window.backend
    if how == 'the old renderer does not exit':
        backend._restarting, backend._restart_start = True, window._start_backend
        backend._restart_stuck()
        return (f'The video renderer (mpv) did not exit within {backend.RESTART_EXIT_S} s, so it could not be '
                'restarted. Restart the player.')
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: False))
    backend.attempts = 400                          # its 400th try to connect, 10 s after the new mpv started
    backend._connect()
    return 'The video renderer did not answer within 10 seconds. Restart the player.'


@pytest.mark.parametrize('how', RESTART_FAILS)
@pytest.mark.parametrize('when', ['due before the open', 'while the file loads', 'before the seek'])
def test_a_renderer_restart_that_fails_ends_the_wait_at_once(tmp_path, monkeypatch, media, clock, how, when):
    """The restart's renderer cannot start (the window shows why, and nothing loads then): with the clock standing
    still, the wait ends at once. An open it held fails with the player's error, a command it held is not run and
    its record has the error; the step goes on, as after any open that failed."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    lost = lambda: window.backend._lines('stderr', LOST)  # noqa: E731
    seek_held = when == 'before the seek'
    runner, channel = touring_with(window, tmp_path, WITH_COMPARE if seek_held else STEP,
                                   before={'compare': lost} if seek_held else None)
    try:
        if when == 'due before the open':
            load(window, fake, files['Ep 2.mkv'])
            lost()
            fake.clear()
        runner.start()
        if when != 'due before the open':
            wait_until(runner, 'waiting for the video to load')
        if when == 'while the file loads':
            lost()
        elif seek_held:
            load(window, fake, files['Ep 1.mkv'], open=False)
        wait_until(runner, 'waiting for the video renderer to restart')
        QTest.qWait(3 * local_tour.POLL_MS)
        assert restarts == ['_start_backend'] and window.loading     # loading: _restart_mpv's, for its resume
        error = restart_fails(window, monkeypatch, how)
        settle(runner, timeout=2)
        assert not (window.loading or window.loaded or window.restart_pending)
        gone = ('play', False, 'no video is open')
        if seek_held:
            assert recorded(runner) == [ALL_RAN[0], ('compare', True, ''), ('seek', False, f'not run: {error}'), gone]
            assert channel.calls == taken(ALL_RAN[0], ('compare', True, ''), gone)
        else:
            refused = ('seek', False, 'no video is open')
            assert recorded(runner) == [('open', False, f'the video did not open: {error}'), refused, gone]
            assert channel.calls == taken(('open', True, ''), refused, gone)
        assert stopped(runner) is False
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('how', ['next', 'back', 'finish', 'close'])
def test_an_open_left_before_its_video_loaded_says_so(tmp_path, monkeypatch, media, how):
    """Next, Back, Finish or Close while the step's open waits (here for the renderer to start): the open's record says
    it was left before the video loaded, in the results file too, and nothing more of the step runs. After Next, the
    next step's seek waits for that video, as for any open under way when a step starts."""
    from luxacris.backend import MpvBackend
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    steps = {'next': STEP + [HALF], 'back': [INTRO] + STEP, 'finish': STEP, 'close': STEP}[how]
    runner, channel = touring_with(window, tmp_path, steps)
    left = 1 if how == 'back' else 0
    try:
        runner.start()
        if how == 'back':
            runner.next()
        wait_until(runner, 'waiting for the video renderer to start')
        {'next': runner.next, 'back': runner.back, 'finish': runner.next, 'close': runner.close}[how]()
        QTest.qWait(3 * local_tour.POLL_MS)
        assert recorded(runner, left) == [('open', False, 'left before the video loaded')]
        assert stopped(runner, left) is False and channel.calls == taken(('open', True, '')) and playback(fake) == []
        if how == 'finish':
            assert runner.finished and not runner.running and runner.waiting == ''
        if how != 'next':
            return
        assert runner.index == 1 and runner.waiting == 'waiting for the video renderer to start'
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        sent(fake)
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        assert recorded(runner, 1) == [('seek', True, '')]
        assert channel.calls == taken(('open', True, ''), ('seek', True, ''))
        assert playback(fake) == [('loadfile', 'Ep 1.mkv'), ('seek', 30.0, 'absolute+exact')]
    finally:
        runner.close()
        window.close()


MASTER = ('#EXTM3U\n#EXT-X-VERSION:6\n'
          '#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1920x1080,CODECS="avc1.640028,mp4a.40.2"\nv1080/index.m3u8\n'
          '#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=1280x720,CODECS="avc1.64001f,mp4a.40.2"\nv720/index.m3u8\n')


MEDIA = '#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXT-X-PLAYLIST-TYPE:VOD\n' + '#EXTINF:4,\ns.ts\n' * 60 + '#EXT-X-ENDLIST\n'


@pytest.mark.parametrize('shows', ['the tour starts', 'Next'])
def test_a_step_shown_while_an_open_starts_a_stopped_renderer_again_waits_for_it(tmp_path, monkeypatch, media, shows):
    """The renderer stopped after a second loss soon after the first (the window says so), its cooldown over: a video
    being looked at (the command line's, or the viewer's) starts it again once found. A step shown meanwhile waits
    for that open, the renderer's start and the video, and its seek and play reach it: the failed renderer does not
    end the wait while the open that starts it again is under way."""
    from luxacris import local_open
    from luxacris.app import PlayerWindow
    _folder, files = media
    held, find = threading.Event(), local_open.find

    def slow(request, library):
        held.wait(10)
        return find(request, library)
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    steps = ([INTRO] if shows == 'Next' else []) + FROM_THE_COMMAND_LINE
    runner, channel = touring_with(window, tmp_path, steps)
    try:
        load(window, fake, files['Ep 2.mkv'])
        window.backend._lines('stderr', LOST)                   # a loss: the renderer restarts
        QTest.qWait(30)
        assert restarts == ['_start_backend']
        window._ready()
        load(window, fake, files['Ep 2.mkv'], open=False)
        window.backend._lines('stderr', LOST)                   # another soon after: the renderer stops
        assert window.stopped_after_loss and window.backend.failed and not window.restart_pending
        assert 'The video renderer is stopped' in window.stopped_message()
        window._restarts[-1] -= window.RESTART_WINDOW_S + 1     # the stop's cooldown is over
        if shows == 'Next':
            runner.start()
        monkeypatch.setattr(local_open, 'find', slow)
        monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)
        window.open_paths([str(files['Ep 1.mkv'])])             # looked at on its thread
        fake.clear()
        runner.next() if shows == 'Next' else runner.start()
        QTest.qWait(3 * local_tour.POLL_MS)
        assert window.opening() is not None and window.backend.failed
        assert runner.running and runner.waiting == 'waiting for the video to load' and channel.calls == []
        held.set()
        deadline = time.monotonic() + 5
        while len(restarts) < 2 and time.monotonic() < deadline:
            QTest.qWait(10)
        assert restarts == ['_start_backend'] * 2 and window.restart_pending    # the open started it again
        window._ready()
        sent(fake)
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        step = len(steps) - 1
        assert recorded(runner, step) == SEEK_PLAY and channel.calls == taken(*SEEK_PLAY) and playback(fake) == PLAYS
        assert stopped(runner, step) is False
    finally:
        held.set()
        runner.close()
        window.close()


def test_a_step_answered_while_its_actions_run_says_it_still_runs(tmp_path, monkeypatch, media):
    """OK or Problem while the step's open waits: the answer is written at once, with the step's ``running`` true
    (its open's record can still change); once the video has loaded, ``running`` is false and the record final. A
    step not shown yet is not running either."""
    from luxacris.backend import MpvBackend
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    runner, channel = touring_with(window, tmp_path, [{**STEP[0], 'actions': STEP[0]['actions'][:1]}, INTRO])
    try:
        runner.start()
        wait_until(runner, 'waiting for the video renderer to start')
        runner.answer('problem', 'not open yet')
        first, second = results(runner)['steps']
        assert first['running'] is True and first['answer'] == 'problem'
        assert [a['ok'] for a in first['actions']] == [True]
        assert second['running'] is False and second['visits'] == 0
        monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
        window._ready()
        sent(fake)
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner)
        first = results(runner)['steps'][0]
        assert first['running'] is False and first['note'] == 'not open yet'
        assert recorded(runner) == [('open', True, '')]
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('how', RESTART_FAILS)
def test_a_renderer_restart_that_fails_lets_the_display_sleep(tmp_path, monkeypatch, media, how):
    """The renderer about to go loaded the file (the display kept awake) before the restart it is due for fails:
    nothing plays then, and the display may sleep again."""
    from luxacris import win_window
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    try:
        window.open_path(files['Ep 1.mkv'])
        window.backend._lines('stderr', LOST)
        load(window, fake, files['Ep 1.mkv'], open=False)       # the old renderer's, before the restart's timer
        assert window.restart_pending and window.loaded and window._awake
        win_window.SYSTEM.calls.clear()
        restart_fails(window, monkeypatch, how)
        assert not (window.loaded or window.loading or window._awake)
        assert [call for call in win_window.SYSTEM.calls if call[0] == 'awake'] == [('awake', None, False)]
    finally:
        window.close()


def sent_file(fake, name, timeout=5):
    """mpv was asked to open ``name``."""
    deadline = time.monotonic() + timeout
    while ('loadfile', name) not in playback(fake) and time.monotonic() < deadline:
        QTest.qWait(5)
    assert ('loadfile', name) in playback(fake), playback(fake)


REPLACED = local_tour.REPLACED


@pytest.mark.parametrize('leave', [False, True], ids=['the tour looks', 'Next before it looks'])
@pytest.mark.parametrize('renderer, how, before', [
    ('starting', 'a drop', ''), ('there', 'Next in the playlist', ''), ('there', 'a drop', 'Ep 2.mkv')],
    ids=['starting, a drop', 'there, Next in the playlist', 'there, a drop, the same video before'])
def test_an_open_another_open_replaced_says_so_and_stops_the_step(tmp_path, monkeypatch, media, renderer, how,
                                                                  before, leave):
    """While the step's open of Ep 1 waits (for the renderer to start, or for Ep 1 to load), the viewer opens Ep 2 (a
    drop, or Next in the playlist), also when Ep 2 played before the step's open, which loads: the open's record says
    another open replaced it, at once, the step's seek and play never reach the viewer's video, which
    plays on, and the step is marked stopped. Next before the tour looks again leaves the step with that record too
    (not "left"), the step not stopped but left."""
    from luxacris.backend import MpvBackend
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, connect=renderer == 'there')
    if before:
        load(window, fake, files[before])
        fake.calls.clear()
    runner, channel = touring_with(window, tmp_path, STEP + [INTRO])
    try:
        runner.start()
        if renderer == 'starting':
            wait_until(runner, 'waiting for the video renderer to start')
        else:
            sent_file(fake, 'Ep 1.mkv')
            wait_until(runner, 'waiting for the video to load')
        if how == 'a drop':
            window.open_paths([str(files['Ep 2.mkv'])])
        else:
            listed(window)
            window.play_neighbor(1)
        if renderer == 'starting':
            monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
            window._ready()                                     # mpv connected: the window opens the video asked last
        sent_file(fake, 'Ep 2.mkv')
        listed(window)
        load(window, fake, files['Ep 2.mkv'], open=False)       # no look of the tour's until Next, when it leaves
        if leave:
            runner.next()
        settle(runner, timeout=5)                               # at once, not after the 60 s wait
        assert recorded(runner) == [('open', False, REPLACED if leave else f'{REPLACED} (the step stopped here)')]
        assert stopped(runner) is (not leave) and runner.index == int(leave)
        if not leave:
            assert runner.view()['problems'] == f'open: {REPLACED} (the step stopped here)'     # on the card
        assert channel.calls == taken(('open', True, ''))       # no seek, no play
        assert playback(fake) == [('loadfile', 'Ep 1.mkv')] * (renderer == 'there') + [('loadfile', 'Ep 2.mkv')]
        assert window.loaded and window.local_path == str(files['Ep 2.mkv'])     # the viewer's video plays on
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('order', ['the picker held', 'one tick'])
def test_an_open_after_the_steps_open_failed_stops_the_step(tmp_path, monkeypatch, media, order):
    """The step's Ep 1 fails (mpv's end-file error), and the viewer opens Ep 2: the step's seek, which would
    reach Ep 2, is not run (another open replaced the step's), and the step stops; the next step's seek reaches
    Ep 2. The viewer picks Ep 2 in Open file, whose window holds the seek while Ep 1 fails, or opens it in the
    tick Ep 1 fails."""
    from luxacris import local_app
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, STEP + [{'look_for': 'x', 'actions': [
        {'cmd': 'seek', 'time': 30}]}])
    picker = 'a window owns the player (Open file)'

    def fail():
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})

    def choose(*args):
        # the modal picker, without a native window: Ep 1 fails while it is up, and the seek waits for it
        with monkeypatch.context() as up:
            up.setattr(channel, 'busy', lambda: picker)
            fail()
            wait_until(runner, picker)
        return str(files['Ep 2.mkv']), ''
    monkeypatch.setattr(local_app.QFileDialog, 'getOpenFileName', choose)
    try:
        runner.start()
        sent_file(fake, 'Ep 1.mkv')
        if order == 'the picker held':
            window.open_file()
        else:
            fail()
            window.open_path(files['Ep 2.mkv'])
        sent_file(fake, 'Ep 2.mkv')
        load(window, fake, files['Ep 2.mkv'], open=False)
        settle(runner, timeout=5)
        opened, *after = recorded(runner)
        assert opened[:2] == ('open', False) and opened[2].startswith(f'{local_tour.NOT_OPENED}: ')
        assert after == [('seek', False, f'not run: {REPLACED} (the step stopped here)')] and stopped(runner)
        assert playback(fake) == [('loadfile', 'Ep 1.mkv'), ('loadfile', 'Ep 2.mkv')]      # Ep 2 not sought
        runner.next()
        settle(runner, timeout=5)
        assert recorded(runner, 1) == [('seek', True, '')] and playback(fake)[-1] == ('seek', 30.0, 'absolute+exact')
    finally:
        runner.close()
        window.close()


URL = 'http://127.0.0.1:9/film.mkv'        # a media file's address: the window plays it directly (no page, no manifest)


HLS = '#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\nlocal.ts\n#EXT-X-ENDLIST\n'     # a local HLS stream: one video


@pytest.mark.parametrize('before', ['Ep 1 plays', 'Ep 1 plays after an open that failed', 'nothing plays'])
def test_a_steps_open_of_a_subtitle_file_is_not_waited_for(tmp_path, monkeypatch, media, before):
    """The step opens a subtitle file: it opens no video (it is added to the one that plays), so it is not waited for
    and the next action runs at once. While Ep 1 plays (also after an open that failed, the last open asked) its
    record stays as the player answered it, Ep 1 playing on; with nothing playing the player refused it: the subtitle
    file was not added, with the player's error."""
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    if before != 'nothing plays':
        load(window, fake, files['Ep 1.mkv'])
    if before == 'Ep 1 plays after an open that failed':
        window.open_path(tmp_path / 'gone.mkv')
        assert window.error_banner.message().startswith('File not found') and window.loaded
    runner, channel = touring_with(window, tmp_path, [{'look_for': 'x', 'actions': [
        {'cmd': 'open', 'path': 'Show/Ep 1.en.srt'}, {'cmd': 'compare', 'on': True}]}])
    try:
        fake.clear()
        runner.start()
        settle(runner, timeout=5)
        opened = (('open', False, NOT_ADDED)
                  if before == 'nothing plays' else ('open', True, ''))
        assert recorded(runner) == [opened, ('compare', True, '')] and stopped(runner) is False
        assert channel.calls == taken(('open', True, ''), ('compare', True, '')) and playback(fake) == []
        assert window.loaded is (before != 'nothing plays')
        assert window.local_path == ('' if before == 'nothing plays' else str(files['Ep 1.mkv']))
    finally:
        runner.close()
        window.close()


def test_a_stream_held_for_a_restart_after_its_manifest_read_stays_one_open(tmp_path, monkeypatch):
    """The viewer opens an HLS address and the renderer's restart becomes due while the player reads its manifest:
    the read's end holds the stream for the new renderer, which opens it as the same open, not as another."""
    from luxacris import local_addresses, manifests
    from stream_server import Server
    site = tmp_path / 'site'
    for name in ('v1080', 'v720'):
        (site / name).mkdir(parents=True)
        (site / name / 'index.m3u8').write_text(MEDIA, encoding='utf-8')
    (site / 'movie.m3u8').write_text(MASTER, encoding='utf-8')
    server = Server(site)
    monkeypatch.setattr(manifests, 'read_async', READ_ASYNC)           # the player's own thread, not the tests'
    monkeypatch.setattr(local_addresses, 'MANIFEST_WAIT', 30.0)        # the read ends when the test says
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    try:
        assert window.open_paths([f'{server.address}/hold/movie.m3u8'])
        asked = window.asked_open
        assert local_addresses.streams_of(window).waiting is not None   # its manifest is being read
        window.backend._lines('stderr', LOST)
        deadline = time.monotonic() + 5
        while not restarts and time.monotonic() < deadline:
            QTest.qWait(5)
        server.release.set()                                    # the manifest's answer, the restart still due
        deadline = time.monotonic() + 5
        while not window.initial_source and time.monotonic() < deadline:
            QTest.qWait(5)
        assert window.initial_source and fake.named('loadfile') == [] and window.asked_open is asked
        window._ready()                                         # the new renderer: it opens the held stream
        sent(fake)
        assert window.asked_open is asked and len(fake.named('loadfile')) == 1
    finally:
        window.close()
        server.close()


OPENS = {'a file': 'Ep 1.mkv', 'a folder': 'Ep 1.mkv', 'a playlist file': 'Ep 2.mkv', 'several at once': 'Ep 1.mkv',
         'a stream': 'film.mkv', 'a file held while the renderer starts': 'Ep 1.mkv',
         'a stream held while the renderer starts': 'film.mkv', "the renderer's restart": 'Ep 10.mkv',
         'a subtitle file': None}


@pytest.mark.parametrize('how', list(OPENS))
def test_the_window_counts_each_open_asked_once(tmp_path, monkeypatch, media, how):
    """The window counts each open the viewer or a client asks for once, where it is asked (asked_open): a file, a
    folder or a playlist file (whose first video the player opens after the scan as the same open), several at once
    (expanded on a worker thread), a stream; an open held while the renderer starts, which the player opens once it
    is there. The renderer's restart opens the same video again and counts nothing, nor does a subtitle file, which
    opens no video."""
    from luxacris.backend import MpvBackend
    folder, files = media
    (tmp_path / 'list.m3u8').write_text(f"#EXTM3U\n{files['Ep 2.mkv']}\n{files['Ep 1.mkv']}\n", encoding='utf-8')
    held = how.endswith('while the renderer starts')
    window, fake, restarts = restarting_window(tmp_path, monkeypatch, connect=not held)
    try:
        if not held:
            load(window, fake, files['Ep 10.mkv'])              # the open before
            fake.clear()
        before = window.asked_open
        {'a file': lambda: window.open_path(files['Ep 1.mkv']),
         'a folder': lambda: window.open_path(folder),
         'a playlist file': lambda: window.open_path(tmp_path / 'list.m3u8'),
         'several at once': lambda: window.open_paths([str(folder), str(files['Ep 10.mkv'])]),
         'a stream': lambda: window.open_stream(URL),
         'a file held while the renderer starts': lambda: window.open_path(files['Ep 1.mkv']),
         'a stream held while the renderer starts': lambda: window.open_stream(URL),
         "the renderer's restart": lambda: window.backend._lines('stderr', LOST),
         'a subtitle file': lambda: window.open_path(folder / 'Ep 1.en.srt')}[how]()
        asked = window.asked_open                               # counted when asked, before any scan has ended
        if held:
            assert playback(fake) == []
            monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
            window._ready()                                     # the renderer is there: the player opens it
        elif how == "the renderer's restart":
            deadline = time.monotonic() + 5
            while not restarts and time.monotonic() < deadline:
                QTest.qWait(5)
            window._ready()                                     # the new renderer: it opens the video again
        if OPENS[how]:
            sent(fake)
        listed(window)
        counted = how not in ("the renderer's restart", 'a subtitle file')
        assert (asked is not before, window.asked_open is asked) == (counted, True)
        assert playback(fake) == ([('loadfile', OPENS[how])] if OPENS[how] else [])
    finally:
        window.close()


def slow_look(monkeypatch, name):
    """The look at the file ``name`` (local_open.find, off the GUI thread) waits until the test sets ``release`` (a
    share slow to answer); every other look as usual -> (started, release)."""
    from luxacris import local_open
    from luxacris.app import PlayerWindow
    started, release, find = threading.Event(), threading.Event(), local_open.find

    def slow(request, library):
        if Path(str(request.path)).name == name:
            started.set()
            release.wait(10)
        return find(request, library)
    monkeypatch.setattr(local_open, 'find', slow)
    monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)
    return started, release


def slow_next(monkeypatch):
    """Next's file is found off the GUI thread, slowly, until the test sets ``release`` -> (started, release)."""
    from luxacris import local_queue
    from luxacris.app import PlayerWindow
    started, release, find = threading.Event(), threading.Event(), local_queue.Route.find

    def slow(route, step):
        if step == 1 and not release.is_set():
            started.set()
            release.wait(10)
        return find(route, step)
    monkeypatch.setattr(local_queue.Route, 'find', slow)
    monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', True)
    return started, release


def connect_now(window, monkeypatch):
    """The renderer is there: mpv connected (the window opens what it held)."""
    from luxacris.backend import MpvBackend
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    window._ready()


def so_far(runner, step=0):
    """The step's records made so far, (command, ok, error) for each action (the results file is written later)."""
    return [(entry['action']['cmd'], entry['ok'], entry.get('error', '')) for entry in runner.answers[step]['actions']]


def entry_coming(window):
    """An entry of a page's playlist asked is on its way: mpv has neither started nor refused it."""
    from luxacris.page_playlist import page_playlist_of
    return page_playlist_of(window).asked is not None


def loads(fake, count, timeout=5):
    """mpv was asked to open ``count`` files."""
    deadline = time.monotonic() + timeout
    while len(fake.named('loadfile')) < count and time.monotonic() < deadline:
        QTest.qWait(5)
    assert len(fake.named('loadfile')) >= count, playback(fake)


def slow_scan(monkeypatch, tmp_path, scan='run_scan'):
    """A folder Other (with Ep 5.mkv) whose scan (``scan``: a batch's is run_several), off the GUI thread, waits until
    the test sets ``release`` -> (the folder, started, release)."""
    from luxacris import local_queue
    other = tmp_path / 'Other'
    other.mkdir()
    (other / 'Ep 5.mkv').write_bytes(b'x' * 100)
    started, release, run = threading.Event(), threading.Event(), getattr(local_queue, scan)

    def slow(job, library):
        started.set()
        release.wait(10)
        return run(job, library)
    monkeypatch.setattr(local_queue, scan, slow)
    return other, started, release


@pytest.mark.parametrize('what', ['a file looked at', 'a folder scanned'])
def test_the_renderers_ready_leaves_a_newer_open_on_its_way_to_open(tmp_path, monkeypatch, media, what):
    """The step's Ep 1 is held for the renderer starting; the viewer opens Ep 2, still looked at (a slow share), or a
    folder, still scanned, when the renderer is there: the held Ep 1 gives way (mpv never gets it), the viewer's video
    opens once found, and it replaced the step's open."""
    _folder, files = media
    if what == 'a file looked at':
        started, release = slow_look(monkeypatch, 'Ep 2.mkv')
        asked = opens = files['Ep 2.mkv']
    else:
        asked, started, release = slow_scan(monkeypatch, tmp_path)
        opens = asked / 'Ep 5.mkv'
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    runner, channel = touring_with(window, tmp_path, STEP)
    try:
        runner.start()
        wait_until(runner, 'waiting for the video renderer to start')
        window.open_paths([str(asked)])
        newer = window.asked_open
        assert started.wait(3)
        connect_now(window, monkeypatch)
        assert window.open_on_its_way() and playback(fake) == []       # the viewer's open goes on, no Ep 1
        release.set()
        sent_file(fake, opens.name)
        load(window, fake, opens, open=False)
        settle(runner, timeout=5)
        assert playback(fake) == [('loadfile', opens.name)] and window.asked_open is newer
        assert recorded(runner) == [('open', False, f'{REPLACED} (the step stopped here)')]
    finally:
        release.set()
        runner.close()
        window.close()


def test_a_batch_of_paths_ends_an_older_look(tmp_path, monkeypatch, media):
    """The viewer opens Ep 1, still looked at (a slow share), then drops a folder and a file: that batch is the newer
    open, so the older look ends: Ep 1, found while the batch is expanded, never opens; the batch's first video
    opens."""
    _folder, files = media
    other, expanding, go_on = slow_scan(monkeypatch, tmp_path, 'run_several')
    started, release = slow_look(monkeypatch, 'Ep 1.mkv')
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        window.open_path(files['Ep 1.mkv'])
        assert started.wait(3)
        window.open_paths([str(other), str(files['Ep 10.mkv'])])
        batch = window.asked_open
        assert expanding.wait(3)
        release.set()
        QTest.qWait(300)                                        # the look's thread ends: its file is dropped
        assert playback(fake) == []
        go_on.set()
        sent_file(fake, 'Ep 5.mkv')
        assert playback(fake) == [('loadfile', 'Ep 5.mkv')] and window.asked_open is batch
    finally:
        release.set()
        go_on.set()
        window.close()


@pytest.mark.parametrize('order', ['one tick', 'the tour looks first', 'the renderer cannot start'])
def test_a_file_held_for_the_renderer_opens_after_a_newer_open_fails(tmp_path, monkeypatch, media, order):
    """The step's Ep 1 is held for the renderer starting, and the viewer opens a file that is gone: that open fails
    (the player says so), Ep 1 is the window's open again and opens once the renderer is there, and the step's
    open, seek and play run: with no turn of the event loop until Ep 1 loads, or with the tour looking at each turn
    (a renderer start takes longer than the tour's poll). A renderer that cannot start fails Ep 1's open, held for
    it, with its error."""
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch, connect=False)
    runner, channel = touring_with(window, tmp_path, STEP)
    looks = order != 'one tick'
    try:
        runner.start()
        if looks:
            wait_until(runner, 'waiting for the video renderer to start')
        window.open_path(tmp_path / 'gone.mkv')
        looked_at(window)
        assert window.error_banner.message().startswith('File not found') and window.asked_open.outcome == 'failed'
        assert Path(window.initial_source).name == 'Ep 1.mkv'      # still held
        if looks:
            QTest.qWait(3 * local_tour.POLL_MS)
        if order == 'the renderer cannot start':
            said = 'The video renderer (mpv) could not start. Reinstall the players, or restart the PC.'
            window.backend.failed = True
            window.backend.error.emit(said)
            settle(runner, timeout=5)
            assert recorded(runner)[0] == ('open', False, f'the video did not open: {said}') and playback(fake) == []
            return
        connect_now(window, monkeypatch)
        sent_file(fake, 'Ep 1.mkv')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner, timeout=5)
        assert recorded(runner) == ALL_RAN and playback(fake) == PLAYS and channel.calls == taken(*ALL_RAN)
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('how', ['too soon after the stop', 'its start fails at once'])
def test_an_open_while_the_renderer_is_stopped_fails_at_once_saying_why(tmp_path, monkeypatch, media, how):
    """The renderer stopped after a second loss soon after the first. The step's open of Ep 1 then fails at once,
    quoting the player's text: too soon, the stop's (the renderer starts again for a video played later); after
    the stop's cooldown, where the new renderer's start fails at once, that start's failure. Nothing waits for a
    renderer, and the step goes on."""
    from luxacris.backend import MpvBackend
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, STEP)
    try:
        load(window, fake, files['Ep 2.mkv'])
        window.backend._lines('stderr', LOST)                   # a loss: the renderer restarts
        QTest.qWait(30)
        window._ready()
        load(window, fake, files['Ep 2.mkv'], open=False)
        window.backend._lines('stderr', LOST)                   # another soon after: the renderer stops
        assert window.stopped_after_loss and window.backend.failed
        if how == 'its start fails at once':
            window._restarts[-1] -= window.RESTART_WINDOW_S + 1     # the stop's cooldown is over

            def cannot_start(self, start=None):
                restarts.append('cannot start')
                self.failed = True
                self.error.emit('The video renderer (mpv) could not start: the file is missing.')
            monkeypatch.setattr(MpvBackend, 'restart', cannot_start)
            said = 'The video renderer (mpv) could not start: the file is missing.'
        else:
            said = window.stopped_message()
        fake.clear()
        runner.start()
        settle(runner, timeout=2)
        refused = [('seek', False, 'no video is open'), ('play', False, 'no video is open')]
        assert recorded(runner) == [('open', False, f'the video did not open: {said}'), *refused]
        assert playback(fake) == [] and not window.restart_pending and not window.initial_source
        assert restarts == ['_start_backend'] + ['cannot start'] * (how == 'its start fails at once')
    finally:
        runner.close()
        window.close()


NOT_ADDED = f'{local_tour.SUBTITLE_NOT_ADDED}: Open a video before adding subtitles.'


@pytest.mark.parametrize('when', ['a stream still opening', 'an open held for the renderer restarting'])
def test_a_quality_change_leaves_a_newer_open_under_way_to_open(tmp_path, monkeypatch, media, when):
    """A page through yt-dlp is opening (or plays while a renderer restart is due) and the viewer's Ep 1 is under way,
    still looked at (or held for the new renderer), when the viewer changes Quality: the player's reopen of the
    stream gives way, opening nothing (the quality is kept for the open to come); Ep 1 opens, and the step's actions
    on it run."""
    from luxacris import local_ytdlp
    _folder, files = media
    held = when.startswith('an open held')
    if held:
        window, fake, restarts = restarting_window(tmp_path, monkeypatch)
        runner, channel = touring_with(window, tmp_path, [{'look_for': 'x', 'actions': [{'cmd': 'seek', 'time': 60}]}])
    else:
        started, release = slow_look(monkeypatch, 'Ep 1.mkv')
        window, fake = make_window(tmp_path, monkeypatch)
        runner, channel = touring_with(window, tmp_path, STEP)
    try:
        assert window.open_stream('http://127.0.0.1/watch') and window.loading
        if held:
            load(window, fake, 'http://127.0.0.1/watch', open=False)
            window.backend._lines('stderr', LOST)
            deadline = time.monotonic() + 5
            while not restarts and time.monotonic() < deadline:
                QTest.qWait(5)
            window.open_path(files['Ep 1.mkv'])                 # held: the restart is due
            assert window.initial_source == str(files['Ep 1.mkv'])
            runner.start()
        else:
            runner.start()
            assert started.wait(3)
        before = len(fake.named('loadfile'))
        local_ytdlp.feature_of(window).set_quality('720')
        assert local_ytdlp.feature_of(window).quality == '720' and len(fake.named('loadfile')) == before
        if held:
            assert window.initial_source == str(files['Ep 1.mkv'])
            window._ready()                                     # the new renderer opens the held Ep 1
        else:
            assert window.opening() is not None
            release.set()
        sent_file(fake, 'Ep 1.mkv')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner, timeout=5)
        assert window.local_path == str(files['Ep 1.mkv'])
        assert recorded(runner) == ([('seek', True, '')] if held else ALL_RAN) and stopped(runner) is False
    finally:
        if not held:
            release.set()
        runner.close()
        window.close()


def test_up_next_gives_way_to_an_open_being_looked_at(tmp_path, monkeypatch, media):
    """Ep 2 plays; the step opens Ep 1, still looked at (a slow share) when Ep 2 reaches its end: Up next does not
    start (no countdown, nothing opened over the step's open); Ep 1 opens, and the step's actions run."""
    from luxacris.local_app import LocalPlayerWindow
    _folder, files = media
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_SECONDS', 1)
    monkeypatch.setattr(LocalPlayerWindow, 'UP_NEXT_TICK_MS', 10)
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, STEP)
    release = None
    try:
        window.set_autoplay(True)
        load(window, fake, files['Ep 2.mkv'])
        started, release = slow_look(monkeypatch, 'Ep 1.mkv')
        runner.start()
        assert started.wait(3)
        window._event({'event': 'property-change', 'name': 'eof-reached', 'data': True})     # Ep 2 ends
        QTest.qWait(200)
        assert not window.up_next_active() and len(fake.named('loadfile')) == 1
        release.set()
        sent_file(fake, 'Ep 1.mkv')
        load(window, fake, files['Ep 1.mkv'], open=False)
        settle(runner, timeout=5)
        assert recorded(runner) == ALL_RAN and playback(fake) == [('loadfile', 'Ep 2.mkv'), *PLAYS]
    finally:
        if release is not None:
            release.set()
        runner.close()
        window.close()


@pytest.mark.parametrize('how', ['several at once', 'Open URL while a restart is due', 'Next in the playlist'])
def test_an_open_asked_ends_up_nexts_countdown(tmp_path, monkeypatch, media, how):
    """Up next counts down to Ep 2 after Ep 1: an open asked ends the countdown at once, so it never opens its video
    over that open: several videos at once (a folder among them, expanded on a worker thread), an address held for a
    restart due, Next in the playlist as soon as it is pressed (its file still being found)."""
    _folder, files = media
    folder = files['Ep 1.mkv'].parent
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    release = None
    try:
        window.set_autoplay(True)
        load(window, fake, files['Ep 1.mkv'])
        window.display.end_reached(True)            # Ep 1 at its end: Up next counts down
        window._start_up_next()
        assert window.up_next_active() and window.up_next_target == files['Ep 2.mkv']
        if how == 'several at once':
            window.open_paths([str(folder), str(files['Ep 10.mkv'])])
        elif how == 'Open URL while a restart is due':
            window.backend._lines('stderr', LOST)
            deadline = time.monotonic() + 5
            while not restarts and time.monotonic() < deadline:
                QTest.qWait(5)
            window.open_stream(URL)
            assert window.initial_source == URL
        else:
            started, release = slow_next(monkeypatch)
            window.play_neighbor(1)
        assert not window.up_next_active() and window.up_next_target is None
    finally:
        if release is not None:
            release.set()
        window.close()


WATCH = 'http://127.0.0.1/watch'        # a page through yt-dlp: no manifest is read, mpv's yt-dlp opens it


def looked_at(window, timeout=5):
    """The open being looked at (off the GUI thread) has been delivered."""
    deadline = time.monotonic() + timeout
    while window.opening() is not None and time.monotonic() < deadline:
        QTest.qWait(5)
    assert window.opening() is None


def page_playing(window, current=0):
    """A page's playlist plays entry ``current`` (test_local_addresses' PAGE), its entries known (its start-file
    again after the page's playlist)."""
    from test_local_addresses import PAGE, expanded
    assert window.open_stream(PAGE)
    expanded(window, current=current)
    expanded(window, current=current)


@pytest.mark.parametrize('during', ['the renderer starts', 'its file loads'])
@pytest.mark.parametrize('closed', [True, False], ids=['Close file', 'nothing closed it'])
def test_close_file_during_the_steps_open_ends_it_and_nothing_opens_after(tmp_path, monkeypatch, media, during,
                                                                          closed):
    """The step's Ep 1 is held for the renderer starting (or has gone to mpv and loads) when the viewer presses Close
    file (Ctrl+W): the held open is dropped (the renderer, once there, opens nothing: no load, seek or play), and the
    step's open is recorded as closed by Close file, the step stopped. With nothing closing it, Ep 1 opens (at the
    renderer's ready) and the step's actions run."""
    _folder, files = media
    starting = during == 'the renderer starts'
    window, fake = make_window(tmp_path, monkeypatch, connect=not starting)
    runner, channel = touring_with(window, tmp_path, STEP)
    try:
        runner.start()
        if starting:
            wait_until(runner, 'waiting for the video renderer to start')
            assert window.initial_source == str(files['Ep 1.mkv']) and playback(fake) == []
        else:
            sent_file(fake, 'Ep 1.mkv')
            wait_until(runner, 'waiting for the video to load')
        if closed:
            window.close_file()
            settle(runner, timeout=5)
            assert recorded(runner) == [('open', False, f'{local_tour.CLOSED} (the step stopped here)')]
            assert stopped(runner) is True
        if starting:
            connect_now(window, monkeypatch)
        if not closed:
            sent_file(fake, 'Ep 1.mkv')
            load(window, fake, files['Ep 1.mkv'], open=False)
            settle(runner, timeout=5)
        QTest.qWait(3 * local_tour.POLL_MS)
        assert playback(fake) == (([] if starting else PLAYS[:1]) if closed else PLAYS)
        assert recorded(runner) == ([('open', False, f'{local_tour.CLOSED} (the step stopped here)')] if closed
                                    else ALL_RAN)
        assert channel.calls == (taken(('open', True, '')) if closed else taken(*ALL_RAN))
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('closed', [True, False], ids=['Close file', 'nothing closed it'])
def test_close_file_while_a_renderer_restart_is_due_leaves_nothing_to_open_again(tmp_path, monkeypatch, media, closed):
    """Ep 1 plays when the renderer's restart becomes due (a lost device), and the viewer presses Close file: the new
    renderer opens nothing (the video it would open again is forgotten). With nothing closing it, it opens Ep 1 again
    where it was."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'])
        window.backend._lines('stderr', LOST)
        deadline = time.monotonic() + 5
        while not restarts and time.monotonic() < deadline:
            QTest.qWait(5)
        assert restarts and window.restart_pending
        if closed:
            window.close_file()
        fake.clear()
        window._ready()
        assert playback(fake) == ([] if closed else [('loadfile', 'Ep 1.mkv')])
    finally:
        window.close()


def test_an_address_with_nothing_to_play_is_not_opened_again_by_a_restart(tmp_path, monkeypatch):
    """An address loads when the renderer is lost (its restart is due, to open the address again), and the old mpv
    still answers: the address has no video or audio track. The player says why and shows the home page, and the new
    renderer opens nothing."""
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    try:
        assert window.open_stream(WATCH)
        restart_due(window, restarts)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        fake.reply(window, 'track-list', [])
        assert window.error_banner.message().startswith('Nothing to play at this address') and window.home_visible()
        fake.clear()
        window._ready()
        assert playback(fake) == []
    finally:
        window.close()


@pytest.mark.parametrize('held', ["the step's open loading", "a page's entry asked"])
def test_a_renderer_stopped_after_a_second_loss_fails_the_open_it_held_saying_why(tmp_path, monkeypatch, media, held):
    """The renderer is lost and restarts (its video loads again), and is lost again soon after: the player stops it
    and says why. The open it held fails with that text: the step's Ep 1, sent and loading (its record quotes it,
    and its seek and play find no video), or an entry of a page's playlist asked (nothing waits for it any more)."""
    from test_local_addresses import expanded
    _folder, files = media
    page = held == "a page's entry asked"
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    runner = None
    try:
        if page:
            page_playing(window)
        else:
            load(window, fake, files['Ep 2.mkv'])
        restart_due(window, restarts)
        window._ready()
        if page:
            expanded(window)
            window.play_neighbor(1)
            assert entry_coming(window)
        else:
            load(window, fake, files['Ep 2.mkv'], open=False)
            runner, _channel = touring_with(window, tmp_path, STEP)
            runner.start()
            sent_file(fake, 'Ep 1.mkv')
        record = window.asked_open
        window.backend._lines('stderr', LOST)                   # another soon after: the renderer stops
        said = window.error_banner.message()
        assert said.startswith('Playback stopped:') and window.stopped_after_loss
        assert (record.outcome, record.reason) == ('failed', said) and not entry_coming(window)
        if not page:
            settle(runner, timeout=5)
            refused = [('seek', False, 'no video is open'), ('play', False, 'no video is open')]
            assert recorded(runner) == [('open', False, f'the video did not open: {said}'), *refused]
    finally:
        if runner is not None:
            runner.close()
        window.close()


@pytest.mark.parametrize('quality', [False, True], ids=['nothing else', 'a Quality change meanwhile'])
def test_a_step_shown_while_a_page_entry_asked_starts_waits_for_it(tmp_path, monkeypatch, quality):
    """A page's playlist plays Entry 1; the viewer presses Next (Entry 2), and Next on the card before mpv starts
    Entry 2 (Entry 1 still plays): the new step's seek waits for Entry 2 to start and load, and then reaches it. A
    Quality change just before plays Entry 1 again, and mpv starts it after its answer to Next: the seek still waits
    for Entry 2."""
    from luxacris import local_ytdlp
    from test_local_addresses import PAGE, expanded
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, [{'look_for': 'Choose the next entry'}, {
        'look_for': 'The next entry, one minute in', 'actions': [{'cmd': 'seek', 'time': 60}]}])
    try:
        page_playing(window)
        runner.start()
        settle(runner)
        if quality:
            local_ytdlp.feature_of(window).set_quality('720')
            assert ('playlist-play-index', 'current') in fake.calls
        window.play_neighbor(1)
        request = fake.request
        assert fake.by_id[request] == ('playlist-play-index', 1) and entry_coming(window)
        runner.next()
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.running and runner.waiting == 'waiting for the video to load' and so_far(runner, 1) == []
        assert playback(fake) == [('loadfile', Path(PAGE).name)]
        window._event({'request_id': request, 'error': 'success'})     # mpv takes the command
        if quality:
            expanded(window, current=0)                         # then starts the replay, asked before Entry 2
        QTest.qWait(3 * local_tour.POLL_MS)
        assert runner.running and so_far(runner, 1) == [] and entry_coming(window)
        assert playback(fake) == [('loadfile', Path(PAGE).name)]
        expanded(window, current=1)                             # mpv starts Entry 2, and it loads
        settle(runner, timeout=5)
        assert recorded(runner, 1) == [('seek', True, '')]
        # Entry 2, asked for, plays (set as mpv starts it)
        assert playback(fake) == [('loadfile', Path(PAGE).name), ('set_property', 'pause', False),
                                  ('seek', 60.0, 'absolute+exact')]
        assert channel.calls == taken(('seek', True, ''))
    finally:
        runner.close()
        window.close()


@pytest.mark.parametrize('look', ['finds Ep 1', 'finds nothing'])
def test_an_address_with_nothing_to_play_fails_its_open_and_a_newer_look_goes_on(tmp_path, monkeypatch, media, look):
    """An address still loads when the step's Ep 1 is looked at (a slow share); it loads with no video or audio track:
    the player says why and mpv stops it, but the window stays on it while the newer open is on its way (the look
    goes on). The look finds Ep 1: it plays, the step's open loaded and its seek and play reach it. The look
    finds nothing (Ep 1 is gone): the step's open failed with its own message, the address ends (the home page), and
    the step goes on: its seek and play find no video."""
    folder, files = media
    found = look == 'finds Ep 1'
    if not found:
        files['Ep 1.mkv'].unlink()
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, STEP)
    release = None
    try:
        assert window.open_stream(WATCH)
        started, release = slow_look(monkeypatch, 'Ep 1.mkv')
        runner.start()
        assert started.wait(3)
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        fake.reply(window, 'track-list', [])
        said = window.error_banner.message()
        assert said.startswith('Nothing to play at this address') and window.opening() is not None
        assert window.stream_url == WATCH and not window.home_visible() and fake.named('stop') == [('stop',)]
        release.set()
        if found:
            sent_file(fake, 'Ep 1.mkv')
            load(window, fake, files['Ep 1.mkv'], open=False)
            settle(runner, timeout=5)
            assert recorded(runner) == ALL_RAN and playback(fake) == [('loadfile', 'watch'), *PLAYS]
            assert channel.calls == taken(*ALL_RAN)
            return
        settle(runner, timeout=5)
        gone = f"File not found: {folder / 'Ep 1.mkv'}"
        assert window.home_visible() and window.stream_url == '' and window.error_banner.message() == gone
        refused = [('seek', False, 'no video is open'), ('play', False, 'no video is open')]
        assert recorded(runner) == [('open', False, f'the video did not open: {gone}'), *refused]
        assert playback(fake) == [('loadfile', 'watch')] and channel.calls == taken(('open', True, ''), *refused)
    finally:
        if release is not None:
            release.set()
        runner.close()
        window.close()


@pytest.mark.parametrize('then', ['nothing else', 'mpv refuses it', 'a file opened', 'a file held for a renderer',
                                  'Close file', 'a new renderer', 'mpv is away'])
def test_a_page_entry_asked_is_waited_for_until_another_load_close_or_renderer_ends_it(tmp_path, monkeypatch, media,
                                                                                      then):
    """The viewer asks for a page's next entry, which mpv has not started yet, and then mpv refuses it (its open
    failed, saying mpv's error; another command refused is not it), or the viewer opens a file (its load replaces
    the page), presses Close file, or a new renderer connects: that entry will not start, and nothing waits for it
    any more. With nothing else, it is waited for until mpv starts it. With mpv away, its open fails at once."""
    from test_local_addresses import expanded
    _folder, files = media
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        page_playing(window)
        if then == 'mpv is away':
            monkeypatch.setattr(window.backend, 'command', lambda *args: None)     # nothing reaches it
        window.play_neighbor(1)
        asked, request = window.asked_open, fake.request
        assert entry_coming(window) is (then != 'mpv is away')
        if then == 'mpv refuses it':
            answer(window, fake, window.backend.command('show-text', 'x'), error='invalid parameter')
            assert entry_coming(window) and not asked.outcome
            answer(window, fake, request, error='invalid parameter')
            said = window.error_banner.message()
            assert said.startswith('mpv: invalid parameter') and (asked.outcome, asked.reason) == ('failed', said)
        elif then == 'a file opened':
            window.open_path(files['Ep 1.mkv'])
            sent_file(fake, 'Ep 1.mkv')
        elif then == 'a file held for a renderer':
            window.restart_pending = True       # a new renderer is on its way: the file waits for it
            window.open_path(files['Ep 1.mkv'])
        elif then == 'Close file':
            window.close_file()
        elif then == 'a new renderer':
            window._ready()
        assert entry_coming(window) is (then == 'nothing else')
        assert asked.outcome == {'Close file': 'closed', 'a file opened': '', 'a file held for a renderer': '',
                                 'nothing else': ''}.get(then, 'failed')
        if then == 'nothing else':
            expanded(window, current=1)
            assert not entry_coming(window)
    finally:
        window.close()


HELD_SEEK_PLAY = [{'look_for': 'First video, one minute in', 'actions': [{'cmd': 'seek', 'time': 60}, {'cmd': 'play'}]}]


def restart_due(window, restarts):
    """A lost device: the window's renderer restart is due (the new renderer opens the video again)."""
    window.backend._lines('stderr', LOST)
    deadline = time.monotonic() + 5
    while not restarts and time.monotonic() < deadline:
        QTest.qWait(5)
    assert restarts and window.restart_pending


@pytest.mark.parametrize('renderer, close', [('start', 'Close file, then Ep 2 at once'), ('start', 'Close file'),
                                             ('start', 'a warning, Close file'), ('restart', 'Close file'),
                                             ('restart', 'a file that is gone, Close file'),
                                             ('restart', 'no Close file')])
def test_close_file_during_a_hold_for_an_open_the_step_did_not_ask_for_ends_its_actions(tmp_path, monkeypatch, media,
                                                                                       renderer, close):
    """The step's seek and play wait for an open it did not ask for: the command line's Ep 1, held for the renderer
    starting, or Ep 1 that played when a renderer restart became due (a lost device: the new renderer opens it again).
    The viewer presses Close file (also after a warning the player showed meanwhile, or after opening a file that is
    gone, which failed and left the restart to open Ep 1 again) and opens Ep 2 (at once, or 0.3 s later): Close file
    ended what they waited for, so they are not run (`not run: closed by Close file`, the step stopped), and Ep 2
    opens alone. With no Close file, the viewer's Ep 2 asked during the restart is the video the renderer opens, and
    the seek and play wait for it and reach it. (A Close file before the tour ends nothing of it.)"""
    _folder, files = media
    if renderer == 'start':
        window, fake = make_window(tmp_path, monkeypatch, connect=False)
        window.close_file()
        window.open_path(files['Ep 1.mkv'])
        assert window.initial_source == str(files['Ep 1.mkv'])
    else:
        window, fake, restarts = restarting_window(tmp_path, monkeypatch)
        window.close_file()
        load(window, fake, files['Ep 1.mkv'])
        restart_due(window, restarts)
    runner, channel = touring_with(window, tmp_path, HELD_SEEK_PLAY)
    closed = close != 'no Close file'
    not_run = [('seek', False, f'not run: {local_tour.CLOSED} (the step stopped here)')]
    try:
        runner.start()
        wait_until(runner, f'waiting for the video renderer to {renderer}')
        fake.clear()
        if close.startswith('a warning'):
            window._error('mpv: Could not open the audio device')
            assert not window.error_banner.isHidden()
        elif close.startswith('a file that is gone'):
            window.open_path(tmp_path / 'gone.mkv')
            QTest.qWait(3 * local_tour.POLL_MS)
            assert window.error_banner.message().startswith('File not found') and window.restart_pending
            assert runner.running and so_far(runner) == []
        if closed:
            window.close_file()
        if not close.endswith('at once'):
            QTest.qWait(3 * local_tour.POLL_MS)
            assert runner.running is not closed and so_far(runner) == (not_run if closed else [])
        window.open_path(files['Ep 2.mkv'])
        assert window.initial_source == str(files['Ep 2.mkv'])
        QTest.qWait(3 * local_tour.POLL_MS)
        if renderer == 'start':
            connect_now(window, monkeypatch)
        else:
            window._ready()
        sent_file(fake, 'Ep 2.mkv')
        load(window, fake, files['Ep 2.mkv'], open=False)
        settle(runner, timeout=5)
        if closed:
            assert recorded(runner) == not_run and stopped(runner) is True
            assert playback(fake) == [('loadfile', 'Ep 2.mkv')] and channel.calls == []
        else:
            assert recorded(runner) == SEEK_PLAY and stopped(runner) is False
            assert playback(fake) == [('loadfile', 'Ep 2.mkv')] + PLAYS[1:]
            assert channel.calls == taken(*SEEK_PLAY)
    finally:
        runner.close()
        window.close()


def test_the_players_own_end_during_a_hold_quotes_its_error(tmp_path, monkeypatch):
    """The command line's address loads, and the step's seek and play wait for it; it loads with no video or audio
    track, so the player ends it and says why: the held seek is not run, its record quoting the address's failure (no
    Close file), and the step goes on, as after a renderer that stopped: its play finds no video."""
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, HELD_SEEK_PLAY)
    try:
        assert window.open_stream(WATCH)
        runner.start()
        wait_until(runner, 'waiting for the video to load')
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        fake.reply(window, 'track-list', [])
        said = window.error_banner.message()
        assert said.startswith('Nothing to play at this address') and window.closes == 0 and window.home_visible()
        settle(runner, timeout=5)
        none = ('play', False, 'no video is open')
        assert recorded(runner) == [('seek', False, f'not run: {said}'), none] and stopped(runner) is False
        assert playback(fake) == [('loadfile', 'watch')] and channel.calls == taken(none)
    finally:
        runner.close()
        window.close()


def test_a_video_opened_before_the_tour_that_finds_nothing_ends_the_steps_hold_with_why(tmp_path, monkeypatch):
    """--tour <file> <video>: the command line's video is still looked at (a slow share) when the step shows, and
    cannot be read (the look raises: `Cannot open <path>: <why>`): its open failed, with the player's text for it,
    and nothing plays. The held seek is not run, its record quoting that text (as for any failure of the newest open
    while nothing plays), and the step goes on: its play finds no video."""
    from luxacris import local_open
    name = 'unreadable.mkv'
    started, release = slow_look(monkeypatch, name)
    slow = local_open.find

    def unreadable(request, library):
        slow(request, library)
        raise OSError('the share went away')
    monkeypatch.setattr(local_open, 'find', unreadable)
    window, fake = make_window(tmp_path, monkeypatch)
    runner, channel = touring_with(window, tmp_path, FROM_THE_COMMAND_LINE)
    try:
        window.open_paths([str(tmp_path / name)])
        assert started.wait(3)
        runner.start()
        assert runner.running and runner.waiting == 'waiting for the video to load'
        release.set()
        settle(runner, timeout=5)
        said = window.error_banner.message()
        assert said and window.asked_open.outcome == 'failed'
        none = ('play', False, 'no video is open')
        assert recorded(runner) == [('seek', False, f'not run: {said}'), none] and stopped(runner) is False
        assert playback(fake) == [] and channel.calls == taken(none)
    finally:
        release.set()
        runner.close()
        window.close()


def hls_site(tmp_path, monkeypatch):
    """An HLS stream on a local server whose answers under /hold/ wait for ``server.release``, read by the player's own
    thread (MANIFEST_WAIT 30 s: the read ends when the test says) -> the server."""
    from luxacris import local_addresses
    from stream_server import Server
    site = tmp_path / 'site'
    for name in ('v1080', 'v720'):
        (site / name).mkdir(parents=True)
        (site / name / 'index.m3u8').write_text(MEDIA, encoding='utf-8')
    (site / 'movie.m3u8').write_text(MASTER, encoding='utf-8')
    monkeypatch.setattr(manifests, 'read_async', READ_ASYNC)           # the player's own thread, not the tests'
    monkeypatch.setattr(local_addresses, 'MANIFEST_WAIT', 30.0)
    return Server(site)


def test_an_older_addresss_manifest_read_ends_when_a_newer_open_is_asked(tmp_path, monkeypatch, media):
    """The viewer opens an HLS address, whose manifest is read from a slow server; the renderer's restart becomes due
    (a lost device) and the viewer opens Ep 1, held for it: the newer open ends the read, so the new renderer opens
    Ep 1, and the read's late answer opens nothing."""
    from luxacris import local_addresses
    _folder, files = media
    server = hls_site(tmp_path, monkeypatch)
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    streams = local_addresses.streams_of(window)
    try:
        assert window.open_stream(f'{server.address}/hold/movie.m3u8') and streams.waiting is not None
        restart_due(window, restarts)
        window.open_path(files['Ep 1.mkv'])
        newer = window.asked_open
        assert window.initial_source == str(files['Ep 1.mkv']) and streams.waiting is None
        window._ready()
        sent_file(fake, 'Ep 1.mkv')
        server.release.set()
        QTest.qWait(300)
        assert playback(fake) == [('loadfile', 'Ep 1.mkv')] and window.asked_open is newer
    finally:
        server.release.set()
        window.close()
        server.close()


@pytest.mark.parametrize('newer', ['two files dropped', 'an address held for the restart'])
def test_a_next_still_being_found_ends_when_a_newer_open_is_asked(tmp_path, monkeypatch, media, newer):
    """Ep 1 plays and the viewer presses Next in the playlist, whose file is still found (slowly, off the GUI thread)
    when the viewer drops two files, or opens an address held for the renderer's restart: the newer open ends the
    Next, so Ep 2 never opens over it, and the newer open is the one that opens."""
    _folder, files = media
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    release = None
    try:
        load(window, fake, files['Ep 1.mkv'])
        started, release = slow_next(monkeypatch)
        window._find_neighbors()                                # the buttons' own find: no open on its way
        assert started.wait(3) and window._neighbor_waiting is not None and not window.open_on_its_way()
        window.play_neighbor(1)                                 # Next waits for that find: its open is on its way
        assert window.open_on_its_way()
        fake.clear()
        if newer == 'two files dropped':
            window.open_paths([str(files['Ep 10.mkv']), str(files['Ep 2.mkv'])])
        else:
            restart_due(window, restarts)
            assert window.open_stream(WATCH) and window.initial_source == WATCH
        assert window._neighbor_waiting is None
        release.set()
        QTest.qWait(300)                                        # the Next's thread ends: its file is dropped
        if newer == 'an address held for the restart':
            window._ready()
        loads(fake, 1)
        assert playback(fake) == [('loadfile', 'Ep 10.mkv' if newer == 'two files dropped' else 'watch')]
    finally:
        if release is not None:
            release.set()
        window.close()


@pytest.mark.parametrize('newer', ["an address's manifest read", 'a file looked at'])
def test_an_old_videos_error_while_a_newer_open_is_on_its_way_leaves_the_window_to_it(tmp_path, monkeypatch, media,
                                                                                     newer):
    """Ep 1 plays when the viewer opens an HLS address, whose manifest is read from a slow server, or Ep 2, looked at
    on a slow share; Ep 1 then fails (mpv's end-file error: its share went away): the player says so, but the window
    is left to the newer open: the address and its read go on, and it loads once read; Ep 2 is not found, and Ep 1
    ends then (the home page)."""
    from luxacris import local_addresses
    _folder, files = media
    server = hls_site(tmp_path, monkeypatch)
    window, fake = make_window(tmp_path, monkeypatch)
    streams = local_addresses.streams_of(window)
    address = f'{server.address}/hold/movie.m3u8'
    release = None
    try:
        load(window, fake, files['Ep 1.mkv'])
        if newer == 'a file looked at':
            started, release = slow_look(monkeypatch, 'Ep 2.mkv')
            files['Ep 2.mkv'].unlink()
            window.open_path(files['Ep 2.mkv'])
            assert started.wait(3)
        else:
            assert window.open_stream(address) and streams.waiting is not None
        asked = window.asked_open
        window._event({'event': 'end-file', 'reason': 'error', 'file_error': 'loading failed'})
        assert window.error_banner.message() and not window.home_visible()
        fake.clear()
        if newer == 'a file looked at':
            release.set()
            looked_at(window)
            assert window.home_visible() and window.error_banner.message().startswith('File not found')
            assert fake.named('loadfile') == [] and window.asked_open.outcome == 'failed'
            return
        assert window.stream_url == address and streams.waiting is not None
        server.release.set()
        sent(fake)
        assert window.stream_url == address and not window.home_visible() and window.asked_open is asked
        window.open_path(tmp_path / 'gone.mkv')                 # an open that fails later leaves the address
        looked_at(window)
        assert window.stream_url == address and not window.home_visible()
    finally:
        if release is not None:
            release.set()
        server.release.set()
        window.close()
        server.close()


@pytest.mark.parametrize('moved', [True, False], ids=["mpv's own next entry", 'the same entry'])
def test_a_track_list_reply_is_the_play_s_that_asked_it(tmp_path, monkeypatch, moved):
    """A page's Entry 1 has loaded (its track list asked of mpv), and mpv goes on to Entry 2 itself before it
    answers: the answer, empty (Entry 2 is not loaded yet), is not Entry 2's, which goes on. The same answer while
    Entry 1 still plays says there is nothing to play there: its open failed, mpv stops it, the home page."""
    from test_local_addresses import ENTRIES
    window, fake = make_window(tmp_path, monkeypatch)
    try:
        page_playing(window)
        assert fake.queries('track-list')
        fake.clear()
        if moved:
            window.backend.current_entry = ENTRIES[1]['id']        # the backend's own at start-file
            window._event({'event': 'start-file', 'playlist_entry_id': ENTRIES[1]['id']})
        fake.reply(window, 'track-list', [])
        if moved:
            assert window.error_banner.isHidden() and not window.home_visible() and window.asked_open.outcome == ''
            assert fake.named('stop') == []
        else:
            said = window.error_banner.message()
            assert said.startswith('Nothing to play at this address') and window.home_visible()
            assert (window.asked_open.outcome, window.asked_open.reason) == ('failed', said)
            assert fake.named('stop') == [('stop',)]
    finally:
        window.close()


def test_a_restart_fails_a_page_entry_asked_and_not_started(tmp_path, monkeypatch):
    """A page's playlist plays Entry 1; the viewer asks for Entry 2 (Next), and the renderer's restart becomes due (a
    lost device) before mpv starts it: the new renderer cannot start an entry of the old one's playlist, so Entry 2's
    open fails with the restart's notice, and the restart opens the page's address again."""
    from test_local_addresses import PAGE
    window, fake, restarts = restarting_window(tmp_path, monkeypatch)
    try:
        page_playing(window)
        window.play_neighbor(1)                                 # Entry 2 asked
        asked = window.asked_open
        assert entry_coming(window)
        restart_due(window, restarts)
        fake.clear()
        window._ready()
        notice = window.renderer_notice[1] if window.renderer_notice else ''
        assert notice and (asked.outcome, asked.reason) == ('failed', notice) and not entry_coming(window)
        assert playback(fake) == [('loadfile', Path(PAGE).name)]
    finally:
        window.close()


def answer(window, fake, request, error='success', data=None):
    """mpv's reply to the command ``request``, read as the backend reads it (an error is said first: command_error)."""
    backend = window.backend
    backend.pending[request] = fake.by_id[request]
    reply = {'request_id': request, 'error': error, **({'data': data} if data is not None else {})}
    backend.lines.append(json.dumps(reply).encode('utf-8'))
    backend._dispatch()


CLOSE_DURING = {"the step's open, for the renderer to start": 'waiting for the video renderer to start',
                "a seek, for the command line's video": 'waiting for the video to load',
                'a seek, for a busy window': 'waiting for the window to be free',
                'nothing: the actions ran': ''}


@pytest.mark.parametrize('wait', list(CLOSE_DURING))
def test_close_while_a_step_waits_writes_once_that_it_no_longer_runs(tmp_path, monkeypatch, media, wait):
    """Close while the step waits, for an open of its own or with none (a seek held for the command line's video, or
    for a window something owns): the results are written once more, the step no longer running, and the wait's look,
    queued before the Close, writes nothing after it. Close once the step's actions ran writes nothing."""
    folder, files = media
    own = wait.startswith("the step's open")
    window, fake = make_window(tmp_path, monkeypatch, connect=not own)
    runner, channel = touring_with(window, tmp_path, STEP if own else FROM_THE_COMMAND_LINE)
    writes, save = [], runner.save

    def counted():
        writes.append([(step['visits'], step['running']) for step in runner.answers])
        save()
    monkeypatch.setattr(runner, 'save', counted)
    try:
        if wait == "a seek, for the command line's video":
            command_line(window, folder, files, 'a file looked at at once')
        elif wait != "the step's open, for the renderer to start":
            load(window, fake, files['Ep 1.mkv'])
        if wait == 'a seek, for a busy window':
            channel.busy = lambda: CLOSE_DURING[wait]
        runner.start()
        if CLOSE_DURING[wait]:
            wait_until(runner, CLOSE_DURING[wait])
        else:
            settle(runner)
        writes.clear()
        runner.close()
        QTest.qWait(local_tour.BUSY_MS + 3 * local_tour.POLL_MS)    # past the wait's next look
        assert writes == ([[(1, False)]] if CLOSE_DURING[wait] else [])
        assert results(runner)['steps'][0]['running'] is False
        assert recorded(runner) == {"the step's open, for the renderer to start": [('open', False, local_tour.LEFT)],
                                    'nothing: the actions ran': SEEK_PLAY}.get(wait, [])
    finally:
        runner.close()
        window.close()


def test_a_held_key_acts_once(touring):
    window, _fake, runner, _files = touring
    key_press(window, K.Key_Return)                        # Next
    settle(runner)
    assert runner.index == 1
    for key in (K.Key_Return, K.Key_Return, K.Key_Backspace, K.Key_B, K.Key_O, K.Key_H):
        key_press(window, key, repeat=True)                # a held key's repeats: dropped
    settle(runner)
    assert runner.index == 1 and not window.compare.isChecked() and not runner.folded
    assert results(runner)['steps'][1]['answer'] is None
    key_press(window, K.Key_P)                             # a note: a held Enter keeps it once
    key_press(window, K.Key_Return)
    key_press(window, K.Key_Return, repeat=True)
    assert runner.index == 1 and results(runner)['steps'][1]['answer'] == 'problem'


def test_results_are_written_off_the_gui_thread(touring, monkeypatch):
    window, _fake, runner, _files = touring
    assert runner.wait_saved()
    gate = threading.Event()
    real = Path.write_text
    on_gui_thread = []

    def slow(self, *args, **kwargs):          # the results' drive takes its time
        if local_tour.RESULTS_SUFFIX + '.' in self.name and self.suffix == '.tmp':   # its temporary file
            on_gui_thread.append(threading.current_thread() is threading.main_thread())
            gate.wait(5)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(local_tour.Path, 'write_text', slow)
    started = time.monotonic()
    QTest.keyClick(window, K.Key_O)                        # an answer: the results are written again
    QTest.keyClick(window, K.Key_B)
    assert time.monotonic() - started < 1                  # the keys did not wait for the drive
    assert runner.card.answer.text() == 'Your answer: OK' and window.compare.isChecked()
    gate.set()
    assert runner.wait_saved()
    assert on_gui_thread and not any(on_gui_thread)
    assert results(runner)['steps'][0]['answer'] == 'ok'


def test_a_note_typed_at_the_native_window_is_the_notes(touring, monkeypatch):
    """Qt gives a key to the native window first, where the player's key filter acts on its bindings: the
    tour takes the keys there, so the letters the player binds (S, A, M, F, the digits, Space) are typed into
    the note and act on nothing else."""
    window, fake, runner, _files = touring
    window.show()                                          # off-screen: a native window to type at
    QTest.qWait(20)
    # The player's key filter acts only for its active window, as the user's is during a tour (never
    # activated here: the window says it is).
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))
    handle = window.windowHandle()
    assert handle is not None
    muted, full = window.mute.isChecked(), window.isFullScreen()
    QTest.keyClick(handle, K.Key_P)
    assert runner.note_text == '' and runner.card.note.isVisible() and runner.card.note_hint.isVisible()
    # Deliver each press to the native window synchronously. Only the reads we run between keys can intervene.
    def press(key, text=''):
        windows_key(handle, key, Qt.KeyboardModifier.NoModifier, text)

    fake.reply(window, 'display-sync-active', False)               # settle any queries from before the note
    before = len(fake.calls)
    for char in 'samf 1bx':
        press(ord(char.upper()), char)
    assert runner.note_text == 'samf 1bx'
    assert shown(runner.card.note) == 'Note: samf 1bx▏'            # drawn as it is typed, with a caret

    polled = len(fake.calls)
    window._refresh_feature().poll_sync()
    fake.reply(window, 'display-sync-active', True)                # also asks for the speed correction
    window.drops_timer.timeout.emit()
    for prop in window.AUDIO_QUERY:
        window._ask_audio(prop)
    window.audio_extras._query_output()
    reads = ([('get_property', prop) for prop in local_refresh.SYNC_POLLED]
             + [('expand-text', picture_status.DROPS_TEXT)]
             + [('get_property', prop) for prop in window.AUDIO_QUERY]
             + [('get_property', 'audio-out-params')])
    assert fake.calls[polled:] == reads

    press(K.Key_Backspace)                                         # deletes a character (not Normal speed)
    assert runner.note_text == 'samf 1b'
    assert (window.mute.isChecked(), window.isFullScreen(), window.compare.isChecked()) == (muted, full, False)
    press(K.Key_Escape)                                            # drops the note
    assert runner.note_text is None and not runner.card.note.isVisible()
    press(K.Key_P, 'p')
    press(K.Key_O, 'o')
    press(K.Key_K, 'k')
    press(K.Key_Return)                                            # keeps the second note
    assert fake.calls[before:] == reads
    assert results(runner)['steps'][0]['note'] == 'ok' and runner.index == 0
    QTest.keyClick(handle, K.Key_O)                                 # the tour's keys at the native window too
    assert results(runner)['steps'][0]['answer'] == 'ok'


def windows_key(target, key, modifiers, text, virtual=0):
    """A press as Windows gives it to Qt: Ctrl+S types the control character U+0013, not 's'."""
    for kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
        QApplication.sendEvent(target, QKeyEvent(kind, key, modifiers, 0, virtual, 0, text))


def test_a_chord_typed_into_a_note_stays_the_players(touring, tmp_path, monkeypatch):
    """While a note is typed, a Ctrl or Alt chord that types no character (Ctrl+S, Ctrl+Right, Alt+F4) is
    the player's or Windows' still; AltGr (Ctrl+Alt on Windows) typing a character types it."""
    window, fake, runner, _files = touring
    window.show()
    QTest.qWait(20)
    monkeypatch.setattr(QApplication, 'activeWindow', staticmethod(lambda: window))
    handle = window.windowHandle()
    M = Qt.KeyboardModifier
    QTest.keyClick(handle, K.Key_P)
    QTest.keyClick(handle, K.Key_A)
    before = len(fake.calls)
    windows_key(handle, K.Key_S, M.ControlModifier, '\x13')               # Ctrl+S: a screenshot
    template, = [call[2] for call in fake.calls[before:] if call[:2] == ('set_property', 'screenshot-template')]
    assert runner.note_text == 'a' and Path(template.replace('%%', '%')).parent == tmp_path / 'shots'
    for key, modifiers in ((K.Key_Right, M.ControlModifier), (K.Key_F4, M.AltModifier)):
        event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers, '')
        assert runner.eventFilter(handle, event) is False                   # not the note's
        override = QKeyEvent(QEvent.Type.ShortcutOverride, key, modifiers, '')
        assert runner.eventFilter(handle, override) is False
    windows_key(handle, K.Key_At, M.ControlModifier | M.AltModifier, '@')  # AltGr+Q on a German layout
    assert runner.note_text == 'a@'
    QTest.keyClick(handle, K.Key_Escape)


def test_o_and_p_work_on_a_layout_without_latin_letters(touring):
    """On a Cyrillic layout Qt names the P key by its letter (З); the tour matches its virtual key too."""
    window, _fake, runner, _files = touring
    if os.name != 'nt':
        pytest.skip('virtual keys are matched on Windows')
    window.show()
    QTest.qWait(20)
    windows_key(window, 0x417, Qt.KeyboardModifier.NoModifier, 'з', virtual=0x50)        # P: a note
    assert runner.note_text == ''
    windows_key(window, 0x417, Qt.KeyboardModifier.NoModifier, 'з', virtual=0x50)        # then a letter
    assert runner.note_text == 'з'
    QTest.keyClick(window, K.Key_Escape)
    windows_key(window, 0x429, Qt.KeyboardModifier.NoModifier, 'щ', virtual=0x4F)        # O: OK
    assert results(runner)['steps'][0]['answer'] == 'ok'
    windows_key(window, 0x420, Qt.KeyboardModifier.NoModifier, 'р', virtual=0x48)        # H: Fold
    assert runner.folded


def held(runner, monkeypatch):
    """Show the window with its card sized only by the test's own fit: a move or resize of the window
    that Windows delivers late would fit the card to the window's size instead."""
    runner.window.show()
    QTest.qWait(20)
    monkeypatch.setattr(runner.card, 'follow', lambda: None)


def inside(card, label):
    """``label`` is within the card and as wide as its longest unbreakable part: nothing runs past the edge."""
    left = label.mapTo(card, label.rect().topLeft()).x()
    assert left + label.width() <= card.width(), label.objectName()
    assert label.minimumSizeHint().width() <= label.width(), label.objectName()


def test_a_long_word_in_a_note_and_the_answer_wraps_inside_the_card(touring, monkeypatch):
    window, _fake, runner, _files = touring
    held(runner, monkeypatch)
    card = runner.card
    card.restyle(1.0)
    runner.note_text = 'x' * 150
    runner.render()
    card.fit(1280 - 32, 600, 640)
    whole(card)
    inside(card, card.note)
    assert shown(card.note) == 'Note: ' + 'x' * 150 + '▏'
    runner.keep_note()                                                     # the answer line quotes it
    card.fit(1280 - 32, 600, 640)
    assert shown(card.answer) == 'Your answer: Problem · ' + 'x' * 150
    whole(card)
    inside(card, card.answer)
    assert card.width() == local_tour.WIDTH                                # not widened by the word


def test_a_sentence_in_a_note_keeps_its_words_whole(touring, monkeypatch):
    """Only a word too long for a line breaks anywhere; a sentence wraps at its spaces."""
    window, _fake, runner, _files = touring
    sentence = 'the edges are soft and blurry whenever the camera pans across the bright sky at the top'
    assert local_tour.wrap_long_words(sentence) == sentence
    assert local_tour.wrap_long_words('x' * 30) == 'x' * 30
    assert local_tour.wrap_long_words('a ' + 'y' * 31) == 'a ' + local_tour.ZERO_WIDTH.join('y' * 31)
    held(runner, monkeypatch)
    card = runner.card
    card.restyle(1.0)
    runner.note_text = sentence
    runner.render()
    card.fit(1280 - 32, 600, 640)
    assert card.note.text() == f'Note: {sentence}▏'                  # no break inside a word
    runner.keep_note()
    assert card.answer.text() == f'Your answer: Problem · {sentence}'
    card.fit(1280 - 32, 600, 640)
    whole(card)


def test_problem_closes_an_open_settings_sheet(touring):
    window, _fake, runner, _files = touring
    window.show()
    window.toggle_block('video')
    QTest.qWait(20)
    assert window.settings_menu.isVisible()
    runner.card.bad.click()
    assert runner.note_text == '' and not window.settings_menu.isVisible()


LONG_TITLE = 'Motion Smooth: the picture right after a start'        # 46 characters
# Longer than any "Look for" a tour should need (over 446 characters).
LONG_LOOK = ('Play a video of your own and watch the whole picture from the start of the scene. ' * 5
             + 'Then look for the same thing once more.')


def whole(card):
    """Every text and button of the card shows whole: each label as tall as its wrapped text, inside the card."""
    card.layout().activate()
    card.body.layout().activate()
    QApplication.processEvents()
    for label in (card.caption, card.title, card.look, card.showing, card.answer, card.note, card.note_hint):
        if label.isHidden():
            continue
        assert label.height() >= label.heightForWidth(label.width()), label.objectName()
    for button in (card.back, card.flip, card.fold, card.ok, card.bad, card.next):
        if button.isHidden():
            continue
        top_left = button.mapTo(card, button.rect().topLeft())
        assert card.rect().contains(top_left) and card.rect().contains(top_left + button.rect().bottomRight())
        assert button.width() >= button.sizeHint().width(), button.text()     # no button text cut off


@pytest.mark.parametrize('k, width, height', [
    (1.0, 1280, 650),        # a maximized window on a 4K TV at 300 %
    (1.0, 960, 540),         # a smaller window
    (2.0, 2560, 1440),       # full screen on a 4K TV at 150 % (ui_scale 2)
    (3.0, 3840, 2160),       # full screen on a 4K TV at 100 % (ui_scale 3)
    (1.0, 1280, 420),        # a low window: a wider card
])
def test_the_longest_texts_show_whole(touring, monkeypatch, k, width, height):
    from luxacris.player_ui import status_band
    window, _fake, runner, _files = touring
    assert len(LONG_LOOK) >= 446
    runner.save_problem = 'the answers could not be saved to eye check.results.json: Access is denied'
    held(runner, monkeypatch)
    card = runner.card
    margin = round(local_tour.MARGIN * k)
    room = height - status_band(height) - 2 * margin
    # The card is sized again for each text, as the steps change it (shorter, then longer, then typing).
    shorter = LONG_LOOK[:LONG_LOOK.index(' Play', 250)]
    for look, typing in ((LONG_LOOK, None), (shorter, None), (LONG_LOOK, None),
                         (LONG_LOOK, 'the edges of the subtitles are soft')):
        runner.tour['steps'][0].update(title=LONG_TITLE, look_for=look)
        runner.note_text = typing
        runner.render()
        card.restyle(k)
        card.fit(width - 2 * margin, room, width // 2)
        assert card.height() <= room
        assert card.width() == round(local_tour.WIDTH * k) or card.width() <= width // 2
        if height == 420 and look == LONG_LOOK:
            assert card.width() > local_tour.WIDTH                  # too tall at 380 px: wider, not cut
        whole(card)
        assert not card.problem.isHidden()                          # the save problem is one of the texts
        bar = card.scroll.verticalScrollBar().maximum()
        if height == 420 and typing:
            # With the note too, the widest card (half the window) is too tall (measured 23 px): its text
            # scrolls, the note and the buttons stay whole
            assert card.width() == width // 2 and bar > 0
        else:
            assert bar == 0, 'the text scrolls although the card fits'


def test_a_card_too_tall_for_any_width_scrolls_its_text(touring, monkeypatch):
    from luxacris.player_ui import status_band
    window, _fake, runner, _files = touring
    runner.tour['steps'][0].update(title=LONG_TITLE, look_for=LONG_LOOK)
    held(runner, monkeypatch)
    card = runner.card
    runner.note_text = 'soft'
    runner.render()
    card.restyle(1.0)
    room = 300 - status_band(300) - 32
    card.fit(640 - 32, room, 320)
    assert card.height() <= room
    whole(card)
    assert card.scroll.verticalScrollBar().maximum() > 0          # the text scrolls; the note and buttons stay


def test_a_tour_started_again_on_a_window_leaves_one_card(tmp_path, monkeypatch, media):
    window, _fake = make_window(tmp_path, monkeypatch)
    try:
        tour = write_tour(tmp_path, [{'look_for': 'one', 'actions': []}, {'look_for': 'two', 'actions': []}])
        window.tour = local_tour.start(window, tour)
        first = window.tour
        settle(first)
        first.answer('ok')
        window.tour = local_tour.start(window, tour)
        window.show()
        QTest.qWait(20)
        settle(window.tour)
        window.tour.answer('problem')
        window.tour.next()
        QTest.qWait(20)
        cards = [w for w in QApplication.topLevelWidgets() if isinstance(w, local_tour.TourCard) and w.isVisible()]
        assert first.closed and cards == [window.tour.card]
        # The older tour's answers are kept: the new one writes beside them.
        assert first.results_file == results_path(tour)
        assert window.tour.results_file == results_path(tour).with_name('eye check.results-2.json')
        assert results(first)['steps'][0]['answer'] == 'ok'
        assert results(window.tour)['steps'][0]['answer'] == 'problem'
        second = window.tour
        window.tour = local_tour.start(window, tour)                        # and a third beside both
        assert window.tour.results_file == results_path(tour).with_name('eye check.results-3.json')
        assert results(second)['steps'][0]['answer'] == 'problem'
    finally:
        if window.tour:
            window.tour.close()
        window.close()


def test_the_card_keeps_clear_of_the_console(touring, monkeypatch):
    """The console, shown when the pointer moves, never covers the card's buttons: the card ends above it."""
    from PySide6.QtCore import QPoint
    window, _fake, runner, _files = touring
    runner.tour['steps'][0].update(title=LONG_TITLE, look_for=LONG_LOOK)
    held(runner, monkeypatch)
    runner.render()
    card, video = runner.card, window.video
    for height in range(360, 761, 20):          # each height a card of another size meets the console
        window.resize(1280, height)
        QTest.qWait(10)
        card.place()
        console_top = video.mapToGlobal(QPoint(0, video.height() - window.controls.bar_height())).y()
        assert card.y() + card.height() <= console_top, height
        whole(card)
    # A new scale (full screen on a 4K screen) placed before the console has taken it: its height at the new scale.
    from luxacris import player_ui
    window.resize(1280, 720)                    # a card that fills its room
    QTest.qWait(30)
    window.controls.timer.stop()                # the console keeps its old scale until the card is placed
    monkeypatch.setattr(player_ui, 'ui_scale', lambda _p: 2.0)
    card.place()
    console_top = video.mapToGlobal(QPoint(0, video.height() - round(player_ui.Controls.HEIGHT * 2))).y()
    assert window.controls.k == 1.0
    assert card.k == 2.0 and card.y() + card.height() <= console_top


@pytest.mark.parametrize('own', [True, False])
def test_close_at_the_end_closes_the_window_the_tour_opened(tmp_path, monkeypatch, media, own):
    window, _fake = make_window(tmp_path, monkeypatch)
    tour = write_tour(tmp_path, [{'look_for': 'one', 'actions': []}])
    if own:
        runner = window.tour = local_tour.start(window, tour)     # --tour: the window is the tour's own
    else:
        runner = local_tour.TourRunner(window, load_tour(tour), results_path(tour))
        runner.start()
    window.show()
    QTest.qWait(20)
    settle(runner)
    runner.next()                                       # Finish
    assert runner.finished and window.isVisible()
    runner.next()                                       # Close
    QTest.qWait(20)
    assert runner.closed
    assert window.isVisible() is not own
    assert results(runner)['finished']
    window.close()
