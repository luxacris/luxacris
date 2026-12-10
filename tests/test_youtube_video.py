# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's video controls, the local player's: Video ▸ Chapters with YouTube's chapters and their
marks on the seek bar, Picture size (local_view.WindowViewFeature: a session per video, its options the file's own),
Screenshots (one setting for both players, read where used; a video named after its title, Private video for a
private window's), Window size, and what the page forwards or gets of them (the view action, the keys, the page's
Screenshots). Playback speed: tests/test_local_speed.py."""
import os

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMenu

from luxacris import crop_check, field_check, local_view, settings_check, view_math
from luxacris.page_playlist import address_video, page_playlist_of
from luxacris.player_ui import ElideLabel, MenuRow
from isolation import require_isolated

VIDEO = 'aqz-KE-bpKQ'
URL = f'https://www.youtube.com/watch?v={VIDEO}'
OTHER = 'https://www.youtube.com/watch?v=Ab3_dE5-gH7'
CHAPTERS = [{'start': 0.0, 'end': 60.0, 'title': 'Intro'}, {'start': 60.0, 'end': 200.0, 'title': 'Main'},
            {'start': 200.0, 'end': 300.0, 'title': 'End credits'}]
HD = {'w': 1920, 'h': 1080, 'dw': 1920, 'dh': 1080}
LOCAL = 'file-local-options/'       # where the window sets the view's options: the file's own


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


def start(w, source=URL, title='Talk'):
    """mpv starts a file: the window opened `source` (what its open decides of it: an address's Video, a file's as the
    open's thread reads it; open_file: the open itself), not loaded until mpv says; None: what the window has open (an
    entry of a page's playlist, the open's own file)."""
    if source is not None:
        w.source = source
        w.opened_video = address_video(source) if '://' in source else field_check.file_video(source)
    w.source_titles['force-media-title'] = title
    w.loaded = False
    w._event({'event': 'start-file'})


def play(w, source=URL, title='Talk', duration=300.0, params=HD):
    """A video opened and loaded as mpv reports it: start-file, then loaded."""
    start(w, source, title)
    loaded(w, title, duration, params)


def loaded(w, title='Talk', duration=300.0, params=HD):
    """The file mpv started is loaded: its title, picture, video track and duration, then file-loaded."""
    w.source_titles['force-media-title'] = title
    w.loaded = True
    w.video_params = dict(params) if params else None
    w.media_tracks = [{'type': 'video', 'id': 1, 'selected': True}]
    w._event({'event': 'property-change', 'name': 'duration', 'data': duration})
    w._event({'event': 'file-loaded'})


def open_file(w, path, params=HD):
    """The window's own open of a local file (its source box): looked at on the open's thread (at once as tests run),
    then mpv starts and loads it."""
    w.url.setText(str(path))
    w.open_source()
    assert w.source == os.path.abspath(path)
    start(w, None)
    loaded(w, params=params)


def view(w):
    return local_view.feature_of(w)


def rows(menu):
    """(title, value) of each row of the open page, back row excluded."""
    return [(b.property('title'), (labels[1].full_text if len(labels := b.findChildren(ElideLabel)) > 1 else ''))
            for b in menu.body.findChildren(MenuRow) if b.property('title')][1:]


def row(menu, title):
    return next(b for b in menu.body.findChildren(MenuRow) if b.property('title') == title)


def sets(w):
    return [c[1:] for c in w.calls if c[0] == 'set_property']


def template(w):
    return next(c[2] for c in reversed(w.calls) if c[:2] == ('set_property', 'screenshot-template'))


# ---------------------------------------------------------------- chapters
def test_the_video_page_lists_youtubes_chapters_and_a_pick_plays_one(window):
    play(window)
    menu = window.settings_menu
    menu.open_page('video')
    assert [title for title, _ in rows(menu)] == ['Picture size', 'Refresh rate', 'Screenshots', 'Browser sign-in'], \
        'no chapters, no row'
    window.chapters, window.position = CHAPTERS, 60.0       # at a chapter's very start: that chapter
    menu.options('video')
    assert rows(menu)[0] == ('Chapters', '2/3')
    menu.options('chapters')
    assert rows(menu) == [('Intro', '0:00'), ('Main', '1:00'), ('End credits', '3:20')]
    ticked = [b.property('title') for b in menu.body.findChildren(MenuRow) if b.property('marked')]
    assert ticked == ['Main']
    row(menu, 'End credits').click()
    assert window.calls[-1] == ('seek', 200.0, 'absolute+exact') and window.shown[-1] == 'Chapter 3/3 · End credits'
    assert not menu.isVisible()
    menu.open_page('chapters')
    menu.go_back()
    assert menu.page == 'video'
    window.calls.clear()
    window.select_chapter(3)            # a pick from a page drawn before the video had fewer chapters
    assert window.calls == []


def test_pgup_in_the_first_seconds_of_the_first_chapter_goes_to_its_start_and_nothing_acts_unloaded(window):
    play(window)
    window.chapters, window.position = CHAPTERS, 2.0
    window.key_callback('previous_chapter', None)()
    assert window.calls[-1] == ('seek', 0.0, 'absolute+exact') and window.shown[-1] == 'Chapter 1/3 · Intro'
    window.loaded = False
    window.calls.clear()
    window.select_chapter(1)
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


def test_chapters_that_arrive_on_a_paused_video_show_on_its_open_page(window):
    play(window)
    window.paused, window.position = True, 0.0
    menu = window.settings_menu
    menu.open_page('video')
    assert 'Chapters' not in [title for title, _ in rows(menu)]
    window._event({'event': 'property-change', 'name': 'storyboard', 'data': {'video': VIDEO, 'chapters': CHAPTERS}})
    QApplication.processEvents()
    assert rows(menu)[0] == ('Chapters', '1/3')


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
    assert [title for title, _ in rows(menu)] == ['Refresh rate', 'Screenshots', 'Browser sign-in']
    play(window)
    menu.options('video')
    assert rows(menu)[0] == ('Picture size', 'Fit') and ('Screenshots', 'JPEG') in rows(menu)


def test_picture_size_picks_reach_mpv_as_the_files_own_options_and_w_steps_the_sizes(window):
    play(window)
    menu = window.settings_menu
    menu.open_page('view')
    assert rows(menu) == [('Fit', ''), ('Fill', ''), ('Crop 2.39:1', ''), ('Crop 1.85:1', ''),
                          ('Auto crop', 'Not checked: not a file on this PC'), ('Zoom in', '100 %'), ('Zoom out', ''),
                          ('Aspect ratio', 'Auto · 16:9')]
    menu.go_back()
    assert menu.page == 'video'
    menu.options('view')
    row(menu, 'Fill').click()
    assert (LOCAL + 'panscan', '1') in sets(window) and menu.page == 'view' and window.shown == []
    window.key_callback('picture_size', None)()
    assert view(window).mode == 'crop-2.39' and window.shown[-1] == 'Picture: Crop 2.39:1'
    assert (LOCAL + 'video-crop', '1920x804+0+138') in sets(window)
    window.calls.clear()
    view(window).change_view({'zoom': 1})
    assert sets(window) == [(LOCAL + 'video-zoom', '0.1')] and window.shown[-1] == 'Zoom 107 %'
    menu.options('view')
    assert rows(menu)[5:8] == [('Zoom in', '107 %'), ('Zoom out', ''), ('Reset zoom', '')]
    view(window).change_view({'aspect': '4:3'})
    assert (LOCAL + 'video-aspect-override', '4:3') in sets(window) and window.shown[-1] == 'Aspect ratio: 4:3'


def test_an_open_picture_size_page_follows_the_picture(window):
    """Its rows say what the picture is: Aspect ratio follows the video's shape once mpv reports it."""
    play(window, params=None)
    menu = window.settings_menu
    menu.open_page('view')
    assert rows(menu)[-1] == ('Aspect ratio', 'Auto · …')
    window._event({'event': 'property-change', 'name': 'video-params', 'data': dict(HD)})
    QApplication.processEvents()
    assert rows(menu)[-1] == ('Aspect ratio', 'Auto · 16:9')


def test_a_reload_keeps_the_picture_size_and_finds_its_crop_on_the_new_picture(window):
    play(window)
    view(window).set_mode('crop-2.39', osd=False)
    view(window).nudge_zoom(1)
    window.calls.clear()
    play(window, params=None)                       # the same video at another quality: its picture not known yet
    assert (view(window).mode, view(window).zoom) == ('crop-2.39', 0.1)
    assert (LOCAL + 'video-zoom', '0.1') in sets(window)
    assert [value for key, value in sets(window) if key == LOCAL + 'video-crop'] == [''], 'no crop of the old size'
    window._event({'event': 'property-change', 'name': 'video-params',
                   'data': {'w': 1280, 'h': 720, 'dw': 1280, 'dh': 720}})
    assert sets(window)[-1] == (LOCAL + 'video-crop', '1280x536+0+92')
    play(window, 'https://youtu.be/' + VIDEO)       # the same video by another of its addresses
    assert view(window).mode == 'crop-2.39'


def test_auto_crops_bars_found_on_one_file_are_not_the_next_files(window, tmp_path, monkeypatch):
    from test_local_view import SCOPE_BOUNDS, auto_checks, found
    UHD = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160}
    starts = auto_checks(view(window), monkeypatch)
    first, second = tmp_path / 'first.mkv', tmp_path / 'second.mkv'
    first.write_bytes(b'x')
    second.write_bytes(b'y')
    window.settings.setValue('view/auto_crop', True)
    play(window, str(first), params=UHD)
    view(window).crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
    assert view(window).crop == '3840x1608+0+276' and len(starts) == 1
    play(window, str(second), params=UHD)            # its own check, nothing of the first file's
    assert view(window).mode == 'auto' and view(window).crop == '' and len(starts) == 2


