# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The matrix cores checked on this GPU, once per GPU, driver and build of the player: the same picture as the
plain passes, and not slower.

matrix_cores.allowed turns the matrix-core variants of Restore and Double on by the GPU's name. A name says
nothing about a driver that computes them wrongly, or slowly: so before they are relied on, the local player's
preparation for this GPU (design 11.22) runs this check. For Restore, and for Double Movie where the build
ships it, it plays one second of a bundled test clip twice in mpv_probe's window (never shown, off every
display, no sound), once with the plain passes and once with the matrix cores (a measurement: up to ROUNDS of
them where one failed or was slower), and compares

- the last picture of each (8-bit RGB at the window's size): they differ where any sample is more than
  MAX_CODES apart or the mean difference is above MEAN_CODES;
- the plugin's GPU time (mpv's own pass timers, averaged): slower where the matrix passes take more than
  1 + SLOWER_BY times the plain ones' time in two measurements in a row.

A run counts only where mpv played the clip to its end (END) and left with exit code 0, on Vulkan and on the
GPU the verdict is kept for (its log names the device, its ID and its driver), mpv named the plugin's passes
with a time for each, and the picture was saved at the window's size (measure); two runs are compared only where both
ended on the same frame of the clip (no frame is dropped: `--framedrop=no`, and mpv's `time-pos` at the end is
the same).

Measured on an RX 9070 XT (Vulkan, the 1080p SDR clip): the two pictures are at most 1 code apart (mean 0.0008
Restore, 0.0004 Double), the same in every run, and the plain passes' picture does not change from run to run
at all; a matrix shader with one fault put in (a matrix read from the wrong place, a product of the wrong
matrix, a sum that drops its running total) was 22-23 codes off at its worst (mean 0.04-0.45). The matrix
passes took 0.65-0.96 ms against 1.25-1.57 ms (Restore) and 4.5-7.0 ms against 8.4-12.4 ms (Double, 1080p to
2160p), 0.43-0.81 of the plain passes' time over all pairs timed on it up to 2026-11-21 (the probe runs and
the test suite's; a later run can fall a little outside); the whole check 9.2-11.7 s. Two runs of the same
plain passes, one after the other, read up to 26 % apart (15 pairs in two sessions; the second lower in 10).
The sample limit is set between the sound picture's 1 and the faults' 22; the mean limit is half a code,
below what 8 bits show, for a picture a little off everywhere (none of the three faults needs it); slower is
beyond what two runs of the same passes differed by. No other GPU has run the check yet.

A verdict (Verdict.state):
- 'ok': the picture is the plain passes' in every plugin measured, and the matrix cores stay in use. Its
  `slower` names the plugins whose matrix passes were slower than their plain ones: for such a plugin the plain
  passes run (matrix_cores.decide with the plugin), the other plugin keeps its matrix passes, and so does
  Double Max, which has no plain passes to run instead;
- 'differs', 'failed' (twice in a row, with the plain passes running before each time, mpv did not get to the
  clip's end with the matrix passes, or they did not run): a driver that computes them wrongly or not at all.
  The plain passes run instead, for Restore and Double alike, and Double Max is off (matrix_cores.decide is one
  gate for the GPU: that plugin ends the check), and the player says why, naming the plugin
  (matrix_cores.checked, decide);
- 'unknown': the check could not tell (no clip, the plain passes did not run either, a run that could not be
  read: no picture, another frame, a clip that ended early, another GPU, a result mpv_probe could not write or
  that was lost, passes mpv did not name; ROUNDS measurements without two in a row that agree; cancelled):
  nothing decided changes, what was kept before goes on deciding, and it is tried again at a later launch,
  TRIES times at most for one driver and build (counted for the build that ran last: two builds started in turn
  each check again).

Store keeps the verdict next to mpv's shader cache, one per GPU model (the latest driver's): clearing the cache
checks again, and so does a new driver or a new build of the player (its version or its mpv: the shaders and
what compiles them are part of what is checked, so a fix reaches a GPU that failed); until that check has
told, the kept verdict goes on deciding. recall() gives the stored verdicts to matrix_cores at a player's
start (both players) and before the local player decides whether to check; only the local player runs the
check (LocalPlayerWindow._matrix_check_begin). A store file another player is replacing is asked for again for
0.08 s at most; one denied longer, or a newer player's, is left alone: nothing is recalled, checked or kept
beside it (Store.unread).
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QObject, Signal

