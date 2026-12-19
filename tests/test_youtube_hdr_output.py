# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The YouTube player's HDR output (docs/local-player-design.md 8 and 11.13): the Local Player's
display handling (display_integration) and HDR output pages (display_menu) in both players: the
same output modes, tone curves, peak detection, contrast recovery, SDR video choices and ranges,
rendered by both Qt gear menus and the browser's in-page menu, changed through the allowlisted
'display' action. Also the in-page keys from the window's key table."""
import dataclasses
import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QPushButton

from luxacris import backend, display_menu, local_hdr
from luxacris.backend import MpvBackend
from luxacris.browser_protocol import DISPLAY, PAGE_KEY_ACTIONS, validate, validate_display
from luxacris.display_menu import DISPLAY_PAGES, GLYPHS, display_rows
from luxacris.display_output import DV_OUTPUT_REASON, SDR_PROPERTIES, DisplaySetup
from luxacris.display_probe import DisplayInfo
from luxacris.player_ui import KEY_TABLE, PAGE_ACTIONS, WINDOW_ACTIONS, YOUTUBE_ACTIONS, MenuRow, key_bindings
from step_sliders import pick, sliders
from test_picture_status import change
from test_youtube_parity import ElideLabel, make_local, make_youtube

ROOT = Path(__file__).resolve().parents[1]
VIDEO = 'aqz-KE-bpKQ'
HDR_DESKTOP = DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=True, hdr_supported=True, max_nits=1000.0,
                          sdr_white_nits=240.0)
PQ = {'w': 3840, 'h': 2160, 'dw': 3840, 'dh': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'pq',
      'primaries': 'bt.2020', 'colorlevels': 'limited', 'max-cll': 1000.0}


@pytest.fixture(params=['youtube', 'local'])
def window(request, tmp_path, monkeypatch):
    win = make_youtube(tmp_path, monkeypatch) if request.param == 'youtube' else make_local(tmp_path, monkeypatch)
    yield win
    win.settings_menu.hide()
    win.close()


def qt_rows(menu):
    """(title, value, checked, enabled) of each row of the open Qt page, back row excluded."""
    rows = []
    for button in [b for b in menu.body.findChildren(MenuRow) if b.property('title')][1:]:
        labels = [label.full_text for label in button.findChildren(ElideLabel)]
        checked = button.isChecked() if button.isCheckable() else button.property('marked')
        rows.append((labels[0], labels[1] if len(labels) > 1 else '', bool(checked), button.isEnabled()))
    return rows


def model_rows(rows):
    return [(r['title'], r['value'] or '', bool(r.get('checked')) if r['kind'] != 'link' else False,
             r.get('enabled', True)) for r in rows if r['kind'] in ('link', 'choice', 'toggle')]


def test_both_gear_menus_render_every_hdr_output_page_from_one_definition(window):
    """The HDR output row sits before Post-processing in both players; each page shows exactly
    display_menu's rows (titles, values, check marks, disabled rows)."""
    menu = window.settings_menu
    rows = [row[3] for row in menu.main_rows()]
    assert rows.index('display') == rows.index('post') - 1
    window.display.info = HDR_DESKTOP
    local = hasattr(menu, 'blocks')
    for page in DISPLAY_PAGES:
        menu.options(page)
        assert qt_rows(menu) == model_rows(display_rows(window, page)), page
        if page == 'display':       # both players' HDR page ends in the Windows HDR switch (local_hdr, design 11.26)
            assert qt_rows(menu)[-1] == (local_hdr.TITLE, '', False, True)
        # and its sliders: title, value and steps as the model gives them
        assert [(s.title, s.value, s.steps) for s in sliders(menu)] == [
            (r['title'], r['value'], r['steps']) for r in display_rows(window, page) if r['kind'] == 'slider'], page
        # The Local Player names the block HDR (local-player-menus.md); the YouTube player HDR output.
        title = 'HDR' if local and page == 'display' else display_menu.DISPLAY_TITLES[page]
        assert menu.body.findChildren(QPushButton)[0].property('title') == title


def test_a_youtube_menu_choice_is_applied_saved_and_restored(tmp_path, monkeypatch):
    """A pick on the YouTube window's page is sent to mpv live and restored from the saved HDR
    choices when the window opens again."""
    window = make_youtube(tmp_path, monkeypatch)
    sent = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: sent.__setitem__(key, value))
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    try:
        window.loaded = True
        menu = window.settings_menu
        menu.options('tone_curve')
        next(b for b in menu.body.findChildren(QPushButton) if b.property('title') == 'Hable').click()
        assert window.display_setup().tone_curve == 'hable' and menu.page == 'tone_curve'
        assert sent.get('tone-mapping') == 'hable'
        menu.options('display')
        pick(menu, 'Peak brightness', '600 nits')        # a slider; the pick stays on the page
        assert window.display_setup().peak == 600 and menu.page == 'display'
        window.settings.sync()
    finally:
        window.close()
    again = make_youtube(tmp_path, monkeypatch)
    try:
        assert (again.display_setup().tone_curve, again.display_setup().peak) == ('hable', 600)
    finally:
        again.close()