def test_a_file_is_the_same_video_until_it_is_written_again(window, tmp_path, monkeypatch):
    """The window's open reads a file's path, size and time on its own thread: opened again as it is (its path written
    otherwise too), the same video keeps its picture size and its crop; replaced in place, it is another video, at Fit
    or Auto crop as a new one, its bars looked for again."""
    from test_local_view import SCOPE_BOUNDS, auto_checks, found
    UHD = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160}
    starts = auto_checks(view(window), monkeypatch)
    film = tmp_path / 'Film.mkv'
    film.write_bytes(b'x')
    window.settings.setValue('view/auto_crop', True)
    open_file(window, film, params=UHD)
    view(window).crop_check._emit(found(*[SCOPE_BOUNDS] * 10))
    assert view(window).crop == '3840x1608+0+276' and len(starts) == 1
    view(window).nudge_zoom(1)
    open_file(window, str(film).upper().replace('\\', '/'), params=UHD)     # opened again, written otherwise
    assert (view(window).zoom, view(window).crop, len(starts)) == (0.1, '3840x1608+0+276', 1)
    film.write_bytes(b'another film')               # replaced in place
    open_file(window, film, params=UHD)
    assert (view(window).mode, view(window).zoom, view(window).crop, len(starts)) == ('auto', 0.0, '', 2)


