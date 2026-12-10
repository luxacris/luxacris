# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Explicit installed-copy smoke check, with isolated settings and no browser changes. Its windows stay
off the user's desktop (luxacris.offscreen): off-screen, never activated, their mpv rendering and muted."""
import copy
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from .config import ROOT, executable

# The shader file names of the player's stage kinds (app.STAGE_KINDS values). Dither is left out:
# Auto dithering may add its shader (8-bit output), and effects() drops it.
CHAIN_PREFIXES = {'denoise': 'denoise-', 'rca': 'rca-', 'pmp': 'pmp-', 'chroma': 'chroma-',
                  'double': 'double-', 'upscale': 'upscale-', 'downscale': 'downscale-',
                  'motion': 'motion-', 'levels': 'levels-', 'sharpen': 'sharpen-', 'room': 'room-'}
# Run by the check's choices (Downscale by default, Sharpen Medium), unless the player says why not.
REQUIRED = ('downscale', 'sharpen')


def expected_chain(active):
    """The file-name prefixes mpv's glsl-shaders should hold for the stage kinds that run, in PIPELINE order."""
    from .app import STAGE_KINDS
    from .config import PIPELINE
    return [CHAIN_PREFIXES[STAGE_KINDS[stage]] for stage in PIPELINE
            if stage != 'dither' and STAGE_KINDS.get(stage) in active]


def chain_problem(active, names):
    """'' when mpv's shader names are the running stages in order, else what differs."""
    expected = expected_chain(active)
    if len(names) == len(expected) and all(name.startswith(e) for name, e in zip(names, expected)):
        return ''
    return f'mpv holds {names}, the player runs {expected}'


def off_reason(player, kind):
    """The player's own reason a REQUIRED stage does not run, '' when it gives none."""
    if kind == 'downscale':
        if not (player.rescale.isChecked() and player.rescale_policy.downscales):
            return 'the Rescale pipeline does not downscale'
        return player.downscale_error or ('Downscale failed in mpv' if player.downscale_failed else '')
    status = player.sharpen_status
    return status if status.startswith('Sharpening off') else ''


def check_chain(player, effects, settle, timeout=5.0):
    """(mpv's shader names, {kind: reason} for the REQUIRED stages that do not run) once mpv's list matches
    the stages the player says run. The player's stages are read before and after the query: a re-apply
    in between (Fit to this GPU, a hook found idle) is read again until timeout. AssertionError when they
    never agree, or a REQUIRED stage is off without a reason."""
    deadline = time.monotonic() + timeout
    while True:
        before = frozenset(player.active_shaders)
        names = effects()
        after = frozenset(player.active_shaders)
        problem = 'the player re-applied its picture during the query' if before != after \
            else chain_problem(after, names)
        if not problem:
            break
        if time.monotonic() >= deadline:
            raise AssertionError(problem)
        settle()
    off = {}
    for kind in REQUIRED:
        if kind not in after:
            off[kind] = off_reason(player, kind)
            assert off[kind], (f'{kind} does not run and the player says no reason', sorted(after))
    return names, off


def local_self_check():
    """`luxacris-core.exe --local --self-check <report.json>`, reached through LuxAcris.exe.

    Proves the launcher passes --local and this core contains the local player,
    without creating any window. The full local playback check is part of main().
    """
    destination = Path(sys.argv[2]).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    report = {'mode': 'local', 'root': str(ROOT), 'frozen': bool(getattr(sys, 'frozen', False)),
              'launch_cwd': os.environ.get('LUXACRIS_LAUNCH_CWD'), 'ok': False}
    try:
        from .app import PlayerWindow
        from .local_app import LocalPlayerWindow, main as local_main
        from .local_library import Library
        from .local_media import ASSOCIATED_EXTENSIONS
        assert callable(local_main) and issubclass(LocalPlayerWindow, PlayerWindow)
        assert callable(Library) and ASSOCIATED_EXTENSIONS
        report['window'] = LocalPlayerWindow.__name__
        report['ok'] = True
    except Exception as error:
        report['error'] = repr(error)
    finally:
        destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return 0 if report['ok'] else 1