def test_youtube_sends_the_local_players_display_properties(tmp_path, monkeypatch):
    """What the YouTube player sends for an HDR video on an HDR desktop is what the Local
    Player sends (display_output.display_properties): mpv's defaults are no longer left alone."""
    youtube, local = make_youtube(tmp_path, monkeypatch, 'yt'), make_local(tmp_path, monkeypatch)
    sent = {id(youtube): {}, id(local): {}}
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    try:
        for w in (youtube, local):
            monkeypatch.setattr(w.backend, 'set', lambda key, value, w=w: sent[id(w)].__setitem__(key, value))
            w.display.info = HDR_DESKTOP
            w.loaded = True
            if w is local:
                local.local_path = str(tmp_path / 'hdr.mkv')    # a file is open: its video-params count
            change(w, 'video-params', PQ)
            w.display.apply()
        # The subtitles' white (Subtitles ▸ Brightness in HDR) too. Both windows sync to the display.
        assert sent[id(youtube)]['sub-hdr-peak'] == 203
        assert sent[id(youtube)]['video-sync'] == 'display-resample'
        assert sent[id(youtube)] and sent[id(youtube)] == sent[id(local)]
        assert sent[id(youtube)]['hdr-reference-white'] == 240     # Windows' SDR white, as in the Local Player
    finally:
        youtube.close()
        local.close()


def test_the_youtube_status_line_and_values_say_what_runs(tmp_path, monkeypatch):
    """Off means off on YouTube too: Dolby Vision output cannot be picked and its row says why (in short as its
    value, whole as its tip; no line of its own repeats it), a Display tone-mapper on SDR output says the player
    tone-maps, a curve says when it is unused."""
    window = make_youtube(tmp_path, monkeypatch)
    try:
        window.display.info = DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=False, hdr_supported=True)
        page = display_rows(window, 'display_mode')
        modes = {r['title']: r for r in page if r['kind'] == 'choice'}
        vision = next(r for title, r in modes.items() if 'Dolby Vision' in title)
        assert vision['enabled'] is False and vision['change'] is None
        assert (vision['value'], vision['tip']) == ('This PC cannot send it', DV_OUTPUT_REASON)
        assert not [r for r in page if r['kind'] == 'note' and DV_OUTPUT_REASON in r['text']]
        window.set_display_setup(tone_mapper='display')
        assert window.settings_menu.tone_mapper_value() == 'Player · SDR output'
        window.set_display_setup(mode='hdr10')
        window.display.info = HDR_DESKTOP
        assert window.settings_menu.curve_value() == 'Not used · display tone-maps'
    finally:
        window.close()


def test_the_backend_observes_what_the_hdr_pages_read_back():
    assert {'display-fps', *SDR_PROPERTIES} <= set(backend.OBSERVED)


def test_every_hdr_glyph_and_note_icon_ships_with_the_extension():
    icons = ROOT / 'edge-extension' / 'icons'
    for name in (*GLYPHS, 'alert', 'information-outline'):
        assert (icons / f'{name}.png').is_file(), name


# ---------------------------------------------------------------- the browser's in-page menu