def test_auto_crop_is_greyed_on_a_file_the_open_finds_it_cannot_look_at(window, tmp_path, monkeypatch):
    """A file on a mapped network drive or an edit list, as the window's open reads it on its own thread: Auto crop is
    greyed with the reason, the file opens at Fit where Auto crop is the films' choice, and a Fit there leaves it."""
    monkeypatch.setattr(crop_check, 'ENABLED', True)        # as shipped
    monkeypatch.setattr(crop_check.CropCheck, 'start', lambda *a: pytest.fail('not to be checked'))
    window.settings.setValue('view/auto_crop', True)
    share, edl = tmp_path / 'Share.mkv', tmp_path / 'Parts.mkv'
    share.write_bytes(b'x')
    edl.write_bytes(b'# mpv EDL v0\n' + bytes(64))
    mapped = os.path.normcase(str(share))
    monkeypatch.setattr(field_check, '_drive_type',
                        lambda path: field_check.DRIVE_REMOTE if os.path.normcase(path) == mapped else 0)
    for path, reason in ((share, 'a network drive'), (edl, 'an edit list')):
        open_file(window, path)
        assert view(window).mode == 'fit', reason
        [auto] = [r for r in view(window).view_rows('view') if r.get('change') == {'mode': 'auto'}]
        assert (auto['enabled'], auto['value']) == (False, f'Not checked: {reason}')
        view(window).set_mode('fit', osd=False)
        assert window.settings.value('view/auto_crop') in (True, 'true'), reason


