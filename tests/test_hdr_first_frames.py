# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The first frames of a video whose kind differs from the last one's, and Dolby Vision whose
RPU is not applied (design 11.21; routine: a fake mpv, header bytes written here).

mpv 0.41 says nothing about a video's transfer before its first frame is decoded (measured:
track-list has no colour fields), so the player reads the file's header itself
(media_colour) and sends the new kind's settings right after loadfile. Real mpv:
tests/test_hdr_first_frames_mpv.py.
"""
import threading
import time

from PySide6.QtTest import QTest

from luxacris import local_tone, media_colour
from luxacris.display_menu import dolby_vision_value
from luxacris.media_colour import Colour
from test_local_player import make_window, load, media, no_display_probe, qapp  # noqa: F401
from test_media_colour import BASE_FRAME, RPU_FRAME, avc_sps, avcc, dovi, hevc_sps, hvcc, mkv
from test_sdr_to_hdr import HDR, PQ_VIDEO, SDR_VIDEO, hdr_window, params, sdr_sets

HLG_VIDEO = {**PQ_VIDEO, 'gamma': 'hlg'}
DV_FRAMES = {**PQ_VIDEO, 'colormatrix': 'dolbyvision'}     # mpv maps a frame's RPU to PQ BT.2020


def hevc_file(folder, name, colour, dv=None, frame=RPU_FRAME):
    path = folder / name
    path.write_bytes(mkv([('V_MPEGH/ISO/HEVC', hvcc(hevc_sps(colour)), 1, 1, dv, None)], frame=frame))
    return path


def dv_track(profile=8, codec='hevc'):
    return [{'type': 'video', 'id': 1, 'codec': codec, 'selected': True, 'dolby-vision-profile': profile}]


def after_loadfile(fake):
    """The settings sent by open_path after its loadfile command (before mpv decodes)."""
    names = [call[0] for call in fake.calls]
    index = len(names) - 1 - names[::-1].index('loadfile')
    return [(call[1], call[2]) for call in fake.calls[index + 1:] if call[0] == 'set_property']


def test_a_change_of_kind_is_sent_with_loadfile_not_at_the_first_frame(tmp_path, monkeypatch):
    sdr = hevc_file(tmp_path, 'sdr.mkv', (1, 1))
    pq = hevc_file(tmp_path, 'pq.mkv', (9, 16))
    hlg = hevc_file(tmp_path, 'hlg.mkv', (9, 18))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        load(window, fake, sdr)
        params(window, SDR_VIDEO)
        assert window.display.kind() == 'sdr'
        fake.clear()
        window.open_path(pq)
        # Before the file has started: the HDR set follows loadfile.
        assert ('hdr-reference-white', 160) in after_loadfile(fake)
        assert ('gamut-mapping-mode', 'auto') in after_loadfile(fake)
        assert window.display.predicted() == 'hdr'
        load(window, fake, pq, open=False)
        assert window.display.source() is None and window.display.kind() == 'hdr'
        fake.clear()
        params(window, PQ_VIDEO)            # the first frame: nothing left to send
        assert sdr_sets(fake) == []
        # HLG after PQ: the same kind, nothing between the files.
        fake.clear()
        load(window, fake, hlg)
        params(window, HLG_VIDEO)
        assert sdr_sets(fake) == []
        # And back to SDR: Brighter's white goes out with loadfile.
        fake.clear()
        window.open_path(sdr)
        assert ('hdr-reference-white', 300) in after_loadfile(fake)
        load(window, fake, sdr, open=False)
        fake.clear()
        params(window, SDR_VIDEO)
        assert sdr_sets(fake) == []
    finally:
        window.close()


def test_without_a_header_the_last_kind_holds_until_the_first_frame(tmp_path, monkeypatch, media):
    """A file media_colour cannot read (here 100 bytes of x) predicts nothing: today's
    behaviour, the last kind until video-params (design 11.13)."""
    folder, files = media
    pq = hevc_file(tmp_path, 'pq.mkv', (9, 16))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        load(window, fake, pq)
        params(window, PQ_VIDEO)
        fake.clear()
        window.open_path(files['Ep 1.mkv'])
        assert window.display.expected is None and after_loadfile(fake) == []
        load(window, fake, files['Ep 1.mkv'], open=False)
        assert window.display.kind() == 'hdr'
        params(window, SDR_VIDEO)
        assert ('hdr-reference-white', 300) in fake.sets()
    finally:
        window.close()


def test_a_header_read_that_fails_never_stops_the_open(tmp_path, monkeypatch, media):
    """Whatever goes wrong in the header read, loadfile is sent."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch)
    try:
        def broken(path):
            raise TypeError('a bug in the reader')
        monkeypatch.setattr(media_colour, 'probe', broken)
        window.open_path(files['Ep 1.mkv'])
        assert fake.named('loadfile') and window.display.expected is None
        monkeypatch.setattr(media_colour, 'probe_async', lambda path: (_ for _ in ()).throw(RuntimeError()))
        fake.clear()
        window.open_path(files['Ep 2.mkv'])
        assert fake.named('loadfile') and window.display.expected is None
        # An EBML header of unknown size: tests/test_media_colour.py (the probe itself).
    finally:
        window.close()


