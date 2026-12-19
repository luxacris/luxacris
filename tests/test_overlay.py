# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import math
import os
import re
import types

import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtWidgets import QApplication, QWidget

from luxacris import attached_overlay
from luxacris.attached_overlay import AttachedOverlay, layout, page_fit, page_place
from luxacris.browser_protocol import validate
from luxacris.app import PlayerWindow
from conftest import FOREGROUND, background_window
from test_player_layout import any_size  # noqa: F401  (any_size: the windows here are sized past a small screen)


def frame(**changes):
    return dict(visible=True, title='Video - YouTube', dpr=1.5, width=1000,
                height=700, rect=dict(x=20, y=-40, width=800, height=450),
                holes=[dict(x=20, y=350, width=800, height=60)], **changes)


def test_a_moving_overlay_logs_its_place_once_a_second(monkeypatch):
    """A page scrolling under the attached player moves it every frame: one line a second at
    most, the last place written before the next state's line."""
    lines, now = [], [0.0]
    monkeypatch.setattr(attached_overlay.player_log, 'write_line', lambda path, line: lines.append(line))
    from luxacris.player_log import PlaybackJournal
    player = types.SimpleNamespace(journal=PlaybackJournal('youtube'))
    overlay = types.SimpleNamespace(player=player, traced=None, traced_at=float('-inf'), trace_pending=None, clock=lambda: now[0])
    AttachedOverlay.trace(overlay, 'shown A')
    for n in range(10):
        now[0] += 0.05
        AttachedOverlay.trace(overlay, f'shown B{n}', moving=True)
    assert lines == ['shown A']
    AttachedOverlay.trace(overlay, 'hidden: page hidden')
    assert lines == ['shown A', 'shown B9', 'hidden: page hidden']
    AttachedOverlay.trace(overlay, 'shown C')
    now[0] += 2
    AttachedOverlay.trace(overlay, 'shown D', moving=True)
    assert lines[-2:] == ['shown C', 'shown D']


def test_layout_clips_scrolling_and_preserves_video_aspect_on_negative_monitor():
    geometry, clip, holes = layout(frame(), (-1920, 100, 1500, 1050))
    assert geometry == (-1890, 40, 1200, 675)
    assert clip == (0, 60, 1200, 675)
    assert holes == [(0, 585, 1200, 675)]


def test_layout_snaps_video_and_cutouts_to_shared_device_pixel_edges():
    # 150% scaling puts odd CSS coordinates on half pixels. Python's banker's
    # rounding moved some edges down; rounding sizes separately left a 1 px
    # sliver of video beside a cutout covering the same element.
    rect = dict(x=101, y=41, width=301, height=169)
    value = frame(); value.update(rect=rect, holes=[rect])
    geometry, clip, holes = layout(value, (0, 0, 1500, 1050))
    assert geometry == (152, 62, 451, 253)
    assert holes == [(0, 0, 451, 253)] and clip == (0, 0, 451, 253)
    rect = dict(x=103, y=43, width=300, height=168)
    value.update(rect=rect, holes=[])
    assert layout(value, (0, 0, 1500, 1050))[0] == (155, 65, 450, 252)


@pytest.mark.parametrize('patch', [dict(dpr=math.nan), dict(dpr=20), dict(width=True),
    dict(title=''), dict(holes=[{}]*33), dict(rect={'x':0,'y':0,'width':-1,'height':200}),
    dict(visible='yes'), dict(screen=[8, 86]), dict(screen={}), dict(screen={'x': 8}),
    dict(screen={'x': '8', 'y': 86}), dict(screen={'x': 8, 'y': 131073})])
def test_invalid_overlay_geometry_rejected(patch):
    value = frame(); value.update(patch)
    with pytest.raises(ValueError):
        validate(dict(action='overlay', video='aqz-KE-bpKQ', value=value))


def test_the_page_s_place_on_the_screen_is_kept_only_where_the_page_gives_it():
    """Firefox's frame carries the viewport's place on the screen (CSS pixels, as far as the screen reaches at the
    smallest scale); Chromium's has none, and none is made up."""
    message = dict(action='overlay', video='aqz-KE-bpKQ')
    placed = validate(dict(message, value=frame(screen={'x': -131072, 'y': 86.4})))['value']
    assert placed['screen'] == {'x': -131072.0, 'y': 86.4}
    assert 'screen' not in validate(dict(message, value=frame()))['value']


@pytest.mark.parametrize('view, client, full, place', [
    # inside the client area, below the toolbars
    ((100, 150, 1600, 900), (100, 50, 1600, 1000), False, (100, 150, 1600, 900)),
    # left of it, above it
    ((99, 150, 1600, 900), (100, 50, 1600, 1000), False, None),
    ((100, 49, 1600, 900), (100, 50, 1600, 1000), False, None),
    # at its top edge: a window has its toolbars above the page, so this is no place Firefox gives
    ((0, 0, 1600, 900), (0, 0, 1600, 1000), False, None),
    # full screen: the window fills its monitor and the page spans it, or spans its height (a sidebar) or its width
    # (the find bar)
    ((0, 0, 1600, 1000), (0, 0, 1600, 1000), True, (0, 0, 1600, 1000)),
    ((300, 0, 1300, 1000), (0, 0, 1600, 1000), True, (300, 0, 1300, 1000)),
    ((0, 0, 1300, 1000), (0, 0, 1600, 1000), True, (0, 0, 1300, 1000)),
    ((0, 0, 1600, 940), (0, 0, 1600, 1000), True, (0, 0, 1600, 940)),
    # resistFingerprinting's full screen at 250 % display scaling: 0, 0 and a scale of 2, so 80 % of the window
    ((0, 0, 3072, 1728), (0, 0, 3840, 2160), True, None),
    # the page's whole-pixel size may pass the far edges by 4 pixels, no more; the place stops at them
    ((100, 150, 1604, 904), (100, 50, 1600, 1000), False, (100, 150, 1600, 900)),
    ((100, 150, 1605, 900), (100, 50, 1600, 1000), False, None),
    ((100, 150, 1600, 905), (100, 50, 1600, 1000), False, None),
])
def test_a_firefox_page_s_place_counts_only_where_it_fits_its_window(view, client, full, place):
    assert page_fit(view, client, full) == place