def test_another_video_starts_at_fit_whatever_the_last_one_was_set_to(window, tmp_path):
    play(window)
    view(window).set_mode('fill', osd=False)
    view(window).nudge_zoom(1)
    view(window).set_aspect('4:3')
    window.calls.clear()
    play(window, OTHER)
    assert (view(window).mode, view(window).zoom, view(window).aspect, view(window).crop) == ('fit', 0.0, 'no', '')
    assert view(window).view_text() == 'Fit'
    assert all(key.startswith(LOCAL) for key, _ in sets(window) if key in (LOCAL + 'panscan', LOCAL + 'video-zoom'))
    view(window).set_mode('fill', osd=False)
    window._event({'event': 'end-file', 'reason': 'error'})     # it failed: a hand-over of it again is a new video
    play(window, OTHER)
    assert view(window).mode == 'fit'


def test_each_entry_of_a_pages_playlist_is_a_video_of_its_own(window):
    source = URL + '&list=PLReviewPlaylist'
    window.source = source
    page = page_playlist_of(window)
    page.ids = {11, 12}
    page.playlist = [{'id': 11, 'filename': URL}, {'id': 12, 'filename': OTHER}]
    window.backend.current_entry = 11
    play(window, source)
    view(window).set_mode('fill', osd=False)
    view(window).nudge_zoom(1)
    play(window, source)                            # the entry again (another quality)
    assert (view(window).mode, view(window).zoom) == ('fill', 0.1)
    window.backend.current_entry = 12               # mpv starts the next entry
    play(window, source)
    assert (view(window).mode, view(window).zoom) == ('fit', 0.0)


def test_a_pages_first_entry_started_before_its_address_keeps_its_picture_size_through_a_reload(window):
    """An address that names no video (a playlist's own, a channel's): mpv starts the playlist's first entry before it
    gives its address. The page names that entry by its id until its address comes, then by its video, on the same
    session: a reload of it (another quality) keeps its picture size; the next entry starts at Fit."""
    page = page_playlist_of(window)
    window.backend.current_entry = 1
    play(window, 'https://www.youtube.com/playlist?list=PLReviewPlaylist', params=None)
    window._event({'event': 'end-file', 'reason': 'redirect', 'playlist_entry_id': 1, 'inserted_ids': [2, 3]})
    window.backend.current_entry = 2                # its first entry, its address not given yet
    start(window, None)
    loaded(window)
    view(window).set_mode('fill', osd=False)
    window._event({'event': 'property-change', 'name': 'playlist',
                   'data': [{'id': 2, 'filename': URL}, {'id': 3, 'filename': OTHER}]})
    assert view(window).video == address_video(URL)
    page.play_again(2, 'Changing resolution…')      # the same entry again: mpv starts it anew
    start(window, None)
    assert view(window).mode == 'fill'
    window.backend.current_entry = 3
    start(window, None)
    assert view(window).mode == 'fit'


def test_a_reopen_keeps_its_video_and_one_at_another_address_is_that_addresss(window):
    """The player's own reopen of the same address (another quality, a sign-in) is the same video; a renderer restart
    opens a page's playlist again at the video that played (reopened_source): the window's video is that address's."""
    window.url.setText(URL)
    window.open_source()
    opened = window.opened_video
    assert opened == address_video(URL)
    window.open_source(resume=True)
    assert window.opened_video is opened
    window.url.setText(OTHER + '&list=PLReviewPlaylist')
    window.open_source(resume=True)
    assert window.opened_video == address_video(OTHER)


