# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The control channel of the running local player (docs/dev/control.md, design 11.35).

Hidden: served only when the player starts with ``--control`` or ``LUXACRIS_CONTROL=1``, and not in
any menu. It rides on the hand-off pipe (local_instance), so it has the hand-off's rules: this
user, this Windows session, this computer (local_pipes). Each command is a dict with ``cmd``; each
answer is a dict with ``ok`` and, when refused, ``error`` in the player's own words.

What it may do is what a user does with the window, by the same code: a menu row is set by
clicking it in the player's own menu (``LocalSettingsMenu``), so a greyed row stays greyed and an
option that cannot run stays off and says why (off means off); only a row the user can reach now
from the block list is set, and never one that opens a dialog, another program or the network
(its ``opens``: player_ui.OPENS). Compare original is the B key's toggle; pause and play are the
media keys' paths; open is a hand-off's open, of a full path on this PC. No command reaches mpv
itself. While a modal window or the preparation screen owns the window, every command that changes
something is refused, with what owns it.

The menu is read and clicked in a second, never-shown copy of the player's menu (``reader``), so the
user's own sheet is not rebuilt under them: its page, focus, scroll and a speed being typed stay. A
set re-renders the user's open page afterwards, as a value change does (not while a value is typed).

The tour runner (local_tour) uses the same commands in the player's own process; the AI tools
(local_mcp) reach them over the pipe through ``request``.
"""
import json
import os
import uuid

from . import local_pipes

SWITCH = 'LUXACRIS_CONTROL'
ARGUMENT = '--control'
# The commands that change something: refused while a modal window or the preparation screen owns the
# window (busy).
MUTATING = frozenset({'open', 'seek', 'pause', 'play', 'set', 'compare', 'speed', 'window'})
NOT_DONE = 'which the control channel does not do'
FALLBACK_OPENS = 'opens a window'      # a row titled with … that its builder did not mark
DRIVE_REMOTE = 4


def switched_on(argument=False, environ=None):
    """The channel is served: the start argument, or LUXACRIS_CONTROL=1."""
    return bool(argument) or (os.environ if environ is None else environ).get(SWITCH) == '1'


class Refused(Exception):
    """A command the player does not carry out; its text is the answer's ``error``."""


def seconds_of(value):
    """Seconds from a number or a clock ('1:02:03', '12:30', '75'); Refused for anything else, a
    negative time or part ('1:-30') too."""
    if isinstance(value, bool):
        raise Refused(f'not a time: {value!r}')
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        if '-' in value:
            raise Refused(f'not a time: {value!r} (a time is not negative)')
        try:
            parts = [float(part) for part in value.strip().split(':')]
        except ValueError:
            raise Refused(f'not a time: {value!r}') from None
        if not parts or len(parts) > 3:
            raise Refused(f'not a time: {value!r}')
        seconds = 0.0
        for part in parts:
            seconds = seconds * 60 + part
    else:
        raise Refused(f'not a time: {value!r}')
    if seconds != seconds or seconds < 0 or seconds == float('inf'):
        raise Refused(f'not a time: {value!r}')
    return seconds


def path_problem(path, drive_type=None):
    """Why ``path`` is not a file the channel opens ('' when it is): blank, a web address, not a full
    path (relative, or without a drive), or on another computer (a network path, or a network drive).
    The disk itself is not looked at (design 11.34); ``drive_type``: GetDriveTypeW, for tests."""
    if not isinstance(path, str) or not path.strip():
        return '"path" names a file: it is blank'
    if '://' in path:
        return f'{path} is a web address: the control channel opens files on this PC'
    if os.name != 'nt':
        return '' if os.path.isabs(path) else f'{path} is not a full path'
    norm = path.replace('/', '\\')
    if norm.startswith('\\\\'):
        long = norm.startswith('\\\\?\\') and not norm[4:].upper().startswith('UNC\\')
        if not long:
            return (f'{path} is a network or device path: the control channel opens files on this PC '
                    'only')
        norm = norm[4:]
    drive, rest = os.path.splitdrive(norm)
    if len(drive) != 2 or drive[1] != ':' or not rest.startswith('\\'):
        return f'{path} is not a full path: give the drive and folders (such as C:\\Videos\\clip.mkv)'
    if drive_type is None:
        import ctypes
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(drive + '\\')
    if drive_type == DRIVE_REMOTE:
        return f'{path} is on a network drive: the control channel opens files on this PC only'
    return ''


