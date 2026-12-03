# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Routine GUI/GPU tests must not occupy the user's desktop or steal focus."""
import atexit
import importlib.util
import linecache
import os
import re
import shutil
import sys
import tempfile
import threading
import time

import pytest


FOREGROUND = os.environ.get('LUXACRIS_FOREGROUND_TESTS') == '1'
# Set by tests/hidden_desktop.py callers, and true only where this process really runs on a desktop other than
# the one the user sees: the tests behind it activate windows and go full screen for real.
ON_HIDDEN_DESKTOP = os.environ.get('LUXACRIS_ON_HIDDEN_DESKTOP') == '1'
if ON_HIDDEN_DESKTOP:
    from hidden_desktop import off_the_input_desktop
    ON_HIDDEN_DESKTOP = off_the_input_desktop()
# Without Qt (a Python without PySide6, such as the torch Python of LUXACRIS_TORCH_PY) no player can be made, and the
# fixtures that adjust players have nothing to do.
QT = importlib.util.find_spec('PySide6') is not None


INTEGRATION = os.environ.get('LUXACRIS_INTEGRATION') == '1'
# Tight timing limits, as measured where the tests were written: on by LUXACRIS_STRICT_TIMING=1 (and, for the
# GPU tests, on the calibrated GPU of tests/data/fit_to_gpu/); otherwise limits with room for a slower or busier
# machine, and a part only a GPU like that one can show is skipped and named.
STRICT_TIMING = os.environ.get('LUXACRIS_STRICT_TIMING') == '1'
# The tests' mpv: LUXACRIS_MPV, else the player's own build in the checkout's .tools/mpv-patched, pinned here (for
# the processes the tests start too), so that the tests' own mpv starts and the players they start run one build,
# without each test process hashing it again (config.checkout_mpv). Without that build the switch stays unset (a
# player then stops and says why). A test of the lookup unsets it (monkeypatch).
TEST_MPV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.tools', 'mpv-patched', 'mpv.exe')
if not os.environ.get('LUXACRIS_MPV') and os.path.isfile(TEST_MPV):
    os.environ['LUXACRIS_MPV'] = TEST_MPV
# The release scripts' kept stores (the runtime archive of scripts/archive_runtime.py, the offer's store of
# scripts/build_release.py) are never a test's: the tests, the modules they import (some read the paths at import)
# and the processes they start get empty folders of this run's own, whatever the machine sets for every process
# of its Python. Folders a test run already made stay (this run's xdist workers, a conftest that loads this one
# after making its own): a folder in the system temp holding STORES_MARK. A test that needs one sets its own.
KEPT_SWITCHES = ('LUXACRIS_RUNTIME_ARCHIVE', 'LUXACRIS_SOURCE_OFFER')
STORES_MARK = 'luxacris-test-stores'


def made_by_a_run(path):
    """Whether ``path`` is in a folder of the system temp that a test run made for its stores (it holds
    STORES_MARK)."""
    try:
        temp, folder = (os.path.normcase(os.path.realpath(p)) for p in (tempfile.gettempdir(), os.path.dirname(path)))
        return (folder != temp and os.path.commonpath((temp, folder)) == temp
                and os.path.isfile(os.path.join(folder, STORES_MARK)))
    except (OSError, ValueError):
        return False


# Folders this process made (a process a test starts that imports this file too) go when it exits.
KEPT_STORES = None
if not all(os.environ.get(_name) and made_by_a_run(os.environ[_name]) for _name in KEPT_SWITCHES):
    KEPT_STORES = tempfile.mkdtemp(prefix='luxacris-tests-stores-')
    atexit.register(shutil.rmtree, KEPT_STORES, ignore_errors=True)
    open(os.path.join(KEPT_STORES, STORES_MARK), 'w').close()
    for _name in KEPT_SWITCHES:
        os.environ[_name] = os.path.join(KEPT_STORES, _name.lower().removeprefix('luxacris_').replace('_', '-'))
# Tiers that need the real desktop or the display, or one GPU to themselves, run in one process: real
# popups, activation, display modes and driver matrices cannot share a desktop or a GPU (docs/dev/testing.md).
DESKTOP_TIERS = ('LUXACRIS_HIDDEN_DESKTOP_TESTS', 'LUXACRIS_FOREGROUND_TESTS', 'LUXACRIS_GPU_MATRIX', 'LUXACRIS_REFRESH_TESTS',
                 'LUXACRIS_SHELL_TESTS', 'LUXACRIS_ONLINE', 'LUXACRIS_ON_HIDDEN_DESKTOP')
# The real-GPU tier (LUXACRIS_INTEGRATION=1) runs its tests that may share the GPU on a few workers
# (scripts/test_tiers.py); the ones marked serial run in one process afterwards.
SERIAL_TIERS = ('LUXACRIS_INTEGRATION', *DESKTOP_TIERS)


def tier_flags(names):
    return [name for name in names if os.environ.get(name) == '1']


def default_workers(config):
    """pytest-xdist workers for a routine run of whole folders: LUXACRIS_TEST_WORKERS (default 4, leaving CPUs
    for other work), or 0 (one process) for a run of chosen files or tests,
    a GPU or desktop tier, a debugger, or a run without pytest-xdist. The real-GPU tier spreads only
    when asked (-n, or scripts/test_tiers.py)."""
    from pathlib import Path
    if not config.pluginmanager.hasplugin('xdist') or os.environ.get('PYTEST_XDIST_WORKER'):
        return 0
    if tier_flags(SERIAL_TIERS) or os.environ.get('LUXACRIS_BD_SAMPLE'):
        return 0
    if config.getoption('usepdb', False) or config.getoption('collectonly', False):
        return 0
    if not all(Path(arg).is_dir() for arg in config.args):
        return 0
    try:
        return max(0, int(os.environ.get('LUXACRIS_TEST_WORKERS', '4')))
    except ValueError:
        return 4


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    """A routine run spreads over pytest-xdist workers unless -n says otherwise (runs before xdist's own hook)."""
    if getattr(config.option, 'numprocesses', 0) is None:
        config.option.numprocesses = default_workers(config)