def slow_probe(monkeypatch, colour, seconds):
    """media_colour.probe answers `colour` after `seconds` (a slow network drive)."""
    started = threading.Event()

    def probe(path):
        started.set()
        time.sleep(seconds)
        return colour
    monkeypatch.setattr(media_colour, 'probe', probe)
    return started


def test_a_slow_header_read_does_not_hold_the_open_and_counts_late(tmp_path, monkeypatch):
    """The GUI waits PROBE_BUDGET at most; an answer after loadfile is applied
    while no frame has been decoded."""
    sdr = hevc_file(tmp_path, 'sdr.mkv', (1, 1))
    pq = hevc_file(tmp_path, 'pq.mkv', (9, 16))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        QTest.qWait(50)                 # the window's deferred mpv start (it resets what was sent)
        load(window, fake, sdr)
        params(window, SDR_VIDEO)
        slow_probe(monkeypatch, Colour('hevc', 16, 9, 'bitstream'), 0.3)
        fake.clear()
        begin = time.monotonic()
        window.open_path(pq)
        assert time.monotonic() - begin < 0.5           # the budget (0.1 s), not the 0.3 s read
        assert fake.named('loadfile') and after_loadfile(fake) == []
        QTest.qWait(600)
        assert ('hdr-reference-white', 160) in fake.sets() and window.display.kind() == 'hdr'
    finally:
        window.close()


def test_a_read_that_finishes_just_after_the_budget_still_counts(tmp_path, monkeypatch):
    """The read may finish between the timed wait and loadfile."""
    sdr = hevc_file(tmp_path, 'sdr.mkv', (1, 1))
    pq = hevc_file(tmp_path, 'pq.mkv', (9, 16))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        QTest.qWait(50)                 # the window's deferred mpv start (it resets what was sent)
        load(window, fake, sdr)
        params(window, SDR_VIDEO)
        real = window._colour_within
        calls = []

        def timed_out_then_done(probe, seconds):
            if not calls:
                calls.append(seconds)
                probe.result(timeout=5)         # done now, yet the wait reported a timeout
                return None
            return real(probe, seconds)
        monkeypatch.setattr(window, '_colour_within', timed_out_then_done)
        fake.clear()
        window.open_path(pq)
        QTest.qWait(100)
        assert ('hdr-reference-white', 160) in fake.sets() and window.display.kind() == 'hdr'
    finally:
        window.close()


def test_a_late_header_read_loses_to_decoded_frames_and_to_the_next_open(tmp_path, monkeypatch):
    sdr = hevc_file(tmp_path, 'sdr.mkv', (1, 1))
    pq = hevc_file(tmp_path, 'pq.mkv', (9, 16))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        QTest.qWait(50)                 # the window's deferred mpv start (it resets what was sent)
        load(window, fake, sdr)
        params(window, SDR_VIDEO)
        slow_probe(monkeypatch, Colour('hevc', 16, 9, 'bitstream'), 0.3)
        window.open_path(pq)
        load(window, fake, pq, open=False)
        params(window, SDR_VIDEO)                       # the frames came first
        fake.clear()
        QTest.qWait(600)
        assert sdr_sets(fake) == [] and window.display.kind() == 'sdr'
        # Its Colour is still kept (for the RPU reason and the base layer), nothing sent.
        assert window.display.expected == Colour('hevc', 16, 9, 'bitstream')
        # Another file opened meanwhile: the first read's answer is dropped.
        window.open_path(pq)
        slow_probe(monkeypatch, Colour('hevc', 1, 1, 'bitstream'), 0.0)
        window.open_path(sdr)
        fake.clear()
        QTest.qWait(600)
        assert ('hdr-reference-white', 160) not in fake.sets()
    finally:
        window.close()


