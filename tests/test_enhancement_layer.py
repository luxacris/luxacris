# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""enhancement_layer: a Dolby Vision profile 7 video's enhancement layer as the player renders it
(measured: docs/plugins/denoise.md, docs/local-player-design.md 11.18)."""
import pytest

from luxacris import enhancement_layer as E


@pytest.mark.parametrize('profile, options, layer', [
    (None, {}, None), (8, {'residual': False}, None), (5, {}, None),
    (7, {'residual': True}, E.COMPOSED),
    (7, {'residual': False}, E.MEL),
    (7, {}, E.UNKNOWN),
    (7, {'residual': False, 'composed_seen': True}, E.COMPOSED),     # the rendered passes win
    (7, {'residual': None, 'composed_seen': True}, E.COMPOSED),
    (7, {'residual': True, 'layer_on': False}, E.OFF),
    (7, {'residual': True, 'layer_on': False, 'composed_seen': True}, E.OFF),
    (7, {'residual': True, 'rpu_applied': False}, E.BASE),
    (7, {'residual': None, 'rpu_applied': False, 'layer_on': False}, E.BASE),
    (7, {'unread': True}, E.UNREAD),                                # a disc whose header could not be read
    (7, {'unread': True, 'rpu_applied': False}, E.BASE),
    (7, {'unread': True, 'layer_on': False}, E.OFF),
    (7, {'unread': True, 'composed_seen': True}, E.COMPOSED),
])
def test_state(profile, options, layer):
    assert E.state(profile, **options) == layer


def test_only_an_added_or_unidentified_layer_has_a_reason():
    assert E.reason(E.COMPOSED) == 'Dolby Vision enhancement layer (FEL)'
    assert E.reason(E.UNKNOWN) == 'Dolby Vision profile 7 (enhancement layer not identified)'
    assert E.reason(E.UNREAD) == "Dolby Vision not identified (the disc's header could not be read)"
    assert [E.reason(layer) for layer in (None, E.MEL, E.OFF, E.BASE)] == [''] * 4


def test_the_residual_pass_in_the_rendered_passes():
    # libplacebo merges the residual's pass into the colour decoding pass (as rendered for the FEL span)
    assert E.composed_in(['color decoding, reshaping, ortho (horiz) upscaling (spline36), ortho (horiz) upscaling '
                          '(spline36), ortho (horiz) upscaling (spline36), enhancement layer',
                          'spline tone map (4000 -> 203)'])
    assert not E.composed_in(['color decoding, reshaping'])
    assert not E.composed_in(None) and not E.composed_in([None, ''])


def test_the_player_reads_the_layer_from_the_file_the_options_and_the_passes(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    from luxacris.media_colour import Colour, DolbyVision
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    try:
        display = window.display
        window.dv_profile = 7
        assert display.enhancement_layer() == E.UNKNOWN          # no record read: not identified
        display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(7, 6, el=True, compatibility=6,
                                                                    in_stream=True, residual=False)))
        assert display.enhancement_layer() == E.MEL
        assert not display.passes_seen(['color decoding, reshaping'])
        assert display.passes_seen(['color decoding, reshaping, enhancement layer'])
        assert not display.passes_seen(['color decoding, reshaping, enhancement layer'])   # once
        assert display.enhancement_layer() == E.COMPOSED
        display.setup = display.setup.__class__(enhancement_layer=False)
        assert display.enhancement_layer() == E.OFF
        display.setup = display.setup.__class__(dolby_vision=False)
        assert display.enhancement_layer() == E.BASE
        window.dv_profile = 8                                    # the record is another track's
        assert display.enhancement_layer() is None
        # The rendered passes re-decide only what they change: with the RPU saying FEL already, the
        # hook check and the overlay go on with the same reply (_layer_passes is False).
        window.dv_profile, display.setup, display.el_composed = 7, display.setup.__class__(), False
        added = ['color decoding, reshaping, enhancement layer']
        display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(7, 6, el=True, in_stream=True, residual=True)))
        assert window._layer_passes(added) is False and display.enhancement_layer() == E.COMPOSED
        display.el_composed = False
        display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(7, 6, el=True, in_stream=True, residual=False)))
        assert window._layer_passes(added) is True and display.enhancement_layer() == E.COMPOSED
        assert window._layer_passes(added) is False
    finally:
        window.close()


def test_a_discs_separate_layer_and_a_composed_frame_name_profile_7(tmp_path, monkeypatch):
    """A UHD Blu-ray's layout (the enhancement layer and RPU on a stream of their own): mpv names no
    profile in track-list and video-params say bt.2020-ncl, yet the RPU is applied and a FEL composed
    (measured). The header's separate record, or a rendered frame with the layer added
    (a file whose header could not be read), makes it profile 7 with the RPU applied."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    from luxacris.media_colour import Colour, DolbyVision
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    try:
        display = window.display
        window.dv_profile, window.loaded = None, True
        window.media_tracks = [{'type': 'video', 'id': 1, 'selected': True, 'codec': 'hevc'}]
        window.video_params = {'gamma': 'pq', 'colormatrix': 'bt.2020-ncl', 'primaries': 'bt.2020'}
        assert display.dolby_vision_profile() is None and display.rpu() is None
        display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(7, 6, el=True, compatibility=6,
                                                                    in_stream=True, residual=True,
                                                                    separate=True)))
        assert display.separate_layer() and display.dolby_vision_profile() == 7
        assert display.rpu() == 'applied' and display.enhancement_layer() == E.COMPOSED
        assert display.video_track()['dolby-vision-profile'] == 7
        assert 'dolby-vision-profile' not in window.media_tracks[0]           # the track-list entry kept
        assert window._source().dolby_vision_profile == 7                    # Deband Auto's profile 7 rule
        display.setup = display.setup.__class__(dolby_vision=False)
        assert display.rpu() == 'off' and display.enhancement_layer() == E.BASE
        # No header read: the rendered layer says it.
        display.setup, display.expected = display.setup.__class__(), None
        assert display.dolby_vision_profile() is None
        assert display.passes_seen(['color decoding, reshaping, enhancement layer'])
        assert display.dolby_vision_profile() == 7 and display.rpu() == 'applied'
        assert display.enhancement_layer() == E.COMPOSED
    finally:
        window.close()


