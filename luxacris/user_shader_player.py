# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Your shaders in a player window (design 11.32): the list (user_shaders.Entry), its checks' verdicts and
the texts already run, kept in settings both desktop players share (user_shaders.SHARED_SCOPE); what each
one does now (user_shaders.evaluate); the check on this GPU (user_shader_check) and the crash marker (in
the player's own settings), for PlayerWindow (both desktop players) and the views of it (the Your shaders
window, the Post-processing row, the browser's read-only page, Playback info, the Playback log).

Files are read off the UI thread: at start, when a video opens or the window opens (refresh), and for
a file not read yet (its shader waits, READING); on the UI thread only when the user lists one (Add, Check
again). A listed file on a sleeping drive or a network share does not stall the player. mpv gets a copy of
each shader named by its text's hash (the text that was checked), never the user's file, so an edited
file never runs unchecked.

The shared list is read again before every save and at each refresh: this window's own changes since it
last read or wrote it are applied to the list as saved (user_shaders.merge), so two open players never
undo each other's changes.

Off means off (tests/test_no_silent_fallbacks.py): a shader that cannot run stays in the list, off, with
its reason on its line, in Playback info and once in the Playback log; nothing runs in its place, and a
doubler that cannot run leaves Double off too only while it runs (Double comes back, said)."""
import dataclasses
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from PySide6.QtCore import QObject, QSettings, QTimer, Signal

from . import gpu_api, quality_tiers, settings_check
from . import user_shaders as us
from .config import SHADER_CACHE, with_stage
from .doubler.shader import runs_when
from .plugin_shaders import SHADER_NAMES
from .shader_write import write_once

FIRST_RUN_MS = 3000      # a shader new to the player's own mpv counts as tried once frames played this long with it
SOURCE_LINE = 16         # a source line this long or longer names its shader in libplacebo's compile log
TOO_SLOW = 'too slow on this GPU for this video'      # a doubler's reason, kept for the video playing
# Lines so common in mpv shaders that they name none (any pass may have them)
GENERIC = frozenset({'vec4 color = HOOKED_texOff(0);', 'return HOOKED_texOff(0);', 'return HOOKED_tex(HOOKED_pos);',
                     'vec4 color = HOOKED_tex(HOOKED_pos);'})
_NUMBERED = re.compile(r'\]\s+\[\s*\d+\] ?(.*)$')       # '[vo/gpu-next/libplacebo] [ 86]     code'
FOLDER = SHADER_CACHE / 'yours'     # the doubler's gated copies and the check's files (tests: their own)
SHARED_INI = 'your-shaders.ini'     # beside a player's ini file (tests, a portable profile): the shared settings
SHARED_FILE = None                  # with native player settings: None is user_shaders.SHARED_SCOPE (tests: a file)


COPY_KEEP_S = 600      # a copy for mpv written this recently is never removed (the other player's mpv)
SPENT_KEEP_S = 3600    # a check's copy or a temporary file this recent may still be in use (a check, a write)


def _stamp(path):
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None
    return (info.st_mtime_ns, info.st_size)


def _read(path):
    """(stamp, user_shaders.read) of a file: what refresh keeps. Never raises: a file that cannot be
    read says why."""
    try:
        return _stamp(path), us.read(path)
    except Exception as error:      # noqa: BLE001 - whatever it is, the shader says it and stays off
        return None, (None, f'the file cannot be read ({error or type(error).__name__})')


class YourShaders(QObject):
    """`window`: the PlayerWindow. `checker`: a ShaderCheck (made on first use; tests give a fake one)."""
    changed = Signal()
    _refreshed = Signal(object)         # {path: (stamp, read)} from refresh's thread

    def __init__(self, window, checker=None, folder=None):
        super().__init__(window)
        self.window = window
        self.entries = []
        self.verdicts = {}
        self.played = set()          # shader texts that have run in a player's own mpv on this PC
        self.states = []
        self.checker = checker
        self.folder = Path(folder or FOLDER)
        self.trials = {}             # path -> 'first run': its text first runs in the player's own mpv
        self._checking = {}          # text key -> the paths of its files, while its check runs
        self._asked_for = {}         # text key -> the paths its check was asked for, until it begins
        self._marked = {}            # path -> the key of the text its first run in the marker names
        self._said = {}              # path -> the line last said in the Playback log
        self._asked = set()          # (key, api) checks asked this session
        self._slow = {}              # path -> readings in a row its doubler did not fit the budget alone
        self._lines = {}             # shader text key -> its source lines that name it (named)
        self._plugin_lines = {}      # a loaded player shader's path -> its source lines (named leaves them out)
        self._read_cache = {}        # path -> (stamp, user_shaders.read's result)
        self._resets = {}            # path -> GPU resets during its first run in the player
        self._check_resets = {}      # text key -> GPU resets during its check
        self._evaluated = None       # (api, known) of the last evaluate
        self._shared = None
        self._base = ([], {}, set())  # the shared list, verdicts and runs as this window last read or wrote them
        self._reading = set()        # paths being read off the UI thread
        self.cost_ms = None          # the running shaders' GPU time a frame, when last read
        self.counted_at = 0.0        # time.monotonic() its doubler's last counted reading was asked (Fit's window)
        self._first_run = QTimer(self)
        self._first_run.setSingleShot(True)
        self._first_run.setInterval(FIRST_RUN_MS)
        self._first_run.timeout.connect(self._first_run_done)
        self._refreshed.connect(self._apply_refresh)

    # ---------------------------------------------------------------------------------- saved state
    @property
    def settings(self):
        """The player's own settings: the crash marker (each player's own process)."""
        return self.window.settings

    @property
    def shared(self):
        """The settings both desktop players share: the list, the verdicts, the texts already run. Beside
        the player's ini file when it has one (tests, a portable profile), else user_shaders.SHARED_SCOPE."""
        if self._shared is None:
            own = self.window.settings
            if own.format() == QSettings.Format.IniFormat:
                path = Path(own.fileName()).with_name(SHARED_INI)
                self._shared = QSettings(str(path), QSettings.Format.IniFormat)
            elif SHARED_FILE is not None:
                self._shared = QSettings(str(SHARED_FILE), QSettings.Format.IniFormat)
            else:
                self._shared = QSettings(*us.SHARED_SCOPE)
            self.window.settings_check.watch(self._shared, settings_check.SHADERS)     # saved?
        return self._shared

    def restore(self):
        """Read the list, the verdicts and the marker. A marker whose player is gone turns the shaders it
        was trying off, with the reason (said once in the Playback log)."""
        self.entries, self.verdicts, self.played, problems = self._load_shared()
        self._remember()
        for problem in problems:
            self.window._player_note(f'Your shaders: {problem}')
        stale = us.stale_trial(self.settings.value(us.TRIAL_KEY, '') or '')
        if stale is not None:
            for trial in stale['trials']:
                reason = us.crash_reason(trial.get('phase'), stale.get('written'))
                entry = us.entry_for(self.entries, trial)
                if entry is not None:
                    entry.off = reason
                    entry.on = True
                    continue
                # another text of a listed file (other values, set while it was checked): kept for that text
                key = trial.get('key')
                other = next((e for e in self.entries if us.same_file(e.path, trial.get('path', ''))), None)
                if other is not None and isinstance(key, str) and key:
                    held = {k: v for k, v in other.off_texts.items() if k != key}
                    held[key] = reason
                    other.off_texts = dict(list(held.items())[-us.OFF_TEXTS:])
            self.settings.remove(us.TRIAL_KEY)
            self.save()
        self.refresh(take=False)        # the files, off the UI thread: the first picture waits for them (READING)

    def _load_shared(self):
        shared = self.shared
        shared.sync()
        entries, problems = us.load(shared.value(us.SETTINGS_KEY, '') or '')
        verdicts = us.load_verdicts(shared.value(us.VERDICTS_KEY, '') or '')
        played = {k for k in str(shared.value(us.PLAYED_KEY, '') or '').split(',') if k}
        return entries, verdicts, played, problems

    def _remember(self):
        self._base = ([us.Entry(e.path, e.placement, e.on, e.key, e.off, dict(e.params), dict(e.off_texts))
                       for e in self.entries],
                      dict(self.verdicts),
                      set(self.played))

    def save(self):
        """Write this window's changes into the shared list as saved now (the other player's changes
        stay: user_shaders.merge). Returns True when the other player's changes came in."""
        entries, verdicts, played, _ = self._load_shared()
        base_entries, base_verdicts, _ = self._base
        merged = us.merge(base_entries, self.entries, entries)
        came = [e.to_json() for e in merged] != [e.to_json() for e in self.entries]
        mine = {e.path: e for e in self.entries}
        for e in merged:             # this window's Entry objects stay (its states point at them)
            old = mine.get(e.path)
            if old is not None:
                old.placement, old.on, old.key, old.off, old.params, old.off_texts = (
                    e.placement, e.on, e.key, e.off, e.params, e.off_texts)
        self.entries = [mine.get(e.path, e) for e in merged]
        merged_verdicts = us.merge_verdicts(base_verdicts, self.verdicts, verdicts)
        came = came or merged_verdicts != self.verdicts or not played <= self.played
        self.verdicts = merged_verdicts
        # texts that have run, kept for the texts listed now (an edited file's old text goes: a storage bound)
        self.played = (self.played | played) & {e.key for e in self.entries if e.key}
        shared = self.shared
        values = {us.SETTINGS_KEY: us.dump(self.entries), us.VERDICTS_KEY: us.dump_verdicts(self.verdicts),
                  us.PLAYED_KEY: ','.join(sorted(self.played))}
        # Written when they differ from what was just read: every video opened saves (sync), and with an ini
        # file (tests, a portable profile) QSettings writes the whole file again for any
        # setValue, even of the value it holds (a median of 8 ms, up to 26, on the UI thread). In the registry
        # (an installed player) an unchanged save costs about 0.03 ms. The settings hold the same values either way.
        if any(shared.value(key) != value for key, value in values.items()):
            for key, value in values.items():
                shared.setValue(key, value)
            shared.sync()
        self._remember()
        return came

    def sync(self):
        """The other player's changes to the shared list, taken in (a video or the window opens)."""
        if self.save():
            self._clean_copies()
            self.window.apply_picture()
            self.changed.emit()

    def _marker_trials(self):
        """[(Entry, phase)] the marker names, in the list's order: a file's text under check (the text asked,
        not the file's own once its values changed meanwhile), then its first run in the player."""
        out = []
        for e in self.entries:
            for key, paths in self._checking.items():
                if e.path in paths:
                    out.append((e if e.key == key else us.Entry(e.path, key=key), 'check'))
            if e.path in self.trials:
                out.append((e, self.trials[e.path]))
        return out

    def _write_marker(self):
        trials = self._marker_trials()
        if trials:
            self.settings.setValue(us.TRIAL_KEY, json.dumps(us.trial_marker(trials)))
        else:
            self.settings.remove(us.TRIAL_KEY)
        self._marked = {e.path: e.key for e in self.entries if e.path in self.trials}
        self.settings.sync()        # on disk before the risky step

    # ----------------------------------------------------------------------------------- the list
    def add(self, paths):
        """Add files at the placement each fits (Source where none does: then off, with why). Returns
        [(name, why)] of those refused (already listed, the same text, the player's own shader)."""
        refused = []
        for path in paths:
            path = str(Path(path))
            found = self._read_cache[path] = _read(path)
            text, shader = found[1]
            why = us.add_problem(self.entries, path, text, shader if text is not None else None)
            if why:
                refused.append((Path(path).name, why))
                self.window._player_note(f'Your shaders: {Path(path).name} not added: {why}')
                continue
            placement = (us.fit(shader) if text is not None else None) or 'source'
            self.entries.append(us.Entry(path, placement, True, shader.key if text is not None else ''))
        self._edited()
        return refused

    def remove(self, index):
        entry = self.entries.pop(index)
        self.trials.pop(entry.path, None)
        self._said.pop(entry.path, None)
        self._read_cache.pop(entry.path, None)
        self._edited()

    def move(self, index, delta):
        to = index + delta
        if 0 <= index < len(self.entries) and 0 <= to < len(self.entries):
            self.entries[index], self.entries[to] = self.entries[to], self.entries[index]
            self._edited()

    def set_on(self, index, on):
        entry = self.entries[index]
        if on and not entry.on or on and entry.off:
            entry.off = ''          # turned on again: tried once more (a kept failure or crash is forgotten,
            entry.off_texts = {}    # its other texts' too)
            self._resets.pop(entry.path, None)
            self._check_resets.pop(entry.key, None)
        entry.on = bool(on)
        self._edited()

    def set_placement(self, index, placement):
        if placement in us.PLACEMENTS:
            self.entries[index].placement = placement
            self._edited()

    def set_params(self, index, values):
        """The values of the shader's //!PARAM numbers ({name: value}; {} for its defaults). The text that runs
        carries them as its defaults (user_shaders.with_values): a changed value is a new text, checked on this
        GPU before it runs."""
        entry = self.entries[index]
        values = {str(name): str(value) for name, value in values.items()}
        if values != entry.params:
            entry.params = values
            self._edited()

    def check_again(self, index):
        """Read the file again, forget its verdict on this GPU and its kept failures: checked again before
        it runs."""
        entry = self.entries[index]
        entry.off = ''
        entry.off_texts = {}
        self._read_cache[entry.path] = _read(entry.path)
        self._check_resets.pop(entry.key, None)
        key = us.verdict_key(entry.key, self.gpu(), self.lookup_api())
        self.verdicts.pop(key, None)
        self._asked = {asked for asked in self._asked if asked[0] != entry.key}
        self._edited()

    def _edited(self):
        # the texts' keys first (values set, a file read again), so the list saved names the texts the crash
        # marker will name when they are checked or first run (apply_picture)
        self._evaluate(self.lookup_api(), bool(self.api()))
        self.save()
        self._clean_copies()
        self.window.apply_picture()
        self.changed.emit()

    # ----------------------------------------------------------------------------------- reading
    def read(self, path):
        """user_shaders.read as last read (Add, Check again, refresh). A file not read yet is read off the
        UI thread; meanwhile its shader waits (READING)."""
        cached = self._read_cache.get(path)
        if cached is None:
            self.refresh(paths=[path], take=False)
            return None, us.READING
        return cached[1]

    def refresh(self, background=True, paths=None, take=True):
        """Read the listed files again where their time or size changed (an edited shader is read,
        checked and tried again); off the UI thread unless `background` is False. `take`: first take in
        the other player's changes to the list (sync). The player applies the picture again if anything
        changed."""
        if take:
            self.sync()
        paths = [p for p in (paths if paths is not None else [e.path for e in self.entries])
                 if not (background and p in self._reading)]
        if not paths:
            return
        known = {p: self._read_cache.get(p, (None,))[0] for p in paths}

        def work():
            found = {}
            try:
                for p in paths:
                    stamp = _stamp(p)
                    if stamp is None or stamp != known.get(p) or p not in self._read_cache:
                        found[p] = (known.get(p), *_read(p))
            finally:            # every path read gets its answer, so none waits forever
                if background:
                    try:
                        self._refreshed.emit((paths, found))
                    except RuntimeError:
                        pass    # the window closed meanwhile
            return paths, found

        if background:
            self._reading.update(paths)
            threading.Thread(target=work, name='Your shaders: read', daemon=True).start()
        else:
            self._apply_refresh(work())

    def _apply_refresh(self, done):
        """What a read found: a result read from a cache entry that changed meanwhile (a newer read, Add,
        Check again) is dropped."""
        paths, found = done
        self._reading.difference_update(paths)
        changed = False
        for path, (started, stamp, result) in found.items():
            now = self._read_cache.get(path)
            if (now[0] if now is not None else None) != started:
                continue        # read again since: that read is newer
            if now is None or now[0] != stamp or (stamp is None and now[1] != result):
                self._read_cache[path] = (stamp, result)
                changed = True
        if changed:
            self._edited()              # the new texts' keys saved and shared; an edited file's old copy goes

    # ----------------------------------------------------------------------------------- evaluation
    def gpu(self):
        return _gpu_key()

    def api(self):
        """The renderer the player's mpv said it renders with ('' before it has: nothing is checked)."""
        return self.window.render_api() or ''

    def lookup_api(self):
        """The renderer whose verdicts count: the one mpv renders with, else the one asked for (a shader
        passed on it runs from the first frame)."""
        if self.api():
            return self.api()
        try:
            return gpu_api.request(os.environ).api
        except ValueError:
            return ''

    def evaluate(self, bypass=False):
        api, known = self.lookup_api(), bool(self.api())
        self._evaluated = (api, known)
        self.states = self._evaluate(api, known, bypass)
        return self.states

    def _evaluate(self, api, known, bypass=False):
        return us.evaluate(self.entries, read_file=self.read, verdicts=self.verdicts, gpu=self.gpu(), api=api,
                           patterns=SHADER_NAMES, double_chosen=self.window._doubler_chosen(), bypass=bypass,
                           known=known)

    def renderer_known(self):
        """mpv said which renderer it uses (PlayerWindow._gpu_context_changed): evaluated again with its
        verdicts, and the checks waiting for it start."""
        if self._evaluated != (self.lookup_api(), bool(self.api())):
            self.window.apply_picture()

    def with_shaders(self, props, bypass=False):
        """props with every shader that runs at its placement's stage, in list order (a doubler as a copy
        gated where Double would run); schedules the checks the others wait for, says what changed and
        holds the marker for those first tried in the player's own mpv."""
        states = self.evaluate(bypass)
        unwritten = False
        for i, state in enumerate(states):
            if not state.runs:
                continue
            path = self.gated(state) if state.entry.placement == 'doubler' else self.copy(state)
            if path is None:
                # its copy could not be written (copy/gated keep why on the entry): off, and said as off
                # everywhere its state is read (the row, Playback info, Double's place, the first runs)
                states[i] = dataclasses.replace(state, runs=False, why=state.entry.off, waiting=False)
                unwritten = True
                continue
            props = with_stage(props, us.STAGES[state.entry.placement], path)
        if unwritten:
            self.save()                 # the reason is kept, as for the other kept failures
        self._schedule_checks()
        self._say()
        self._hold_first_runs()
        self.changed.emit()
        return props

    def copy(self, state):
        """The copy of the text that was read and checked, named by its hash, that mpv loads (never the
        user's file: one edited since runs only once read and checked again); None (said) when it cannot
        be written."""
        path = self.folder / f'yours-{state.shader.key[:16]}.glsl'
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            write_once(path, state.text)
        except OSError as error:
            state.entry.off = f'its copy for mpv could not be written ({error.strerror or error})'
            return None
        return str(path)

    def _clean_copies(self):
        """Remove the copies of texts no listed shader has now (an edited file's old text, a removed one), in
        this window's list or the shared one (the other player's newest are kept). A copy written in the
        last COPY_KEEP_S stays: the other player's mpv may have loaded it (each player writes its copies
        again before it sets glsl-shaders, so this only guards that). The check's copies and temporary
        files left by a write that was cut short go too, once older than SPENT_KEEP_S."""
        keys = {e.key[:16] for e in (*self.entries, *self._load_shared()[0]) if e.key}
        try:
            copies = list(self.folder.glob('yours-*.glsl'))
            # the check's copies (user_shader_check: one per text checked, unused once it is done) and the
            # temporary files of a write that was cut short
            spent = [*self.folder.glob('check-*.glsl'), *self.folder.glob('*.tmp')]
        except OSError:
            return
        now = time.time()
        for path, keep in [*((p, COPY_KEEP_S) for p in copies), *((p, SPENT_KEEP_S) for p in spent)]:
            if keep == COPY_KEEP_S and path.stem.split('-')[1] in keys:
                continue
            try:
                if now - path.stat().st_mtime < keep:
                    continue
                path.unlink()
            except OSError:
                pass            # in use, or gone already

    def gated(self, state):
        """The doubler's copy that runs where Double would (user_shaders.gated_text), or None (said) when
        it cannot be written."""
        gate = self.window.rescale_policy.double_above
        path = self.folder / f'yours-{state.shader.key[:16]}-from-{gate:g}.glsl'
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            write_once(path, us.gated_text(state.text, runs_when(gate)))
        except OSError as error:
            state.entry.off = f'its copy for Double\'s place could not be written ({error.strerror or error})'
            return None
        return str(path)

    def running(self):
        return [s for s in self.states if s.runs]

    def doubler(self):
        return next((s for s in self.running() if s.entry.placement == 'doubler'), None)

    def culprit_of(self, path):
        """The blame kind ('yours:<path>') of the shader whose copy mpv loads from `path` (copy, gated), or None."""
        name = os.path.basename(str(path))
        return next((f'yours:{s.entry.path}' for s in self.states
                     if s.shader is not None and s.shader.key and name.startswith(f'yours-{s.shader.key[:16]}')), None)

    def kinds(self):
        """The blame kinds of the running shaders ('yours:<path>'), for PlayerWindow._shader_culprit."""
        return {f'yours:{s.entry.path}' for s in self.running()}

    def patterns(self):
        """{'yours:<path>': regex} of the names each running shader carries (its //!DESC, //!SAVE,
        //!TEXTURE, //!BUFFER), as libplacebo's messages and the compile log show them."""
        out = {}
        for s in self.running():
            names = [n for n in s.shader.names() if len(n) >= 3]
            if names:
                out[f'yours:{s.entry.path}'] = re.compile('|'.join(rf'(?<![\w]){re.escape(n)}(?![\w])' for n in names))
        return out

    def named(self, line):
        """The running shaders a line of mpv's output names: by one of their own source lines, as libplacebo
        prints a pass's source ('[ 86]     color.rgb *= …'; lines of SOURCE_LINE characters or more that
        are not mpv's own macros nor a line of a player's shader loaded with them), or by their names
        (patterns)."""
        m = _NUMBERED.search(line)
        code = m[1].strip() if m else None
        out = []
        if code:
            theirs = self._players_lines() if any(code in self._code_lines(s) for s in self.running()) else set()
            for s in self.running():
                if code in self._code_lines(s) and code not in theirs:
                    out.append(f'yours:{s.entry.path}')
        for kind, pattern in self.patterns().items():
            if kind not in out and pattern.search(line):
                out.append(kind)
        return out

    def _code_lines(self, state):
        key = state.shader.key
        if key not in self._lines:
            body = [ln.strip() for ln in state.text.replace(us.CRLF, us.LF).split(us.LF)]
            self._lines[key] = {ln for ln in body if len(ln) >= SOURCE_LINE and not ln.startswith(('//', '#'))
                                and ln not in GENERIC}
        return self._lines[key]

    def _players_lines(self):
        """The source lines of the player's own shaders in glsl-shaders now (read once per file: their
        names carry their text's hash)."""
        mine = {s.entry.path for s in self.running()}
        paths = [p for p in self.window._sigmoid_inputs[2]
                 if p not in mine and Path(p).parent != self.folder]
        lines = set()
        for path in paths:
            if path not in self._plugin_lines:
                try:
                    text = Path(path).read_text(encoding='utf-8', errors='replace')
                except OSError:
                    text = ''
                self._plugin_lines[path] = {ln.strip() for ln in text.splitlines() if len(ln.strip()) >= SOURCE_LINE}
            lines |= self._plugin_lines[path]
        for gone in set(self._plugin_lines) - set(paths):
            del self._plugin_lines[gone]
        return lines

    def fail(self, kind, line=''):
        """A failure in the player named this shader: its text off until it is turned on again (kept for that
        text: other values or an edited file are checked and tried)."""
        path = kind.removeprefix('yours:')
        entry = next((e for e in self.entries if e.path == path), None)
        if entry is None:
            return
        said = line.strip()
        if said.startswith('[') and ']' in said:
            said = said[said.index(']') + 1:].strip()
        entry.off = 'failed on this GPU' + (f': {said[:160]}' if said else '')
        self.trials.pop(entry.path, None)
        self._resets.pop(entry.path, None)
        self._write_marker()
        self.save()

    # ----------------------------------------------------------------------------------- the check
    def _checker(self):
        if self.checker is None:
            from .user_shader_check import ShaderCheck
            w = self.window
            self.checker = ShaderCheck(w.video, arguments=w.warmup_arguments, folder=self.folder,
                                       playing=lambda: bool(w.loaded and not w.paused))
        if not getattr(self.checker, '_yours', False):
            self.checker.done.connect(self._checked)
            reset = getattr(self.checker, 'reset', None)
            if reset is not None:
                reset.connect(self._check_reset)
            began = getattr(self.checker, 'check_began', None)
            if began is not None:
                began.connect(self._check_started)
            self.checker._yours = True
        return self.checker

    def _schedule_checks(self):
        api = self.api()
        if not api:
            return          # not before the player's mpv says which renderer it uses
        for state in self.states:
            if not (state.waiting and state.why == us.CHECKING and state.shader is not None):
                continue
            asked = (state.shader.key, api)
            if asked in self._asked:
                continue
            self._asked.add(asked)
            self._asked_for.setdefault(state.shader.key, set()).add(state.entry.path)
            self.window._player_note(f'Your shaders: checking {state.entry.name} on this GPU')
            self._checker().request(state.shader.key, state.text, api)

    def _check_started(self, key):
        """A queued shader's check begins: the crash marker names it (and only it: the others still
        queued were not tried) until its verdict or reset: the files it was asked for and those that have
        its text now, even after their values changed (a first run of their new text is named beside it)."""
        # those with its text now: defensive (a second file with the same text is off as a duplicate)
        self._checking[key] = self._asked_for.pop(key, set()) | {e.path for e in self.entries if e.key == key}
        self._write_marker()

    def _clear_check_trials(self, key):
        self._checking.pop(key, None)
        self._write_marker()

    def _checked(self, key, api, verdict):
        """A check's verdict, kept for the renderer the check's mpv rendered with (the one asked for when
        it never said)."""
        self.verdicts[us.verdict_key(key, self.gpu(), api)] = verdict
        self._check_resets.pop(key, None)
        self._clear_check_trials(key)
        name = next((e.name for e in self.entries if e.key == key), 'a shader')
        measured = us.measured_text(verdict)
        at = f' at {verdict.size}' if verdict.size else ''
        self.window._player_note(f'Your shaders: {name} checked on this GPU{at}: '
                                 + ('passed' if verdict.ok else 'off') + (f' ({measured})' if measured else '')
                                 + (f'; {verdict.why}' if verdict.why else ''))
        self.save()
        self.window.apply_picture()
        self.changed.emit()

    def _check_reset(self, key, api):
        """A GPU reset cut a check short: not the shader's verdict; it is checked again after RESET_WAIT_S.
        A second reset during its check turns it off (the reset may be its own doing)."""
        self._clear_check_trials(key)
        resets = self._check_resets.get(key, 0) + 1
        name = next((e.name for e in self.entries if e.key == key), 'a shader')
        if resets >= 2:
            self._check_resets.pop(key, None)
            for entry in self.entries:
                if entry.key == key:
                    entry.off = us.RESETS_IN_CHECK
            self.window._player_note(f'Your shaders: {name} off: {us.RESETS_IN_CHECK}')
            self.save()
            self.window.apply_picture()
        else:
            self._check_resets[key] = resets
            self.window._player_note(f'Your shaders: the check of {name} stopped: the GPU reset; '
                                     f'it is checked again in {us.RESET_WAIT_S} s')

            def again():
                self._asked.discard((key, api))
                self.window.apply_picture()
            QTimer.singleShot(us.RESET_WAIT_S * 1000, self, again)
        self.changed.emit()

    # ---------------------------------------------------------------------------- the crash marker
    def _hold_first_runs(self):
        """A shader about to run in the player's own mpv for the first time on this PC is held in the
        marker until frames have played with it (FIRST_RUN_MS)."""
        new = [s for s in self.running() if s.shader.key not in self.played]
        changed = False
        for s in new:
            # another text of a file in its first run (other values) is named in its place
            if self.trials.get(s.entry.path) != 'first run' or self._marked.get(s.entry.path) != s.shader.key:
                self.trials[s.entry.path] = 'first run'
                changed = True
        for path, phase in list(self.trials.items()):
            if phase == 'first run' and not any(s.entry.path == path for s in new):
                self.trials.pop(path)
                changed = True
        if changed:
            self._write_marker()
        if any(phase == 'first run' for phase in self.trials.values()):
            self._first_run.start()

    def _first_run_done(self):
        w = self.window
        if not (w.loaded and not w.paused and w.backend.connected):
            self._first_run.start()       # frames have to play with it: wait
            return
        for s in self.running():
            if self.trials.get(s.entry.path) == 'first run':
                self.trials.pop(s.entry.path)
                self._resets.pop(s.entry.path, None)
                self.played.add(s.shader.key)
        self._write_marker()
        self.save()

    def _first_tried(self):
        return [path for path, phase in self.trials.items() if phase == 'first run']

    def mpv_stopped(self, *_):
        """The player's own mpv stopped by itself (it crashed: MpvBackend.recover, or it could not go on)
        while a shader was first tried in it: that shader is off, with the reason, before the player
        restarts mpv (the restart runs without it)."""
        tried = self._first_tried()
        if not tried:
            return
        for entry in self.entries:
            if entry.path in tried:
                entry.off = us.MPV_STOPPED
                self.trials.pop(entry.path)
                self._resets.pop(entry.path, None)
        self._first_run.stop()
        self._write_marker()
        self.save()
        self.changed.emit()

    def renderer_reset(self, *_):
        """The player's mpv lost its GPU device (a driver reset) while a shader was first tried in it: not
        the shader's doing unless a failure named it (fail), so it is tried again after the restart; a
        second reset during its first run turns it off."""
        tried = self._first_tried()
        if not tried:
            return
        for entry in self.entries:
            if entry.path not in tried:
                continue
            resets = self._resets.get(entry.path, 0) + 1
            if resets >= 2:
                entry.off = us.RESETS_IN_RUN
                self.trials.pop(entry.path)
                self._resets.pop(entry.path, None)
                self.window._player_note(f'Your shaders: {entry.name} off: {us.RESETS_IN_RUN}')
            else:
                self._resets[entry.path] = resets
        self._write_marker()
        self.save()
        self.changed.emit()

    # ----------------------------------------------------------------------------------- the views
    def _say(self):
        """The Playback log says each shader's state once, when it changes."""
        for s in self.states:
            line = s.line()
            if self._said.get(s.entry.path) != line:
                self._said[s.entry.path] = line
                self.window._player_note('Your shaders: ' + line)

    def value(self):
        return us.row_value(self.states)

    def info_line(self):
        line = us.info_line(self.states)
        if line and self.cost_ms is not None and self.running():
            line += f' · {self.cost_ms:.2f} ms a frame'
        return line

    def reading(self, passes, budget=None, newest=None, asked=None, renders=None, direct=False):
        """The running shaders' GPU time from a vo-passes reply (their //!DESC names): their passes of the new
        frame and, under display sync, those of the output stages' renders it pays (`renders`, `direct`:
        quality_tiers.output_charges; None: not read, as for Fit to this GPU). A doubler whose own
        time does not fit the frame budget in two readings in a row is off for this file, said (Fit to
        this GPU never steps a shader of the user's otherwise: it says their share). `newest`: that time
        from each pass's last `newest` samples only (Fit's _tier_newest, so two readings are of different
        frames, since `asked` of the last one that counted: counted_at); fewer than quality_tiers.MIN_SAMPLES
        leave the count as it is."""
        fresh = passes.get('fresh') if isinstance(passes, dict) else None
        if not isinstance(fresh, list):
            return None
        running = self.running()
        names = {d for s in running for d in s.shader.descriptions()}
        if not names:
            return None
        # each pass by the samples Fit to this GPU reads (`newest`; 0 while nothing renders: the averages), so
        # the share is of Fit's whole frame
        recent = newest or None
        times = [quality_tiers._recent(p, recent) for p in fresh
                 if isinstance(p, dict) and isinstance(p.get('avg'), (int, float)) and str(p.get('desc', '')) in names]
        out = (quality_tiers.output_charges(fresh, passes.get('redraw'), recent, renders, direct)
               if renders is not None else [])
        if out is None or any(not isinstance(t, (int, float)) or not 0 <= t < 1e9 for t in times):
            return None
        mine = [ms for desc, ms in out if desc in names]
        if not times and not mine:
            return None
        self.cost_ms = sum(times) / 1e6 + sum(mine)
        doubler = self.doubler()
        if doubler is not None and budget:
            own = set(doubler.shader.descriptions())
            ms = self._own_ms(fresh, own, newest)
            if ms is None:
                return self.cost_ms
            self.counted_at = time.monotonic() if asked is None else asked
            misses = self._slow.get(doubler.entry.path, 0) + 1 if ms > budget else 0
            self._slow[doubler.entry.path] = misses
            if misses >= 2:
                self._slow.pop(doubler.entry.path)
                doubler.entry.off = (f'{TOO_SLOW} ({ms:.1f} ms a frame alone, '
                                     f'the frame has {budget:.1f} ms)')
                self.file_changed(keep=doubler.entry.path, read=False)
                self.window.apply_picture()
        return self.cost_ms

    @staticmethod
    def _own_ms(fresh, own, newest):
        """The doubler's passes' time (ms): mpv's average, or with `newest` the mean of each pass's last
        `newest` samples; None with too few."""
        mine = [p for p in fresh if isinstance(p, dict) and str(p.get('desc', '')) in own]
        if newest is None:
            return sum(p['avg'] for p in mine if isinstance(p.get('avg'), (int, float))) / 1e6
        if newest < quality_tiers.MIN_SAMPLES:
            return None
        total = 0.0
        for p in mine:
            samples = p.get('samples')
            recent = [v for v in samples[-newest:] if isinstance(v, (int, float))] if isinstance(samples, list) else []
            if len(recent) < quality_tiers.MIN_SAMPLES:
                return None
            total += sum(recent) / len(recent)
        return total / 1e6

    def file_changed(self, keep=None, read=True):
        """A new file plays: a doubler too slow for the last one is tried again (that reason is the file's),
        and the listed files are read again off the UI thread (refresh)."""
        for e in self.entries:
            if e.path == keep:
                continue
            if e.off.startswith(TOO_SLOW):
                e.off = ''
            e.off_texts = {k: why for k, why in e.off_texts.items() if not why.startswith(TOO_SLOW)}
        self.cost_ms = None
        if read:
            self.refresh()

    def page_rows(self):
        """The browser's read-only page: a line per shader and where they are edited."""
        rows = [{'kind': 'section', 'text': s.line()} for s in self.states]
        if not rows:
            rows.append({'kind': 'section', 'text': 'No shaders of your own'})
        rows.append({'kind': 'section', 'text': 'Add, order and place them in the desktop player: Post-processing ▸ Your shaders.'})
        return rows

    def stop(self):
        """The player closes: a check cut short or a first run not finished is not a crash (the user
        closed it); those shaders are checked or tried again at the next start."""
        self._first_run.stop()
        if self.checker is not None:
            self.checker.stop()
        if self.trials or self._checking:
            self.trials.clear()
            self._checking.clear()
            self._write_marker()


_GPU = []


def _gpu_key():
    """The rendering GPUs as a short key (quality_tiers.identity: names, ids, driver)."""
    if not _GPU:
        _GPU.append(hashlib.sha256(repr(quality_tiers.identity()).encode()).hexdigest()[:12])
    return _GPU[0]