def test_a_firefox_page_s_place_is_rounded_to_the_pixel_as_layout_rounds():
    """Firefox's own numbers, floats as a page read them after a move at 250 %: 22.8 is 56.999998 pixels."""
    value = dict(frame(), dpr=2.5, screen=dict(x=22.799999237060547, y=83.5999984741211), width=500, height=241)
    assert page_place(value) == (57, 209, 1250, 603)


def firefox_window(surface, width=1600, height=1100):
    """A window never shown, standing for Firefox's as far as its client area goes, and its client area's reading."""
    import ctypes
    from ctypes import wintypes
    window = QWidget()
    hwnd = int(window.winId())
    surface.u.SetWindowPos(hwnd, None, -10000, -9000, width, height, 0x14)    # no z-order, no activation

    def client():
        r, origin = wintypes.RECT(), wintypes.POINT()
        assert surface.u.GetClientRect(hwnd, ctypes.byref(r)) and surface.u.ClientToScreen(hwnd, ctypes.byref(origin))
        return origin.x, origin.y, r.right, r.bottom
    return window, hwnd, client


def report(x, y, width, height, scale=1.5):
    """A Firefox page's report of its place on the screen and its size, in physical pixels at `scale`."""
    return dict(frame(), dpr=scale, screen=dict(x=x/scale, y=y/scale), width=width/scale, height=height/scale)


@pytest.mark.skipif(os.name != 'nt', reason='Win32 window placement')
def test_a_firefox_page_s_place_is_taken_only_from_a_report_read_where_the_window_is():
    """A report's place is taken where the window has not moved since the report before it: the first one (none
    before it) and one read before a move and handled after it are not (`stale`: the page reads its place again).
    A place taken stays relative to the window: it moves with the window, without a word from the page."""
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    surface = WindowsSurface()
    window, hwnd, client = firefox_window(surface)
    other, second, _ = firefox_window(surface)
    try:
        x, y, w, h = client()
        first = report(x+30, y+180, w-30, h-204)
        assert surface.page_viewport(hwnd, first) is None and surface.stale is first
        taken = dict(first)
        assert surface.page_viewport(hwnd, taken) == (hwnd, (x+30, y+180, w-30, h-204)) and surface.stale is None
        surface.u.SetWindowPos(hwnd, None, -9000, -8500, 0, 0, 0x15)          # moved, not resized
        x2, y2, _, _ = client()
        assert (x2, y2) != (x, y)
        assert surface.page_viewport(hwnd, taken) == (hwnd, (x2+30, y2+180, w-30, h-204))
        # read before the move, handled after it: not taken (it would put the picture where the window was)
        crossed = dict(first)
        assert surface.page_viewport(hwnd, crossed) == (hwnd, (x2+30, y2+180, w-30, h-204))
        assert surface.stale is crossed
        # read again: a toolbar shown above the page and the find bar gone below it, the same size
        moved = report(x2+30, y2+204, w-30, h-204)
        assert surface.page_viewport(hwnd, moved) == (hwnd, (x2+30, y2+204, w-30, h-204)) and surface.stale is None
        # no place taken for another window; a page that gives no place (an add-on from before) has none
        assert surface.page_viewport(second, moved) is None
        assert surface.page_viewport(hwnd, frame()) == (hwnd, None)
        app.processEvents()
    finally:
        window.close()
        other.close()


@pytest.mark.skipif(os.name != 'nt', reason='Win32 window placement')
def test_a_report_read_while_the_window_was_elsewhere_and_handled_after_it_came_back_is_not_taken():
    """The window moves and comes back to its place between two reports, the page reading its place while the window
    was away: Windows' location events of the bound window say each move, so that report is not taken (the page reads
    its place again), and the place taken before stays with the window."""
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    surface = WindowsSurface()
    window, hwnd, client = firefox_window(surface)
    surface.changed = lambda event: None
    try:
        x, y, w, h = client()
        first = report(x+30, y+180, w-30, h-204)
        surface.page_viewport(hwnd, first)
        assert surface.page_viewport(hwnd, dict(first)) == (hwnd, (x+30, y+180, w-30, h-204))
        surface.binding = hwnd, os.getpid()
        surface.watch(os.getpid())
        surface.u.SetWindowPos(hwnd, None, -9000, -8500, 0, 0, 0x15)          # away
        x2, y2, _, _ = client()
        away = report(x2+30, y2+180, w-30, h-204)                            # read there
        surface.u.SetWindowPos(hwnd, None, -10000, -9000, 0, 0, 0x15)         # back
        for _ in range(20):
            app.processEvents()
        assert client()[:2] == (x, y)
        assert surface.page_viewport(hwnd, away) == (hwnd, (x+30, y+180, w-30, h-204)) and surface.stale is away
        again = report(x+30, y+180, w-30, h-204)
        assert surface.page_viewport(hwnd, again) == (hwnd, (x+30, y+180, w-30, h-204)) and surface.stale is None
    finally:
        surface.watch(None)
        window.close()