def pytest_configure(config):
    """The markers; routine workers run at below-normal priority, like other CPU work on a shared machine; a
    desktop tier refuses -n."""
    config.addinivalue_line('markers', 'integration: needs the real GPU, mpv or Win32 desktop; runs only with '
                                       'LUXACRIS_INTEGRATION=1, which runs only these')
    config.addinivalue_line('markers', 'serial: a real-GPU test that times playback or needs the GPU, a lock or the '
                                       'display to itself; never on pytest-xdist workers')
    config.addinivalue_line('markers', 'release: a real-GPU test beyond the tier\'s representative subset; runs only '
                                       'with LUXACRIS_RELEASE_TESTS=1 (scripts/test_tiers.py --release)')
    config.addinivalue_line('markers', 'user_gpu_cache: the test\'s mpvs use the user\'s own GPU shader cache '
                                       '(config.GPU_SHADER_CACHE) on purpose, not the tests\' (TEST_GPU_CACHE)')
    config.addinivalue_line('markers', 'user_shader_folder: the test reads the user\'s own shader folder '
                                       '(config.SHADER_CACHE) on purpose, not the tests\' (TEST_SHADERS)')
    if os.environ.get('PYTEST_XDIST_WORKER'):
        if not INTEGRATION:                 # real playback keeps normal priority (mpv inherits it)
            try:
                import psutil
                psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            except Exception:               # noqa: BLE001 - no psutil, or not allowed: run at normal priority
                pass
    elif getattr(config.option, 'numprocesses', 0) and tier_flags(DESKTOP_TIERS):
        raise pytest.UsageError('desktop and display tiers run in one process: drop -n (docs/dev/testing.md)')


def pytest_collection_modifyitems(config, items):
    """Tier selection. Without LUXACRIS_INTEGRATION=1, integration tests skip. With it alone, only they run
    (the routine tests have their own, parallel run); with another opt-in switch as well, everything
    collected runs, as that tier needs. Tests marked release skip unless LUXACRIS_RELEASE_TESTS=1. On
    pytest-xdist workers, serial tests skip: they run in the serial pass (scripts/test_tiers.py)."""
    if not INTEGRATION:
        skip = pytest.mark.skip(reason='needs LUXACRIS_INTEGRATION=1 (real GPU and mpv)')
        for item in items:
            if item.get_closest_marker('integration'):
                item.add_marker(skip)
        return
    if not tier_flags(DESKTOP_TIERS) and not os.environ.get('LUXACRIS_BD_SAMPLE'):
        kept = [item for item in items if item.get_closest_marker('integration')]
        dropped = [item for item in items if not item.get_closest_marker('integration')]
        if dropped:
            config.hook.pytest_deselected(items=dropped)
            items[:] = kept
    if not os.environ.get('LUXACRIS_RELEASE_TESTS'):
        skip = pytest.mark.skip(reason='release: runs with LUXACRIS_RELEASE_TESTS=1 (scripts/test_tiers.py --release)')
        for item in items:
            if item.get_closest_marker('release'):
                item.add_marker(skip)
    if os.environ.get('PYTEST_XDIST_WORKER'):
        skip = pytest.mark.skip(reason='serial: runs in one process after the parallel pass (scripts/test_tiers.py)')
        for item in items:
            if item.get_closest_marker('serial'):
                item.add_marker(skip)


# The skips of a run, for scripts/test_tiers.py --release (its skip summary, and the check that no test marked
# release skipped for a reason that is no opt-in): one JSON line per skip at LUXACRIS_SKIP_RECORD, written by
# the controlling process (pytest-xdist's workers' reports reach it), after a session line. "release": the test
# is marked release; None for a module skipped while it was collected (its tests' marks are not known).
SKIP_RECORD = os.environ.get('LUXACRIS_SKIP_RECORD')


def skip_reason(report):
    """The reason a skipped report gives, without pytest's "Skipped: " prefix."""
    longrepr = report.longrepr
    text = str(longrepr[2]) if isinstance(longrepr, tuple) and len(longrepr) == 3 else str(longrepr or '')
    return text.removeprefix('Skipped: ').strip()


def record_skip(report, release):
    if not SKIP_RECORD or not report.skipped or hasattr(report, 'wasxfail') or os.environ.get('PYTEST_XDIST_WORKER'):
        return
    import json
    with open(SKIP_RECORD, 'a', encoding='utf-8') as record:
        record.write(json.dumps({'test': report.nodeid, 'reason': skip_reason(report), 'release': release}) + '\n')


def pytest_sessionstart(session):
    """A session line first, so that scripts/test_tiers.py can tell a record of no skips from no record. The
    tests that start mpv themselves (LUXACRIS_MPV, else .tools/mpv-patched) get the Vulkan loader the player would give it
    (luxacris.vulkan_loader.prepare: the build's own on the PATH they inherit where Windows has none)."""
    from pathlib import Path
    from luxacris.vulkan_loader import prepare
    prepare(os.environ.get('LUXACRIS_MPV') or str(Path(__file__).resolve().parents[1] / '.tools' / 'mpv-patched' / 'mpv.exe'))
    if SKIP_RECORD and not os.environ.get('PYTEST_XDIST_WORKER'):
        import json
        with open(SKIP_RECORD, 'a', encoding='utf-8') as record:
            record.write(json.dumps({'session': os.getpid()}) + '\n')


def pytest_runtest_logreport(report):
    record_skip(report, 'release' in report.keywords)


def pytest_collectreport(report):
    record_skip(report, None)


def effects(shaders):
    """glsl-shaders without the output-dither shader, which Auto adds only on an
    8-bit swapchain (display dependent)."""
    return [s for s in shaders if 'dither' not in os.path.basename(s)]


def styled_app(fusion=True):
    """The QApplication with the player's style sheet (and Fusion), as main() sets them. Setting either again
    re-polishes every live widget, and the windows earlier tests closed are still alive: in a full
    LUXACRIS_INTEGRATION=1 run that cost 10 to 37 s per test by the local player's modules.
    So each is set only when it differs."""
    from PySide6.QtWidgets import QApplication
    from luxacris.player_ui import STYLE
    app = QApplication.instance() or QApplication([])
    if fusion and app.style().name().lower() != 'fusion':
        app.setStyle('Fusion')
    if app.styleSheet() != STYLE:
        app.setStyleSheet(STYLE)
    return app


def gpu_rejects(window, line, paths):
    """A GPU that rejects shaders, as the player hears of it: mpv's log `line`, and, on an mpv that lists the
    shaders libplacebo disabled (window.disabled_listed: the player's own build), that list naming `paths` (the
    glsl-shaders entries libplacebo would have disabled), answered at once. The list keeps every shader named
    before on the window, as libplacebo's does for its renderer's life. A stock mpv hears the line only."""
    if not window.disabled_listed:
        window._diagnostic(line)
        return
    own = 'query' in vars(window)
    real = window.query
    named = window.__dict__.setdefault('_gpu_rejected', [])
    named.extend(p for p in map(str, paths) if p not in named)

    def query(prop, callback):
        if prop != 'glsl-shaders-disabled':
            return real(prop, callback)
        callback(list(named))
        return 0
    window.query = query
    try:
        window._diagnostic(line)
    finally:
        if own:
            window.query = real
        else:
            del window.query