from . import atomic_file, gpu_api, matrix_cores, mpv_probe, plugin_shaders

ENABLED = True              # the tests turn it off (conftest): no check runs and nothing stored is read
VERSION = 1
STORE_NAME = 'luxacris-matrix-check.json'
# The test clip: Fit to this GPU's 1080p SDR calibration clip (prepare_screen.CALIBRATIONS' first), a synthetic
# pattern with noise at a web release's bitrate, bundled with the player
CLIP = Path(__file__).resolve().parent / 'calibration' / 'sdr-1080p.mkv'
SOURCE = plugin_shaders.Source(1920, 1080, 8)       # what CLIP is: the shaders are made for it
# The plugins with a matrix-core variant and the window each is shown in (Double enlarges twice)
PLUGINS = (('restore', (1920, 1080)), ('double', (3840, 2160)))
SECONDS = 1.0               # of the clip per run: its 24th frame is the picture compared
PLAY = 10.0                 # seconds a run may take to play them: past that it did not get to the clip's end
ROUNDS = 3                  # measurements of one plugin at most (a failed or slower one is measured again)
SAME_FRAME = 0.001          # seconds: two runs' ends further apart are other frames (the clip's are 0.042 s apart)
MAX_CODES = 4               # of 255: a sample further apart is another picture (measured: 1 sound, 22-23 faulty)
MEAN_CODES = 0.5            # the mean difference above which it is another picture: half a code (measured: 0.0008)
SLOWER_BY = 0.30            # matrix passes within this of the plain ones' time are not slower (two runs of the
#                             same passes read up to 26 % apart)
END = 0.95                  # seconds: the clip's time a run's last picture is of, at least (its 24th frame: 0.958)
TIMEOUT = 60.0              # seconds for one run (measured: about 2 s)
TRIES = 2                   # checks that could not tell, for one GPU, driver and build, before it is left alone
READ_TRIES = 5              # readings of the store file while Windows denies it (another player is replacing it),
READ_WAIT_S = 0.02          # this far apart: 0.08 s at most
MATRIX_TAG = ' mma'         # how the matrix variants' passes end (rca.shader, doubler.shader: MMA_TAG)
OK, DIFFERS, SLOWER, FAILED, UNKNOWN = 'ok', 'differs', 'slower', 'failed', 'unknown'
BAD = (DIFFERS, FAILED)     # the states that turn the GPU's matrix cores off (slower is one plugin's: Verdict.slower)
CANCELLED = 'cancelled'
# What the player says after "not used on this GPU: " (matrix_cores.decide), with the plugin's name (said)
WHY = {DIFFERS: "in {} their picture differs from the plain passes'",
       SLOWER: 'in {} they are slower than the plain passes here',
       FAILED: 'in {} they did not get through the check'}
ARGS = ('--vo=gpu-next', '--gpu-api=vulkan', '--hwdec=no', '--ytdl=no', '--dither=no', '--dither-depth=8',
        '--framedrop=no')


class Reading(NamedTuple):
    """One run: whether it counts (measure; else why not, and `broke`: the run itself went wrong, mpv did not
    get to the clip's end or the plugin's passes did not run, rather than could not be read), the passes' GPU
    time, the last picture, and the clip's time it is of."""
    ran: bool
    why: str = ''
    ms: float = 0.0
    picture: bytes | None = None
    size: tuple = (0, 0)
    at: float = 0.0
    broke: bool = False


def said(state, plugin):
    """What the player says of matrix cores that are not used: which plugin's passes it was, and how (`state`:
    DIFFERS, FAILED or SLOWER)."""
    return WHY[state].format(plugin_shaders.LABELS[plugin])


def labels(plugins):
    """'Restore and Double': the plugins' names, for the Playback log."""
    return ' and '.join(plugin_shaders.LABELS[plugin] for plugin in plugins)


class Verdict(NamedTuple):
    state: str              # OK, DIFFERS, FAILED or UNKNOWN
    why: str = ''           # for the Playback log: which plugin, with its numbers
    numbers: dict = {}      # plugin -> {'plain_ms', 'matrix_ms', 'mean', 'max'}: what was measured
    plugin: str = ''        # DIFFERS, FAILED: the plugin whose passes it was
    slower: tuple = ()      # OK: the plugins whose matrix passes were slower than their plain ones

    @property
    def ok(self):
        return self.state == OK

    @property
    def decided(self):
        """The check could tell: the verdict is stored and the matrix cores follow it."""
        return self.state != UNKNOWN

    @property
    def cancelled(self):
        return self.state == UNKNOWN and self.why == CANCELLED

    def reason(self):
        """What the player says of matrix cores this verdict turns off for the GPU ('' for one that keeps
        them)."""
        return said(self.state, self.plugin) if self.state in BAD else ''

    def slow(self):
        """{plugin: what the player says} for the plugins whose plain passes run because their matrix passes
        are slower."""
        return {plugin: said(SLOWER, plugin) for plugin in self.slower}