def _text(label):
    full = getattr(label, 'full_text', None)
    return full if full is not None else label.text()


class Control:
    """The commands, against one LocalPlayerWindow. ``handle`` is the whole interface."""

    def __init__(self, window):
        self.window = window
        self._reader = None

    # ------------------------------------------------------------ the dispatcher
    def handle(self, command):
        """The answer to one command dict (never raises for a command's own refusal)."""
        if not isinstance(command, dict):
            return {'ok': False, 'error': 'a command is a JSON object with "cmd"'}
        name = command.get('cmd')
        handler = COMMANDS.get(name) if isinstance(name, str) else None
        if handler is None:
            return {'ok': False, 'error': f'unknown command {name!r}', 'commands': sorted(COMMANDS)}
        try:
            if name in MUTATING:
                why = self.busy()
                if why:
                    raise Refused(why)
            return {'ok': True, **handler(self, command)}
        except Refused as refusal:
            return {'ok': False, 'error': str(refusal)}

    def busy(self):
        """Why the window does not take a change now ('' when it does): a modal window, a context menu
        or the preparation screen owns it."""
        from PySide6.QtWidgets import QApplication
        modal = QApplication.activeModalWidget()
        if modal is not None:
            title = modal.windowTitle()
            return f'a window owns the player ({title})' if title else 'a window owns the player'
        popup = QApplication.activePopupWidget()
        if popup is not None and popup is not self.window.settings_menu:
            return 'a menu of the player is open'
        if getattr(self.window, 'video_covered', False):
            return 'the preparation screen owns the window (preparing for this GPU)'
        if getattr(self.window, '_closing', False):
            return 'the window is closing'
        return ''

    @property
    def reader(self):
        """The channel's own copy of the player's menu: the same class and pages, never shown, so
        reading and clicking it leaves the user's sheet as it is."""
        if self._reader is None:
            kind = type(self.window.settings_menu)
            # The control bar's underline follows the user's sheet alone (mark_block).
            reader = type('ControlMenu', (kind,), {'mark_block': lambda self: None})
            self._reader = reader(self.window)
            self._reader.setObjectName('controlMenu')
        return self._reader

    # ------------------------------------------------------------ reading the menu as drawn
    def page_ids(self):
        """{page: (title, parent)} of every page the menu has, the block list first."""
        from .local_ui import BLOCK_LIST
        menu = self.reader
        pages = {BLOCK_LIST: (menu.TITLES.get(BLOCK_LIST, BLOCK_LIST), None)}
        for page, title in menu.TITLES.items():
            pages.setdefault(page, (title, menu.PARENTS.get(page)))
        return pages

    def blocks(self):
        return [page for page, _name, _glyph in self.reader.blocks()]

    def _check_page(self, page):
        if not isinstance(page, str) or page not in self.page_ids():
            raise Refused(f'no menu page {page!r} (the command "pages" lists them)')
        return page

    def _render(self, page):
        """The menu's own rendering of ``page`` (``options``: its rows as a click finds them)."""
        self.reader.options(page)     # always rendered again: what the player says now

    def _items(self):
        """The rendered page's rows and status lines in their order: ('row', MenuRow) or ('text', str)."""
        from PySide6.QtWidgets import QLabel, QWidget
        from .player_ui import MenuRow
        from .step_slider import StepSlider
        menu = self.reader
        items = []

        def walk(layout):
            for index in range(layout.count()):
                item = layout.itemAt(index)
                widget = item.widget()
                if widget is None:
                    if item.layout() is not None:
                        walk(item.layout())
                    continue
                if isinstance(widget, MenuRow):
                    items.append(('row', widget))
                elif isinstance(widget, StepSlider):
                    items.append(('slider', widget))
                elif isinstance(widget, QLabel):
                    if widget.text().strip():
                        items.append(('text', widget.text().strip()))
                elif isinstance(widget, QWidget):
                    rows = widget.findChildren(MenuRow)
                    if rows:
                        items.extend(('row', row) for row in rows)
                    elif widget.property('title'):
                        items.append(('control', widget))
        if menu.body is not None:
            walk(menu.rows)
        if menu.footer_rows is not None:
            walk(menu.footer_rows)
        return items

    def _target(self, page, title):
        """The page a link (or a switch's options chevron) titled ``title`` on ``page`` opens, by the
        rule that a page is titled as its row (design 11.27); None when not one page."""
        from .local_ui import BLOCK_LIST
        menu = self.reader
        if page == BLOCK_LIST:
            found = [block for block, name, _ in menu.blocks() if name == title]
        else:
            found = [p for p, t in menu.TITLES.items() if t == title and menu.PARENTS.get(p) == page]
        return found[0] if len(found) == 1 else None

    def _row(self, page, button, statuses):
        """One row as the player draws it; ``opens``: what its click does beyond the menu."""
        from .player_ui import TitleValue
        texts = button.findChild(TitleValue)
        title = button.property('title') or ''
        value = _text(texts.value) if texts is not None and texts.value is not None else ''
        row = {'title': title, 'value': value, 'enabled': button.isEnabled()}
        if button.isCheckable():
            row['kind'] = 'switch'
            row['on'] = button.isChecked()
            more = button.property('advanced')
            if more is not None:
                if more.property('opens'):
                    row['options_opens'] = more.property('opens')
                elif more.isEnabled():
                    row['options'] = self._target(page, title)
        elif button.property('submenu'):
            row['kind'] = 'link'
            row['page'] = self._target(page, title)
        else:
            row['kind'] = 'choice'
            row['marked'] = bool(button.property('marked'))
        opens = button.property('opens') or (FALLBACK_OPENS if title.endswith('…') else '')
        if opens:
            row['opens'] = opens
            row.pop('page', None)       # a link to a window: no page of this menu
        tip = button.toolTip()
        if tip:
            row['tip'] = tip
        if not button.isEnabled():
            row['reason'] = tip or value or ' · '.join(statuses) or 'greyed in the menu'
        return row

    def read_page(self, page):
        """{'page', 'title', 'parent', 'rows', 'status'}: the page as the menu renders it now, with
        the page's own status lines and notes in their order."""
        self._render(page)
        items = self._items()
        statuses = [text for kind, text in items if kind == 'text']
        rows = []
        for kind, thing in items:
            if kind == 'row':
                if thing.property('back'):
                    continue
                rows.append(self._row(page, thing, statuses))
            elif kind == 'control':
                rows.append({'title': thing.property('title'), 'kind': 'control', 'enabled': thing.isEnabled(),
                             'value': thing.accessibleName() or ''})
            elif kind == 'slider':
                rows.append(self._slider(thing))
        title, parent = self.page_ids()[page]
        return {'page': page, 'title': title, 'parent': parent, 'rows': rows, 'status': statuses}

    def find_row(self, page, title):
        """The MenuRow titled ``title`` on the rendered ``page``, and the page's status lines."""
        items = self._items()
        statuses = [text for kind, text in items if kind == 'text']
        rows = [thing for kind, thing in items if kind == 'row' and not thing.property('back')]
        found = [row for row in rows if row.property('title') == title]
        if not found:
            titles = ', '.join(repr(row.property('title')) for row in rows)
            raise Refused(f'no row {title!r} on the page {page!r} (its rows: {titles})')
        return found[0], statuses

    def route_problem(self, page):
        """Why the user cannot reach ``page`` now from the block list ('' when they can): each page on
        the way, from its parent (the block list for a block), must have an enabled row to the next
        that opens it in the menu (not a window)."""
        from .local_ui import BLOCK_LIST
        if page == BLOCK_LIST:
            return ''
        blocks = self.blocks()
        steps, child = [], page
        while child != BLOCK_LIST:
            parent = BLOCK_LIST if child in blocks else self.reader.PARENTS.get(child)
            if parent is None or any(child == c for _, c in steps):
                return f'no row of the menu leads to the page {page!r}'
            steps.append((parent, child))
            child = parent
        for parent, child in reversed(steps):        # from the block list down
            rows = self.read_page(parent)['rows']
            ways = [row for row in rows if row.get('page') == child or row.get('options') == child]
            if any(row.get('options') == child or row['enabled'] for row in ways):
                continue
            if ways:
                return f'{ways[0]["title"]} on the page {parent!r} is greyed: {ways[0]["reason"]}'
            # A row titled as the page that opens a window instead (Rescale's options, Your shaders).
            title = self.reader.TITLES.get(child)
            window = next((row for row in rows if row['title'] == title
                           and (row.get('opens') or row.get('options_opens'))), None)
            if window is not None:
                what = 'its options open' if window.get('options_opens') else 'it opens'
                opens = (window.get('options_opens') or window['opens']).split(' ', 1)[1]
                return f'{title} on the page {parent!r}: {what} {opens}, not this page'
            return f'the page {parent!r} has no row to {child!r} now'
        return ''

    def _refresh_user_menu(self):
        """The user's open sheet shows what a set changed: its page drawn again on the row it had in
        focus, at its scroll position (LocalSettingsMenu.refresh_values), unless a value is typed."""
        menu = self.window.settings_menu
        editing = getattr(menu, 'editing', None)
        if not menu.isVisible() or menu.body is None or (editing is not None and editing()):
            return
        focused = getattr(menu, '_focused_title', None)
        focus = focused() if focused is not None else None
        scroll = menu.scroll.verticalScrollBar().value()
        if menu.page == 'main':
            menu.main()
        else:
            menu.options(menu.page)
        menu.layout().activate()
        menu.body.adjustSize()
        menu.scroll.verticalScrollBar().setValue(scroll)
        titled = getattr(menu, '_row_titled', None)
        button = titled(focus) if focus and titled is not None else None
        if button is not None:
            button.setFocus()
            menu.scroll.reveal(button)

    # ------------------------------------------------------------ the commands
    def cmd_pages(self, _command):
        """Every page's id, title and parent, and the blocks the control bar opens."""
        return {'pages': [{'page': page, 'title': title, 'parent': parent}
                          for page, (title, parent) in self.page_ids().items()],
                'blocks': self.blocks()}

    def cmd_menu(self, command):
        """One page (``page``) as rendered now; with ``unreachable``, why not, where the user cannot reach
        it now (route_problem)."""
        page = command.get('page')
        if page is None:
            raise Refused('"page" names the page to read (the command "pages" lists them)')
        page = self._check_page(page)
        reachable = self.route_problem(page)
        return {**self.read_page(page), 'unreachable': reachable} if reachable else self.read_page(page)

    @staticmethod
    def _slider(control):
        """An inline step slider (step_slider): its value and its steps, as the menu draws them."""
        steps = [{'title': step['title'], 'label': step.get('label'), 'marked': bool(step.get('checked')),
                  'enabled': step.get('enabled', True), **({'reason': step['tip']} if step.get('tip') else {})}
                 for step in control.steps]
        return {'title': control.title, 'kind': 'slider', 'value': control.value, 'enabled': control.isEnabled(),
                'steps': steps}

    def cmd_set(self, command):
        """Set row ``row`` of page ``page`` by clicking it in the menu: a switch to ``value``
        (true/false); a choice (``value`` omitted or true); a link's choice by its title (``value`` a
        row title on the page it opens). Refused: a page the user cannot reach now, a greyed row (with
        its reason), and a row that opens a dialog, another program or the network. The answer holds
        the row and the page's status as the menu draws them after."""
        page = self._check_page(command.get('page'))
        title = command.get('row')
        if not isinstance(title, str):
            raise Refused('"row" names a row by its title')
        value = command.get('value')
        problem = self.route_problem(page)
        if problem:
            raise Refused(f'the page {page!r} is not open to the user now: {problem}')
        self._render(page)
        slider = next((thing for kind, thing in self._items() if kind == 'slider' and thing.title == title), None)
        if slider is not None:
            return self._set_slider(page, slider, value)
        button, statuses = self.find_row(page, title)
        row = self._row(page, button, statuses)
        if row['kind'] == 'link' and not row.get('opens'):
            target = row.get('page')
            if not isinstance(value, str):
                raise Refused(f'{title!r} opens a page: give "value" as one of its rows, or set that page')
            if not row['enabled']:
                raise Refused(f'{title} is greyed: {row["reason"]}')
            if target is None:
                raise Refused(f'{title!r} opens a page this channel cannot name')
            return self._set_on(target, value, True)
        return self._set_on(page, title, True if value is None else value)

    def _set_slider(self, page, slider, value):
        """A step of an inline slider, by its title or its label (``value``: '120 fps · 5×' or '120', which
        holds when the titles change with the playback speed), picked as the slider picks it."""
        titles = [step['title'] for step in slider.steps]
        labels = [step.get('label') for step in slider.steps]
        if value in titles:
            step = slider.steps[titles.index(value)]
        elif value and labels.count(value) == 1:
            step = slider.steps[labels.index(value)]
            value = step['title']
        elif value and labels.count(value) > 1:
            raise Refused(f'{value!r} is the label of several steps of {slider.title}: "value" is a step\'s title')
        else:
            raise Refused(f'{slider.title} is a slider: "value" is one of its steps ({", ".join(map(repr, titles))})'
                          f' or its label ({", ".join(map(repr, labels))})')
        if not step.get('enabled', True):
            raise Refused(f'{value} is greyed: {step.get("tip") or "greyed in the menu"}')
        clicked = not step.get('checked') or bool(slider.track is not None and slider.track.repick)
        if clicked:
            slider.pick_title(value)
            self._refresh_user_menu()
        self._render(page)
        after = next(thing for kind, thing in self._items() if kind == 'slider' and thing.title == slider.title)
        statuses = [text for kind, text in self._items() if kind == 'text']
        return {'page': page, 'clicked': clicked, 'row': self._slider(after), 'status': statuses}

    def _set_on(self, page, title, value):
        self._render(page)
        button, statuses = self.find_row(page, title)
        row = self._row(page, button, statuses)
        if not row['enabled']:
            raise Refused(f'{title} is greyed: {row["reason"]}')
        if row.get('opens'):
            raise Refused(f'{title} {row["opens"]}, {NOT_DONE}')
        if row['kind'] == 'link':
            raise Refused(f'{title!r} opens a page: set a row of that page ({row.get("page")!r})')
        if row['kind'] == 'switch':
            if not isinstance(value, bool):
                raise Refused(f'{title} is a switch: "value" is true or false')
            clicked = row['on'] != value
        else:
            if value is not True:
                raise Refused(f'{title} is a choice: it is picked ("value" true or omitted)')
            clicked = True
        # Motion following Auto shows the level Auto gives: a state asked that agrees with it is set all the same, as
        # the viewer's choice in Auto's place (design 11.17), which the menu's switch, always changing it, makes too
        chosen = (not clicked and row['kind'] == 'switch' and (page, title) == ('post', 'Motion')
                  and getattr(self.window, 'motion_auto', False))
        if clicked:
            button.click()          # the click's own code: its rules, its page after
        elif chosen:
            self.window.set_picture({'motion': self.window.motion.currentText() if value else 'Off'})
        self._render(page)
        after, statuses = self.find_row(page, title)
        if clicked or chosen:
            self._refresh_user_menu()
        return {'page': page, 'clicked': clicked, 'row': self._row(page, after, statuses), 'status': statuses}

    def cmd_open(self, command):
        """Open file ``path`` (as a hand-off opens it), from ``time`` when given: a full path on this PC
        (path_problem). The disk is not looked at here (design 11.34: never on the GUI thread): a file
        that is not there gets the player's own error, which ``state`` and the window show."""
        path = command.get('path')
        problem = path_problem(path)
        if problem:
            raise Refused(problem)
        path = os.path.normpath(path)
        start = command.get('time')
        if start is not None:
            self.window.open_path(path, start=seconds_of(start))
        else:
            self.window.open_paths([path])
        return {'opening': path}

    def _playing(self):
        if not self.window.loaded:
            raise Refused('no video is open' if not self.window.loading else 'the video is still opening')

    def cmd_seek(self, command):
        """Seek to ``time`` (seconds or a clock), as the seek bar does."""
        self._playing()
        seconds = seconds_of(command.get('time'))
        duration = self.window.duration or 0
        if duration and seconds > duration:
            raise Refused(f'{seconds:g} s is after the end ({duration:g} s)')
        self.window.seek_to(seconds)
        return {'seeking': seconds}

    def cmd_pause(self, _command):
        self._playing()
        self.window._set_pause(True)        # the media Pause key's path
        return {'requested': 'pause'}

    def cmd_play(self, _command):
        self._playing()
        self.window._set_pause(False)       # the media Play key's path (a feature may defer it)
        return {'requested': 'play'}

    def cmd_compare(self, command):
        """Compare original: toggled as B toggles it, or to ``on`` when given."""
        w = self.window
        on = command.get('on')
        if on is not None and not isinstance(on, bool):
            raise Refused('"on" is true or false')
        if not w.compare.isEnabled():
            raise Refused('Compare original is greyed' + (f': {w.compare.toolTip()}' if w.compare.toolTip() else ''))
        if on is None or w.compare.isChecked() != on:
            w.toggle_compare()
        return {'compare': w.compare.isChecked()}

    def cmd_speed(self, command):
        """Playback speed to ``value``, as the Video page's control sets it."""
        from . import local_speed
        value = command.get('value')
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise Refused('"value" is a number: the playback speed (1 is Normal)')
        if not local_speed.LOW <= value <= local_speed.HIGH:
            raise Refused(f'{value:g} is outside Playback speed ({local_speed.text(local_speed.LOW)} to '
                          f'{local_speed.text(local_speed.HIGH)})')
        self.window.speed.setValue(value)
        return {'speed': self.window.speed.value()}

    def cmd_window(self, command):
        """The window's size as the user makes it: ``size`` "maximized", or a fraction (0.25 to 1) of its
        screen's free area on each side (the window's minimum size at the least), kept on that screen.
        Refused in full screen."""
        w = self.window
        size = command.get('size')
        if w.isFullScreen():
            raise Refused('the player is in full screen')
        if size == 'maximized':
            w.showMaximized()
        elif isinstance(size, (int, float)) and not isinstance(size, bool) and 0.25 <= size <= 1:
            if w.isMaximized():
                w.showNormal()
            area = w.screen().availableGeometry()
            frame = w.frameGeometry()
            extra_w, extra_h = frame.width() - w.width(), frame.height() - w.height()
            w.resize(round(area.width() * size) - extra_w, round(area.height() * size) - extra_h)
            # the whole frame on the screen at the size it got, where it was when it fits there
            width, height = w.width() + extra_w, w.height() + extra_h
            x = max(min(frame.x(), area.x() + area.width() - width), area.x())
            y = max(min(frame.y(), area.y() + area.height() - height), area.y())
            if (x, y) != (frame.x(), frame.y()):
                w.move(x, y)
        else:
            raise Refused('"size" is "maximized" or a fraction of the screen from 0.25 to 1')
        return {'window': self.window_state()}

    def window_state(self):
        w = self.window
        return {'width': w.width(), 'height': w.height(), 'maximized': w.isMaximized(),
                'full_screen': w.isFullScreen()}

    def cmd_state(self, _command):
        """What plays and how, as the player says it: the file, the time, the playback speed, the
        window's size, the subtitle track, the renderer, the display rate, the Fit to this GPU line, the
        Refresh rate row and Motion's row and status. The rows come from the definitions the menu renders
        (player_ui.picture_rows, the Video page's rows): no page is drawn for them."""
        from .player_ui import picture_rows
        w = self.window
        motion = next(({'title': row['title'], 'value': row.get('value', '')} for row in picture_rows(w, 'post')
                       if row.get('title') == 'Motion'), None)
        motion_status = [row['text'] for row in picture_rows(w, 'motion') if row['kind'] == 'section']
        refresh = next(({'title': name, 'value': value} for name, value, _glyph, _page
                        in w.settings_menu.video_rows() if name == 'Refresh rate'), None)
        return {'file': (w.local_path or w.source or None), 'title': w.info_title(),
                'loaded': bool(w.loaded), 'loading': bool(w.loading),
                'time': round(float(w.position or 0.0), 3), 'duration': round(float(w.duration or 0.0), 3),
                'paused': bool(w.paused), 'compare': w.compare.isChecked(), 'speed': w.speed.value(),
                'window': self.window_state(), 'subtitles': w.subtitle_value(),
                'renderer': w.renderer_line(), 'display_rate': w.refresh_rate_now(),
                'refresh_rate': refresh, 'fit': w.gpu_fit_line(),
                'motion': {'row': motion, 'status': motion_status},
                'error': w.error_banner.message() if not w.error_banner.isHidden() else '',
                'busy': self.busy()}