def test_the_display_action_accepts_only_allowlisted_settings():
    ok = {'mode': 'hdr10', 'tone_mapper': 'display', 'peak': 1000, 'input_range': 'full', 'output_range': 'limited',
          'dolby_vision': False, 'enhancement_layer': False, 'tone_curve': 'st2094-40', 'tone_peak_detect': False,
          'tone_contrast': 0.3, 'sdr_mode': 'expand', 'sdr_white': 300, 'sdr_peak': None, 'sdr_wide': True,
          'scene_ahead': True, 'dv_offsets': True, 'dv_trims': False, 'dv_levels': True, 'room': 'bright'}
    assert set(ok) | {'sub_white'} == set(DISPLAY) - {'sync', 'hdr_switch'} <= set(DisplaySetup.__dataclass_fields__)
    # Brightness in HDR: the Windows SDR white (0) or whole nits within its range
    assert [validate_display({'sub_white': value}) for value in (0, 10, 203, 1000)] == [
        {'sub_white': value} for value in (0, 10, 203, 1000)]
    for bad in (None, False, 5, 1001, 202.5, 'windows'):
        with pytest.raises(ValueError):
            validate_display({'sub_white': bad})
    assert validate_display({'sync': False}) == {'sync': False}
    assert validate_display({'hdr_switch': True}) == {'hdr_switch': True}
    assert validate({'action': 'display', 'video': VIDEO, 'value': ok})['value'] == ok
    assert validate_display({'peak': None}) == {'peak': None}
    assert validate_display({'peak': 1000.0}) == {'peak': 1000} and validate_display({'tone_contrast': 0}) == {
        'tone_contrast': 0.0}
    for bad in ({}, [], {'sync': 1}, {'hdr_switch': 'on'}, {'mode': 'dolby-vision'}, {'mode': 'hdr'}, {'peak': 5}, {'peak': 20000}, {'peak': 999.5},
                {'peak': True}, {'sdr_white': 2000}, {'sdr_white': None}, {'tone_contrast': 0.4}, {'sdr_wide': 1},
                {'tone_curve': 'reinhard'}, {'icc-profile': 'x'}, {'mode': True}):
        with pytest.raises(ValueError):
            validate({'action': 'display', 'video': VIDEO, 'value': bad})


def test_every_change_the_pages_offer_passes_the_allowlist(tmp_path, monkeypatch):
    window = make_youtube(tmp_path, monkeypatch)
    try:
        for info in (None, HDR_DESKTOP):
            window.display.info = info
            for page in DISPLAY_PAGES:
                entry = display_menu.display_page(window, page)
                assert entry['action'] == 'display'
                for row in entry['rows']:
                    for change in [row.get('change')] + [step['change'] for step in row.get('steps', ())]:
                        if change is not None:
                            assert validate_display(json.loads(json.dumps(change))) == change, (page, row)
    finally:
        window.close()


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    import os
    from luxacris.browser_bridge import BrowserBridge
    window = make_youtube(tmp_path, monkeypatch)
    bridge = BrowserBridge(window, name=f'luxacris-hdr-{os.getpid()}-{id(window)}')
    window.source = f'https://www.youtube.com/watch?v={VIDEO}'
    bridge.page_video = VIDEO  # as a page's hand-over of it, whose open records it
    window.loaded = True
    yield bridge
    bridge.close()
    window.close()


def test_the_browser_changes_hdr_output_and_the_reply_shows_it(bridge):
    w = bridge.window
    state = bridge.handle({'action': 'page', 'video': VIDEO, 'value': 'display', 'page': 'display'})
    assert state['pages']['display']['value'] == state['menuRows']['display']['value'] == w.display_status()[0]
    reply = bridge.handle({'action': 'display', 'video': VIDEO, 'value': {'tone_curve': 'hable'}, 'page': 'tone_curve'})
    assert w.display_setup().tone_curve == 'hable'
    hable = next(r for r in reply['pages']['tone_curve']['rows'] if r.get('title') == 'Hable')
    assert hable['checked'] is True
    with pytest.raises(ValueError):
        bridge.handle({'action': 'display', 'video': VIDEO, 'value': {'mode': 'dolby-vision'}})
    assert w.display_setup().mode == 'auto'


def test_the_status_keys_are_the_window_key_table(bridge):
    """The page's keys come from the table the window binds (player_ui.KEY_TABLE): every
    window key is there under the browser's name but the window's own, Always on top, what plays next in it
    (Up next, Next and Previous of a page's playlist: YouTube's own N, Shift+N and Shift+P in the page), the audio
    delay's Ctrl+=, Ctrl++ and Ctrl+- (the browser's zoom in the page) and the window sizes' Alt+0, Alt+1 and Alt+2
    (the page's box sets the size there), and nothing else."""
    w = bridge.window
    keys = bridge.state()['keys']
    assert keys == key_bindings(PAGE_ACTIONS, w.SHORTCUT_KEYS)
    assert sorted(set(keys.values())) == sorted(a for a in YOUTUBE_ACTIONS if a not in WINDOW_ACTIONS and any(
        k not in w.SHORTCUT_KEYS for k in KEY_TABLE[a][2]))
    assert len(keys) == len(w.key_map()) - 10 and {'on_top', 'up_next_now', 'next_file', 'previous_file', 'audio_later',
                                                   'audio_earlier', 'size_50', 'size_100',
                                                   'size_200'} <= set(w.key_map().values())
    assert not {'Alt+0', 'Alt+1', 'Alt+2'} & set(keys)
    assert [keys[key] for key in ('[', ']', 'Backspace', 'w', 'Ctrl+s', 'Ctrl+Shift+s', 'Alt+s')] == [
        'speed_down', 'speed_up', 'speed_reset', 'picture_size', 'screenshot', 'screenshot_plain', 'screenshot_pair']
    assert 'Shift+t' not in keys and keys['t'] == 'theater'
    assert not {'n', 'N', 'Shift+n', 'Shift+N', 'Shift+p', 'Shift+P'} & set(keys)
    assert keys['Ctrl+ArrowLeft'] == 'back_60' and keys['PageDown'] == 'next_chapter' and keys[','] == 'previous_frame'
    assert 'F11' not in keys and 'Escape' not in keys       # the browser's own in the page