# Windows' own boxes are no Qt windows: SEM_FAILCRITICALERRORS (a missing DLL), SEM_NOGPFAULTERRORBOX (a crash's
# "stopped working"), SEM_NOOPENFILEERRORBOX. The process and the children it starts then fail with a status.
SYSTEM_ERROR_BOXES_OFF = 0x0001 | 0x0002 | 0x8000


def quiet_system_errors():
    """No system error box for this process and the processes it starts (they inherit the error mode); on
    Windows only. -> the earlier mode (None elsewhere)."""
    if os.name != 'nt':
        return None
    kernel32 = ctypes.WinDLL('kernel32')
    return kernel32.SetErrorMode(kernel32.GetErrorMode() | SYSTEM_ERROR_BOXES_OFF)


# The whole check ends by then, whatever waits: check_installer gives it longer (its timeout). A Python
# thread: a main thread stuck in a native call that holds the interpreter can keep it from running.
WATCHDOG_S = 150.0


class Watchdog:
    """Should the check still run after `seconds`, ends its mpv (child_jobs.MPV), removes its temporary
    folder (`folder`, once the check made it), writes its report (a snapshot of `report` and the keeper's
    record, taken under the lock) with the error 'timed out' to `destination` and ends the process with
    status 1 (`exit`): nothing it shows waits for an answer nobody can give. finish(): the check ended
    first, or the watchdog is ending it."""

    def __init__(self, destination, report, keeper, seconds=WATCHDOG_S, exit=os._exit):
        self.destination, self.report, self.keeper, self.seconds, self.exit = destination, report, keeper, seconds, exit
        self.folder = None
        self.lock = threading.Lock()
        self.timer = threading.Timer(seconds, self.fire)
        self.timer.daemon = True
        self.timer.start()

    def snapshot(self):
        error = f'timed out after {self.seconds:g} s'
        try:
            final = {**copy.deepcopy(dict(self.report)), **copy.deepcopy(self.keeper.record())}
            final.update(ok=False, error=error)
            return json.dumps(final, indent=2)
        except Exception:           # changed meanwhile, or not serialisable
            return json.dumps({'root': str(ROOT), 'ok': False, 'error': error}, indent=2)

    def fire(self):
        if not self.lock.acquire(blocking=False):
            return                  # the check is writing its own report
        try:
            text = self.snapshot()
            from . import child_jobs
            child_jobs.MPV.terminate()          # its mpv holds the clip open
            if self.folder:
                # A process the job ended may hold its files a moment longer: tried for up to 2 s.
                for _ in range(20):
                    shutil.rmtree(self.folder, ignore_errors=True)
                    if not os.path.exists(self.folder):
                        break
                    time.sleep(0.1)
            self.destination.write_text(text, encoding='utf-8')
        finally:
            self.exit(1)

    def finish(self):
        self.timer.cancel()
        self.lock.acquire()


def windows_format(name):
    """Qt's MIME name of the registered Windows clipboard format `name`."""
    return f'application/x-qt-windows-mime;value="{name}"'


# Marks clipboard content as kept out of Windows' clipboard history (Win+V) and its cloud sync.
PRIVATE_CLIPBOARD = {windows_format('ExcludeClipboardContentFromMonitorProcessing'): b'\0',
                     windows_format('CanIncludeInClipboardHistory'): (0).to_bytes(4, 'little'),
                     windows_format('CanUploadToCloudClipboard'): (0).to_bytes(4, 'little')}


def clipboard_copy(clipboard):
    """A copy of the clipboard's content (every format Qt reads, an image as its image), None when empty.
    Formats Qt cannot read (handle-based ones: an enhanced metafile, a bitmap-only image, owner-display)
    are not in it."""
    from PySide6.QtCore import QMimeData
    data = clipboard.mimeData()
    if data is None or not (data.formats() or data.hasImage()):
        return None
    saved = QMimeData()
    for name in data.formats():
        saved.setData(name, data.data(name))
    if data.hasImage():
        saved.setImageData(data.imageData())
    return saved