def use_your_shaders(window, *paths, placement=None, apply=True, tried=True):
    """Your shaders (luxacris.user_shaders, design 11.32) as given, each passed by the check on this GPU on every
    renderer and already tried in the player (the routine tests' stand-in for the check, which
    tests/test_user_shaders_mpv.py runs for real). `placement`: each at the one it fits when None;
    `tried=False`: not tried in the player yet (its first run is still ahead)."""
    from luxacris import user_shaders as us
    model = window.your_shaders
    model.entries = []
    model._read_cache.clear()       # read as they are now (an edited file included)
    for path in paths:
        text, shader = us.read(path)
        place = placement or (us.fit(shader) if text is not None else None) or 'source'
        model.entries.append(us.Entry(str(path), place, True, shader.key if text is not None else ''))
        if text is not None:
            for api in ('vulkan', 'd3d11', 'opengl'):
                model.verdicts[us.verdict_key(shader.key, model.gpu(), api)] = us.Verdict(True)
            if tried:
                model.played.add(shader.key)
    model.refresh(background=False, take=False)      # read here, at once (the player reads them off the UI thread)
    if apply:
        window.apply_picture()


def background_window(window):
    if FOREGROUND:
        return
    # Off-screen, shown without activation; a popup becomes a tool window (Qt activates popups
    # on Windows even off-screen, and fails whenever Windows refuses). Keyboard handling is tested
    # through the widget's own focus child, not OS activation; a popup keeps accepting focus, so it
    # still tracks its focused row. The package check parks its windows the same way.
    from luxacris.offscreen import park
    park(window)


SLEEP_CALL = re.compile(r'\bsleep\(', re.IGNORECASE)     # time.sleep(, sleep(, kernel32.Sleep(
_monotonic = time.monotonic       # bound now: a test may stand in for time.monotonic


def ticking(frame):
    """The frame of a thread that polls: at a sleep call, or in a timed wait (Event.wait(timeout),
    Condition.wait(timeout), queue.get(timeout=...) all end in Condition.wait with a timeout). An
    untimed wait (an idle worker waiting for work) does not tick."""
    if frame is None:
        return False
    code = frame.f_code
    if code.co_name == 'wait' and code.co_filename == threading.__file__:
        return frame.f_locals.get('timeout') is not None
    if code.co_filename == threading.__file__:
        return False
    return bool(SLEEP_CALL.search(linecache.getline(code.co_filename, frame.f_lineno)))


def _where(frame):
    """file:line of the innermost frame outside threading.py (the code that waits or sleeps)."""
    while frame is not None and frame.f_code.co_filename == threading.__file__:
        frame = frame.f_back
    return f'{frame.f_code.co_filename}:{frame.f_lineno}' if frame is not None else '?'


def leaked_threads(before, grace=2.0, step=0.02):
    """Threads not in `before` (a set of Thread objects: Windows reuses thread ids) that must not
    outlive a test: a non-daemon thread (it keeps the run from exiting), or a daemon thread seen
    polling (see ticking) in any look. A test that stands in for time.sleep catches every thread's
    sleep: such a thread, left by an earlier test, once counted as the archive lock's wait.
    Idle daemon workers in an untimed wait (the app's next-episode lookup) may stay.
    The new threads are looked at again every `step` seconds, each joined briefly, until they have
    all ended or `grace` seconds have passed; those still alive then and flagged in some look are
    returned. -> [description]."""
    me = threading.current_thread()
    flagged = {}
    deadline = _monotonic() + grace
    while True:
        new = [t for t in threading.enumerate() if t not in before and t is not me and t.is_alive()
               and not isinstance(t, threading._DummyThread)]
        frames = sys._current_frames()
        for t in new:
            frame = frames.get(t.ident)
            why = 'not a daemon' if not t.daemon else 'daemon, polling' if ticking(frame) else ''
            if why:
                flagged[t] = f'{why} at {_where(frame)}'
        if not new or _monotonic() >= deadline:
            break
        for t in new:
            t.join(max(0.0, min(step / len(new), deadline - _monotonic())))
    return [f'{t.name} ({why})' for t, why in flagged.items() if t.is_alive()]


@pytest.fixture(autouse=True)
def no_leaked_threads():
    """A test stops the threads it starts (see leaked_threads)."""
    before = set(threading.enumerate())
    yield
    left = leaked_threads(before)
    if left:
        pytest.fail('the test left threads running: ' + '; '.join(left), pytrace=False)


@pytest.fixture
def hdr_swapchain(monkeypatch):
    """For tests that force an HDR output (HDR10, a target peak) in an off-screen
    window. Vulkan offers HDR colour spaces only to a window on an HDR monitor
    (AMD: an off-screen window gets sRGB surface formats only); Direct3D 11 sets
    one on any window. Off-screen these tests therefore render with Direct3D 11
    unless LUXACRIS_GPU_API names an API. On screen (the hidden desktop,
    LUXACRIS_FOREGROUND_TESTS=1) they run on the default API, Vulkan:
    tests/test_hdr_hidden_desktop.py."""
    if FOREGROUND:
        return
    api = os.environ.get('LUXACRIS_GPU_API', '').strip().lower()
    if api == 'vulkan':
        pytest.skip('Vulkan gives an off-screen window no HDR swapchain (tests/test_hdr_hidden_desktop.py)')
    if not api:
        monkeypatch.setenv('LUXACRIS_GPU_API', 'd3d11')


@pytest.fixture(autouse=True)
def no_display_probe_by_default(request, monkeypatch):
    """Routine tests never depend on the machine's monitor: both players probe it
    (display_integration). A test sets its own DisplayInfo; real-GPU tests keep the real probe."""
    if not QT or request.node.get_closest_marker('integration'):
        return
    from luxacris import display_probe
    monkeypatch.setattr(display_probe, 'display_info', lambda target=None: None)
    # The screen's size decides whether the doubler is loaded (PlayerWindow._doubler_reachable): a
    # 3840x2160 screen, whatever the machine has; a test may set its own.
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, '_display_pixels', lambda self: (3840, 2160))


@pytest.fixture(autouse=True)
def no_hdr_ahead_by_default(request, monkeypatch):
    """The HDR output's warm-up (PlayerWindow._hdr_ahead) is out of reach in tests: on a machine whose display
    meets every condition (Direct3D 11, an HDR display with Windows HDR off) a real-GPU test's player would
    start ahead jobs of its own after HDR_AHEAD_MS. A module that tests it sets HDR_AHEAD = True."""
    if not QT or getattr(request.module, 'HDR_AHEAD', False):
        return
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, 'HDR_AHEAD_MS', 2 ** 31 - 1)    # QTimer's longest, about 24.8 days