def test_forwarded_keys_run_the_windows_callback_with_its_osd_text(bridge, monkeypatch):
    w = bridge.window
    shown = []
    monkeypatch.setattr(w, 'show_text', lambda text, ms=2000: shown.append(text))
    reply = bridge.handle({'action': 'key', 'video': VIDEO, 'value': 'compare'})
    assert w.compare.isChecked() and reply['compare'] is True and shown[-1] == 'Original'
    bridge.handle({'action': 'key', 'video': VIDEO, 'value': 'subtitles_later'})
    assert w.subtitle_delay() == pytest.approx(0.1)
    bridge.handle({'action': 'key', 'video': VIDEO, 'value': 'mute'})
    assert w.mute.isChecked() and shown[-1] == 'Mute'
    sent = []
    monkeypatch.setattr(w.backend, 'command', lambda *args: sent.append(args) or len(sent))
    w.position = 50.0
    bridge.handle({'action': 'key', 'video': VIDEO, 'value': 'start_over'})
    assert shown[-1] == 'Start' and sent == [('seek', 0.0, 'absolute+exact')]
    assert w.shown_position() == 0.0 and bridge._playback_state()['seeking']   # the page clock waits for 0
    assert bridge._playback_state()['position'] == 0.0 and w.position == 50.0
    for bad in ('theater', 'volume_up', 'seek_percent', 'open_file', 'quit', None, 3):
        with pytest.raises(ValueError):
            bridge.handle({'action': 'key', 'video': VIDEO, 'value': bad})


def test_the_extension_forwards_exactly_the_keys_the_host_accepts():
    js = (ROOT / 'edge-extension' / 'player-controls.js').read_text(encoding='utf-8')
    listed = re.search(r"const forwardedKeys=\[([^\]]*)\]", js).group(1)
    assert tuple(re.findall(r"'([a-z_0-9]+)'", listed)) == PAGE_KEY_ACTIONS
    assert set(PAGE_KEY_ACTIONS) <= set(YOUTUBE_ACTIONS)
    shared = (ROOT / 'edge-extension' / 'shared.js').read_text(encoding='utf-8')
    assert "'display', 'key'" in shared        # the controls the extension's worker passes on (CONTROLS)


def test_only_the_youtube_player_repeats_the_signal_lines_on_post_processing(tmp_path, monkeypatch):
    """The YouTube player keeps its Tone mapping and Output lines on the Post-processing page
    (also the browser's, rendered from the player); the Local Player has them on its HDR output
    page and in the I overlay only."""
    from luxacris.player_ui import picture_rows
    youtube, local = make_youtube(tmp_path, monkeypatch, 'yt'), make_local(tmp_path, monkeypatch)
    try:
        for w in (youtube, local):
            w.loaded = True
            change(w, 'video-params', PQ)
            change(w, 'video-target-params', {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0})
        sections = {name: [r['text'] for r in picture_rows(w, 'post') if r['kind'] == 'section']
                    for name, w in (('youtube', youtube), ('local', local))}
        assert any(t.startswith('Tone mapping:') for t in sections['youtube'])
        assert any(t.startswith('Output:') for t in sections['youtube'])
        assert not any(t.startswith(('Tone mapping:', 'Output:')) for t in sections['local'])
        assert local.signal_lines() == ('', '') and not local._passes_timer.isActive()
        assert youtube._passes_timer.isActive()        # the YouTube player reads the passes for its line
    finally:
        youtube.close()
        local.close()