def test_a_pages_first_entry_is_the_video_its_address_names_before_its_own_address_comes(window):
    """A playlist's address that names a video (watch?v=…&list=…, as a renderer restart opens it again): mpv starts
    the playlist at that video before it gives the entry's address, the same video, its picture size kept."""
    play(window)
    view(window).set_mode('fill', osd=False)
    window.backend.current_entry = 1
    start(window, URL + '&list=PLReviewPlaylist')   # the playlist from this video
    window._event({'event': 'end-file', 'reason': 'redirect', 'playlist_entry_id': 1, 'inserted_ids': [2, 3]})
    window.backend.current_entry = 2
    start(window, None)
    assert view(window).mode == 'fill'


def test_auto_crop_is_greyed_where_it_cannot_look_and_its_default_stays_the_films(window, monkeypatch):
    """A YouTube video is a stream: Auto crop cannot look at it. Its row says why, W passes it, the page cannot
    pick it, the video opens at Fit even where Auto crop is the films' choice, and a Fit picked there leaves that
    choice alone."""
    monkeypatch.setattr(crop_check, 'ENABLED', True)        # as shipped
    monkeypatch.setattr(crop_check.CropCheck, 'start', lambda *a: pytest.fail('a stream was checked'))
    window.settings.setValue('view/auto_crop', True)       # chosen in the local player
    play(window)
    assert view(window).mode == 'fit'
    [auto] = [r for r in view(window).view_rows('view') if r.get('change') == {'mode': 'auto'}]
    assert (auto['enabled'], auto['value']) == (False, 'Not checked: not a file on this PC')
    assert auto['tip'].endswith('Not checked: not a file on this PC.')
    menu = window.settings_menu
    menu.open_page('view')
    assert not row(menu, 'Auto crop').isEnabled()
    view(window).change_view({'mode': 'auto'})
    assert view(window).mode == 'fit'
    for _ in range(5):
        window.key_callback('picture_size', None)()
    assert [text for text in window.shown if text.startswith('Picture:')] == [
        'Picture: Fill', 'Picture: Crop 2.39:1', 'Picture: Crop 1.85:1', 'Picture: Fit', 'Picture: Fill']
    view(window).set_mode('fit', osd=False)
    assert window.settings.value('view/auto_crop') in (True, 'true')


def test_fit_or_auto_crop_picked_on_a_file_is_the_films_choice_whatever_the_other_player_picked_since(
        window, tmp_path, monkeypatch):
    monkeypatch.setattr(crop_check, 'ENABLED', True)
    checked = []
    monkeypatch.setattr(crop_check.CropCheck, 'start', lambda self, *args: checked.append(args))
    clip = tmp_path / 'film.mkv'
    clip.write_bytes(b'x')
    play(window, str(clip))
    view(window).set_mode('auto', osd=False)
    assert window.settings.value('view/auto_crop') in (True, 'true') and checked
    window.settings.setValue('view/auto_crop', False)      # the local player's Fit meanwhile
    view(window).set_mode('auto', osd=False)               # picked here last
    assert window.settings.value('view/auto_crop') in (True, 'true')
    window.settings.setValue('view/auto_crop', True)
    view(window).set_mode('fit', osd=False)
    assert window.settings.value('view/auto_crop') in (False, 'false')
    window.settings.setValue('view/auto_crop', True)
    other = tmp_path / 'other film.mkv'
    other.write_bytes(b'y')
    play(window, str(other))
    assert view(window).mode == 'auto', 'a file opens at Auto crop where it was chosen last'