@pytest.fixture(autouse=True)
def keep_test_players_offscreen(monkeypatch):
    if not QT:
        return
    from PySide6.QtWidgets import QWidget
    from luxacris.app import PlayerWindow
    from luxacris import backend
    original = PlayerWindow.__init__
    original_show = PlayerWindow.show
    renderer = backend.renderer_arguments
    # mpv normally skips occluded rendering. Exercise real GPU passes while the
    # test windows are offscreen (or on the never-shown hidden desktop), and keep
    # media audio out of the user's session: muted in every tier, the foreground one too:
    # no test plays sound.
    from luxacris.offscreen import MPV_ARGUMENTS
    monkeypatch.setattr(backend, 'renderer_arguments', lambda *a, **kw: [*renderer(*a, **kw), *MPV_ARGUMENTS])
    if FOREGROUND:
        return      # the foreground tier, or the hidden desktop: windows stay real and on its screen

    def initialize(self, *args, **kwargs):
        original(self, *args, **kwargs)
        background_window(self)
        for child in self.findChildren(QWidget):
            if child.isWindow():
                background_window(child)

    monkeypatch.setattr(PlayerWindow, '__init__', initialize)

    def show(self):
        # Qt restoreGeometry pulls offscreen windows back onto a monitor.
        # Reapply the test-only placement before overlay detach shows them.
        background_window(self)
        original_show(self)

    monkeypatch.setattr(PlayerWindow, 'show', show)


@pytest.fixture(autouse=True)
def matrix_core_gpu(monkeypatch):
    """Routine tests decide matrix cores for a fixed GPU of the allow-list (an RX 9070 XT
    with the 16x16x16 fp16 shape), whatever GPU runs them, and spawn no Vulkan probe.
    Real playback (LUXACRIS_INTEGRATION=1) probes the GPU it runs on."""
    if os.environ.get('LUXACRIS_INTEGRATION') == '1' or not QT:
        return
    from luxacris import matrix_cores as MC
    gpu = MC.Device('AMD Radeon RX 9070 XT', MC.AMD, 0x7550, True, True, ((16, 16, 16, 0, 0, 1, 1, 3),))
    monkeypatch.setattr(MC, 'device', lambda: gpu)
    monkeypatch.setattr(MC, 'answered', lambda: gpu)
    monkeypatch.setattr(MC, 'prefetch', lambda on_done=None: None)


@pytest.fixture(autouse=True)
def no_matrix_check(monkeypatch):
    """The matrix cores' check (luxacris.matrix_check) starts no mpv and reads no stored verdict unless a
    test turns it on, in the real-mpv tiers too; and a verdict one test gives matrix_cores is not the next
    test's (module state)."""
    if not QT:
        return
    from luxacris import matrix_check, matrix_cores
    monkeypatch.setattr(matrix_check, 'ENABLED', False)
    monkeypatch.setattr(matrix_cores, '_CHECKS', {})


@pytest.fixture(autouse=True)
def keep_overlay_log_private(monkeypatch, tmp_path_factory):
    """The attached overlay's state log goes to a temp file, never the user's
    overlay.log in %LOCALAPPDATA%\\LuxAcris\\Logs (players started by tests inherit the variable)."""
    monkeypatch.setenv('LUXACRIS_OVERLAY_LOG', str(tmp_path_factory.getbasetemp() / 'luxacris-overlay.log'))


@pytest.fixture(autouse=True)
def keep_your_shaders_private(monkeypatch, tmp_path_factory):
    """Your shaders' files (the doubler's gated copies, the check's copies and clip) go to a folder of the
    test session's own, never %TEMP%\\LuxAcris\\Shaders\\yours, and a player with native settings shares its
    list through a file of its own, never the user's (luxacris.user_shader_player FOLDER, SHARED_FILE)."""
    if not QT:
        return
    import uuid
    from luxacris import user_shader_player
    base = tmp_path_factory.getbasetemp()
    monkeypatch.setattr(user_shader_player, 'FOLDER', base / 'your-shaders')
    monkeypatch.setattr(user_shader_player, 'SHARED_FILE', base / f'your-shaders-{uuid.uuid4().hex}.ini')
    # the presets both players share: a file of the test's own, never the user's LuxAcris\Presets
    from luxacris import preset_player
    monkeypatch.setattr(preset_player, 'SHARED_FILE', base / f'presets-{uuid.uuid4().hex}.ini')


@pytest.fixture(autouse=True)
def keep_gpu_fit_cache_private(request, monkeypatch, tmp_path_factory):
    """Fit to this GPU's measured costs (luxacris.quality_tiers) go to a file of the test's own, never
    the user's %LOCALAPPDATA%\\LuxAcris\\gpu-fit.json (fake pass times must not decide their playback;
    players started by tests inherit the variable). Routine tests key it on a fixed GPU and driver,
    and their made-up vo-passes replies count as read long after the picture changed (every sample
    is of the chain that plays; tests of that window call PlayerWindow.TIER_NEWEST themselves)."""
    import uuid
    from luxacris import quality_tiers
    monkeypatch.setenv(quality_tiers.CACHE_ENV, str(tmp_path_factory.getbasetemp() / f'gpu-fit-{uuid.uuid4().hex}.json'))
    if os.environ.get('LUXACRIS_INTEGRATION') != '1' and not request.node.get_closest_marker('integration'):
        monkeypatch.setattr(quality_tiers, '_IDENTITY', [(('AMD Radeon RX 9070 XT', 0x1002, 0x7550, '1.0.0.1'),)])
        # its memory as DXGI gives it (dedicated, shared), whatever GPU runs the tests
        monkeypatch.setattr(quality_tiers, '_MEMORY', [{(0x1002, 0x7550): (16 << 30, 8 << 30)}])
        monkeypatch.setattr(quality_tiers, 'power_source', lambda: '')     # on mains power, whatever the PC
        monkeypatch.setattr(quality_tiers, 'mains_power', lambda: True)
        monkeypatch.setattr(quality_tiers, 'notify_saver', lambda hwnd: None)
        if QT:
            from luxacris.app import PlayerWindow
            monkeypatch.setattr(PlayerWindow, 'TIER_NEWEST', PlayerWindow._tier_newest, raising=False)
            monkeypatch.setattr(PlayerWindow, '_tier_newest', lambda self, asked=None, counted=0.0: quality_tiers.SAMPLES)