def pixels(path):
    """(the PNG's pixels as RGB bytes, (width, height)), or (None, (0, 0))."""
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    if image.isNull():
        return None, (0, 0)
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    width, height = image.width(), image.height()
    data = bytes(image.constBits())
    stride = image.bytesPerLine()
    row = width * 3
    if stride == row:
        return data[:row * height], (width, height)
    return b''.join(data[y * stride:y * stride + row] for y in range(height)), (width, height)


def difference(a, b):
    """(mean, largest) absolute difference of two pictures' bytes, or None where they cannot be compared
    (one missing, other sizes)."""
    if not a or not b or len(a) != len(b):
        return None
    if a == b:
        return 0.0, 0
    total = worst = 0
    for x, y in zip(a, b):
        if x != y:
            d = x - y if x > y else y - x
            total += d
            if d > worst:
                worst = d
    return total / len(a), worst


def differs(found):
    """Whether difference()'s result is another picture."""
    return found is None or found[1] > MAX_CODES or found[0] > MEAN_CODES


def same_gpu(seen, device):
    """Whether mpv's log names `device` as the GPU it rendered on (`seen`: mpv_probe.rendering_device with
    'id', mpv_probe.device_id): Vulkan's device name, its vendor and device ID (as numbers: the log writes
    them without leading zeros), and its driver version in hex, the number matrix_cores' probe reads."""
    return (seen is not None and seen.get('name') == device.name
            and _ids(seen.get('id')) == (device.vendor, device.device_id)
            and str(seen.get('driver') or '').split(' · ')[0].strip().lower() == f'{device.driver:x}')


def measure(mpv, clip, plugin, size, matrix, folder, cancel=None, run=mpv_probe.run, device=None):
    """Play SECONDS of `clip` with `plugin`'s plain or matrix-core shader in mpv_probe's window: a Reading.
    `device` (matrix_cores.Device): the GPU the verdict is for; a run on another one does not count."""
    folder = Path(folder) / f'{plugin}-{"matrix" if matrix else "plain"}'
    folder.mkdir(parents=True, exist_ok=True)
    try:
        shader = plugin_shaders.shader_file(plugin, SOURCE, folder, mma=matrix, api='vulkan')
    except (OSError, ValueError) as error:
        return Reading(False, f'its shader could not be written ({error})')
    shot, log = folder / 'last.png', folder / 'mpv.log'
    for old in (shot, log):     # a second measurement: never the first one's picture or log
        try:
            old.unlink()
        except OSError:
            pass
    result = run(mpv, clip, [*ARGS, f'--glsl-shaders={shader}', f'--end={SECONDS}'], size=size, paused=False,
                 play=PLAY, timeout=TIMEOUT, shot=shot, cancel=cancel, log_file=log)
    if cancel is not None and cancel.is_set():
        return Reading(False, CANCELLED)
    reason = str(result.get('reason'))
    if reason == 'failed':      # the window or mpv could not be made: nothing ran
        return Reading(False, f'mpv did not start ({result.get("failed")})')
    if reason.startswith('no result: '):    # mpv_probe's script could not write what it read: nothing is known
        return Reading(False, f'the run could not be read ({reason[len("no result: "):]})')
    if reason == 'no result' and result.get('exit') == 0:
        # mpv quits with 0 only as its script tells it to, after the result: it was lost on the way here
        return Reading(False, 'the run left no result')
    # Where it rendered comes before how it ended: a run on another renderer or GPU says nothing of this one,
    # however it went
    context = result.get('current-gpu-context')
    if context and gpu_api.context_api(context) != 'vulkan':
        return Reading(False, f'mpv rendered with {context}')
    seen = None
    if device is not None:
        try:
            said_in_log = log.read_text(encoding='utf-8', errors='replace')
        except OSError:
            said_in_log = ''
        seen = mpv_probe.rendering_device(said_in_log)
        if seen is not None:
            seen = {**seen, 'id': mpv_probe.device_id(said_in_log)}
        if seen is not None and not same_gpu(seen, device):
            return Reading(False, f"mpv rendered on {seen['name']} ({seen['id'] or 'no ID'}, driver "
                                  f"{seen['driver']}), not on {device.name} ({gpu_key(device)}, driver "
                                  f'{device.driver:x})')
    if reason != 'end' or result.get('exit') != 0:
        return Reading(False, f'mpv ended with "{reason}", exit code {result.get("exit")}', broke=True)
    if not context:
        return Reading(False, 'mpv rendered with no renderer')
    if device is not None and seen is None:
        return Reading(False, f'mpv rendered on a GPU its log does not name, not on {device.name} '
                              f'({gpu_key(device)}, driver {device.driver:x})')
    # Then whether it played the clip: a run that did not says nothing of the passes either
    at = result.get('time-pos')
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return Reading(False, 'mpv did not say where the clip ended')
    if at < END:
        return Reading(False, f'the clip ended early, at {at:.3f} s')
    named = result.get('vo-passes')
    if not isinstance(named, dict):     # no list is not an empty list: only passes mpv names can be missing
        return Reading(False, 'mpv did not say which passes ran')
    passes = [row for row in mpv_probe.pass_times(named)
              if row[0] == 'fresh' and plugin_shaders.is_pass(plugin, row[1])]
    if not passes:
        return Reading(False, 'its passes did not run', broke=True)
    if matrix != any(row[1].rstrip().endswith(MATRIX_TAG) for row in passes):
        return Reading(False, 'the other variant ran')
    if not all(row[3] > 0 for row in passes):       # one pass without a time would make the sum look fast
        return Reading(False, 'its passes were not all timed')
    ms = sum(row[3] for row in passes)
    picture, shown = pixels(shot) if result.get('shot') is True else (None, (0, 0))
    if picture is None:
        return Reading(False, 'no picture was saved')
    if shown != tuple(size):
        return Reading(False, f"the picture is {shown[0]}×{shown[1]}, not the window's {size[0]}×{size[1]}")
    return Reading(True, '', ms, picture, shown, float(at))