def _window(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from luxacris.app import PlayerWindow
    from luxacris.backend import MpvBackend
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(MpvBackend, 'start', lambda *_: None)
    window = PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    notes = []
    monkeypatch.setattr(window, '_player_note', notes.append)
    return window, notes


def test_a_disc_whose_header_does_not_read_is_not_identified_and_said(tmp_path, monkeypatch):
    """A disc's header read (its title's clip) counts whenever it comes, past PROBE_LATE; one that does
    not read at all is said in the Playback log, and an HEVC PQ picture then counts as a layer not
    identified: Restore, Deband and Double stay off with the reason."""
    from concurrent.futures import Future
    from PySide6.QtTest import QTest
    from luxacris import doubler, pmp_deband, rca
    from luxacris.media_colour import Colour, DolbyVision
    window, notes = _window(tmp_path, monkeypatch)
    try:
        display = window.display
        window.loaded = True
        window.media_tracks = [{'type': 'video', 'id': 1, 'selected': True, 'codec': 'hevc'}]
        params = {'gamma': 'pq', 'colormatrix': 'bt.2020-ncl', 'primaries': 'bt.2020', 'pixelformat': 'yuv420p10',
                  'w': 3840, 'h': 2160, 'chroma-location': 'left'}
        window.video_params = params
        display.expect(None)
        assert display.enhancement_layer() is None                 # nothing said yet: no layer
        failed = Future()
        failed.disc = True
        failed.set_result(None)
        window._colour_late(failed, window._open_count, None)
        assert display.header_unread and display.enhancement_layer() == E.UNREAD
        assert [n for n in notes if "header could not be read" in n], notes
        for module in (rca, pmp_deband, doubler):
            fmt = module.video_format(params, display.enhancement_layer())
            assert not fmt.supported and fmt.reason == E.UNREAD_REASON, (module, fmt)
        window.media_tracks[0]['codec'] = 'h264'
        assert display.enhancement_layer() is None                 # an AVC disc carries no profile 7
        window.media_tracks[0]['codec'] = 'hevc'
        display.setup = display.setup.__class__(dolby_vision=False)
        assert display.enhancement_layer() == E.BASE               # the RPU off: the base layer is all
        display.setup = display.setup.__class__()
        # A late header (after PROBE_LATE) of a disc still counts, and replaces the unread state.
        late = Future()
        late.disc = True
        window._colour_late(late, window._open_count, None)
        QTest.qWait(60)
        late.set_result(Colour('hevc', 16, 9, 'bitstream', DolbyVision(7, 6, el=True, compatibility=6,
                                                                       in_stream=True, residual=False,
                                                                       separate=True)))
        window.PROBE_LATE = 0.0
        for _ in range(50):
            QTest.qWait(20)
            if display.expected is not None:
                break
        assert not display.header_unread and display.enhancement_layer() == E.MEL
        # A file's late read keeps its deadline.
        display.expect(None)
        stale = Future()
        stale.set_result(Colour('hevc', 16, 9, 'bitstream', None))
        window._colour_late(stale, window._open_count, 0.0)
        assert display.expected is None and not display.header_unread
    finally:
        window.close()


def test_restore_deband_and_double_off_for_the_layer_are_said_once_per_file(tmp_path, monkeypatch):
    window, notes = _window(tmp_path, monkeypatch)
    try:
        window.artifacts.setChecked(True)
        window.deband.setChecked(True)
        monkeypatch.setattr(window, '_doubler_chosen', lambda: True)
        notes.clear()
        window._layer_notes(E.COMPOSED)
        window._layer_notes(E.COMPOSED)
        window._layer_notes(E.MEL)
        assert notes == [f'{name} off: {E.FEL_REASON}' for name in ('Restore', 'Deband', 'Double')]
        window._layer_notes(E.UNKNOWN)                              # another reason is said
        assert notes[3:] == [f'{name} off: {E.UNKNOWN_REASON}' for name in ('Restore', 'Deband', 'Double')]
        window._event({'event': 'start-file'})                     # the next file says it again
        notes.clear()
        window.deband.setChecked(False)
        window._layer_notes(E.UNKNOWN)
        assert notes == [f'{name} off: {E.UNKNOWN_REASON}' for name in ('Restore', 'Double')]
    finally:
        window.close()


def test_denoise_off_for_the_layer_is_said_where_its_form_after_the_layer_cannot_run(tmp_path, monkeypatch):
    """Denoise, chosen, is named in the Playback log where the layer keeps it off (a layer not identified, or a
    full layer on a picture its form after the layer does not take), never where that form runs."""
    from luxacris import denoise as dnz
    window, notes = _window(tmp_path, monkeypatch)
    params = {'gamma': 'pq', 'primaries': 'bt.2020', 'pixelformat': 'yuv420p10', 'w': 3840, 'h': 2160,
              'chroma-location': 'uhd'}
    try:
        window.denoise.setChecked(True)
        notes.clear()
        window._layer_notes(E.COMPOSED, dnz.video_format(params, E.COMPOSED))     # its form after the layer runs
        assert not any(n.startswith('Denoise off') for n in notes), notes
        window._layer_notes(E.UNKNOWN, dnz.video_format(params, E.UNKNOWN))
        window._layer_notes(E.UNKNOWN, dnz.video_format(params, E.UNKNOWN))     # once per file
        assert [n for n in notes if n.startswith('Denoise')] == [f'Denoise off: {E.UNKNOWN_REASON}']
        window._event({'event': 'start-file'})
        notes.clear()
        sampled_422 = {**params, 'pixelformat': 'yuv422p10'}     # 4:2:2: its form after the layer does not take it
        window._layer_notes(E.COMPOSED, dnz.video_format(sampled_422, E.COMPOSED))
        assert [n for n in notes if n.startswith('Denoise')] == [f'Denoise off: {E.FEL_REASON}']
        window._event({'event': 'start-file'})
        notes.clear()
        window.denoise.setChecked(False)                                        # not chosen: nothing said
        window._layer_notes(E.UNKNOWN, dnz.video_format(params, E.UNKNOWN))
        assert not any(n.startswith('Denoise') for n in notes), notes
    finally:
        window.close()


def test_the_stats_name_a_discs_profile_7(tmp_path, monkeypatch):
    from luxacris.media_colour import Colour, DolbyVision
    window, _ = _window(tmp_path, monkeypatch)
    try:
        window.loaded, window.dv_profile = True, None
        window.media_tracks = [{'type': 'video', 'id': 1, 'selected': True, 'codec': 'hevc'}]
        window.video_params = {'gamma': 'pq', 'colormatrix': 'bt.2020-ncl', 'pixelformat': 'yuv420p10',
                               'w': 3840, 'h': 2160}
        window.display.expect(Colour('hevc', 16, 9, 'bitstream', DolbyVision(7, 6, el=True, in_stream=True,
                                                                            residual=True, separate=True)))
        window._show_stats()
        assert 'Dolby Vision profile 7' in window.stats.text()
    finally:
        window.close()