@pytest.fixture(autouse=True)
def keep_player_log_private(monkeypatch, tmp_path_factory):
    """The persistent player log (luxacris.player_log) goes to a temp folder, never the user's
    %LOCALAPPDATA%\\LuxAcris\\Logs (players started by tests inherit the variable). The values a test hides
    (player_log.hide) are that test's own."""
    from luxacris import player_log
    player_log.close()
    monkeypatch.setenv('LUXACRIS_LOG_DIR', str(tmp_path_factory.getbasetemp() / 'player-logs'))
    monkeypatch.setattr(player_log, '_hidden', set())
    yield
    player_log.close()


@pytest.fixture(autouse=True)
def delete_closed_players(monkeypatch, no_leaked_threads, keep_player_log_private, keep_playback_log_contained,
                          no_url_dialog, keep_ytdlp_contained, keep_release_check_contained):
    """Player windows a test made and left closed (or never showed) are deleted after it, with every menu
    and popup they own. Qt keeps a closed window alive, and every later style change, event pass and
    widget walk in the run visits it. The events they left posted (their settings' writes to disk, their
    timers' deletion, a start of mpv queued when the window was made) are delivered here too, not in the
    next test's first event pass, and while the test's monkeypatch still holds: a fixture is torn down
    before the ones it uses, so monkeypatch, set up for this one, is undone after it; so are the fixtures
    it uses that check what a test reached (a real dialog, a thread left running), the player log's and the
    release check's (test_safety_fixtures).
    Windows that existed before the test (a module- or session-scoped fixture's, set up first) and windows
    still shown are left alone."""
    if not QT:
        yield
        return
    import shiboken6
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow

    def players():
        app = QApplication.instance()
        return [w for w in (app.topLevelWidgets() if app else []) if isinstance(w, PlayerWindow)]
    before = {shiboken6.getCppPointer(w)[0] for w in players()}
    yield
    stale = [w for w in players() if shiboken6.getCppPointer(w)[0] not in before and not w.isVisible()]
    for window in stale:
        window.deleteLater()
    if stale:
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.sendPostedEvents()        # all but deletions, which only a call of their own delivers
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


# The compiled-programs cache of every mpv the tests start (players, warm-ups, preparations) and the
# warm-up's and preparation's records beside it (luxacris-rca-warm.json, luxacris-prepared.json): the tests'
# own, never the user's %TEMP%\LuxAcris\GpuShaders. It is kept between runs (a cold cache costs Direct3D 11
# seconds of FXC a shader); LUXACRIS_TEST_GPU_CACHE moves it.
TEST_GPU_CACHE = os.environ.get('LUXACRIS_TEST_GPU_CACHE') or os.path.join(
    os.environ.get('TEMP') or os.environ.get('TMP') or '.', 'LuxAcris-tests', 'GpuShaders')


@pytest.fixture(autouse=True)
def tests_gpu_shader_cache(request, monkeypatch):
    """Every test's mpv compiles into TEST_GPU_CACHE unless the test points it elsewhere itself (its
    own tmp_path, as most real-GPU tests do) or is marked `user_gpu_cache` on purpose."""
    if not QT or request.node.get_closest_marker('user_gpu_cache'):
        return
    from pathlib import Path
    import luxacris.backend
    monkeypatch.setattr(luxacris.backend, 'GPU_SHADER_CACHE', Path(TEST_GPU_CACHE))


# The player's generated shader files and the warm-up's clips (config.SHADER_CACHE, the user's
# %TEMP%\LuxAcris\Shaders): the tests' own folder, never the user's. It is kept between runs (each name
# carries its text's digest, and no_kept_shader_names names every shader from its text); LUXACRIS_TEST_SHADERS
# moves it.
TEST_SHADERS = os.environ.get('LUXACRIS_TEST_SHADERS') or os.path.join(
    os.environ.get('TEMP') or os.environ.get('TMP') or '.', 'LuxAcris-tests', 'Shaders')
# Every luxacris module that binds config.SHADER_CACHE when it is imported (tests/test_safety_fixtures.py keeps
# the list whole; scripts/probe_env.py points the same ones).
SHADER_CACHE_USERS = ('config', 'player_shaders', 'shader_warmup', 'user_shader_check', 'user_shader_player')


@pytest.fixture(autouse=True)
def tests_shader_folder(request, monkeypatch):
    """Every test's generated shaders and warm-up clips go to TEST_SHADERS (unless the test points them at
    its own folder): config.SHADER_CACHE and each imported module's copy of it. A module first imported during
    a test binds the patched value, so it writes there too, and keeps it after the test; a test marked
    `user_shader_folder` points config's copies in every imported module at config's own (the user's) folder,
    so it reads the user's folder whatever was imported before it. Nothing is done after the test: the other
    fixtures' teardowns still run with every patch in place."""
    from pathlib import Path
    import luxacris.config
    if request.node.get_closest_marker('user_shader_folder'):
        folder = luxacris.config.SHADER_CACHE
    else:
        folder = Path(TEST_SHADERS)
    for name in SHADER_CACHE_USERS:
        module = sys.modules.get(f'luxacris.{name}')
        if module is not None:
            monkeypatch.setattr(module, 'SHADER_CACHE', folder)


@pytest.fixture(autouse=True)
def no_kept_shader_names(monkeypatch):
    """Routine and real-GPU tests name every shader from its text (luxacris.shader_names off): a test that
    patches a generator then never leaves a kept name that a later test would trust (TEST_SHADERS is kept
    between runs). tests/test_shader_names.py turns it on in its own folders."""
    from luxacris import downscale, pmp_deband, rca, shader_names, upscale
    for module in (rca, pmp_deband, downscale, upscale):
        monkeypatch.setattr(module, shader_names.slot(module), None)


@pytest.fixture(autouse=True)
def write_shaders_inline(monkeypatch):
    """Routine tests get a missing doubler shader written at once (deterministic rows);
    tests of the worker, and of real playback, set PlayerWindow.SHADER_WORKER back."""
    if not QT:
        return
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, 'SHADER_WORKER', False)


@pytest.fixture(autouse=True)
def open_files_inline(monkeypatch):
    """Routine tests look at an opened file inline (deterministic: the open is done when open_path returns);
    tests of the open's thread, and of real playback that need it, set PlayerWindow.OPEN_WORKER back
    (tests/test_local_open.py)."""
    if not QT:
        return
    from luxacris.app import PlayerWindow
    monkeypatch.setattr(PlayerWindow, 'OPEN_WORKER', False)


@pytest.fixture
def private_folder(tmp_path_factory):
    """The private data of the autouse fixtures below (the local library, yt-dlp's update folder, the local
    features' data), each in its own new folder inside one numbered folder per test. One mktemp a test,
    not three: mktemp lists the whole base folder to number each new folder, so with three a worker's
    base folder grew by three folders a test and every mktemp listed them all (see
    docs/dev/testing.md)."""
    root = tmp_path_factory.mktemp('contained')

    def folder(name):
        path = root / name
        path.mkdir()
        return path
    return folder


