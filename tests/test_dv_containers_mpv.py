# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Dolby Vision profile 7 in every container the player opens.
Run with LUXACRIS_INTEGRATION=1 on Windows, under scripts/locked_run.py and fgwatch (0 foreground changes).

Spans of two of your own UHD Blu-ray videos (kept outside the repository, tests/media.py: one with a minimal
enhancement layer, one with a full one) are remuxed into each layout by scripts/dv_remux.py: Matroska as
given, MPEG-TS and M2TS with one stream (the layer and the RPU inside the base layer's, as a remux
writes them), M2TS with the disc's two streams (base layer on 0x1011, the layer and its RPU on 0x1015), a
Blu-ray folder around that clip (bd://), and MP4; and that folder as a UDF disc image. The
Local Player, off-screen and muted, opens each with Restore, Deband,
Chroma and Denoise chosen. The file's header (media_colour) must name the layer before the first
frame, and the rendered passes (vo-passes) must agree: with the full layer (FEL) added, Restore and
Deband run after the layer where this mpv has the stage there and renders with Vulkan (else they are off with
the reason), Chroma runs on the base layer and Denoise after the layer;
with the minimal one (MEL) all four run on the planes. What mpv itself does in each layout was measured
with the same files: docs/local-player-design.md 11.18, "Dolby Vision enhancement layer"."""
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

import media
from conftest import styled_app
from luxacris import denoise as DN, enhancement_layer as EL, pixel_formats as PF
from test_display_output_mpv import pytestmark  # noqa: F401
from test_dv_enhancement_layer_mpv import SPANS, after_layer, before_layer, on_base_layer, ran, rendered
from test_local_integration import Player

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / 'scripts'))      # after tests/: scripts/ has a golden_frames.py of its own
import dv_remux  # noqa: E402

TITLES = {'mel': False, 'fel': True}                # the title's layer: full (FEL) or minimal (MEL)
LAYOUTS = ('single.ts', 'single.m2ts', 'dual.m2ts', 'dual-dovi.m2ts', 'disc', 'single.mp4')


@pytest.fixture(scope='module')
def remuxes(tmp_path_factory):
    """{(title, layout): path}: each title's span in every layout."""
    from disc_fixtures import write_bdmv
    out = tmp_path_factory.mktemp('dv-containers')
    made = {}
    for title in TITLES:
        segment = Path(media.span(SPANS[title])[0])
        files = dv_remux.make(segment, out / title)
        made.update({(title, name): str(path) for name, path in files.items()})
        disc = write_bdmv(out / f'{title}-disc', {800: [('00001', 0, 3)]}, name=title,
                          streams={'00001': (files['dual.m2ts'].read_bytes(), 3)})
        made[(title, 'disc')] = str(disc)
    return made


@pytest.fixture(scope='module')
def images(remuxes, tmp_path_factory):
    """{title: path}: each title's Blu-ray folder as a UDF 2.50 disc image (skips without IMAPI2FS)."""
    from disc_fixtures import bluray_iso
    out = tmp_path_factory.mktemp('dv-images')
    return {title: str(bluray_iso(remuxes[(title, 'disc')], out / f'{title}.iso')) for title in TITLES}


@pytest.fixture
def player(tmp_path, monkeypatch):
    from luxacris import local_disc
    monkeypatch.setattr(local_disc, 'MIN_TITLE_SECONDS', 1)     # the 3 s title is the disc's main title
    settings = QSettings(str(tmp_path / 'local.ini'), QSettings.Format.IniFormat)
    settings.setValue('rescale', True)          # Chroma is the chroma upscaler under Rescale
    settings.sync()
    player = Player(styled_app(), tmp_path, '')
    yield player
    player.close()


def identified(player, title, path, separate):
    """Open `path` with Restore, Deband, Chroma and Denoise chosen: the header names the layer before
    the first frame and the rendered passes agree (the module's docstring)."""
    window = player.window
    fel = TITLES[title]
    window.change_rescale('chroma', 'chroma')
    window.set_picture({'denoise': True, 'artifacts': True, 'restorer': 'Restore · detail-preserving',
                        'deband': True, 'debander': 'Deband · detail-preserving'})
    window.open_path(path)
    player.wait(lambda: window.loaded and (window.video_params or {}).get('gamma') == 'pq', 30)
    window.backend.command('set_property', 'pause', True)
    player.wait(lambda: window.display.dolby_vision_profile() == 7, 20)     # track-list, or the header
    dolby_vision = window.display.expected.dolby_vision            # the header, before the first frame
    assert (dolby_vision.profile, dolby_vision.residual) == (7, fel), dolby_vision
    assert dolby_vision.separate == separate
    assert window.display.rpu() == 'applied'
    if fel:
        assert window.display.enhancement_layer() == EL.COMPOSED
        stage = window._after_layer_stage()
        if stage == 'run':      # Restore and Deband after the layer (libplacebo-0019, Vulkan)
            player.wait(lambda: {'chroma', 'denoise', 'rca', 'pmp'} <= set(window.active_shaders), 90)
            passes = rendered(player)
            assert EL.composed_in(passes), passes
            assert after_layer(passes, 'rca') and after_layer(passes, 'pmp'), passes
            assert PF.EL_AFTER in window.artifact_status and PF.EL_AFTER in window.deband_status
        else:
            player.wait(lambda: {'chroma', 'denoise'} <= set(window.active_shaders), 60)
            passes = rendered(player)
            assert EL.composed_in(passes), passes
            assert not ran(passes, 'rca') and not ran(passes, 'pmp'), passes
            why = PF.EL_FEL_D3D11_REASON if stage == 'd3d11' else EL.FEL_REASON
            assert window.artifact_status == f'Artifact removal off · {why}'
            assert window.deband_status == f'Debanding off · {why}'
        assert before_layer(passes) and after_layer(passes), passes
        assert window.chroma_off == '' and on_base_layer(window), window.processing_lines()
        assert f' · {DN.AFTER_LAYER} · ' in window.denoise_status, window.denoise_status
    else:
        assert window.display.enhancement_layer() == EL.MEL
        player.wait(lambda: {'chroma', 'denoise', 'rca', 'pmp'} <= set(window.active_shaders), 90)
        passes = rendered(player)
        assert not EL.composed_in(passes), passes
        assert all(ran(passes, kind) for kind in ('rca', 'pmp', 'chroma', 'denoise')), passes
        assert window.artifact_status.startswith('Restore') and 'Dolby Vision' not in window.deband_status
        assert DN.AFTER_LAYER not in window.denoise_status and window.chroma_off == ''
    assert not player.errors, player.errors


@pytest.mark.parametrize('layout', LAYOUTS)
@pytest.mark.parametrize('title', TITLES)
def test_the_enhancement_layer_is_identified_in_every_container(remuxes, player, title, layout):
    identified(player, title, remuxes[(title, layout)], layout in ('dual.m2ts', 'dual-dovi.m2ts', 'disc'))


@pytest.mark.parametrize('title', TITLES)
def test_a_disc_image_is_read_through_its_file_system(images, player, title):
    """The image's main title's first clip is read inside it (luxacris.udf), as a folder's is."""
    identified(player, title, images[title], True)


@pytest.mark.parametrize('title', TITLES)
def test_double_runs_unless_a_full_enhancement_layer_is_added(remuxes, player, title):
    """Double (Rescale's default, at a crop shown about 2.5x) on profile 7: it runs with a minimal
    layer and with "Enhancement layer" off; with a full layer added after its LUMA hook it is off with
    the FEL reason, and Upscale enlarges."""
    window = player.window
    fel = TITLES[title]
    window.open_path(remuxes[(title, 'single.ts')])
    player.wait(lambda: window.loaded and window.display.dolby_vision_profile() == 7
                and window.scale_state is not None, 30)
    window.backend.command('set_property', 'pause', True)
    w, h = window.scale_state.shown
    cw, ch = int(w / 2.5) // 2 * 2, int(h / 2.5) // 2 * 2
    window.backend.set('video-crop', f'{cw}x{ch}+0+0')
    player.wait(lambda: window.scale_state.source == (cw, ch), 20)

    def doubling():
        return ran(rendered(player, 0.5), 'double')
    if fel:
        player.wait(lambda: window.doubler_off == f'off · {EL.FEL_REASON}', 30)
        assert not doubling() and 'upscale' in window.active_shaders
        window.set_display_setup(enhancement_layer=False)
        player.wait(lambda: window.display.enhancement_layer() == EL.OFF, 20)
    player.wait(lambda: 'double' in window.active_shaders, 120)
    player.wait(doubling, 120)
    assert window.doubler_off == '' and not EL.composed_in(rendered(player))
    assert not player.errors, player.errors
