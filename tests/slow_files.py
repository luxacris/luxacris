# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A sleeping drive or a network share that does not answer, as a test double: every file-system call
on a path under one folder (a real one, in the test's own folder) is recorded with the thread that made
it and, if asked, waits first, as a stat or a read on a sleeping drive or a dead share waits for its
timeout. With `network`, the folder counts as a network share (local_library.is_network), as a UNC path
or a mapped drive does. Nothing on the network is touched.

    with SlowFolder(folder, delay=0.5) as slow:
        window.open_path(folder / 'a.mkv')
    assert not slow.on_gui_thread()
"""
import builtins
import io
import ntpath
import os
import posixpath
import sys
import threading
import time
import traceback

# the package's own folder: a frame there is the player's code (not a folder of the same name elsewhere)
PACKAGE = os.path.normcase(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                        'luxacris', ''))
_PATH_FUNCTIONS = ('isfile', 'isdir', 'exists', 'lexists', 'getsize', 'getmtime', 'islink', 'isjunction')


class SlowFolder:
    def __init__(self, folder, delay=0.0, network=False):
        self.folder = os.path.normcase(os.path.abspath(os.fspath(folder))).rstrip('\\/') + os.sep
        self.delay = delay
        self.network = network
        self.calls = []            # (function, path, thread name, on the GUI thread, our innermost frame)
        self._lock = threading.Lock()
        self._undo = []

    def covers(self, path):
        if isinstance(path, int) or path is None:
            return False
        try:
            text = os.fspath(path)
        except TypeError:
            return False
        if isinstance(text, bytes):
            text = os.fsdecode(text)
        try:
            text = os.path.normcase(os.path.abspath(text))
        except (ValueError, OSError):
            return False
        return text == self.folder.rstrip(os.sep) or text.startswith(self.folder)

    def _record(self, name, path):
        frame = next((f for f in reversed(traceback.extract_stack()[:-2])
                      if os.path.normcase(f.filename).startswith(PACKAGE)), None)
        where = f'{os.path.basename(frame.filename)}:{frame.name}:{frame.lineno}' if frame else '?'
        gui = threading.current_thread() is threading.main_thread()
        with self._lock:
            self.calls.append((name, os.fspath(path), threading.current_thread().name, gui, where))
        if self.delay:
            time.sleep(self.delay)

    def _wrap(self, owner, name, label=None):
        real = getattr(owner, name)

        def slow(path, *args, **kwargs):
            if self.covers(path):
                self._record(label or name, path)
            return real(path, *args, **kwargs)
        setattr(owner, name, slow)
        self._undo.append((owner, name, real))

    def __enter__(self):
        for name in ('stat', 'lstat', 'scandir', 'listdir'):
            self._wrap(os, name)
        self._wrap(builtins, 'open')
        self._wrap(io, 'open', 'open')
        module = ntpath if os.name == 'nt' else posixpath
        for name in _PATH_FUNCTIONS:
            if hasattr(module, name):
                self._wrap(module, name, f'path.{name}')
        if self.network:
            from luxacris import local_library
            real = local_library.is_network
            local_library.is_network = lambda path: self.covers(path) or real(path)
            self._undo.append((local_library, 'is_network', real))
        return self

    def __exit__(self, *exc):
        for owner, name, real in reversed(self._undo):
            setattr(owner, name, real)
        self._undo.clear()
        return False

    def on_gui_thread(self):
        """The calls the player made on the GUI thread (function, path, where); a test's own are left out
        (no frame of luxacris on its stack)."""
        with self._lock:
            return [(name, path, where) for name, path, _, gui, where in self.calls if gui and where != '?']

    def report(self, stream=sys.stdout):
        for name, path, thread, gui, where in list(self.calls):
            print(f'{"GUI" if gui else thread:>24}  {name:<14} {where:<48} {path}', file=stream)