@pytest.fixture(autouse=True)
def keep_local_player_quiet(monkeypatch, private_folder):
    """The local player (a PlayerWindow subclass, so already backgrounded above)
    never opens a real audio device (never exclusive mode) and never touches the
    user's viewing history."""
    try:
        from luxacris import local_library
        from luxacris.local_app import LocalPlayerWindow
    except ImportError:
        return
    monkeypatch.setattr(local_library, 'DEFAULT_PATH', private_folder('library') / 'library.json')
    arguments = LocalPlayerWindow.mpv_arguments
    # Appended last, so it wins over the audio arguments. Tests keep
    # audio-device=auto: a real device name would select WASAPI again.
    monkeypatch.setattr(LocalPlayerWindow, 'mpv_arguments', lambda self: [*arguments(self), '--ao=null'])

    # The Open URL… dialog is a real modal, activating window (QInputDialog): a test reaching it
    # (Ctrl+L, a menu entry) never shows it, and fails after it ends (no_url_dialog). Raising here
    # would not do: an exception inside a Qt slot is only printed by PySide, and the test passes.
    # Tests of Open URL patch ask_url themselves.
    def record_url_dialog(self):
        URL_DIALOGS.append(type(self).__name__)
        return None
    monkeypatch.setattr(LocalPlayerWindow, 'ask_url', record_url_dialog)


URL_DIALOGS = []
PLAYBACK_LOG = []       # what the Playback log's buttons reached: ('clipboard', text), ('folder', path), ('dialog', '')
PLAYBACK_LOG_REAL = {}  # player_log.open_folder and PlaybackLog.ask_path as they are, before the stubs


@pytest.fixture(autouse=True)
def keep_playback_log_contained(monkeypatch):
    """The Playback log's Copy never reaches the user's clipboard, Open log folder never opens
    Explorer (it would come to the front), the window never comes forward, and Save… never
    opens a real dialog (a test of Save patches PlaybackLog.ask_path itself)."""
    if not QT:
        yield
        return
    from luxacris import playback_log, player_log
    PLAYBACK_LOG.clear()
    # the real ones, for the tests of them (with the shell and the dialog patched there)
    PLAYBACK_LOG_REAL.update(open_folder=player_log.open_folder, ask_path=playback_log.PlaybackLog.ask_path)
    monkeypatch.setattr(playback_log, 'set_clipboard', lambda text: PLAYBACK_LOG.append(('clipboard', text)))
    monkeypatch.setattr(player_log, 'open_folder', lambda: PLAYBACK_LOG.append(('folder', str(player_log.folder()))))
    monkeypatch.setattr(playback_log.PlaybackLog, 'ask_path', lambda self: PLAYBACK_LOG.append(('dialog', '')) or '')
    if not FOREGROUND:
        monkeypatch.setattr(playback_log.PlaybackLog, 'come_forward', lambda self: None)
    yield
    reached = [kind for kind, _ in PLAYBACK_LOG if kind == 'dialog']
    PLAYBACK_LOG.clear()
    assert not reached, "a test reached the Playback log's real Save dialog; patch PlaybackLog.ask_path"


@pytest.fixture(autouse=True)
def no_url_dialog():
    """Fails a test that reached the real Open URL… dialog (keep_local_player_quiet records it)."""
    URL_DIALOGS.clear()
    yield
    reached, URL_DIALOGS[:] = list(URL_DIALOGS), []
    assert not reached, 'a test reached the real Open URL dialog; patch LocalPlayerWindow.ask_url'


YTDLP_REACHED = []     # what a test reached of yt-dlp's outside world: ('network', url), ('dialog', title)


@pytest.fixture(autouse=True)
def keep_ytdlp_contained(request, monkeypatch, private_folder):
    """yt-dlp's updates and the local player's Addresses pages never reach the network, the user's
    update folder (%LOCALAPPDATA%\\LuxAcris\\Updates) or a real dialog, and never run a yt-dlp to ask its
    version: a test that needs one of them patches it (fetch, probe_version, ask_text, ask_file).
    Browser sign-in finds no browser's profile folders (ytdlp.BROWSER_ROOTS: none; a test gives its own).
    Work the pages run on a thread runs at once here (local_ytdlp.run_async)."""
    from luxacris import ytdlp
    monkeypatch.setattr(ytdlp, 'BROWSER_ROOTS', {})
    if not QT:
        yield
        return
    from luxacris import component_updates
    try:
        from luxacris import local_ytdlp
    except ImportError:
        local_ytdlp = None
    YTDLP_REACHED.clear()
    folder = private_folder('ytdlp-updates')
    monkeypatch.setattr(component_updates, 'cache_root', lambda: folder)
    if request.module.__name__ not in ('test_component_updates', 'test_mpv_updates'):     # their tests of fetch
        def no_network(url, *args, **kwargs):
            YTDLP_REACHED.append(('network', url))
            raise urllib_error().URLError('tests never reach the network')
        monkeypatch.setattr(component_updates, 'fetch', no_network)
    if local_ytdlp is not None:
        monkeypatch.setattr(local_ytdlp, 'run_async', lambda work, done: done(_value_of(work)))
        monkeypatch.setattr(local_ytdlp, 'probe_version', lambda path: ('2026.08.19', ''))
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_text',
                            lambda self, title, label, text: YTDLP_REACHED.append(('dialog', title)))
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_file',
                            lambda self: YTDLP_REACHED.append(('dialog', 'Your own yt-dlp')))
        # Download yt-dlp's confirmation, in both players (declined: nothing is fetched).
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_download',
                            lambda self: YTDLP_REACHED.append(('dialog', 'Download yt-dlp')) or False)
        monkeypatch.setattr(local_ytdlp.AddressesFeature, 'ask_deno',
                            lambda self: YTDLP_REACHED.append(('dialog', 'Download Deno')) or False)
    try:
        from luxacris import extension_setup
    except ImportError:
        extension_setup = None
    if extension_setup is not None:
        monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_download',
                            lambda self: YTDLP_REACHED.append(('dialog', 'Download yt-dlp')) or False)
        monkeypatch.setattr(extension_setup.ExtensionSetup, 'ask_deno',
                            lambda self: YTDLP_REACHED.append(('dialog', 'Download Deno')) or False)
    try:
        from luxacris import deno_runtime
    except ImportError:
        deno_runtime = None
    if deno_runtime is not None:
        deno_runtime.selected_deno.cache_clear()     # each test's own update folder
    keep_manifests_local(request, monkeypatch)
    yield
    if deno_runtime is not None:
        deno_runtime.selected_deno.cache_clear()
        while deno_runtime._IN_USE:
            deno_runtime._IN_USE.pop().close()
    reached, YTDLP_REACHED[:] = list(YTDLP_REACHED), []
    dialogs = [title for kind, title in reached if kind == 'dialog']
    assert not dialogs, f'a test reached a real dialog of the Addresses pages ({dialogs}); patch it'