@pytest.mark.skipif(os.name != 'nt', reason='Win32 window placement')
def test_a_firefox_page_s_place_goes_when_the_window_changes_size_and_counts_only_where_it_fits():
    """A place taken at one client size is not used at another (a smaller window keeps no old size, a restored window
    no full-screen place) until a report taken at the new size; a place taken that does not fit the window gives the
    window with no viewport (hidden, and the alignment fails after 3 s)."""
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    surface = WindowsSurface()
    window, hwnd, client = firefox_window(surface)
    try:
        x, y, w, h = client()
        value = report(x+30, y+180, w-30, h-204)
        surface.page_viewport(hwnd, value)
        taken = dict(value)
        assert surface.page_viewport(hwnd, taken) == (hwnd, (x+30, y+180, w-30, h-204))
        surface.u.SetWindowPos(hwnd, None, 0, 0, 1600, 1000, 0x16)            # only shorter (the find bar, say)
        assert surface.page_viewport(hwnd, taken) is None
        surface.u.SetWindowPos(hwnd, None, 0, 0, 1000, 700, 0x16)             # resized, not moved
        x, y, w, h = client()
        assert surface.page_viewport(hwnd, value) is None
        assert surface.page_viewport(hwnd, report(x+30, y+180, w-30, h-204)) == (hwnd, (x+30, y+180, w-30, h-204))
        assert surface.page_viewport(hwnd, report(x+30, y, w-30, h)) == (hwnd, None)      # at the top: no full screen
        app.processEvents()
    finally:
        window.close()


@pytest.mark.skipif(os.name != 'nt', reason='Win32 window placement')
def test_firefox_s_full_screen_is_its_window_covering_its_monitor_exactly():
    """A window that covers its monitor exactly is in full screen; a pixel narrower, or a maximized window (it reaches
    past its monitor by its frame), is not."""
    import ctypes
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    surface = WindowsSurface()
    window = QWidget()          # never shown
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    hwnd = int(window.winId())
    try:
        monitor = surface.monitor_info()
        monitor.cbSize = ctypes.sizeof(monitor)
        assert surface.u.GetMonitorInfoW(surface.u.MonitorFromWindow(hwnd, 2), ctypes.byref(monitor))
        m = monitor.rcMonitor
        width, height = m.right-m.left, m.bottom-m.top
        for place, fills in (((m.left, m.top, width, height), True), ((m.left, m.top, width-1, height), False),
                             ((m.left-8, m.top-8, width+16, height+16), False)):
            surface.u.SetWindowPos(hwnd, None, *place, 0x14)
            assert surface.fills_monitor(hwnd) is fills, place
        app.processEvents()
    finally:
        window.close()


def test_each_browser_s_window_is_followed_only_with_its_own_program_its_page_s_title_and_no_menu_open():
    """Edge's and Chrome's window class with their programs, Firefox's with firefox.exe: a window of one class owned
    by another program is no browser the picture follows; nor a window whose title is not the page's, nor one in a
    menu. Firefox's viewport is the page's place."""
    import ctypes
    from luxacris.attached_overlay import WindowsSurface
    surface = WindowsSurface.__new__(WindowsSurface)
    foreground, flags = [0], [0]

    def thread_process(hwnd, pid):
        ctypes.cast(pid, ctypes.POINTER(ctypes.c_ulong)).contents.value = 500 + hwnd
        return 1

    def gui_thread(thread, info):
        ctypes.cast(info, ctypes.POINTER(surface.gui_info)).contents.flags = flags[0]
        return 1
    surface.u = types.SimpleNamespace(IsIconic=lambda h: 0, IsWindowVisible=lambda h: 1,
                                      GetForegroundWindow=lambda: foreground[0], GetGUIThreadInfo=gui_thread,
                                      GetWindowThreadProcessId=thread_process, EnumChildWindows=lambda *a: 1)
    surface.callback = lambda fn: fn
    surface.gui_info = type('Info', (ctypes.Structure,), {'_fields_': [('cbSize', ctypes.c_ulong),
                                                                      ('flags', ctypes.c_ulong)]})
    surface.page_viewport = lambda hwnd, value: (hwnd, (1, 2, 3, 4))
    surface.renderer = None
    title = ['Video - YouTube — Mozilla Firefox']
    cases = [('MozillaWindowClass', 'firefox.exe', (5, (1, 2, 3, 4))),
             ('MozillaWindowClass', 'chrome.exe', None),
             ('MozillaWindowClass', 'librewolf.exe', None),
             ('Chrome_WidgetWin_1', 'firefox.exe', None),
             ('Chrome_WidgetWin_1', 'msedge.exe', (5, None, None)),     # no renderer here
             ('Chrome_WidgetWin_1', 'chrome.exe', (5, None, None)),
             ('MozillaDropShadowWindowClass', 'firefox.exe', None)]
    for kind, program, found in cases:
        surface.browsers = {}
        surface.text = lambda hwnd, name='GetWindowTextW', kind=kind: kind if name == 'GetClassNameW' else title[0]
        surface.program = lambda pid, program=program: program
        assert surface.browser_viewport(5, frame(screen=dict(x=8, y=86))) == found, (kind, program)
    surface.text = lambda hwnd, name='GetWindowTextW': 'MozillaWindowClass' if name == 'GetClassNameW' else title[0]
    surface.program = lambda pid: 'firefox.exe'
    assert surface.browser_viewport(5, frame(screen=dict(x=8, y=86))) == (5, (1, 2, 3, 4))
    title[0] = 'Another page — Mozilla Firefox'
    assert surface.browser_viewport(5, frame(screen=dict(x=8, y=86))) is None
    title[0] = 'Video - YouTube — Mozilla Firefox'
    foreground[0], flags[0] = 5, 4                      # the browser in front, its menu open (GUI_INMENUMODE)
    assert surface.browser_viewport(5, frame(screen=dict(x=8, y=86))) is None
    flags[0] = 0
    assert surface.browser_viewport(5, frame(screen=dict(x=8, y=86))) == (5, (1, 2, 3, 4))


