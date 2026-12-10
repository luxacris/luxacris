# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's video controls, the local player's: Video ▸ Chapters with YouTube's chapters and their
marks on the seek bar, Picture size (local_view.WindowViewFeature, per video), Screenshots (one setting for both
players, a video named after its title, Private video for a private window's), Window size, and what the page
forwards or gets of them (the view action, the keys). Playback speed: tests/test_local_speed.py."""
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMenu

from luxacris import local_view, settings_check, view_math
from luxacris.player_ui import ElideLabel, MenuRow
from isolation import require_isolated

VIDEO = 'aqz-KE-bpKQ'
URL = f'https://www.youtube.com/watch?v={VIDEO}'
OTHER = 'https://www.youtube.com/watch?v=Ab3_dE5-gH7'
CHAPTERS = [{'start': 0.0, 'end': 60.0, 'title': 'Intro'}, {'start': 60.0, 'end': 200.0, 'title': 'Main'},
            {'start': 200.0, 'end': 300.0, 'title': 'End credits'}]
HD = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080}
FIT = [('set_property', key, value) for key, value in view_math.view_properties().items()]


@pytest.fixture(scope='module', autouse=True)
def qt():
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, monkeypatch, settings=None):
    require_isolated('test_youtube_video.make_window')
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    # the screenshot names' room (view_math.PATH_LIMIT) the same at every pytest depth
    monkeypatch.setattr(view_math, 'PATH_LIMIT', len(str(tmp_path)) + 1 + 259)
    store = QSettings(str(tmp_path / 'youtube.ini'), QSettings.Format.IniFormat)
    for key, value in {'screenshot/folder': str(tmp_path / 'shots'), **(settings or {})}.items():
        store.setValue(key, value)
    w = PlayerWindow(settings=store)
    w.calls, w.shown, w.asked = [], [], iter(range(1, 1000))
    monkeypatch.setattr(w.backend, 'command', lambda *args: w.calls.append(args))
    monkeypatch.setattr(w.backend, 'command_async', lambda *args: w.calls.append(args) or next(w.asked))
    monkeypatch.setattr(type(w.backend), 'connected', property(lambda self: True))
    monkeypatch.setattr(w, 'show_text', lambda text, *_: w.shown.append(text))
    return w


@pytest.fixture
def window(tmp_path, monkeypatch):
    w = make_window(tmp_path, monkeypatch)
    yield w
    w.settings_menu.hide()
    w.close()


def play(w, source=URL, title='Talk', duration=300.0):
    """A video loaded as mpv reports it: its title, picture, video track and duration, then file-loaded."""
    w.source = source
    w.source_titles['force-media-title'] = title
    w.loaded = True
    w.video_params = dict(HD)
    w.media_tracks = [{'type': 'video', 'id': 1, 'selected': True}]
    w._event({'event': 'property-change', 'name': 'duration', 'data': duration})
    w._event({'event': 'file-loaded'})


def view(w):
    return local_view.feature_of(w)


def rows(menu):
    """(title, value) of each row of the open page, back row excluded."""
    return [(b.property('title'), (labels[1].full_text if len(labels := b.findChildren(ElideLabel)) > 1 else ''))
            for b in menu.body.findChildren(MenuRow) if b.property('title')][1:]


def sets(w):
    return [c for c in w.calls if c[0] == 'set_property']


# ---------------------------------------------------------------- chapters
def test_the_video_page_lists_youtubes_chapters_and_a_pick_plays_one(window):
    play(window)
    menu = window.settings_menu
    menu.open_page('video')
    assert [title for title, _ in rows(menu)] == ['Picture size', 'Refresh rate', 'Screenshots'], 'no chapters, no row'
    window.chapters, window.position = CHAPTERS, 70.0
    menu.options('video')
    assert rows(menu)[0] == ('Chapters', '2/3')
    menu.options('chapters')
    assert rows(menu) == [('Intro', '0:00'), ('Main', '1:00'), ('End credits', '3:20')]
    ticked = [b.property('title') for b in menu.body.findChildren(MenuRow) if b.property('marked')]
    assert ticked == ['Main']
    next(b for b in menu.body.findChildren(MenuRow) if b.property('title') == 'End credits').click()
    assert window.calls[-1] == ('seek', 200.0, 'absolute+exact') and window.shown[-1] == 'Chapter 3/3 · End credits'
    assert not menu.isVisible()
    menu.open_page('chapters')
    menu.go_back()
    assert menu.page == 'video'
    window.calls.clear()
    window.select_chapter(3)            # a pick from a page drawn before the video had fewer chapters
    assert window.calls == []


def test_an_open_video_or_chapters_page_follows_the_chapter_playing(window):
    play(window)
    window.chapters, window.position = CHAPTERS, 10.0
    menu = window.settings_menu
    for page, before, after in (('video', ('Chapters', '1/3'), ('Chapters', '2/3')),
                                ('chapters', ('Intro', '0:00'), ('Main', '1:00'))):
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 10.0})
        menu.open_page(page)
        ticked = lambda: [b.property('title') for b in menu.body.findChildren(MenuRow) if b.property('marked')]
        assert before in rows(menu) and (page == 'video' or ticked() == ['Intro'])
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': 70.0})
        QApplication.processEvents()
        assert after in rows(menu) and (page == 'video' or ticked() == ['Main'])
        menu.hide()


def test_youtubes_chapters_mark_the_seek_bar_and_a_new_video_clears_them(window):
    play(window, duration=400.0)
    window._event({'event': 'property-change', 'name': 'storyboard',
                   'data': {'video': VIDEO, 'chapters': CHAPTERS, 'storyboard': None}})
    assert window.seek.marks == [60.0 / 400, 200.0 / 400]
    window._event({'event': 'property-change', 'name': 'duration', 'data': 300.0})
    assert window.seek.marks == [60.0 / 300, 200.0 / 300]
    window._new_video()
    assert window.seek.marks == []


def test_the_chapter_playing_is_drawn_again_as_the_video_moves_into_another(window, monkeypatch):
    play(window)
    window.chapters = CHAPTERS
    drawn = []
    monkeypatch.setattr(window.settings_menu, 'refresh_status', lambda: drawn.append(window.position))
    for position in (10.0, 20.0, 61.0, 62.0, 250.0, 5.0):
        window._event({'event': 'property-change', 'name': 'time-pos', 'data': position})
    assert drawn == [10.0, 61.0, 250.0, 5.0]


# ---------------------------------------------------------------- picture size
def test_picture_size_is_on_the_video_page_while_a_video_plays(window):
    menu = window.settings_menu
    menu.open_page('video')
    assert [title for title, _ in rows(menu)] == ['Refresh rate', 'Screenshots']
    play(window)
    menu.options('video')
    assert rows(menu)[0] == ('Picture size', 'Fit') and rows(menu)[-1] == ('Screenshots', 'JPEG')


def test_picture_size_picks_reach_mpv_and_w_steps_the_sizes(window):
    play(window)
    menu = window.settings_menu
    menu.open_page('view')
    assert rows(menu) == [('Fit', ''), ('Fill', ''), ('Crop 2.39:1', ''), ('Crop 1.85:1', ''), ('Auto crop', ''),
                          ('Zoom in', '100 %'), ('Zoom out', ''), ('Aspect ratio', 'Auto · 16:9')]
    menu.go_back()
    assert menu.page == 'video'
    menu.options('view')
    next(b for b in menu.body.findChildren(MenuRow) if b.property('title') == 'Fill').click()
    assert ('set_property', 'panscan', '1') in window.calls and menu.page == 'view' and window.shown == []
    window.key_callback('picture_size', None)()
    assert view(window).mode == 'crop-2.39' and window.shown[-1] == 'Picture: Crop 2.39:1'
    assert ('set_property', 'video-crop', '1920x804+0+138') in window.calls
    window.calls.clear()
    view(window).change_view({'zoom': 1})
    assert sets(window) == [('set_property', 'video-zoom', '0.1')] and window.shown[-1] == 'Zoom 107 %'
    menu.options('view')
    assert rows(menu)[5:8] == [('Zoom in', '107 %'), ('Zoom out', ''), ('Reset zoom', '')]
    view(window).change_view({'aspect': '4:3'})
    assert ('set_property', 'video-aspect-override', '4:3') in window.calls and window.shown[-1] == 'Aspect ratio: 4:3'


def test_an_open_picture_size_page_follows_the_picture(window):
    """Its rows say what the picture is: Aspect ratio follows the video's shape once mpv reports it."""
    play(window)
    window.video_params = None
    menu = window.settings_menu
    menu.open_page('view')
    assert rows(menu)[-1] == ('Aspect ratio', 'Auto · …')
    window._event({'event': 'property-change', 'name': 'video-params', 'data': dict(HD)})
    QApplication.processEvents()
    assert rows(menu)[-1] == ('Aspect ratio', 'Auto · 16:9')


def test_each_video_starts_at_fit_and_a_reload_keeps_its_size(window):
    play(window)
    view(window).set_mode('fill', osd=False)
    window.calls.clear()
    window._event({'event': 'end-file', 'reason': 'stop'})
    assert sets(window) == FIT                 # what the local player's file-local options do: mpv back to Fit
    window.calls.clear()
    play(window)                               # the same video again (another quality)
    assert view(window).mode == 'fill' and ('set_property', 'panscan', '1') in window.calls
    window._event({'event': 'end-file', 'reason': 'stop'})
    play(window, OTHER)
    assert view(window).mode == 'fit' and view(window).view_text() == 'Fit'
    view(window).set_mode('fill', osd=False)
    window.calls.clear()
    window._event({'event': 'end-file', 'reason': 'error'})     # it failed: nothing of it stays
    assert sets(window)[-4:] == FIT and view(window).mode == 'fit'


def test_auto_crop_chosen_in_either_player_starts_the_next_video_and_says_why_a_stream_is_not_checked(window,
                                                                                                    monkeypatch):
    from luxacris import crop_check
    monkeypatch.setattr(crop_check, 'ENABLED', True)        # as shipped: a stream is not checked all the same
    monkeypatch.setattr(crop_check.CropCheck, 'start', lambda *a: pytest.fail('a stream was checked'))
    play(window)
    window.settings.setValue('view/auto_crop', True)       # the local player's choice, one setting for both
    window.shown.clear()
    play(window, OTHER)
    assert view(window).mode == 'auto' and view(window).view_text() == 'Auto crop · not checked: not a file on this PC'
    view(window).set_mode('fit', osd=False)
    assert window.settings.value('view/auto_crop') in (False, 'false')


# ---------------------------------------------------------------- screenshots
def test_a_screenshot_of_a_youtube_video_is_named_after_its_title(window, tmp_path):
    play(window, title='Talk: Q&A / part 1?')
    window.position = 62.5
    window.key_callback('screenshot', None)()
    assert window.calls[-1] == ('screenshot', 'scaled+subtitles')
    template = next(c[2] for c in reversed(window.calls) if c[:2] == ('set_property', 'screenshot-template'))
    assert template == str(tmp_path / 'shots' / 'Talk Q&A part 1 0-01-02.500')
    view(window).event({'request_id': 1, 'error': 'success'})
    assert window.shown[-1] == 'Screenshot saved · Talk Q&A part 1 0-01-02.500.jpg'


def test_a_private_windows_video_is_named_private_video_and_a_local_file_by_its_name(window, tmp_path):
    window.journal.private_video = VIDEO
    play(window)
    window.position = 1.0
    window.key_callback('screenshot_plain', None)()
    template = next(c[2] for c in reversed(window.calls) if c[:2] == ('set_property', 'screenshot-template'))
    assert template == str(tmp_path / 'shots' / 'Private video 0-00-01.000') and window.calls[-1][-1] == 'scaled'
    window.journal.private_video = None
    view(window).event({'request_id': 1, 'error': 'success'})
    play(window, str(tmp_path / 'Holiday 2026.mkv'))
    window.key_callback('screenshot', None)()
    template = next(c[2] for c in reversed(window.calls) if c[:2] == ('set_property', 'screenshot-template'))
    assert template == str(tmp_path / 'shots' / 'Holiday 2026 0-00-01.000')


def test_the_screenshots_page_and_row_show_the_choices_before_a_video(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch, {'screenshot/format': 'png'})
    try:
        menu = window.settings_menu
        menu.open_page('video')
        assert rows(menu)[-1] == ('Screenshots', 'PNG')
        menu.options('screenshots')
        titles = [title for title, _ in rows(menu)]
        assert titles[:2] == ['JPEG', 'PNG (lossless)'] and titles[-3:] == ['Change…', 'Open', 'Default']
        menu.go_back()
        assert menu.page == 'video'
    finally:
        window.settings_menu.hide()
        window.close()


def test_a_new_mpv_asks_no_shot_of_the_one_before(window):
    play(window)
    window.key_callback('screenshot', None)()               # mpv never answers it: it is replaced
    window.key_callback('screenshot', None)()
    assert sum(c[0] == 'screenshot' for c in window.calls) == 1
    window.mpv_arguments()
    window.key_callback('screenshot', None)()
    assert sum(c[0] == 'screenshot' for c in window.calls) == 2


def test_a_screenshot_while_nothing_plays_says_why(window):
    window.key_callback('screenshot', None)()
    assert window.shown == ['Screenshot: open a video first'] and window.calls == []


def test_screenshot_choices_are_one_setting_for_both_players(tmp_path, monkeypatch):
    """Format, HDR and folder are the shared store's: the local player's saved before they were shared come across,
    and a change in one player is what the other's next video uses."""
    from luxacris import app_ids
    monkeypatch.setattr(settings_check, '_TEST_DIRECTORY', tmp_path)
    shared = settings_check.open_store(app_ids.PICTURE_SCOPE)
    shared.setValue('imported', True)       # shared since an earlier version, before the screenshots' choices were
    shared.sync()
    local = settings_check.open_store(app_ids.LOCAL_SCOPE)
    local.setValue('screenshot/format', 'png')
    local.setValue('screenshot/folder', str(tmp_path / 'mine'))
    local.sync()
    youtube = settings_check.PlayerSettings(app_ids.BROWSER_SCOPE, lambda _: None)
    assert (youtube.value('screenshot/format'), youtube.value('screenshot/folder')) == ('png', str(tmp_path / 'mine'))
    other = settings_check.PlayerSettings(app_ids.LOCAL_SCOPE, lambda _: None)
    other.setValue('screenshot/hdr_output', 'sdr')
    assert youtube.value('screenshot/hdr_output') == 'sdr' and not youtube.private.contains('screenshot/hdr_output')


def test_a_video_takes_the_other_players_screenshot_choices_since(window, tmp_path):
    play(window)
    window.settings.setValue('screenshot/format', 'png')     # chosen in the local player meanwhile
    window.settings.setValue('screenshot/folder', str(tmp_path / 'other'))
    assert view(window).shot_format == 'jpg'
    play(window, OTHER)
    assert view(window).shot_format == 'png' and view(window).screenshot_folder() == tmp_path / 'other'


# ---------------------------------------------------------------- the right-click menu and window size
def test_the_right_click_menu_has_window_size_and_the_screenshots(window, monkeypatch):
    def entries():
        context = QMenu(window)
        window.context_actions(context)
        found = {a.text().split('\t')[0]: a for a in context.actions()}
        context.deleteLater()
        return found
    found = entries()
    assert not found['Window size'].isEnabled() and not found['Screenshot'].isEnabled()
    assert found['Open screenshot folder'].isEnabled()
    play(window)
    found = entries()
    assert found['Window size'].isEnabled() and found['Screenshot'].isEnabled()
    sizes = [a.text() for a in found['Window size'].menu().actions()]
    assert sizes == ['50 %\tAlt+0', '100 %\tAlt+1', '200 %\tAlt+2', 'Fit the screen']
    asked = []
    monkeypatch.setattr(window, 'size_window', lambda scale: asked.append(scale))
    found['Window size'].menu().actions()[3].trigger()
    window.key_callback('size_200', None)()
    assert asked == [None, 2.0]


# ---------------------------------------------------------------- the page
@pytest.fixture
def bridge(tmp_path, monkeypatch):
    import os
    from luxacris.browser_bridge import BrowserBridge
    w = make_window(tmp_path, monkeypatch)
    b = BrowserBridge(w, name=f'luxacris-video-{os.getpid()}-{id(w)}')
    b.page_video = VIDEO
    yield b
    b.close()
    w.settings_menu.hide()
    w.close()


def test_the_page_gets_picture_size_while_a_video_plays_and_changes_it_with_the_view_action(bridge):
    w = bridge.window
    assert 'view' not in bridge.state()['menuRows']
    play(w)
    assert bridge.state()['menuRows']['view'] == {'title': 'Picture size', 'value': 'Fit'}
    reply = bridge.handle({'action': 'view', 'video': VIDEO, 'value': {'mode': 'fill'}, 'page': 'view'})
    assert view(w).mode == 'fill' and reply['menuRows']['view']['value'] == 'Fill'
    assert [r['title'] for r in reply['pages']['view']['rows'] if r.get('checked')] == ['Fill']
    assert (reply['pages']['view']['parent'], reply['pages']['view']['value']) == ('main', 'Fill')
    bridge.handle({'action': 'view', 'video': VIDEO, 'value': {'aspect': '16:9'}, 'page': 'view'})
    assert view(w).aspect == '16:9'
    for bad in ({'mode': 'zoom'}, {'zoom': 2}, {'zoom': True}, {'zoom': 1.0}, {'aspect': '21:9'}, {'mode': ['fit']},
                {'size': 'fit'}):
        with pytest.raises(ValueError, match='Unsupported picture size change'):
            bridge.handle({'action': 'view', 'video': VIDEO, 'value': bad})
    for bad in ({'mode': 'fit', 'zoom': 1}, {}, ['fit'], 'fit'):
        with pytest.raises(ValueError, match='Expected a picture size change'):
            bridge.handle({'action': 'view', 'video': VIDEO, 'value': bad})


def test_the_page_gets_the_players_speed_page_and_sets_its_steps(bridge):
    w = bridge.window
    play(w)
    reply = bridge.handle({'action': 'page', 'video': VIDEO, 'value': 'speed', 'page': 'speed'})
    [row] = reply['pages']['speed']['rows']
    assert row['value'] == '1×' and [s['change'] for s in row['steps'] if s['checked']] == [1.0]
    reply = bridge.handle({'action': 'speed', 'video': VIDEO, 'value': 1.1, 'page': 'speed'})
    assert w.speed.value() == 1.1 and reply['pages']['speed']['rows'][0]['value'] == '1.1×'


def test_the_page_forwards_the_speed_picture_size_and_screenshot_keys_to_the_window(bridge, tmp_path):
    w = bridge.window
    play(w)
    for action in ('speed_up', 'speed_up', 'speed_reset', 'speed_down', 'picture_size'):
        bridge.handle({'action': 'key', 'video': VIDEO, 'value': action})
    assert w.shown == ['Speed 1.1×', 'Speed 1.2×', 'Speed 1×', 'Speed 0.9×', 'Picture: Fill']
    assert view(w).mode == 'fill'
    w.position = 2.0
    bridge.handle({'action': 'key', 'video': VIDEO, 'value': 'screenshot_pair'})
    template = next(c[2] for c in reversed(w.calls) if c[:2] == ('set_property', 'screenshot-template'))
    assert w.calls[-1] == ('screenshot', 'scaled')
    assert template == str(tmp_path / 'shots' / 'Talk 0-00-02.000 processed')
    for window_only in ('size_50', 'size_100', 'size_200', 'size_fit'):
        with pytest.raises(ValueError):
            bridge.handle({'action': 'key', 'video': VIDEO, 'value': window_only})
