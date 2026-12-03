# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Which effect a GPU shader failure turns off (PlayerWindow._diagnostic).

libplacebo repeats a failure for frames already queued, names a shader by its
pass or texture, and sometimes names none. Only the generated shader that is
actually running and at fault may fall back; the others keep working."""
from pathlib import Path

import pytest

from conftest import use_your_shaders

UNNAMED = "[vo/gpu-next/libplacebo] shader compilation failed"


@pytest.fixture
def player(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'player.ini'), QSettings.Format.IniFormat))
    props = {}
    monkeypatch.setattr(window.backend, 'set', lambda key, value: props.__setitem__(key, value))
    window.shaders = lambda: [Path(s).name.split('-')[0] for s in props['glsl-shaders']]
    # Rescale loads Double and Upscale too (their failures: tests/test_doubler_player.py, test_upscale.py);
    # with no window size yet, blame that may fall on a scaler waits for it (each gates itself). Spline36
    # in place of Chroma, the default (its failures: tests/test_chroma.py)
    window.change_rescale('chroma', 'spline36')
    window.set_picture({'artifacts': True, 'restorer': 'Restore · compressed video'})
    window.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'}
    window._video_format_changed()
    try:
        yield window
    finally:
        window.close()


def show(window, w, h):
    window.osd_dimensions = {'w': w, 'h': h, 'ml': 0, 'mr': 0, 'mt': 0, 'mb': 0}
    window._scaling_changed()


def failed(window):
    return {name for name in ('deband', 'rca', 'downscale', 'dither') if getattr(window, f'{name}_failed')}


def test_a_named_failure_repeated_drops_only_its_shader(player):
    assert player.shaders() == ['rca', 'pmp', 'double', 'upscale', 'downscale']
    for layer in range(10):     # every RCA pass, and frames already queued, report it
        player._diagnostic(f"[vo/gpu-next/libplacebo] Failed executing hook RCA Y L{layer}")
    assert failed(player) == {'rca'} and player.shaders() == ['pmp', 'double', 'upscale', 'downscale']
    # Unnamed echoes of the same failure right after it change nothing either.
    player._diagnostic(UNNAMED)
    assert failed(player) == {'rca'}


def test_an_unnamed_failure_is_blamed_only_on_a_running_shader(player):
    player._diagnostic(UNNAMED)     # RCA, the largest shader, first
    assert failed(player) == {'rca'} and player.shaders() == ['pmp', 'double', 'upscale', 'downscale']
    player._fallback_at = 0     # later, a new unnamed failure: Double comes before PMP, so blame waits
    player._diagnostic(UNNAMED)     # for the picture size (which scalers ran is not known before it)
    assert failed(player) == {'rca'} and player._held_failure == UNNAMED
    show(player, 1920, 1080)        # 1:1: Double did not run, PMP is next
    assert failed(player) == {'deband', 'rca'} and player.shaders() == ['double', 'upscale', 'downscale']
    assert player._held_failure is None


PARSE = ("[vo/gpu-next/libplacebo] Custom buffer exceeds GPU limitations!\n"
         "[vo/gpu-next/libplacebo] Failed to parse user shader:\n"
         "[vo/gpu-next/libplacebo] [  1] //!BUFFER DBL_FA\n"
         "[vo/gpu-next/libplacebo] [  2] //!VAR uvec4 FA[66355200]\n"
         "[vo/gpu-next/libplacebo] [  5] //!DESC DBL L0\n"
         "[vo/gpu-next/libplacebo]   Backtrace:")


def test_a_parse_failure_blames_double_at_any_size(player):
    # glsl-shaders is read whatever the window size: Double is a suspect even where it does not double.
    # libplacebo prints the shader's source after the failure (as mpv's bundled build logs it): its names
    # say whose it is, Restore loaded before it notwithstanding
    show(player, 1920, 1080)
    player._diagnostic(PARSE)
    assert player.doubler_failed and failed(player) == set() and 'double' not in player.shaders()
    assert player.picture_values()['rescale'] == 'On · Not needed (1:1)'
    # a parse failure whose source names none of ours: the first loaded, at any size
    player._fallback_at = 0
    player.set_picture({'artifacts': False})
    player.doubler_failed = False
    player.apply_picture()
    assert player.shaders() == ['pmp', 'double', 'upscale', 'downscale']
    player._diagnostic("[vo/gpu-next/libplacebo] Failed to parse user shader:\n[vo/gpu-next/libplacebo] [  1] //!HOOK MAIN")
    assert not player.doubler_failed        # more of its source may follow in the next read
    player._parse_timer.timeout.emit()
    assert player.doubler_failed and failed(player) == set()


@pytest.mark.parametrize('split', [2, 3, 4, 5])
def test_a_parse_failure_split_across_reads_is_still_blamed_on_its_shader(player, split):
    # mpv's output arrives in pipe reads: one may end right after the failure, or inside its source lines.
    # The failure waits for them (not Restore, the first loaded); the line after them, or a short timer, ends it
    show(player, 1920, 1080)
    lines = PARSE.splitlines()
    player._diagnostic("\n".join(lines[:split]))
    assert not player.doubler_failed and failed(player) == set()
    assert player._parse_timer.isActive() and player._parse_timer.interval() <= 500
    player._diagnostic("\n".join(lines[split:]))        # ends with Backtrace: blamed now
    assert player.doubler_failed and failed(player) == set() and 'double' not in player.shaders()
    assert not player._parse_timer.isActive() and player._parse_log is None


def test_a_parse_failure_with_nothing_after_its_source_is_blamed_when_the_timer_ends(player):
    show(player, 1920, 1080)
    player._diagnostic("\n".join(PARSE.splitlines()[1:3]))
    player._diagnostic(PARSE.splitlines()[3])
    assert not player.doubler_failed and player._parse_timer.isActive()
    player._parse_timer.timeout.emit()
    assert player.doubler_failed and failed(player) == set() and player._parse_log is None


def flags(window):
    return {name for name in ('deband', 'rca', 'downscale', 'dither', 'doubler', 'upscale', 'denoise', 'sharpen')
            if getattr(window, f'{name}_failed', False)}


def test_a_parse_failure_still_waiting_is_dropped_with_its_file(player):
    # the old file is gone: neither it nor the next one is blamed
    show(player, 1920, 1080)
    player._diagnostic("\n".join(PARSE.splitlines()[:3]))
    assert player._parse_timer.isActive() and flags(player) == set()
    player._event({'event': 'start-file'})
    assert not player._parse_timer.isActive() and player._parse_log is None
    player._parse_timer.timeout.emit()      # had it fired anyway
    player._diagnostic(PARSE.splitlines()[-1])      # the rest of the old file's message
    assert flags(player) == set()


def test_a_parse_failure_still_waiting_ends_with_the_window(player):
    show(player, 1920, 1080)
    player._diagnostic("\n".join(PARSE.splitlines()[:3]))
    player.close()
    assert not player._parse_timer.isActive() and player._parse_log is None
    player._parse_timer.timeout.emit()
    assert flags(player) == set()


def test_unsupported_video_never_blames_pmp(player):
    # 4:4:4: neither PMP, RCA nor Double runs (Upscale does), so an unnamed failure is the downscaler's.
    player.video_params = {'w': 1920, 'h': 1080, 'pixelformat': 'yuv444p', 'gamma': 'bt.1886'}
    player._video_format_changed()
    assert player.shaders() == ['upscale', 'downscale']
    player._diagnostic(UNNAMED)     # no size yet: Upscale or Downscale; blame waits for the size
    assert failed(player) == set() and player._held_failure == UNNAMED
    show(player, 960, 540)          # shrunk: the downscaler's
    assert failed(player) == {'downscale'} and player.shaders() == ['upscale']
    assert 'failed on this GPU' not in player.deband_status


def test_texture_names_identify_the_downscaler(player):
    player._diagnostic("[vo/gpu-next/libplacebo] Failed creating shader: texture LUXACRIS_X2")
    assert failed(player) == {'downscale'} and player.shaders() == ['rca', 'pmp', 'double', 'upscale']


def test_a_failure_of_a_switched_off_shader_is_ignored(player):
    # RCA's first compile can take 30 s; its error may arrive after it was turned off.
    player.set_picture({'artifacts': False})
    player._diagnostic("[vo/gpu-next/libplacebo] Failed executing hook RCA Y L0")
    assert failed(player) == set() and player.shaders() == ['pmp', 'double', 'upscale', 'downscale']


def test_an_unnamed_failure_with_custom_shaders_running_blames_no_shader(player, tmp_path):
    # A custom shader could be its cause: none of ours is turned off, nor is the custom shader.
    custom = tmp_path / 'mine.glsl'
    custom.write_text('//!HOOK MAIN\n')
    use_your_shaders(player, custom)
    player._diagnostic("[vo/gpu-next/libplacebo] Failed parsing user shader")
    player._parse_timer.timeout.emit()      # no source lines follow: blamed now
    assert player._parse_log is None
    assert failed(player) == set() and player.shaders() == ['rca', 'pmp', 'yours', 'double', 'upscale', 'downscale']
    assert [s.entry.path for s in player.your_shaders.running()] == [str(custom)]


def test_a_user_shader_named_like_ours_is_never_taken_for_it(player, tmp_path):
    # Ours by stage, not by file name: with Restore off, a user's rca-*.glsl is not Restore,
    # so neither its hook nor its errors are Restore's.
    custom = tmp_path / 'rca-mine.glsl'
    custom.write_text('//!HOOK MAIN\n')
    use_your_shaders(player, custom, apply=False)
    player.set_picture({'artifacts': False})
    # mpv gets a copy of it named by its text (yours-<hash>.glsl), never the user's own file name
    assert player.shaders() == ['pmp', 'yours', 'double', 'upscale', 'downscale']
    assert 'rca' not in player.active_shaders and 'rca' not in player._hook_paths
    assert player._hook_paths['pmp'].endswith('.glsl') and 'rca-mine' not in player._hook_paths['pmp']
    player._diagnostic("[vo/gpu-next/libplacebo] Failed executing hook RCA Y L0")
    assert failed(player) == set() and player.shaders() == ['pmp', 'yours', 'double', 'upscale', 'downscale']
    # with Restore on, the hook watched is Restore's own shader, not the user's
    player.set_picture({'artifacts': True, 'restorer': 'Restore · compressed video'})
    assert 'rca' in player.active_shaders and player._hook_paths.get('rca', '') != str(custom)


def test_an_unnamed_failure_is_blamed_on_dither_last(player):
    """Dither's error diffusion is last in the chain, small and stable: an unnamed failure falls on
    it only when none of the others runs (on Sharpen, before it, while Sharpen runs)."""
    player.set_picture({'artifacts': False, 'deband': False, 'rescale': False, 'sharpen': True,
                        'sharpener': 'Medium'})
    player.dither.setCurrentText('Error diffusion')
    player.apply_picture()
    show(player, 1920, 1080)
    assert player.active_shaders == {'sharpen', 'dither'}, player.active_shaders
    player._diagnostic(UNNAMED)
    assert player.sharpen_failed and not player.dither_failed
    player._fallback_at = 0
    player._diagnostic(UNNAMED)
    assert player.dither_failed and 'dither' not in player.active_shaders