def check(mpv, clip, folder=None, cancel=None, run=mpv_probe.run, plugins=PLUGINS, device=None):
    """The Verdict for this GPU: each plugin's matrix passes against its plain ones (the module's docstring).
    `cancel` (a threading.Event) ends it at once, as UNKNOWN / CANCELLED. `device`: the GPU the verdict is
    for (measure). Blocks for the runs (9.2-11.7 s measured for both plugins): call it off the GUI thread
    (Runner)."""
    if folder is None:
        with tempfile.TemporaryDirectory(prefix='luxacris-matrix-check-') as made:
            return check(mpv, clip, made, cancel, run, plugins, device)
    if not mpv or not Path(clip).is_file():
        return Verdict(UNKNOWN, 'no mpv' if not mpv else 'the test clip is missing')
    numbers, slow, notes = {}, [], []

    def stopped():
        return cancel is not None and cancel.is_set()

    for plugin, size in plugins:
        if not plugin_shaders.available(plugin):
            continue                # a build without Double's models: Restore's passes decide
        label = plugin_shaders.LABELS[plugin]
        failed = slower = 0         # in a row: one run that failed, or another program's load, is no verdict
        why = ''
        for _ in range(ROUNDS):
            plain = measure(mpv, clip, plugin, size, False, folder, cancel, run, device)
            if stopped():
                return Verdict(UNKNOWN, CANCELLED, numbers)
            if not plain.ran:
                return Verdict(UNKNOWN, f"{label}'s plain passes: {plain.why}", numbers)
            matrix = measure(mpv, clip, plugin, size, True, folder, cancel, run, device)
            if stopped():
                return Verdict(UNKNOWN, CANCELLED, numbers)
            if not matrix.ran or abs(matrix.at - plain.at) > SAME_FRAME:
                why = (f"{label}'s matrix passes: {matrix.why}" if not matrix.ran else
                       f'{label}: the two runs ended on other frames ({plain.at:.3f} s and {matrix.at:.3f} s)')
                failed, slower = (failed + 1 if matrix.broke else 0), 0
                if failed == 2:
                    return Verdict(FAILED, why, numbers, plugin)
                continue
            mean, worst = difference(plain.picture, matrix.picture)     # both of the window's size (measure)
            numbers[plugin] = {'plain_ms': round(plain.ms, 3), 'matrix_ms': round(matrix.ms, 3),
                               'mean': round(mean, 5), 'max': worst}
            if differs((mean, worst)):
                return Verdict(DIFFERS, f'{label}: up to {worst} of 255 apart, {mean:.3f} on average', numbers, plugin)
            if matrix.ms <= plain.ms * (1 + SLOWER_BY):
                break
            why = f'{label}: {matrix.ms:.2f} ms against {plain.ms:.2f} ms'
            failed, slower = 0, slower + 1
            if slower == 2:         # this plugin's plain passes will run; the next plugin is measured all the same
                slow.append(plugin)
                notes.append(why)
                break
        else:
            return Verdict(UNKNOWN, f'{why}; {ROUNDS} measurements, no two in a row that agree', numbers)
    if not numbers:
        return Verdict(UNKNOWN, 'no plugin with matrix cores in this build', numbers)
    return Verdict(OK, '; '.join(notes), numbers, slower=tuple(slow))