def chromium_surface(renderers):
    """A WindowsSurface over an Edge window and its renderers (child hwnd: its rectangle as GetWindowRect gives it)."""
    import ctypes
    from luxacris.attached_overlay import WindowsSurface
    surface = WindowsSurface.__new__(WindowsSurface)
    surface.gui_info = type('Info', (ctypes.Structure,), {'_fields_': [('cbSize', ctypes.c_ulong)]})

    def renderer_rect(hwnd, out):
        out._obj.left, out._obj.top, out._obj.right, out._obj.bottom = renderers[hwnd]
        return 1
    surface.u = types.SimpleNamespace(IsIconic=lambda h: 0, IsWindowVisible=lambda h: 1, GetForegroundWindow=lambda: 0,
                                      GetWindowThreadProcessId=lambda h, pid: 1, GetWindowRect=renderer_rect,
                                      EnumChildWindows=lambda hwnd, visit, _: all(visit(c, 0) for c in list(renderers)))
    surface.callback = lambda fn: fn
    surface.text = lambda hwnd, name='GetWindowTextW': (
        ('Chrome_RenderWidgetHostHWND' if hwnd in renderers else 'Chrome_WidgetWin_1') if name == 'GetClassNameW'
        else 'Video - YouTube - Edge')
    surface.program = lambda pid: 'msedge.exe'
    surface.browsers, surface.renderer = {}, None
    return surface


def test_where_the_page_s_report_and_the_window_disagree_the_page_s_area_is_its_renderer_as_it_is_now():
    """Edge and Chrome: the one renderer of the report's size is the viewport and the page's renderer, the last that
    fitted. Where none has that size (full screen, a resize) or two have it, there is no viewport, and the page's area is
    its renderer as it is now: none where that renderer is gone or no report has fitted one yet."""
    renderers, full = {9: (10, 100, 1510, 1150)}, {**frame(), 'width': 2560, 'height': 1440}
    surface = chromium_surface(renderers)
    assert surface.browser_viewport(5, full) == (5, None, None)
    surface = chromium_surface(renderers)
    assert surface.browser_viewport(5, frame()) == (5, (10, 100, 1500, 1050))
    renderers[9] = (0, 0, 3840, 2160)                                      # full screen
    assert surface.browser_viewport(5, frame()) == (5, None, (0, 0, 3840, 2160))
    assert surface.browser_viewport(5, full) == (5, (0, 0, 3840, 2160))
    renderers[10] = (0, 0, 3840, 2160)                                     # a second renderer of the report's size
    assert surface.browser_viewport(5, full) == (5, None, (0, 0, 3840, 2160))
    renderers[9], renderers[10] = (10, 100, 1510, 1150), (0, 0, 100, 100)  # out of full screen
    assert surface.browser_viewport(5, full) == (5, None, (10, 100, 1500, 1050))
    renderers[9], renderers[10] = (0, 0, 100, 100), (10, 100, 1510, 1150)  # another renderer becomes the page's
    assert surface.browser_viewport(5, frame()) == (5, (10, 100, 1500, 1050))
    assert surface.browser_viewport(5, full) == (5, None, (10, 100, 1500, 1050))
    del renderers[10]
    assert surface.browser_viewport(5, full) == (5, None, None)


def test_the_shown_part_of_a_place_lies_within_the_page_s_area_only_where_each_of_its_edges_does():
    """shown_within: the place's geometry cut by its clip lies within the page's area (left, top, width, height), edge by
    edge; the window beyond its clip and its cutouts do not count; no area holds nothing."""
    from luxacris.attached_overlay import shown_within
    area = (10, 100, 1500, 1050)
    place = lambda *clip: ((0, 50, 2000, 1500), clip, [(0, 0, 2000, 1500)])
    assert shown_within(place(10, 50, 1510, 1100), area)                  # the shown part: (10, 100) to (1510, 1150)
    for outside in (place(9, 50, 1510, 1100), place(10, 49, 1510, 1100), place(10, 50, 1511, 1100),
                    place(10, 50, 1510, 1101)):
        assert not shown_within(outside, area), outside
    assert not shown_within(place(10, 50, 1510, 1100)) and not shown_within(place(10, 50, 1510, 1100), None)


@pytest.mark.parametrize('scroll', [0, 100, 300])
def test_a_scrolled_page_s_picture_lies_within_the_page_s_area_by_its_shown_part(scroll):
    """Edge maximized on a 3840x2160 monitor at 150 %, its renderer below the toolbars; the watch page's player 80 CSS px
    from the page's top, the page scrolled by `scroll` CSS px: from 100 on the picture's window reaches above the
    renderer, and its shown part lies within the renderer and within the full screen's."""
    from luxacris.attached_overlay import layout, shown_within
    windowed, full = (0, 130, 3840, 2030), (0, 0, 3840, 2160)
    report = {**frame(), 'width': 2560, 'height': 1353, 'holes': [],
              'rect': dict(x=24, y=80-scroll, width=1706, height=960)}
    place = layout(report, windowed)
    assert (place[0][1] < windowed[1]) == (scroll > 80)
    assert shown_within(place, windowed) and shown_within(place, full)