def test_dolby_vision_8_2_is_hdr_with_its_rpu_and_sdr_without(tmp_path, monkeypatch):
    """Profile 8.2: an SDR base layer (signal compatibility 2) with an RPU."""
    dv = hevc_file(tmp_path, 'dv82.mkv', (1, 1), dovi(8, 6, compatibility=2))
    sdr = hevc_file(tmp_path, 'sdr.mkv', (1, 1))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        load(window, fake, sdr)
        params(window, SDR_VIDEO)
        fake.clear()
        window.open_path(dv)
        assert ('hdr-reference-white', 160) in after_loadfile(fake)      # the RPU will make it PQ
        load(window, fake, dv, tracks=dv_track(), open=False)
        assert window.display.rpu() == 'pending' and window.display.rpu_applied()
        params(window, DV_FRAMES)
        assert window.display.rpu() == 'applied' and window.display.source() == 'hdr'
        assert local_tone.rpu_applied(window)
        assert dolby_vision_value(window) == 'Metadata · profile 8'
        # The frames say PQ (mapped); the base layer is named from the record.
        assert 'Dolby Vision 8.2 · SDR base' in window.display.input_lines()[1]
        # Base layer chosen: the format filter restores the SDR base, and the kind follows.
        fake.clear()
        window.set_display_setup(dolby_vision=False)
        assert window.display.rpu() == 'off' and not window.display.rpu_applied()
        assert window.display.source() == 'sdr'          # from the record until video-out-params
        assert ('hdr-reference-white', 300) in fake.sets()
        window._event({'event': 'property-change', 'name': 'video-out-params/gamma', 'data': 'bt.1886'})
        assert window.display.source() == 'sdr'
        assert 'RPU off (base layer)' in window.display.input_lines()[1]
        assert dolby_vision_value(window) == 'Base layer · profile 8'
        # Opened again with the RPU off: predicted SDR from the base layer's VUI.
        fake.clear()
        window.open_path(dv)
        assert window.display.predicted() == 'sdr'
    finally:
        window.close()


def test_with_the_rpu_off_video_out_params_names_the_base(tmp_path, monkeypatch, media):
    """Profile 8.4 (an HLG base): no header read (a fake file), video-out-params decides."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/dolby_vision': 'false'})
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=dv_track())
        params(window, DV_FRAMES)
        assert window.display.base_gamma() is None and window.display.source() is None
        window._event({'event': 'property-change', 'name': 'video-out-params/gamma', 'data': 'hlg'})
        assert window.display.source() == 'hdr' and window.display.rpu() == 'off'
        window._event({'event': 'property-change', 'name': 'video-out-params/gamma', 'data': 'bt.1886'})
        assert window.display.source() == 'sdr'
    finally:
        window.close()


def test_a_dolby_vision_track_without_an_rpu_plays_as_its_base_layer(tmp_path, monkeypatch, media):
    """The RPU NAL units removed (or never there): track-list still names profile 8, the
    frames are the base layer (measured: mpv decodes such a file as BT.1886). Off means
    off: it says so, and nothing claims Dolby Vision."""
    folder, files = media
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=dv_track())
        assert window.display.rpu() == 'pending'
        params(window, SDR_VIDEO)
        assert window.display.rpu() == 'missing' and not window.display.rpu_applied()
        assert window.display.source() == 'sdr' and ('hdr-reference-white', 300) in fake.sets()
        assert not local_tone.rpu_applied(window)
        line = window.display.input_lines()[1]
        # Nothing says why (no header read): the neutral reason, in both places.
        assert 'RPU not applied (base layer)' in line and 'RPU off' not in line
        assert dolby_vision_value(window) == 'Not used · RPU not applied (profile 8)'
        assert 'Dolby Vision' not in window.display.tone_line()
    finally:
        window.close()


def test_a_record_without_an_rpu_in_the_frames_is_predicted_as_its_base(tmp_path, monkeypatch):
    """A remux that dropped the RPU NAL units kept the 8.2 record: its first frame has none, so
    the first frames get the SDR base layer's settings."""
    sdr = hevc_file(tmp_path, 'sdr.mkv', (1, 1))
    dv = hevc_file(tmp_path, 'dv82-norpu.mkv', (1, 1), dovi(8, 6, compatibility=2), frame=BASE_FRAME)
    pq = hevc_file(tmp_path, 'pq.mkv', (9, 16))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/sdr_mode': 'brighter',
                                                                'display/sdr_white': '300'})
    try:
        load(window, fake, pq)
        params(window, PQ_VIDEO)
        fake.clear()
        window.open_path(dv)
        assert window.display.predicted() == 'sdr' and ('hdr-reference-white', 300) in after_loadfile(fake)
        load(window, fake, dv, tracks=dv_track(), open=False)
        assert window.display.rpu() == 'pending' and not window.display.rpu_applied()
        params(window, SDR_VIDEO)
        assert window.display.rpu() == 'missing'
        assert 'no RPU in the stream (base layer)' in window.display.input_lines()[1]
        assert dolby_vision_value(window) == 'Not used · no RPU in the stream (profile 8)'
    finally:
        window.close()