def clipboard_restore(clipboard, saved, ours):
    """Put back what clipboard_copy took (None: an empty clipboard), kept out of clipboard history, but only
    while the clipboard still holds the check's own last text `ours`: a copy the user made meanwhile stays.
    -> whether it put it back."""
    from PySide6.QtCore import QMimeData
    current = clipboard.mimeData()
    if current is None or current.text() != ours:
        return False
    back = QMimeData()
    if saved is not None:
        for name in saved.formats():
            back.setData(name, saved.data(name))
        if saved.hasImage():
            back.setImageData(saved.imageData())
    for name, value in PRIVATE_CLIPBOARD.items():
        back.setData(name, value)
    clipboard.setMimeData(back)
    return True


def keep_off_desktop(app):
    """The check's windows stay off the user's desktop: every top-level window `app` shows is off-screen,
    shown without activation and takes no focus (offscreen.Keeper), a window made outside Qt that shows on
    a screen is moved off and recorded (the keeper's sweep, every offscreen.SWEEP_MS; it fails the check),
    and every mpv the players start renders there and is muted (offscreen.MPV_ARGUMENTS after the
    renderer's options). Windows' own error boxes: main() turns them off first (quiet_system_errors).
    -> the Keeper."""
    from . import backend, offscreen
    renderer = backend.renderer_arguments
    backend.renderer_arguments = lambda *a, **kw: [*renderer(*a, **kw), *offscreen.MPV_ARGUMENTS]
    return offscreen.Keeper(app, sweep_ms=offscreen.SWEEP_MS)


def check_settings(folder, name):
    """Each player checks the clip with Motion off in its own settings file. The two switches that act on
    the display (on where nothing is saved) are saved off, so the check's clip, whatever it is, changes
    neither the display's mode nor Windows HDR. (A start still puts back what a player that ended
    unexpectedly left switched, as every start does.)"""
    from .settings_check import ini_store
    settings = ini_store(Path(folder) / name)
    settings.setValue('motion', 'off')
    settings.setValue('display/refresh_match', 'off')
    settings.setValue('display/hdr_switch', 'off')
    return settings