def summary(verdict):
    """The verdict's numbers in words, for the Playback log: 'Restore 0.83 ms against 1.42 ms, …'."""
    parts = []
    for plugin, row in verdict.numbers.items():
        text = f"{plugin_shaders.LABELS[plugin]} {row['matrix_ms']:.2f} ms against {row['plain_ms']:.2f} ms"
        if row.get('max') is not None:
            text += f", pictures up to {row['max']} of 255 apart"
        parts.append(text)
    return '; '.join(parts)


def gpu_key(device):
    return f'{device.vendor:04x}:{device.device_id:04x}'


def _ids(key):
    """(vendor, device id) of a store key, or None."""
    try:
        vendor, device = (int(part, 16) for part in str(key).split(':'))
    except ValueError:
        return None
    return vendor, device


def _checked(key, row):
    """matrix_cores.checked's arguments for a row save() wrote (None for a check that could not tell); raises on
    anything else, where reading it (row, due, save, apply) would."""
    vendor, device = _ids(key)
    driver, _ = int(row['driver']), sum(row.get('tries', {}).values())
    if row['state'] == UNKNOWN:
        return None
    _ = row['build'], dict(row['numbers'])
    if row['state'] == OK:
        return vendor, device, driver, True, '', {plugin: said(SLOWER, plugin) for plugin in row.get('slower', [])}
    if row['state'] in BAD:
        return vendor, device, driver, False, said(row['state'], row['plugin'])
    raise ValueError(f"no state: {row['state']}")