def test_profile_9_is_predicted_as_its_sdr_base(tmp_path, monkeypatch):
    """FFmpeg has no RPU parser for H.264 (source reading, no sample measured): a profile 9
    record does not predict PQ; its frames decide."""
    path = tmp_path / 'dv9.mkv'
    path.write_bytes(mkv([('V_MPEG4/ISO/AVC', avcc(avc_sps((1, 1))), 1, 1, dovi(9, 5, compatibility=2), None)]))
    window, fake = hdr_window(tmp_path, monkeypatch)
    try:
        window.open_path(path)
        assert window.display.expected.dolby_vision.profile == 9
        assert window.display.predicted() == 'sdr' and not window.display._rpu_expected()
        # The stream may carry its RPU: the reason names the decoder, not the stream.
        load(window, fake, path, tracks=dv_track(9, 'h264'), open=False)
        params(window, SDR_VIDEO)
        assert window.display.rpu() == 'missing'
        assert 'RPU not supported for H.264 (base layer)' in window.display.input_lines()[1]
        assert dolby_vision_value(window) == 'Not used · RPU not supported for H.264 (profile 9)'
    finally:
        window.close()


def test_without_a_record_track_lists_profile_and_codec_predict(tmp_path, monkeypatch):
    """A header read without a Dolby Vision record (one the reader does not find)
    falls back to track-list's profile, and its codec."""
    path = hevc_file(tmp_path, 'plain.mkv', (1, 1))
    window, fake = hdr_window(tmp_path, monkeypatch)
    try:
        window.open_path(path)
        assert window.display.expected.dolby_vision is None
        load(window, fake, path, tracks=dv_track(), open=False)
        assert window.display._rpu_expected() and window.display.predicted() == 'hdr'
        load(window, fake, path, tracks=dv_track(9, 'h264'))
        assert not window.display._rpu_expected()
    finally:
        window.close()


def test_an_hdr_screenshot_only_for_an_hdr_picture(tmp_path, monkeypatch):
    """8.2 with Base layer chosen is SDR, saved as SDR."""
    from luxacris import local_view
    dv = hevc_file(tmp_path, 'dv82.mkv', (1, 1), dovi(8, 6, compatibility=2))
    window, fake = hdr_window(tmp_path, monkeypatch)
    try:
        view = next(f for f in window.features if isinstance(f, local_view.ViewFeature))
        view.set_screenshot_options(hdr='png')
        load(window, fake, dv, tracks=dv_track())
        params(window, DV_FRAMES)
        assert view.hdr_png()
        window.set_display_setup(dolby_vision=False)
        assert not view.hdr_png()
    finally:
        window.close()


def test_an_rpu_record_on_an_hdr10_file_without_the_setting(tmp_path, monkeypatch):
    """Profile 8.1 with Base layer chosen: HDR10 either way, predicted from the VUI."""
    path = hevc_file(tmp_path, 'dv81.mkv', (9, 16), dovi(8, 6, compatibility=1))
    window, fake = hdr_window(tmp_path, monkeypatch, settings={'display/dolby_vision': 'false'})
    try:
        window.open_path(path)
        assert not window.display._rpu_expected() and window.display.predicted() == 'hdr'
    finally:
        window.close()


def test_a_new_file_forgets_the_last_ones_dolby_vision(tmp_path, monkeypatch, media):
    folder, files = media
    sdr = hevc_file(tmp_path, 'sdr.mkv', (1, 1))
    window, fake = hdr_window(tmp_path, monkeypatch)
    try:
        load(window, fake, files['Ep 1.mkv'], tracks=dv_track())
        params(window, DV_FRAMES)
        window.open_path(sdr)
        assert window.dv_profile is None and window.display.predicted() == 'sdr'
    finally:
        window.close()
