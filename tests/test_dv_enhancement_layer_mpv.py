# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Chroma and Denoise on Dolby Vision profile 7 in a real mpv.
Run with LUXACRIS_INTEGRATION=1 on Windows, under scripts/locked_run.py and fgwatch (0 foreground changes).

The Local Player, off-screen and muted, opens spans of two of your own UHD Blu-ray videos: one (profile 7
MEL: its enhancement layer is attached but never added) and another (profile 7 FEL: libplacebo adds
the residual after the plane shaders). With the MEL title both run, as on profile 8; with the FEL
title Chroma runs on the base layer and says so (its passes before libplacebo's `enhancement
layer` pass), and Denoise runs on the picture after the layer is
added (its passes after that pass), until "Enhancement layer" is switched off, when both run on the
planes. The rendered passes (vo-passes) confirm what the file's first RPU
predicted. Measurements behind it: docs/plugins/denoise.md and docs/local-player-design.md 11.18."""
import time

import pytest
from PySide6.QtCore import QSettings

from conftest import styled_app
from luxacris import chroma as BC, denoise as DN, enhancement_layer as EL
from luxacris.app import SHADER_NAMES
import media
from test_display_output_mpv import pytestmark  # noqa: F401
from test_local_integration import Player

# Spans of your own videos of the two kinds (kept outside the repository, tests/media.py): MEL and FEL.
SPANS = {'mel': 'dolby-vision-7-mel', 'fel': 'dolby-vision-7-fel'}


@pytest.fixture
def open_title(tmp_path):
    """open(fid) -> (player, window): the Local Player with Chroma (the default) and Denoise
    chosen, the title's span open and paused on its first frames."""
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', True)          # Chroma is the chroma upscaler under Rescale
    settings.sync()
    players = []

    def start(fid):
        path, at = media.span(SPANS[fid])
        player = Player(styled_app(), tmp_path, '')
        players.append(player)
        window = player.window
        window.change_rescale('chroma', 'chroma')
        window.set_picture({'denoise': True})
        window.open_path(path)
        player.loaded(path)
        player.wait(lambda: (window.video_params or {}).get('colormatrix') == 'dolbyvision', 20)
        window.backend.command('set_property', 'pause', True)
        return player, window
    try:
        yield start
    finally:
        for player in players:
            player.close()


def rendered(player, settle=1.5):
    """The pass descriptions of a frame rendered after `settle` seconds (vo-passes, fresh or redraw)."""
    deadline = time.monotonic() + settle
    player.wait(lambda: time.monotonic() > deadline, settle + 5)
    player.window.backend.command('frame-step')     # a new frame since the last change
    deadline = time.monotonic() + 0.8
    player.wait(lambda: time.monotonic() > deadline, 5)
    data = player.query('vo-passes') or {}
    return [p.get('desc') or '' for key in ('fresh', 'redraw') for p in data.get(key) or []]


def ran(passes, kind):
    return any(SHADER_NAMES[kind].search(name) for name in passes)


def test_a_minimal_enhancement_layer_lets_chroma_and_denoise_run(open_title):
    player, window = open_title('mel')
    assert window.display.expected.dolby_vision.residual is False       # the first RPU: MEL
    player.wait(lambda: {'chroma', 'denoise'} <= set(window.active_shaders), 20)
    assert window.display.enhancement_layer() == EL.MEL
    passes = rendered(player)
    assert not EL.composed_in(passes), passes
    assert any('reshaping' in name for name in passes), passes         # the RPU is applied
    assert ran(passes, 'chroma') and ran(passes, 'denoise'), passes
    assert window.chroma_off == '' and 'Dolby Vision' not in window.denoise_status
    assert not player.errors, player.errors


def after_layer(passes, kind='denoise'):
    """kind's passes (Denoise's; Restore's and Deband's at the stage after the layer, libplacebo-0019) all come
    after libplacebo's pass that adds the enhancement layer."""
    first = next(i for i, name in enumerate(passes) if 'enhancement layer' in name)
    ours = [i for i, name in enumerate(passes) if SHADER_NAMES[kind].search(name)]
    return bool(ours) and min(ours) > first


def before_layer(passes):
    """Chroma's passes all come before libplacebo's pass that adds the enhancement layer: they
    work on the base layer's planes (each frame listed, fresh and redraw, adds it after them)."""
    layer = [i for i, name in enumerate(passes) if 'enhancement layer' in name]
    ours = [i for i, name in enumerate(passes) if SHADER_NAMES['chroma'].search(name)]
    return bool(ours) and bool(layer) and ours[0] < layer[0] and all(any(j > i for j in layer) for i in ours)


def on_base_layer(window):
    return window.chroma_base_layer and any(
        line.startswith('Chroma upscaling:') and line.endswith(f'· Chroma · {BC.BASE_LAYER}')
        for line in window.processing_lines())


def test_a_full_enhancement_layer_runs_chroma_on_the_base_layer_and_denoise_after_it(open_title):
    player, window = open_title('fel')
    assert window.display.expected.dolby_vision.residual is True        # the first RPU: FEL
    assert window.display.enhancement_layer() == EL.COMPOSED
    player.wait(lambda: {'chroma', 'denoise'} <= set(window.active_shaders), 60)
    passes = rendered(player)
    assert EL.composed_in(passes), passes                               # libplacebo adds it
    assert before_layer(passes) and after_layer(passes), passes
    assert window.chroma_off == '' and on_base_layer(window), window.processing_lines()
    assert f' · {DN.AFTER_LAYER} · ' in window.denoise_status, window.denoise_status
    # "Enhancement layer" off: mpv drops it, nothing is added after them, both run
    window.set_display_setup(enhancement_layer=False)
    player.wait(lambda: {'chroma', 'denoise'} <= set(window.active_shaders), 60)
    assert window.display.enhancement_layer() == EL.OFF
    passes = rendered(player)
    assert not EL.composed_in(passes), passes
    assert ran(passes, 'chroma') and ran(passes, 'denoise'), passes
    assert DN.AFTER_LAYER not in window.denoise_status, window.denoise_status
    assert window.chroma_off == '' and not on_base_layer(window)
    window.set_display_setup(enhancement_layer=True)
    player.wait(lambda: on_base_layer(window) and DN.AFTER_LAYER in window.denoise_status, 60)
    player.wait(lambda: {'chroma', 'denoise'} <= set(window.active_shaders), 60)
    passes = rendered(player)
    assert before_layer(passes) and after_layer(passes), passes
    assert not player.errors, player.errors