def check_bundle(report):
    """What only an installed copy holds: its own mpv (its version in report['runtimes']), no yt-dlp or
    Deno in the folder, no yt-dlp module in the frozen core. AssertionError otherwise."""
    path = executable('mpv')
    assert path and Path(path).is_relative_to(ROOT), 'mpv is not bundled'
    from .vulkan_loader import describe, problem
    report['vulkan_loader'] = describe(path)    # the vulkan-1.dll mpv loads (luxacris.vulkan_loader)
    assert not problem(path), problem(path)     # an mpv that would not start at all is not started
    result = subprocess.run([path, '--version'], capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.stderr
    report['runtimes']['mpv'] = result.stdout.splitlines()[0]
    # The player ships no yt-dlp and no JavaScript runtime for it.
    shipped = [str(path) for path in (ROOT / '.tools/yt-dlp', ROOT / '.tools/deno', ROOT / '_internal/yt_dlp',
                                      ROOT / '_internal/yt_dlp_ejs') if path.exists()]
    assert not shipped, ('The install folder holds yt-dlp or Deno', shipped)
    if getattr(sys, 'frozen', False):
        import importlib.util
        frozen = [name for name in ('yt_dlp', 'yt_dlp_ejs') if importlib.util.find_spec(name)]
        assert not frozen, ('The frozen build holds yt-dlp modules', frozen)


def windows_stayed_off(keeper):
    """Every window the check showed stayed off the desktop: no popup (it would have activated itself), no
    modal window (closed unanswered), and, at a last sweep, no window made outside Qt on a screen."""
    assert not keeper.popups, ('The check showed a popup, which activates itself', keeper.popups)
    assert not keeper.dialogs, ('The check showed a modal window, closed unanswered', keeper.dialogs)
    keeper.sweep()
    assert not keeper.strays, ('A window of the check or of a program it started showed on a screen',
                               keeper.strays)


def main():
    quiet_system_errors()               # before Qt and the player load, before mpv starts
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QApplication
    from .app import PlayerWindow, STYLE
    from .extension_setup import ExtensionSetup
    from .offscreen import park_all

    destination = Path(sys.argv[2]).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    report = {'root': str(ROOT), 'frozen': bool(getattr(sys, 'frozen', False)), 'ok': False}
    # A file dialog becomes a Qt window, which the keeper sees (a native one it would not).
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    app = QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    keeper = keep_off_desktop(app)
    watchdog = Watchdog(destination, report, keeper)
    player = None
    try:
        report['runtimes'] = {}
        check_bundle(report)
        # Runtime data the generated shaders read (dither mask, RCA weights).
        from .dither import MASK
        from .rca.shader import WEIGHTS
        assert MASK.is_file(), 'Missing dither mask'
        assert all((WEIGHTS / f'{plane}.json').is_file() for plane in ('luma', 'chroma')), 'Missing RCA weights'
        assert (ROOT / 'edge-extension/manifest.json').is_file(), 'Missing extension'
        # The preparation screen's calibration clips (Fit to this GPU's first measurements, design 11.22).
        from .prepare_screen import CALIBRATIONS
        assert CALIBRATIONS and all(c.path.is_file() for c in CALIBRATIONS), 'Missing calibration clips'
        # The logo the windows and the header draw (luxacris/assets, QtSvg).
        from . import brand
        assert not brand.app_icon().isNull() and brand.render_mark(16).pixelColor(8, 8).alpha(), 'Missing logo'
        guide = ExtensionSetup()
        guide.clipboard_formats = PRIVATE_CLIPBOARD     # its copies kept out of clipboard history
        park_all(guide)
        guide.show()
        app.processEvents()
        # The copy buttons write the clipboard: the user's content is put back afterwards.
        saved, ours = clipboard_copy(app.clipboard()), None     # ours: the check's last copy
        try:
            guide.copy_folder.click()
            ours = str(ROOT / 'edge-extension')
            assert app.clipboard().text() == ours
            for index, browser in enumerate(('edge', 'chrome')):
                guide.tabs.setCurrentIndex(index)
                guide.copy_address.click()
                ours = f'{browser}://extensions'
                assert app.clipboard().text() == ours
                app.processEvents()
                guide.grab().save(str(destination.with_name(f'setup-{browser}.png')))
        finally:
            if ours is not None:
                clipboard_restore(app.clipboard(), saved, ours)
        guide.close()
        with tempfile.TemporaryDirectory(prefix='luxacris-package-check-') as folder:
            watchdog.folder = folder
            clip = Path(folder) / 'test video.y4m'
            frame = bytes([100]) * (320 * 180) + bytes([128]) * (320 * 180 // 2)
            with clip.open('wb') as output:
                output.write(b'YUV4MPEG2 W320 H180 F24:1 Ip A1:1 C420jpeg\n')
                for _ in range(24 * 10):
                    output.write(b'FRAME\n' + frame)
            player = PlayerWindow(str(clip), settings=check_settings(folder, 'isolated.ini'))
            errors, responses = [], {}
            player.backend.error.connect(errors.append)
            player.backend.event.connect(lambda event: responses.update({event['request_id']: event}) if 'request_id' in event else None)
            park_all(player)
            player.show()

            def wait(condition, timeout=20):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    app.processEvents()
                    if condition():
                        return
                    time.sleep(.02)
                raise AssertionError(errors or player.backend.last_log or 'Player timed out')

            def query(prop):
                request = player.backend.command('get_property', prop)
                wait(lambda: request in responses)
                assert responses[request]['error'] == 'success', responses[request]
                return responses[request].get('data')

            wait(lambda: player.loaded and player.position > 0)
            report['renderer'] = query('current-vo')
            assert report['renderer'] == 'gpu-next'
            # The GPU API in use (Vulkan by default) and, if Direct3D 11 stood in, why.
            report['gpu_context'] = query('current-gpu-context')
            report['gpu_fallback'] = player.gpu_fallback
            player.backend.set('pause', True)
            wait(lambda: player.paused)
            player.speed.setValue(1.5)
            assert query('speed') == 1.5
            player.backend.command('seek', 4, 'absolute+exact')
            wait(lambda: abs(player.position - 4) < .2)
            # The shipped defaults: Auto artifact removal runs RCA first or not at
            # all, Auto debanding runs PMP or nothing (never mpv's deband),
            # Downscale goes last among source effects and a chosen
            # sharpening strength adds its OUTPUT shader after it. Playback is paused, so no new bitrate sample changes
            # an Auto choice meanwhile.
            # Auto dithering may append its error-diffusion shader (8-bit output).
            def effects():
                names = [Path(s).name for s in query('glsl-shaders')]
                return [n for n in names if not n.startswith('dither-')]
            # Best chroma, Double and Upscale run where the player's defaults put them (the clip is
            # enlarged): mpv holds exactly the stages the player says run, in PIPELINE order (check_chain).
            def settle():
                app.processEvents()
                time.sleep(.1)
            player.set_picture({'sharpen': True, 'sharpener': 'Medium'})
            restore, pmp = 'rca' in player.active_shaders, 'pmp' in player.active_shaders
            assert pmp == bool(player.deband_choice.preset), player.deband_status
            assert restore == bool(player.rca_choice.preset), player.artifact_status
            assert query('deband') is False
            report['effects'], off = check_chain(player, effects, settle)
            if off:
                report['effects_off'] = off
            player.compare.click()
            assert query('deband') is False
            assert query('glsl-shaders') == []
            player.compare.click()
            check_chain(player, effects, settle)
            player.close()
            app.processEvents()
            player = None
            # The local-files player (LuxAcris.exe starts this core with --local),
            # with its own isolated settings and viewing history.
            from .local_app import LocalPlayerWindow
            from .local_library import Library
            from . import local_shell
            # Isolated from the shell as from the settings: the test clip never reaches the user's
            # jump list (written at close) or the media flyout (as tests/conftest.py does).
            local_shell.SMTC_ENABLED = local_shell.JUMPLIST_ENABLED = False
            errors.clear()
            responses.clear()
            player = LocalPlayerWindow(str(clip), settings=check_settings(folder, 'local.ini'),
                                       library=Library(Path(folder) / 'library.json'))
            player.backend.error.connect(errors.append)
            player.backend.event.connect(lambda event: responses.update({event['request_id']: event}) if 'request_id' in event else None)
            park_all(player)
            player.show()
            wait(lambda: player.loaded)
            assert os.path.samefile(query('path'), clip)
            # yt-dlp is on for Open URL (addresses), and a local file never goes through it: mpv's
            # ytdl hook fills user-data/mpv/ytdl only once it ran yt-dlp for a file (the backend
            # consumes replies to its json-subprocess-result itself, so the parent is asked).
            assert query('ytdl') is True, 'The local player opens addresses through yt-dlp'
            # Its hook runs the copy both players run (luxacris.ytdlp.chosen, Automatic unless the viewer chose
            # another), named by its path so the hook never searches for another; none found: a path that does not
            # exist.
            hook = (query('script-opts') or {}).get('ytdl_hook-ytdl_path')
            from .ytdlp import chosen
            assert hook == chosen().hook_path, ("The local player's yt-dlp is the chosen copy", hook)
            report['ytdlp'] = hook
            # The yt-dlp key check (RSA, through pycryptodomex) works in the frozen build.
            from .component_updates import pinned_key_self_check
            report['ytdlp_key'] = pinned_key_self_check()
            ran = player.backend.command('get_property', 'user-data/mpv/ytdl')
            wait(lambda: ran in responses)
            assert responses[ran]['error'] == 'property not found', ('yt-dlp ran for a local file', responses[ran])
            assert query('current-vo') == 'gpu-next'
            status = player.audio_status()
            assert len(status) == 2 and all(isinstance(text, str) for text in status), status
            report['local_audio_status'] = status[1]
            player.close()
            app.processEvents()
            player = None
        windows_stayed_off(keeper)
        report['checks'] = ['bundled mpv, no yt-dlp', 'shader asset', 'extension asset', 'guide tabs and clipboard',
                            'GPU playback', 'pause', 'speed', 'seek', 'picture chain', 'instant comparison', 'clean shutdown',
                            'local player', 'windows off the desktop']
        report['ok'] = True
    except Exception as error:
        report['error'] = repr(error)
    finally:
        if player is not None:
            player.close()
            app.processEvents()
        watchdog.finish()
        report.update(keeper.record())
        destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return 0 if report['ok'] else 1