def test_the_page_reads_its_place_again_only_for_the_report_the_player_did_not_take(player):
    """read_again: the surface did not take the last report (the window moved): the page reads its place again, once."""
    surface = Surface()
    overlay = AttachedOverlay(player, surface)
    player.attached_overlay = overlay
    assert not overlay.read_again
    overlay.attach(); player.loaded = True
    overlay.update(frame(screen=dict(x=8, y=86)))
    assert not overlay.read_again
    surface.stale = overlay.frame
    assert overlay.read_again
    overlay.update(frame(screen=dict(x=8, y=86)))
    assert not overlay.read_again


def test_hidden_overlay_discards_all_coordinates():
    assert validate(dict(action='overlay',video='aqz-KE-bpKQ',value={'visible':False,'hwnd':1234}))['value'] == {'visible':False}


def test_binding_retains_owner_when_an_identical_browser_window_gets_focus():
    import ctypes
    from luxacris.attached_overlay import WindowsSurface
    class User32:
        foreground = 11
        def GetForegroundWindow(self): return self.foreground
        def GetWindowThreadProcessId(self, hwnd, pid):
            ctypes.cast(pid, ctypes.POINTER(ctypes.c_ulong)).contents.value = 100 + hwnd
            return 1
    surface = WindowsSurface.__new__(WindowsSurface)
    surface.u = User32(); surface.binding = None; surface.binding_token = None
    surface.watch = lambda process_id: None
    surface.browser_viewport = lambda hwnd, _: (hwnd, (0, 0, 800, 600))
    value = frame(windowToken='first', focused=True)
    assert surface.viewport(value)[0] == 11
    surface.u.foreground = 22; value['focused'] = False
    assert surface.viewport(value)[0] == 11
    # A moved tab has a new extension-assigned window identity. Never silently
    # attach its content to the previous window, even with an identical title.
    value['windowToken'] = 'second'
    assert surface.viewport(value) is None
    value['focused'] = True
    assert surface.viewport(value)[0] == 22


@pytest.mark.skipif(os.name != 'nt', reason='Win32 window placement')
def test_placement_corrects_external_resize_and_follows_browser_events():
    import ctypes
    from ctypes import wintypes
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    surface = WindowsSurface()
    video, browser = QWidget(), QWidget()
    for window in (video, browser):
        window.resize(300, 200); background_window(window); window.show()
    app.processEvents()
    hwnd, browser_hwnd = int(video.winId()), int(browser.winId())
    geometry = (-10000, -9000, 320, 180)
    def rect():
        r = wintypes.RECT(); surface.u.GetWindowRect(hwnd, ctypes.byref(r))
        return (r.left, r.top, r.right-r.left, r.bottom-r.top)
    styles = surface.enter(hwnd)  # borderless, as attached; no minimum frame size
    try:
        surface.place(hwnd, geometry, (0, 0, 320, 180), [], browser_hwnd)
        assert rect() == geometry
        # Qt resizes the HWND itself on WM_DPICHANGED (browser dragged to a
        # monitor with another scale). An unchanged frame must still correct it.
        surface.u.SetWindowPos(hwnd, None, -10000, -9000, 480, 270, 0x14)
        surface.place(hwnd, geometry, (0, 0, 320, 180), [], browser_hwnd)
        assert rect() == geometry
        # A click raises the browser over the video without changing the
        # insert-after target (HWND_NOTOPMOST); the same frame must restack it.
        assert surface.stacked(hwnd, browser_hwnd)
        surface.u.SetWindowPos(browser_hwnd, None, 0, 0, 0, 0, 0x13)  # HWND_TOP, no move/size/activation
        assert not surface.stacked(hwnd, browser_hwnd)
        surface.place(hwnd, geometry, (0, 0, 320, 180), [], browser_hwnd)
        assert surface.stacked(hwnd, browser_hwnd)
        # Browser moves are delivered immediately rather than at the next poll.
        events = []
        surface.changed = events.append
        surface.binding = (browser_hwnd, os.getpid())
        surface.watch(os.getpid())
        assert surface.hooks
        surface.u.SetWindowPos(browser_hwnd, None, -10000, -8000, 300, 200, 0x14)
        for _ in range(20):
            app.processEvents()
            if 0x800B in events:
                break
        assert 0x800B in events
        surface.leave(hwnd, styles)
        assert not surface.hooks and surface.hooked is None
    finally:
        surface.watch(None); video.close(); browser.close()


def test_private_overlay_keeps_geometry_and_omits_external_error_text(player, monkeypatch, tmp_path):
    path = tmp_path / 'overlay.log'
    monkeypatch.setenv('LUXACRIS_OVERLAY_LOG', str(path))
    surface = Surface()
    overlay = AttachedOverlay(player, surface)
    player.attached_overlay = overlay
    player.journal.select('pRiVaTe_492')
    overlay.attach()
    player.loaded = True
    overlay.update(frame())
    def refused(*args):
        raise OSError('could not place private title pRiVaTe_492')
    monkeypatch.setattr(surface, 'place', refused)
    overlay.refresh()
    assert 'private title' in overlay.error
    player.journal.select(None)
    overlay.refresh()
    text = path.read_text(encoding='utf-8')
    assert 'shown (' in text and 'hidden: failed (Could not place the video window.)' in text
    assert 'pRiVaTe_492' not in text and 'private title' not in text


def test_overlay_binds_browser_during_loading_before_focus_can_move(player):
    surface = Surface(); seen = []
    surface.viewport = lambda f: seen.append(f) or surface.found
    overlay = AttachedOverlay(player, surface); player.attached_overlay = overlay
    overlay.attach(); player.loaded = False; overlay.update(frame())
    assert seen and not overlay.visible
    player.loaded = True; overlay.refresh()
    assert overlay.visible