RELEASE_PAGES = []     # the release pages a test's Download opened (release_check.open_page, recorded)


@pytest.fixture(autouse=True)
def keep_release_check_contained(monkeypatch, private_folder):
    """The new-versions check (luxacris.release_check) keeps its switch in a file of the test's, not
    the user's registry, and its Download opens no browser (recorded in RELEASE_PAGES). Its request
    goes through component_updates.fetch, which keep_ytdlp_contained already refuses, and its state
    through component_updates.cache_root, already the test's folder."""
    RELEASE_PAGES.clear()
    if not QT:
        yield
        return
    from PySide6.QtCore import QSettings
    from luxacris import release_check
    path = str(private_folder('release-settings') / 'maintenance.ini')
    monkeypatch.setattr(release_check, '_store', lambda: QSettings(path, QSettings.Format.IniFormat))
    monkeypatch.setattr(release_check, 'open_page', lambda url: RELEASE_PAGES.append(url))
    yield
    RELEASE_PAGES.clear()


@pytest.fixture(autouse=True)
def keep_settings_check_off_the_registry(monkeypatch):
    """The settings check (luxacris.settings_check) opens no registry key in a test: a store a test makes
    unwritable is a file of its own, and a registry store a test fakes is refused here (Windows error 5) unless
    the test answers for it."""
    if not QT:
        return
    from luxacris import settings_check

    def refuse(hive, path):
        raise PermissionError(13, 'Access is denied', None, 5)
    monkeypatch.setattr(settings_check, 'open_key', refuse)


LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')


def keep_manifests_local(request, monkeypatch):
    """The local player's manifest reads (luxacris.manifests, design 11.31) reach only a server of the
    test's own on the local machine: any other host is refused (and recorded), so an address in a test
    never leaves it. Outside the integration tests the read runs at once on the test's thread (the
    opening goes on as before); the integration tests keep the player's own thread."""
    try:
        from luxacris import local_addresses, manifests
    except ImportError:
        return
    def local_only(url):
        # Every address a read reaches: the first and each redirect's.
        from urllib.parse import urlsplit
        if (urlsplit(url).hostname or '') not in LOCAL_HOSTS:
            YTDLP_REACHED.append(('network', url))
            raise manifests.ManifestError('tests never reach the network')
    monkeypatch.setattr(manifests, '_check', local_only)
    if 'integration' not in request.keywords:
        monkeypatch.setattr(manifests, 'read_async', read_now)
    monkeypatch.setattr(local_addresses.StreamsFeature, 'ask_headers',
                        lambda self, text: YTDLP_REACHED.append(('dialog', 'Request headers')))
    monkeypatch.setattr(local_addresses.StreamsFeature, 'ask_text',
                        lambda self, title, label, text: YTDLP_REACHED.append(('dialog', title)))


def read_now(url, headers=()):
    """manifests.read_async on the caller's thread: both Futures are done when it returns."""
    from concurrent.futures import Future
    from luxacris import manifests
    first, rest = Future(), Future()
    try:
        stream = manifests.read(url, headers)
    except manifests.ManifestError as error:
        first.set_result(error)
        rest.set_result(None)
        return first, lambda variant: rest
    first.set_result(stream)

    def then(variant):
        if not rest.done():
            rest.set_result(manifests.follow(stream, variant, headers, url) if variant is not False else None)
        return rest
    return first, then


def urllib_error():
    import urllib.error
    return urllib.error


def _value_of(work):
    try:
        return work()
    except Exception as error:      # as local_ytdlp.run_async hands it to ``done``
        return error


class NoDisplaySwitch:
    """local_refresh.SYSTEM in tests: the real display-mode API is never reached.
    A test that exercises refresh-rate matching patches in its own fake."""

    def __getattr__(self, name):
        raise AssertionError(f'a test reached the real display-mode API ({name}); '
                             'patch local_refresh.SYSTEM with a fake')

    @staticmethod
    def refuse(name, owner='display_mode.ModeApi'):
        def method(self, *args, **kwargs):
            raise AssertionError(f'a test called {owner}.{name}; only LUXACRIS_REFRESH_TESTS=1 may')
        return method


class NoHdrSwitch(NoDisplaySwitch):
    """local_hdr.SYSTEM in tests: Windows HDR is never read or switched for real.
    A test of the Windows HDR switch patches in its own fake."""

    def __getattr__(self, name):
        raise AssertionError(f'a test reached the real Windows HDR API ({name}); '
                             'patch local_hdr.SYSTEM with a fake')


class UnknownRate:
    """player_display.RATES in tests: the monitor's refresh rate reads as unknown, so mpv keeps the rate it
    started with (no display-fps-override) unless a test gives a rate of its own."""

    def device_for_window(self, hwnd):
        return ''

    def exact_rate(self, device):
        return None

    def current(self, device):
        return None


REFRESH_TESTS = os.environ.get('LUXACRIS_REFRESH_TESTS') == '1'


class RecordedShell:
    """app_identity.SHELL in tests: the taskbar identity calls are recorded, never made, so
    no test process takes a player's AppUserModelID or puts a relaunch command on a window
    (nothing a test does can reach the user's taskbar or pins). ``calls``: (name, ...)."""

    def __init__(self):
        self.calls = []

    def set_process_app_id(self, app_id):
        self.calls.append(('process', app_id))

    def set_window_properties(self, hwnd, values):
        self.calls.append(('window', hwnd, list(values)))

    def window_property(self, hwnd, key):
        raise AssertionError('a test read a real window property; use app_identity.Shell() explicitly')


@pytest.fixture(autouse=True)
def no_real_taskbar_identity(monkeypatch):
    try:
        from luxacris import app_identity
    except ImportError:
        return
    monkeypatch.setattr(app_identity, 'SHELL', RecordedShell())


# local_refresh.MATCH_DEFAULT, local_hdr.DEFAULT and local_refresh.MOTION_DEFAULT as the player ships them
SHIPPED_DISPLAY_DEFAULTS = {}