COMMANDS = {'pages': Control.cmd_pages, 'menu': Control.cmd_menu, 'set': Control.cmd_set,
            'open': Control.cmd_open, 'seek': Control.cmd_seek, 'pause': Control.cmd_pause,
            'play': Control.cmd_play, 'compare': Control.cmd_compare, 'speed': Control.cmd_speed,
            'window': Control.cmd_window, 'state': Control.cmd_state}


# ------------------------------------------------------------ the client (another process)
class NoAnswer(ConnectionError):
    """The player took the command but did not answer in time: it may still carry it out."""


_app = None
ANSWER_MS = 15000     # a menu read draws pages: seconds on a busy player


def request(command, name=None, timeout=3000, answer_timeout=ANSWER_MS):
    """Send one command to the running player and return its answer (a dict). Nothing is sent to a
    pipe that is not this user's player in this session (local_pipes.PipeRefused); ConnectionError
    when no player serves the pipe within ``timeout`` ms, NoAnswer when it did not answer within
    ``answer_timeout`` ms."""
    global _app
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtNetwork import QLocalSocket
    from .local_instance import MAX_MESSAGE, SERVER
    if QCoreApplication.instance() is None:
        _app = QCoreApplication([])
    socket = QLocalSocket()
    socket.connectToServer(name or SERVER)
    try:
        if not socket.waitForConnected(timeout):
            raise ConnectionError('the local player is not running')
        local_pipes.check_server(socket)
        line = json.dumps({'id': uuid.uuid4().hex, 'control': command}, ensure_ascii=False) + '\n'
        socket.write(line.encode('utf-8'))
        if not socket.waitForBytesWritten(timeout):
            raise NoAnswer('the local player did not take the command')
        data = bytearray()
        while b'\n' not in data:
            if not socket.bytesAvailable() and not socket.waitForReadyRead(answer_timeout):
                raise NoAnswer('the local player did not answer in time')
            data += bytes(socket.readAll())
            if len(data) > 4 * MAX_MESSAGE:
                raise NoAnswer('the answer is too long')
        return json.loads(bytes(data).split(b'\n', 1)[0].decode('utf-8'))
    finally:
        # Closed and freed now: this process has no event loop to run a deleteLater.
        socket.abort()
        del socket