@pytest.mark.parametrize('kind', ['youtube', 'local'])
def test_a_display_change_message_reprobes_once_windows_has_settled(kind, tmp_path, monkeypatch):
    """Windows HDR toggled while the window is not activated (the YouTube player in a page never
    is): WM_DISPLAYCHANGE, which Windows sends to every top-level window, re-probes the display
    DISPLAY_CHANGE_MS after the last one. Posted to the test's own off-screen window."""
    import ctypes
    import time
    from ctypes import wintypes
    from PySide6.QtCore import QByteArray
    from PySide6.QtWidgets import QApplication
    window = make_youtube(tmp_path, monkeypatch) if kind == 'youtube' else make_local(tmp_path, monkeypatch)
    probes = []
    monkeypatch.setattr(window.display, 'reprobe', lambda: probes.append(time.monotonic()))
    try:
        app = QApplication.instance()
        ctypes.windll.user32.PostMessageW(int(window.winId()), 0x007E, 32, 0)
        deadline = time.monotonic() + 5
        while not window._display_timer.isActive() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert window._display_timer.isActive() and window._display_timer.interval() == window.DISPLAY_CHANGE_MS
        window._display_timer.stop()
        other = wintypes.MSG()
        other.message = 0x000F     # WM_PAINT: not a display change
        assert window._display_filter.nativeEventFilter(QByteArray(b'windows_generic_MSG'),
                                                        ctypes.addressof(other)) == (False, 0)
        assert not window._display_timer.isActive()
        window.display_message()
        window._display_timer.timeout.emit()
        assert len(probes) == 1
    finally:
        window.close()


def test_a_transfer_change_mid_video_reprobes_the_display(tmp_path, monkeypatch):
    """The output's transfer changed by itself (SDR to PQ and back): the display is read again. With
    Auto the output follows Windows HDR (follows: it turned PQ, so its surface offers HDR10), so
    Windows reports it already: read at once (reprobe); with a chosen format at most every
    PROBE_INTERVAL (maybe_reprobe, which changes nothing when Windows reports the same). A first
    target or a peak change does not."""
    window = make_youtube(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(window.display, 'maybe_reprobe', lambda: calls.append('in a while'))
    monkeypatch.setattr(window.display, 'reprobe', lambda: calls.append('now'))
    sdr = {'gamma': 'bt.1886', 'primaries': 'bt.709', 'max-luma': 203.0}
    pq = {'gamma': 'pq', 'primaries': 'bt.2020', 'max-luma': 1000.0}
    try:
        window.loaded = True
        assert window.display.setup.mode == 'auto'
        change(window, 'video-target-params', sdr)
        change(window, 'video-target-params', {**sdr, 'max-luma': 240.0})
        assert calls == []
        change(window, 'video-target-params', pq)
        change(window, 'video-target-params', sdr)
        assert calls == ['now', 'now']
        monkeypatch.setattr(window.display, 'setup', dataclasses.replace(window.display.setup, mode='hdr10'))
        change(window, 'video-target-params', pq)
        assert calls == ['now', 'now', 'in a while']
    finally:
        window.close()


def test_the_local_players_display_options_stay_local(tmp_path, monkeypatch):
    """The Local Player's own display option: the ranges on its Video page; the YouTube player has them on HDR
    output. Both send the subtitles' white (Subtitles ▸ Brightness in HDR), at their start too. The colour
    profile's read-back is shared."""
    youtube, local = make_youtube(tmp_path, monkeypatch, 'yt'), make_local(tmp_path, monkeypatch)
    try:
        for w in (youtube, local):
            w.display.info = HDR_DESKTOP
            assert w.display.properties()['sub-hdr-peak'] == 203
            assert '--sub-hdr-peak=203' in w.warmup_arguments()
        links = {w: [r['page'] for r in display_rows(w, 'display') if r['kind'] == 'link'] for w in (youtube, local)}
        assert {'input_range', 'output_range'} <= set(links[youtube])
        assert not {'input_range', 'output_range'} & set(links[local])
        for w, back in ((youtube, 'display'), (local, 'video')):
            assert {r['next'] for r in display_rows(w, 'input_range') if r['kind'] == 'choice'} == {back}
            assert w.settings_menu.PARENTS['output_range'] == back
        assert {'icc-profile', 'icc-profile-auto', 'sub-hdr-peak'} <= set(backend.OBSERVED)
        # The YouTube player's status names the Windows profile only once mpv applies it.
        sdr = DisplayInfo(device=r'\\.\DISPLAY1', hdr_enabled=False, advanced_color=False,
                          sdr_profile_name='Monitor calibrated.icm')
        youtube.display.info = sdr
        youtube.display.sent['icc-profile-auto'] = True
        assert youtube.display.colour_management().endswith('Monitor calibrated.icm · …')
        change(youtube, 'icc-profile-auto', True)
        assert youtube.display.colour_management().endswith('(Windows SDR display profile)')
    finally:
        youtube.close()
        local.close()