@pytest.fixture
def shipped_display_defaults(monkeypatch, keep_local_features_contained):
    """Match the display to the video, Turn on Windows HDR for HDR video and Motion's Auto (which reads the
    display's modes) as a fresh install has them (keep_local_features_contained turns them off for every other
    test). Returns the three values. The display APIs stay refused: a test that lets them act brings its fakes."""
    from luxacris import local_hdr, local_refresh
    monkeypatch.setattr(local_refresh, 'MATCH_DEFAULT', SHIPPED_DISPLAY_DEFAULTS['match'])
    monkeypatch.setattr(local_hdr, 'DEFAULT', SHIPPED_DISPLAY_DEFAULTS['hdr'])
    monkeypatch.setattr(local_refresh, 'MOTION_DEFAULT', SHIPPED_DISPLAY_DEFAULTS['motion'])
    return dict(SHIPPED_DISPLAY_DEFAULTS)


@pytest.fixture(autouse=True)
def keep_local_features_contained(monkeypatch, private_folder):
    """Local player features never switch the display mode, touch the media
    flyout (SMTC) or the jump list, or start preview or field-check helpers unless
    a test enables that explicitly; their marker and cache files go to a temp folder."""
    try:
        from luxacris import local_features, local_hdr, local_previews, local_refresh, local_shell
    except ImportError:
        return
    data = private_folder('local-data')
    monkeypatch.setattr(local_features, 'LOCAL_DATA', data)
    monkeypatch.setattr(local_refresh, 'SYSTEM', NoDisplaySwitch())
    monkeypatch.setattr(local_refresh, 'MARKER', data / 'display-restore.json')
    # Launchers started by tests read it too (never the user's real marker).
    monkeypatch.setenv('LUXACRIS_DISPLAY_MARKER', str(data / 'display-restore.json'))
    monkeypatch.setattr(local_hdr, 'SYSTEM', NoHdrSwitch())
    monkeypatch.setattr(local_hdr, 'MARKER', data / 'hdr-restore.json')
    monkeypatch.setenv('LUXACRIS_HDR_MARKER', str(data / 'hdr-restore.json'))
    # A test's player starts with the two display switches off where the test saved nothing, and Motion Off.
    # The shipped player has the switches on and Motion on Auto (SHIPPED_DISPLAY_DEFAULTS, read here before they
    # are set): an HDR video or full screen would reach the APIs refused above, and Auto reads the display's modes
    # for every video. Their own tests take the shipped defaults back (shipped_display_defaults).
    SHIPPED_DISPLAY_DEFAULTS.update(match=local_refresh.MATCH_DEFAULT, hdr=local_hdr.DEFAULT,
                                    motion=local_refresh.MOTION_DEFAULT)
    monkeypatch.setattr(local_refresh, 'MATCH_DEFAULT', 'off')
    monkeypatch.setattr(local_hdr, 'DEFAULT', 'off')
    monkeypatch.setattr(local_refresh, 'MOTION_DEFAULT', 'Off')
    # When a refresh rate last changed (local_refresh.mode_changed_recently, read where Windows HDR the
    # player turned on is found off) is each test's own: one test's rate switch is not "just now" for the
    # next.
    monkeypatch.setattr(local_refresh, '_CHANGED', [float('-inf')])
    # The monitor's rate is not read either: a test's outcome never depends on the real display (the
    # opt-in test of a real change sets the real one itself).
    from luxacris import player_display
    monkeypatch.setattr(player_display, 'RATES', UnknownRate())
    if not REFRESH_TESTS:
        # Any other caller of the real API (a probe imported by a test, a new
        # feature) fails instead of changing the display mode.
        from luxacris import display_mode
        for name in ('switch', 'restore'):
            monkeypatch.setattr(display_mode.ModeApi, name, NoDisplaySwitch.refuse(name))
        # Nor Windows HDR (display_hdr): reading it is harmless, switching it is not.
        from luxacris import display_hdr
        for name in ('set_hdr', 'restore'):
            monkeypatch.setattr(display_hdr.HdrApi, name, NoDisplaySwitch.refuse(name, 'display_hdr.HdrApi'))
    # Always off, also with LUXACRIS_SHELL_TESTS=1: those tests call win_smtc /
    # win_jumplist directly with throw-away ids. A test that enables the feature
    # writes under a throw-away AppID, never the player's LuxAcris.LocalPlayer list.
    monkeypatch.setattr(local_shell, 'SMTC_ENABLED', False)
    monkeypatch.setattr(local_shell, 'JUMPLIST_ENABLED', False)
    monkeypatch.setattr(local_shell, 'APP_ID', f'LuxAcris.Test.{os.getpid()}')
    monkeypatch.setattr(local_previews, 'ENABLED', False)
    monkeypatch.setattr(local_previews, 'CACHE', data / 'previews')
    # Deinterlacing Auto's check starts no helper mpv unless a test enables it (field_check);
    # verdicts remembered by one test are not another's.
    from luxacris import field_check
    monkeypatch.setattr(field_check, 'ENABLED', False)
    monkeypatch.setattr(field_check.FieldCheck, 'CACHE', {})
    # Nor does Auto crop's (crop_check).
    from luxacris import crop_check
    monkeypatch.setattr(crop_check, 'ENABLED', False)
    monkeypatch.setattr(crop_check.CropCheck, 'CACHE', {})


class FakeWindowCalls:
    """win_window.SYSTEM in tests: Always on top, the dark title bars, keeping the display
    awake and keeping a title bar on the screen are recorded, never made (no test window goes
    above the user's windows or moves, and the display sleeps as the user set it). ``calls``:
    (name, hwnd or None, value). No hook listens for the foreground window: ``front`` holds what a test
    says came to the front, (time.monotonic(), own, name) each in the order of their times, and ``watched``
    counts the calls of watch_front, apart from ``calls``, which tests compare whole."""

    def __init__(self):
        self.calls = []
        self.front = []
        self.watched = 0

    def watch_front(self):
        self.watched += 1

    def front_changes(self, since, until):
        return [(own, name) for at, own, name in self.front if since <= at <= until]

    def set_topmost(self, hwnd, on):
        self.calls.append(('topmost', int(hwnd), bool(on)))
        return True

    def dark_title_bar(self, hwnd):
        self.calls.append(('dark', int(hwnd), True))
        return True

    def keep_awake(self, on):
        self.calls.append(('awake', None, bool(on)))
        return True

    def title_bar_on_screen(self, hwnd):
        self.calls.append(('on screen', int(hwnd), True))
        return 0

    def named(self, name):
        return [call for call in self.calls if call[0] == name]


@pytest.fixture(autouse=True)
def keep_window_calls_contained(monkeypatch):
    try:
        from luxacris import win_window
    except ImportError:
        return None
    fake = FakeWindowCalls()
    monkeypatch.setattr(win_window, 'SYSTEM', fake)
    return fake