class Store:
    """The verdicts kept in `folder` (mpv's shader cache folder), one per GPU model: its latest driver's.
    `build`: the player's build a check is made with (its version and its mpv: LocalPlayerWindow._matrix_store);
    a verdict of another build is due again, and goes on deciding until that check has told. A file Windows denies
    (another player is replacing it) is asked for READ_TRIES times; one denied longer, or a newer player's
    (`unread`), is left alone: nothing is recalled, checked or kept beside it. A file of another shape is
    no store, and a row of another shape (_checked) is left out: the next check writes over them."""

    def __init__(self, folder, build=''):
        self.path = Path(folder) / STORE_NAME
        self.build = str(build)
        self.unread = False
        self.gpus = self._read()

    def _read(self):
        for left in reversed(range(READ_TRIES)):
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                break
            except (FileNotFoundError, ValueError):     # none yet, or no store: an empty one
                return {}
            except OSError:
                if not left:
                    self.unread = True
                    return {}
                time.sleep(READ_WAIT_S)
        version = data.get('version') if isinstance(data, dict) else None
        if isinstance(version, int) and version > VERSION:
            self.unread = True
        if version != VERSION or not isinstance(data.get('gpus'), dict):
            return {}
        gpus = {}
        for key, row in data['gpus'].items():
            try:
                _checked(key, row)
                gpus[key] = row
            except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
                pass            # a row of another shape: as if it were not there
        return gpus

    def row(self, device):
        """What is stored for `device` with its driver, or None (nothing, or another driver's)."""
        row = self.gpus.get(gpu_key(device)) if device is not None else None
        if row is None or row.get('driver') != device.driver:
            return None
        return row

    def due(self, device):
        """Whether `device` is to be checked now: the matrix cores are on for it by name (matrix_cores.allowed),
        Vulkan's probe named it with its driver, and nothing is decided for that driver and this build yet (a
        check that could not tell is tried TRIES times for a build; one that found them sound in a build without
        a plugin this one ships checks that plugin too)."""
        if (not ENABLED or self.unread or device is None or device is matrix_cores.PENDING
                or not device.driver or not matrix_cores.allowed(device)[0]):
            return False            # no driver: DXGI's names (the probe found nothing), nothing to key a verdict by
        row = self.row(device)
        if row is None:
            return True
        if row.get('tries', {}).get(self.build, 0) >= TRIES:     # this build's checks that could not tell
            return False
        if row['state'] == UNKNOWN or row['build'] != self.build:
            return True
        return row['state'] == OK and any(plugin not in row['numbers'] and plugin_shaders.available(plugin)
                                          for plugin, _ in PLUGINS)

    def save(self, device, verdict):
        """Keep `verdict` for `device` and its driver (not a cancelled check, nor beside a file this player did
        not read). A check that could not tell is only counted, for this build ('tries'): a verdict decided for
        this driver stays as it is. A folder that cannot be written keeps nothing: checked again later."""
        if verdict.cancelled or self.unread:
            return
        row = self.row(device)
        if verdict.decided:
            row = {'name': device.name, 'driver': device.driver, 'build': self.build, 'state': verdict.state,
                   'why': verdict.why, 'numbers': verdict.numbers, 'when': time.strftime('%Y-%m-%d %H:%M:%S')}
            if verdict.state in BAD:
                row['plugin'] = verdict.plugin
            if verdict.slower:
                row['slower'] = list(verdict.slower)
        else:
            row = row or {'name': device.name, 'driver': device.driver, 'state': UNKNOWN}
            row = {**row, 'tries': {self.build: row.get('tries', {}).get(self.build, 0) + 1}}
        self.gpus[gpu_key(device)] = row
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_file.write_text(self.path, json.dumps({'version': VERSION, 'gpus': self.gpus}, indent=1,
                                                         sort_keys=True))
        except OSError:
            pass

    def apply(self):
        """Give every decided verdict to matrix_cores (checked): decide() follows them from now on."""
        for key, row in self.gpus.items():
            verdict = _checked(key, row)
            if verdict:
                matrix_cores.checked(*verdict)

    def recall(self):
        """The stored verdicts, and only they, are what matrix_cores knows from now on; nothing changes beside a
        file this player did not read (`unread`), or in the tests (ENABLED)."""
        if ENABLED and not self.unread:
            matrix_cores.unchecked()
            self.apply()


def recall(folder=None):
    """At a player's start: the stored verdicts, and only they, are what matrix_cores knows (Store.recall;
    `folder`: mpv's shader cache folder, by default the player's own). Nothing in the tests (ENABLED)."""
    if not ENABLED:
        return
    if folder is None:
        from . import backend
        folder = backend.GPU_SHADER_CACHE
    Store(folder).recall()


def note(device, verdict):
    """Tell matrix_cores of a verdict just reached (a check that could not tell changes nothing)."""
    if verdict.decided:
        matrix_cores.checked(device.vendor, device.device_id, device.driver, verdict.ok, verdict.reason(),
                             verdict.slow())


class Runner(QObject):
    """check() on a thread of its own; `finished(Verdict)` arrives on the thread this object lives on."""
    finished = Signal(object)

    def __init__(self, parent, mpv, clip=CLIP, check=check, device=None):
        super().__init__(parent)
        self.mpv, self.clip, self._check, self.device = mpv, clip, check, device
        self._cancel = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, name='matrix-check', daemon=True)
        self.thread.start()

    def _run(self):
        try:
            verdict = self._check(self.mpv, self.clip, cancel=self._cancel, device=self.device)
        except Exception as error:      # noqa: BLE001 - a check that breaks is a check that could not tell
            verdict = Verdict(UNKNOWN, f'the check failed ({type(error).__name__}: {error})')
        if self._cancel.is_set():       # also where the last run had ended: a cancelled check keeps nothing
            verdict = Verdict(UNKNOWN, CANCELLED)
        try:
            self.finished.emit(verdict)
        except RuntimeError:
            pass                        # the player is gone

    def cancel(self):
        """End the check at once (a video opens, the player closes): its mpv is killed, `finished` says
        UNKNOWN / CANCELLED. A verdict the check had already reached and sent (`finished` on its way to the
        player) is kept: every run of it had the GPU to itself."""
        self._cancel.set()