class Surface:
    def __init__(self):
        self.found = (7, (0, 0, 1500, 1050))
        self.placements = []
        self.hidden = False
    def conceal(self, hwnd): self.hidden = True
    def enter(self, hwnd): return (1, 2)
    def leave(self, hwnd, styles): self.hidden = True
    def hide(self, hwnd): self.hidden = True
    def viewport(self, value): return self.found
    def place(self, hwnd, *args): self.hidden = False; self.placements.append(args)
    stale = None              # Firefox: the report the surface did not take (WindowsSurface.stale)


@pytest.fixture
def player(tmp_path, monkeypatch):
    from luxacris.backend import MpvBackend
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_, **__: None)   # never a real mpv in a routine test
    window = PlayerWindow(settings=QSettings(str(tmp_path/'overlay.ini'), QSettings.Format.IniFormat))
    yield window
    window.close()


def test_overlay_hides_on_focus_loss_hidden_page_and_expired_heartbeat(player):
    clock = [0]
    surface = Surface()
    overlay = AttachedOverlay(player, surface, lambda: clock[0])
    player.attached_overlay = overlay
    original = player.minimumSize()
    overlay.attach(); player.loaded = True
    overlay.update(frame())
    assert overlay.visible and not surface.hidden
    surface.found = None; overlay.refresh()
    assert not overlay.visible and surface.hidden
    surface.found = (7, (0,0,1500,1050)); overlay.refresh()
    assert overlay.visible
    overlay.update({'visible':False}); assert not overlay.visible
    # Background tabs throttle heartbeats to about once a minute (or freeze):
    # a hidden page going quiet must not stop native playback.
    clock[0] = 400; overlay.refresh()
    assert not overlay.visible and not overlay.error
    clock[0] = 0
    overlay.update(frame()); clock[0] = 3; overlay.refresh()
    assert not overlay.visible and not overlay.error
    player.paused = False
    clock[0] = 11; overlay.refresh()
    assert overlay.error and overlay.recovery_paused is False
    overlay.update(frame()); assert not overlay.visible  # sticky recovery, no ghost reappearance
    overlay.detach(False)
    assert overlay.mode == 'detached' and player.minimumSize() == original
    assert player.settings_banner.isHidden()        # settings saved: no Warning to show again


def test_a_shown_picture_stays_above_the_browser_while_the_page_s_report_and_the_window_disagree(player):
    """Edge and Chrome: where the page's last report and the window disagree (full screen, a resize), a shown picture
    stays where it is, placed above the browser again, while its shown part lies within the page's area and for STAY_S
    from the first disagreement at most; then it hides, and plays on in its own window 3 s from that first disagreement.
    It hides at once where it lies outside, where it was hidden, where the player loads, and where the page's area is
    not known (Firefox). A paused picture stays as a playing one."""
    from luxacris.attached_overlay import STAY_S
    clock = [0]
    surface = Surface()
    overlay = AttachedOverlay(player, surface, lambda: clock[0])
    player.attached_overlay = overlay
    overlay.attach(); player.loaded = True
    unplaced = []
    overlay.unplace = lambda: unplaced.append(clock[0])

    def at(when, found):
        clock[0] = when; surface.found = found; overlay.update(frame())
        return overlay.visible
    fits, disagrees = (7, (0, 0, 1500, 1050)), (7, None, (0, 0, 3840, 2160))
    assert at(0, fits)
    shown, placed = surface.placements[-1], len(surface.placements)
    assert at(0, disagrees) and at(STAY_S, disagrees) and not surface.hidden
    assert surface.placements[placed:] == [shown, shown]           # where it was, above the browser again
    assert not at(STAY_S+.01, disagrees) and surface.hidden
    assert not at(STAY_S+.02, disagrees)                           # hidden: nothing to keep
    assert not at(3, disagrees) and not unplaced and not at(3.01, disagrees) and unplaced == [3.01]
    assert at(10, fits) and at(10.1, disagrees) and at(10.2, fits)
    assert at(10.5, disagrees) and at(10.5+STAY_S, disagrees)      # each disagreement from its own start
    beyond = (7, None, (0, 0, 1000, 700))                         # the shown part, (30, 0) to (1230, 675), reaches past it
    for change in (dict(found=beyond), dict(found=(7, None)), dict(loaded=False), dict(hidden=True)):
        assert at(20, fits)
        player.loaded = change.get('loaded', True)
        if change.get('hidden'):
            overlay.update({'visible': False})                    # the page hid it
        assert not at(20.1, change.get('found', disagrees)), change
        player.loaded = True
    assert at(30, fits)
    player.paused = True
    assert at(30.1, disagrees)
    overlay.detach(False)


def test_the_state_log_of_a_test_never_reaches_the_users_log(player, monkeypatch, tmp_path):
    """A test's surface states never reach the overlay's log of the user's real sessions: conftest
    moves it (LUXACRIS_OVERLAY_LOG); without the variable it is the user's, overlay.log in the
    players' log folder (%LOCALAPPDATA%\\LuxAcris\\Logs)."""
    import luxacris.attached_overlay as attached
    from luxacris import player_log
    monkeypatch.delenv('LUXACRIS_LOG_DIR')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'AppData'))
    users = tmp_path / 'AppData' / 'LuxAcris' / 'Logs' / 'overlay.log'
    assert os.environ.get('LUXACRIS_OVERLAY_LOG') and os.path.normcase(attached.trace_path()) != os.path.normcase(users)
    own = tmp_path / 'overlay.log'
    monkeypatch.setenv('LUXACRIS_OVERLAY_LOG', str(own))
    overlay = AttachedOverlay(player, Surface())
    player.attached_overlay = overlay
    overlay.attach()
    assert 'hidden: attaching' in own.read_text(encoding='utf-8')
    overlay.detach(False)
    monkeypatch.delenv('LUXACRIS_OVERLAY_LOG')
    assert os.path.normcase(attached.trace_path()) == os.path.normcase(str(users))
    assert player_log.folder() == users.parent