# ---------------------------------------------------------------- screenshots
def test_a_screenshot_of_a_youtube_video_is_named_after_its_title(window, tmp_path):
    play(window, title='Talk: Q&A / part 1?')
    window.position = 62.5
    window.key_callback('screenshot', None)()
    assert window.calls[-1] == ('screenshot', 'scaled+subtitles')
    assert template(window) == str(tmp_path / 'shots' / 'Talk Q&A part 1 0-01-02.500')
    view(window).event({'request_id': 1, 'error': 'success'})
    assert window.shown[-1] == 'Screenshot saved · Talk Q&A part 1 0-01-02.500.jpg'


def test_a_private_windows_video_is_named_private_video_and_a_local_file_by_its_name(window, tmp_path):
    window.journal.private_video = VIDEO
    play(window)
    window.position = 1.0
    window.key_callback('screenshot_plain', None)()
    assert template(window) == str(tmp_path / 'shots' / 'Private video 0-00-01.000')
    assert window.calls[-1][-1] == 'scaled'
    window.journal.private_video = None
    view(window).event({'request_id': 1, 'error': 'success'})
    play(window, str(tmp_path / 'Holiday 2026.mkv'))
    window.key_callback('screenshot', None)()
    assert template(window) == str(tmp_path / 'shots' / 'Holiday 2026 0-00-01.000')


def test_a_pair_ends_with_its_video_and_asks_nothing_of_the_next(window):
    play(window)
    window.paused = True
    view(window).screenshot_pair()
    [first] = view(window).shots
    start(window, OTHER)                            # the next video starts before mpv answers the first shot
    window._event({'request_id': first, 'error': 'success'})
    assert sum(c[0] == 'screenshot' for c in window.calls) == 1 and not window.compare.isChecked()
    assert view(window).pair_wait is None


def test_a_pair_cut_between_its_shots_by_the_next_video_puts_its_compare_back(window):
    """Compare's switch is the pair's while it is out: the next video starting between its shots gets Compare as the
    viewer had it, and the pair's end later changes nothing the viewer chose meanwhile."""
    play(window)
    window.paused = True
    view(window).screenshot_pair()
    [first] = view(window).shots
    window._event({'request_id': first, 'error': 'success'})     # processed saved: Compare on for the original
    [second] = view(window).shots
    assert window.compare.isChecked()
    start(window, OTHER)                            # the next video starts before mpv answers the second shot
    assert not window.compare.isChecked()
    window.compare.setChecked(True)                 # the viewer's own, on that video
    start(window, URL)                              # and another, still before the answer
    window._event({'request_id': second, 'error': 'success'})
    assert window.compare.isChecked() and view(window).pair_wait is None


def test_a_capture_reads_the_shared_folder_once(window, tmp_path, monkeypatch):
    """Each read of the shared store may find another player's choice: a capture's folder is read once (cleared
    between two reads it would be the working folder)."""
    class Store:
        def __init__(self, store):
            self.store, self.folders, self.formats = store, [str(tmp_path / 'chosen'), ''], 0

        def value(self, key, default=None):
            if key == 'screenshot/folder':
                return self.folders.pop(0)
            self.formats += key == 'screenshot/format'
            return self.store.value(key, default)

        def __getattr__(self, name):
            return getattr(self.store, name)
    play(window)
    store = Store(window.settings)
    monkeypatch.setattr(window, 'settings', store)
    assert view(window).screenshot_folder() == tmp_path / 'chosen'
    view(window).screenshot_value()
    assert store.formats == 1


def test_a_shot_asked_while_the_last_one_is_out_is_taken_once_the_video_has_loaded(window):
    play(window)
    window.key_callback('screenshot', None)()
    [out] = view(window).shots
    start(window, OTHER)
    window.key_callback('screenshot', None)()       # still busy: waits
    window._event({'request_id': out, 'error': 'success'})
    assert sum(c[0] == 'screenshot' for c in window.calls) == 1
    loaded(window)
    assert sum(c[0] == 'screenshot' for c in window.calls) == 2


def test_the_screenshots_page_and_row_show_the_choices_before_a_video(tmp_path, monkeypatch):
    window = make_window(tmp_path, monkeypatch, {'screenshot/format': 'png'})
    try:
        menu = window.settings_menu
        menu.open_page('video')
        assert ('Screenshots', 'PNG') in rows(menu)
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
    and a change in one player is the other's."""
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