def test_the_overlay_log_is_scrubbed_and_rotated_like_the_players_logs(monkeypatch, tmp_path):
    """Three files of MAX_BYTES at most (player_log.write_line), each line timed and scrubbed, and a
    folder that cannot be written never raises."""
    from luxacris import player_log
    monkeypatch.setattr(player_log, 'MAX_BYTES', 300)
    monkeypatch.setenv('USERPROFILE', r'C:\Users\Somebody')
    path = tmp_path / 'Logs' / 'overlay.log'
    for n in range(40):
        player_log.write_line(path, f'shown (0, 0, 1920, 1080) {n} https://www.youtube.com/watch?v=Xy0_aB1-cD2&t=1 '
                                    r'C:\Users\Somebody\x')
    player_log.close()
    assert sorted(p.name for p in path.parent.iterdir()) == ['overlay.log', 'overlay.log.1', 'overlay.log.2']
    assert all(p.stat().st_size <= 400 for p in path.parent.iterdir())
    last = path.read_text(encoding='utf-8').splitlines()[-1]
    assert last.endswith(r'39 <youtube Xy0_aB1-cD2> %USERPROFILE%\x') and 'Somebody' not in last
    assert re.match(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \[\d+\] shown', last)
    blocked = tmp_path / 'file'
    blocked.write_text('')
    player_log.write_line(blocked / 'overlay.log', 'hidden')      # its folder is a file: skipped
    player_log.close()


def test_a_failed_attach_leaves_the_detached_window_whole(player):
    """Windows refuses the attached style: the error goes up, and the window is as before, hidden
    as the native one is (so Detached window shows it again)."""
    surface = Surface()

    def refuse(hwnd):
        surface.hidden = True       # enter's own leave() hides the window natively
        raise OSError('SetLayeredWindowAttributes failed')
    surface.enter = refuse
    overlay = AttachedOverlay(player, surface)
    player.attached_overlay = overlay
    original = player.minimumSize()
    with pytest.raises(OSError):
        overlay.attach()
    assert overlay.mode == 'detached' and not player.isVisible() and player.minimumSize() == original
    assert not player.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_always_on_top_is_the_windows_own_never_the_pages(player, keep_window_calls_contained):
    """Always on top keeps the player above the others in its own window only: attached, its surface takes the
    browser's place among the windows (a topmost one would cover every window), so it is off before the page's
    styles are taken, and stays off through a window state change; back in its own window it is on again, also
    after an attach Windows refused. With Always on top off, the page and back leave it alone."""
    calls = keep_window_calls_contained
    surface = Surface()
    overlay = AttachedOverlay(player, surface)
    player.attached_overlay = overlay
    hwnd = int(player.winId())
    player.set_on_top(True)
    entered = []
    surface.enter = lambda h: entered.append(calls.named('topmost')[-1]) or (1, 2)
    overlay.attach()
    assert entered == [('topmost', hwnd, False)]
    QApplication.sendEvent(player, QEvent(QEvent.Type.WindowStateChange))
    assert calls.named('topmost')[-1] == ('topmost', hwnd, False)
    player.set_on_top(True)          # chosen again while in the page: kept, and the surface stays among the others
    assert player.on_top and calls.named('topmost')[-1] == ('topmost', hwnd, False)
    overlay.detach(False)
    assert calls.named('topmost')[-1] == ('topmost', hwnd, True)

    def refuse(h):
        raise OSError('SetLayeredWindowAttributes failed')
    surface.enter = refuse
    with pytest.raises(OSError):
        overlay.attach()
    assert overlay.mode == 'detached' and calls.named('topmost')[-1] == ('topmost', hwnd, True)
    player.set_on_top(False)
    calls.calls.clear()
    surface.enter = lambda h: (1, 2)
    overlay.attach()
    overlay.detach(False)
    assert calls.named('topmost') == []


def test_tracking_timer_and_banner_only_while_attached(player):
    surface = Surface()
    overlay = AttachedOverlay(player, surface); player.attached_overlay = overlay
    assert not overlay.timer.isActive()  # no 30 Hz wakeups for a detached player
    player.error_banner.show()
    overlay.attach(); player.loaded = True
    assert overlay.timer.isActive() and player.error_banner.isHidden()
    player._error('mpv: property unavailable')  # e.g. a failed set_property
    overlay.update(frame())
    assert overlay.visible and player.error_banner.isHidden()
    # Activation/minimize hooks: a minimize hides before the next poll.
    surface.changed(0x0016)
    assert not overlay.visible and surface.hidden
    surface.changed(0x0003)
    assert overlay.visible
    overlay.detach(False)
    assert not overlay.timer.isActive()


def test_a_picture_with_no_place_over_the_page_plays_on_in_the_own_window_saying_why(player, monkeypatch):
    """No place over the page for over 3 s (an ambiguous renderer, a Firefox place that does not fit its window): never
    a guessed place, and the same playback goes on in the player's own window, as Detached window would; the page is
    told why, once for each time."""
    clock = [0]; surface = Surface(); surface.found = (7, None)
    overlay = AttachedOverlay(player, surface, lambda: clock[0]); player.attached_overlay = overlay
    paused = []
    monkeypatch.setattr(player.backend, 'set', lambda name, value: paused.append(value) if name == 'pause' else None)
    overlay.attach(); player.loaded = True
    overlay.update(frame())
    for i in range(1, 4):
        clock[0] = i; overlay.update(frame())
        assert overlay.mode == 'attached' and not overlay.visible and not overlay.unplaced
    clock[0] = 4; overlay.update(frame())
    assert overlay.mode == 'detached' and not overlay.error and paused == []
    assert overlay.unplaced == (1, attached_overlay.UNPLACED) and player.isVisible()
    overlay.attach(); overlay.update(frame())
    for i in range(5, 10):
        clock[0] = i; overlay.update(frame())
    assert overlay.mode == 'detached' and overlay.unplaced == (2, attached_overlay.UNPLACED)


@pytest.mark.integration
def test_real_overlay_keeps_mpv_hwnd_and_restores_window(tmp_path):
    from test_player import make_clip, wait_until
    from luxacris.attached_overlay import WindowsSurface
    app = QApplication.instance() or QApplication([])
    clip = tmp_path/'overlay.y4m'; make_clip(clip)
    player = PlayerWindow(str(clip), QSettings(str(tmp_path/'gpu.ini'), QSettings.Format.IniFormat))
    surface = WindowsSurface()
    browser = QWidget(); browser.resize(1000, 700); background_window(browser); browser.show()
    # Native placement and clipping use real Win32; discovery is exercised
    # separately against live browsers, never faked as a live-browser test.
    origin = (100, 100) if FOREGROUND else (-10000, -10000)
    surface.viewport = lambda _: (int(browser.winId()), (*origin,1000,700))
    overlay = AttachedOverlay(player, surface); player.attached_overlay = overlay
    player.show()
    errors=[]; player.backend.error.connect(errors.append)
    try:
        wait_until(app, lambda: player.loaded)
        player.backend.set('pause', True)
        wait_until(app, lambda: player.paused)
        native_video = int(player.video.winId())
        original = player.geometry()
        overlay.attach()
        value = frame(); value.update(dpr=1,rect=dict(x=20,y=30,width=800,height=450))
        overlay.update(value)
        for _ in range(10): app.processEvents()
        assert overlay.visible and surface.u.IsWindowVisible(overlay.hwnd)
        assert not surface.u.GetWindowLongPtrW(overlay.hwnd, -20) & 0x8
        assert int(player.video.winId()) == native_video
        assert player.backend.connected and not errors, errors
        assert surface.u.GetWindowLongPtrW(overlay.hwnd,-20) & 0x80020 == 0x80020
        # Another normal application window must cover the video, while the
        # video remains immediately above its own browser window underneath.
        cover = QWidget(); cover.resize(400, 400); background_window(cover); cover.show()
        surface.u.SetWindowPos(int(cover.winId()), None, 0, 0, 0, 0, 0x13)  # HWND_TOP, no move/size/activation
        try:
            for _ in range(10): app.processEvents()
            overlay.refresh()
            assert surface.u.GetWindow(int(browser.winId()), 3) == overlay.hwnd
            above = surface.u.GetWindow(overlay.hwnd, 3)
            seen = set()
            while above and above not in seen:
                seen.add(above); above = surface.u.GetWindow(above, 3)
            assert int(cover.winId()) in seen
            assert overlay.visible and not surface.u.GetWindowLongPtrW(overlay.hwnd, -20) & 0x8
        finally:
            cover.close()
        overlay.detach()
        for _ in range(10): app.processEvents()
        assert player.isVisible() and surface.u.IsWindowVisible(int(player.winId()))
        assert int(player.video.winId()) == native_video
        if FOREGROUND:
            assert player.geometry() == original
        else:
            # The fixture deliberately replaces desktop placement on every
            # show, because Qt clamps restored offscreen geometry to a monitor.
            assert player.size() == original.size()
            assert not any(player.frameGeometry().intersects(screen.geometry()) for screen in app.screens())
        assert not surface.u.GetWindowLongPtrW(int(player.winId()),-20) & 0x80020
        # Returning to YouTube hides Qt; the next connection must restore all
        # native children without replacing the HWND mpv renders into.
        overlay.attach(); overlay.update(value); overlay.detach(False)
        assert not player.isVisible()
        for _ in range(10): app.processEvents()
        # Qt's hidden flag is insufficient: restoring a saved Win32 style must
        # not resurrect WS_VISIBLE after Qt already hid the window.
        assert not surface.u.IsWindowVisible(int(player.winId()))
        overlay.attach(); overlay.update(value)
        for _ in range(10): app.processEvents()
        assert int(player.video.winId()) == native_video
        assert surface.u.IsWindowVisible(native_video)
        assert overlay.visible
        # Repeat return/reconnect cycles: a hidden normal window must never
        # survive a release, and reattaching must retain the mpv video child.
        for _ in range(3):
            overlay.detach(False)
            for _ in range(10): app.processEvents()
            assert not player.isVisible()
            assert not surface.u.IsWindowVisible(int(player.winId()))
            assert not surface.u.GetWindowLongPtrW(int(player.winId()), -20) & 0x8  # WS_EX_TOPMOST
            overlay.attach(); overlay.update(value)
            for _ in range(10): app.processEvents()
            assert surface.u.IsWindowVisible(native_video)
            assert int(player.video.winId()) == native_video
        overlay.close()
        for _ in range(10): app.processEvents()
        assert not surface.u.IsWindowVisible(int(player.winId()))
    finally:
        overlay.close(); player.close(); browser.close()