def test_a_choice_made_in_the_other_player_is_the_next_shots_at_once(window, tmp_path):
    play(window)
    window.settings.setValue('screenshot/format', 'png')     # chosen in the local player, this video playing
    window.settings.setValue('screenshot/folder', str(tmp_path / 'other'))
    window.position = 3.0
    window.key_callback('screenshot', None)()
    assert template(window) == str(tmp_path / 'other' / 'Talk 0-00-03.000')
    assert (('screenshot-format', 'png') in sets(window)) and view(window).screenshot_value() == 'PNG'


def test_open_screenshot_folder_opens_the_folder_chosen_now(window, tmp_path, monkeypatch):
    import subprocess
    opened = []
    monkeypatch.setattr(subprocess, 'Popen', lambda args: opened.append(('select', args[-1])))
    monkeypatch.setattr(local_view.QDesktopServices, 'openUrl', lambda url: opened.append(('open', url.toLocalFile())))
    play(window)
    shots = view(window)
    shots.screenshot_folder().mkdir(parents=True, exist_ok=True)
    shots.last_shot = shots.screenshot_folder() / 'Talk 0-00-01.000.jpg'
    shots.last_shot.touch()
    shots.open_screenshot_folder()
    window.settings.setValue('screenshot/folder', str(tmp_path / 'new-folder'))    # the other player's Change…
    shots.open_screenshot_folder()
    assert opened == [('select', str(tmp_path / 'shots' / 'Talk 0-00-01.000.jpg')),
                      ('open', str(tmp_path / 'new-folder').replace('\\', '/'))]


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
    assert not {'view', 'shots'} & set(bridge.state()['menuRows'])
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


def test_the_pages_screenshots_are_the_three_shots_with_their_keys_and_take_one(bridge, tmp_path):
    """The page's way to the shot without subtitles where the browser keeps Ctrl+Shift+S (Edge's web capture)."""
    w = bridge.window
    play(w)
    assert bridge.state()['menuRows']['shots'] == {'title': 'Screenshots', 'value': 'JPEG'}
    reply = bridge.handle({'action': 'page', 'video': VIDEO, 'value': 'shots', 'page': 'shots'})
    page = reply['pages']['shots']
    assert (page['title'], page['parent'], page['action']) == ('Screenshots', 'main', 'key')
    assert [(r['title'], r['value'], r['change'], r['next']) for r in page['rows']] == [
        ('Screenshot', 'Ctrl+S', 'screenshot', 'shots'),
        ('Screenshot without subtitles', 'Ctrl+Shift+S', 'screenshot_plain', 'shots'),
        ('Screenshots original and processed', 'Alt+S', 'screenshot_pair', 'shots')]
    assert not any(str(tmp_path) in str(value) for value in page.values()), 'no folder in the page'
    w.position = 4.0
    bridge.handle({'action': 'key', 'video': VIDEO, 'value': 'screenshot_plain', 'page': 'shots'})
    assert w.calls[-1] == ('screenshot', 'scaled') and template(w) == str(tmp_path / 'shots' / 'Talk 0-00-04.000')


def test_the_page_gets_the_players_speed_page_and_sets_its_steps(bridge):
    w = bridge.window
    play(w)
    reply = bridge.handle({'action': 'page', 'video': VIDEO, 'value': 'speed', 'page': 'speed'})
    [speed] = reply['pages']['speed']['rows']
    assert speed['value'] == '1×' and [s['change'] for s in speed['steps'] if s['checked']] == [1.0]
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
    assert w.calls[-1] == ('screenshot', 'scaled')
    assert template(w) == str(tmp_path / 'shots' / 'Talk 0-00-02.000 processed')
    for window_only in ('size_50', 'size_100', 'size_200', 'size_fit'):
        with pytest.raises(ValueError):
            bridge.handle({'action': 'key', 'video': VIDEO, 'value': window_only})
