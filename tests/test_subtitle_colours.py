# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Styled subtitles (ASS) over SDR video keep their colours as written (on HDR and SDR
outputs alike; design 11.13): mpv's VSFilter colour compatibility is off
for an ASS track without a `YCbCr Matrix` header on every output, and stays mpv's `basic` everywhere else. Their
greys over SDR video on an HDR output follow the sRGB curve, as over HDR video, through the player's own mpv
build (`sub-ass-color-space=srgb`), asked for its option at each start. Fakes only: no mpv, no display change.
Real mpv: tests/test_subtitle_colours_mpv.py."""
from dataclasses import replace

from luxacris import app as app_module
from luxacris.display_output import (ASS_COLOUR_COMPAT, ASS_COLOUR_SPACE, MPV_DEFAULTS, DisplaySetup, ass_matrix_named,
                                  display_arguments, display_properties)
from luxacris.display_integration import DisplayIntegration
from test_local_display_options import HDR, PQ_TARGET, PQ_VIDEO, SDR_ACM, SDR_CLASSIC, SDR_VIDEO, prop, window  # noqa: F401
from test_local_player import Fake, load, media, no_display_probe, qapp  # noqa: F401

NO_MATRIX = '[Script Info]\nScriptType: v4.00+\nPlayResX: 640\nPlayResY: 360\n\n[V4+ Styles]\nFormat: Name\n'
TV709 = NO_MATRIX.replace('PlayResY: 360\n', 'PlayResY: 360\nYCbCr Matrix: TV.709\n')
TV601 = NO_MATRIX.replace('PlayResY: 360\n', 'PlayResY: 360\nYCbCr Matrix: TV.601\n')


def test_the_header_names_a_matrix_as_libass_reads_it():
    assert ass_matrix_named(None) is None                       # not ASS, or no subtitles
    assert ass_matrix_named(NO_MATRIX) is False
    assert ass_matrix_named(TV709) is True and ass_matrix_named(TV601) is True
    assert ass_matrix_named(NO_MATRIX.replace('PlayResY: 360\n', 'PlayResY: 360\r\nYCbCr Matrix: None\r\n')) is True
    # libass: an empty value is its default (no header); the key is case-sensitive; only [Script Info]
    assert ass_matrix_named(NO_MATRIX.replace('PlayResY: 360\n', 'PlayResY: 360\nYCbCr Matrix:  \n')) is False
    assert ass_matrix_named(NO_MATRIX.replace('PlayResY: 360\n', 'PlayResY: 360\nycbcr matrix: TV.709\n')) is False
    assert ass_matrix_named(NO_MATRIX + 'YCbCr Matrix: TV.709\n') is False
    # two lines: the last counts, as in libass (each one overwrites the one before)
    twice = 'PlayResY: 360\nYCbCr Matrix: TV.601\nYCbCr Matrix: {}\n'
    assert ass_matrix_named(NO_MATRIX.replace('PlayResY: 360\n', twice.format(''))) is False
    assert ass_matrix_named(NO_MATRIX.replace('PlayResY: 360\n', twice.format('TV.709'))) is True
    # an empty header (codec private of no length) is a header without the line
    assert ass_matrix_named('') is False


def test_the_compatibility_is_off_for_sdr_video_without_a_matrix_on_every_output():
    assert MPV_DEFAULTS[ASS_COLOUR_COMPAT] == 'basic'
    for info in (HDR, SDR_ACM, SDR_CLASSIC, None):
        assert display_properties(DisplaySetup(), info, 'sdr', ass_matrix=False)[ASS_COLOUR_COMPAT] == 'no'
    for info, source, matrix in ((HDR, 'sdr', True), (HDR, 'sdr', None), (HDR, 'hdr', False), (HDR, None, False),
                                 (SDR_ACM, 'sdr', True), (SDR_ACM, 'hdr', False), (SDR_CLASSIC, 'sdr', True),
                                 (SDR_CLASSIC, 'sdr', None), (SDR_CLASSIC, 'hdr', False), (None, None, False)):
        assert display_properties(DisplaySetup(), info, source, ass_matrix=matrix)[ASS_COLOUR_COMPAT] == 'basic'
    # SDR forced on an HDR display, HDR10 forced on an SDR one: the same
    assert display_properties(DisplaySetup(mode='sdr'), HDR, 'sdr', ass_matrix=False)[ASS_COLOUR_COMPAT] == 'no'
    assert display_properties(DisplaySetup(mode='hdr10'), SDR_ACM, 'sdr', ass_matrix=False)[ASS_COLOUR_COMPAT] == 'no'
    # Every SDR-video mode and Compare's As SDR alike: it is not a picture choice
    for mode in ('as-sdr', 'brighter', 'expand'):
        assert display_properties(DisplaySetup(sdr_mode=mode), HDR, 'sdr', ass_matrix=False)[ASS_COLOUR_COMPAT] == 'no'
    # Only the overlays: never part of what Restore's programs are compiled for; no start argument
    for info in (HDR, SDR_ACM):
        props = display_properties(DisplaySetup(), info, 'sdr', ass_matrix=False)
        assert ASS_COLOUR_COMPAT not in DisplayIntegration.rca_target(props)
        assert not any(ASS_COLOUR_COMPAT in a for a in display_arguments(DisplaySetup(), info, source='sdr'))


def test_the_greys_take_srgb_only_over_sdr_video_on_an_hdr_output_with_the_players_mpv():
    assert MPV_DEFAULTS[ASS_COLOUR_SPACE] == 'video'
    assert display_properties(DisplaySetup(), HDR, 'sdr', ass_srgb=True)[ASS_COLOUR_SPACE] == 'srgb'
    assert display_properties(DisplaySetup(mode='hdr10'), SDR_ACM, 'sdr', ass_srgb=True)[ASS_COLOUR_SPACE] == 'srgb'
    # whatever the track's header: the greys are the transfer, not the matrix
    for matrix in (None, False, True):
        assert display_properties(DisplaySetup(), HDR, 'sdr', ass_matrix=matrix, ass_srgb=True)[ASS_COLOUR_SPACE] == 'srgb'
    # an mpv without the option (stock mpv), an SDR output, HDR video, no video known: the video's colour space
    for setup, info, source, srgb in ((DisplaySetup(), HDR, 'sdr', False), (DisplaySetup(), SDR_ACM, 'sdr', True),
                                      (DisplaySetup(mode='sdr'), HDR, 'sdr', True), (DisplaySetup(), HDR, 'hdr', True),
                                      (DisplaySetup(), HDR, None, True), (DisplaySetup(), None, 'sdr', True)):
        assert display_properties(setup, info, source, ass_srgb=srgb)[ASS_COLOUR_SPACE] == 'video'
    # never a start argument (a stock mpv would refuse it), never part of Restore's programs
    props = display_properties(DisplaySetup(), HDR, 'sdr', ass_srgb=True)
    assert ASS_COLOUR_SPACE not in DisplayIntegration.rca_target(props)
    assert not any(ASS_COLOUR_SPACE in a for a in display_arguments(DisplaySetup(), HDR, source='sdr'))


def space_sets(window):
    return [value for key, value in window.fake.sets() if key == ASS_COLOUR_SPACE]


def test_the_player_asks_its_mpv_for_the_option_and_sends_it_only_where_it_is(window):
    assert window.fake.queries(ASS_COLOUR_SPACE)            # asked when mpv is ready (make_window: _ready)
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.display.info = HDR
    prop(window, 'video-target-params', PQ_TARGET)
    prop(window, 'video-params', SDR_VIDEO)
    assert space_sets(window) == [] and window.display.ass_srgb is False
    # a stock mpv: unknown property; nothing sent, the Playback log says why once
    window.fake.clear()
    window.fake.reply(window, ASS_COLOUR_SPACE, None, error='property not found')
    assert space_sets(window) == []
    assert "keep the video's greys: this mpv has no sub-ass-color-space" in window.backend.last_log
    window.display.apply()
    assert space_sets(window) == []
    # the player's own mpv: srgb over SDR video on this HDR output, sent at once
    window._ready()
    window.fake.clear()
    window.fake.reply(window, ASS_COLOUR_SPACE, 'video')
    assert window.display.ass_srgb is True and space_sets(window) == ['srgb']
    # HDR video: back to mpv's default; SDR video again: srgb
    window.fake.clear()
    prop(window, 'video-params', PQ_VIDEO)
    prop(window, 'video-params', SDR_VIDEO)
    assert space_sets(window) == ['video', 'srgb']
    # an SDR output (Windows HDR off): the video's colour space, where the codes as written reach the screen
    window.fake.clear()
    window.display.info = replace(HDR, hdr_enabled=False, advanced_color=False)
    window.display.apply()
    assert space_sets(window) == ['video']


TRACKS = [{'type': 'video', 'id': 1, 'codec': 'h264', 'selected': True},
          {'type': 'sub', 'id': 1, 'codec': 'ass', 'title': 'Signs'}, {'type': 'sub', 'id': 2, 'codec': 'SSA'},
          {'type': 'sub', 'id': 3, 'codec': 'hdmv_pgs_subtitle'}, {'type': 'sub', 'id': 4, 'codec': 'subrip'}]


def compat_sets(window):
    return [value for key, value in window.fake.sets() if key == ASS_COLOUR_COMPAT]


def reads(window):
    return len(window.fake.queries('sub-ass-extradata'))


def select(window, sid):
    prop(window, 'track-list', [dict(t, selected=t['type'] == 'video' or t['id'] == sid) for t in TRACKS])
    prop(window, 'sid', sid)


def test_the_player_reads_the_main_tracks_header_and_follows_it(window, monkeypatch):
    waits = []
    monkeypatch.setattr(app_module.QTimer, 'singleShot', lambda ms, context, call: waits.append((ms, call)))
    load(window, window.fake, window.files['Ep 1.mkv'])
    window.display.info = HDR
    prop(window, 'video-target-params', PQ_TARGET)
    prop(window, 'video-params', SDR_VIDEO)
    window.fake.clear()
    select(window, 1)
    assert window.fake.queries('sub-ass-extradata')
    window.fake.reply(window, 'sub-ass-extradata', NO_MATRIX)
    assert compat_sets(window) == ['no']
    # another track whose header names its matrix: mpv's own compatibility again
    window.fake.clear()
    select(window, 2)
    window.fake.reply(window, 'sub-ass-extradata', TV601)
    assert compat_sets(window) == ['basic']
    # an older read answered late is dropped
    window.fake.clear()
    before = reads(window)
    select(window, 1)
    first = window.fake.queries('sub-ass-extradata')[before]       # the track-list's read, then the sid's
    window._event({'request_id': first, 'error': 'success', 'data': NO_MATRIX})
    assert compat_sets(window) == []
    window.fake.reply(window, 'sub-ass-extradata', NO_MATRIX)
    assert compat_sets(window) == ['no']
    # HDR video: nothing to undo (mpv's compatibility does nothing on BT.2020); the same track over SDR again
    window.fake.clear()
    prop(window, 'video-params', PQ_VIDEO)
    assert compat_sets(window) == ['basic']
    prop(window, 'video-params', SDR_VIDEO)
    assert compat_sets(window) == ['basic', 'no']
    # image or plain text subtitles, or none: mpv has no ASS header for them, so nothing is read (mpv would
    # answer "unavailable", a failed command in the Playback log)
    for sid in (3, 4, False):
        window.fake.clear()
        waits.clear()
        before = reads(window)
        select(window, sid)
        assert reads(window) == before and not waits
    assert window.display.sent[ASS_COLOUR_COMPAT] == 'basic'
    # an ASS track mpv has selected but not opened yet: read again until its header comes
    window.fake.clear()
    select(window, 1)
    for _ in range(3):
        window.fake.reply(window, 'sub-ass-extradata', None, error='property unavailable')
        ms, again = waits.pop()
        assert ms == window.HEADER_RETRY_MS
        again()
    window.fake.reply(window, 'sub-ass-extradata', NO_MATRIX)
    assert compat_sets(window) == ['no']
    # at most HEADER_TRIES reads (an SSA track, named in capitals, is read again as an ASS one is)
    window.fake.clear()
    before = reads(window)
    select(window, 2)
    for _ in range(window.HEADER_TRIES + 2):
        window.fake.reply(window, 'sub-ass-extradata', None, error='property unavailable')
        if waits:
            waits.pop()[1]()
    assert reads(window) - before == window.HEADER_TRIES + 1    # the track-list's read, then the sid's tries
    assert compat_sets(window) == ['basic']
    # a later change of track stops the reads of the earlier one
    window.fake.clear()
    before = reads(window)
    select(window, 1)
    window.fake.reply(window, 'sub-ass-extradata', None, error='property unavailable')
    stale = waits.pop()[1]
    select(window, 4)
    stale()
    assert reads(window) - before == 2      # track 1 (two events), track 4 (SRT: none): no read again for track 1
    # an SDR output (Windows HDR off): the same, the colours as written
    window.fake.clear()
    select(window, 1)
    window.fake.reply(window, 'sub-ass-extradata', NO_MATRIX)
    assert compat_sets(window) == ['no']
    window.fake.clear()
    window.display.info = replace(HDR, hdr_enabled=False, advanced_color=False)
    window.display.apply()
    assert compat_sets(window) == [] and window.display.sent[ASS_COLOUR_COMPAT] == 'no'
    select(window, 2)
    window.fake.reply(window, 'sub-ass-extradata', TV601)
    assert compat_sets(window) == ['basic']


SD_VIDEO = {'gamma': 'bt.1886', 'primaries': 'bt.601-525', 'colorlevels': 'limited', 'w': 720, 'h': 480,
            'dw': 720, 'dh': 480}


def test_the_youtube_player_keeps_the_colours_as_written_on_an_sdr_output(tmp_path, monkeypatch):
    """Lux Acris for the browser shares PlayerWindow and DisplayIntegration: on an SDR output (Windows HDR
    off) an ASS track without the header over SDR video, HD or SD, gets `no`; one naming a matrix and HDR
    video (tone-mapped to the SDR output; mpv's compatibility moves nothing on BT.2020) keep mpv's `basic`."""
    from PySide6.QtCore import QSettings
    from luxacris.backend import MpvBackend
    qapp()
    monkeypatch.setattr(MpvBackend, 'start', lambda *a, **k: None)
    monkeypatch.setattr(MpvBackend, 'connected', property(lambda self: True))
    window = app_module.PlayerWindow(settings=QSettings(str(tmp_path / 'p.ini'), QSettings.Format.IniFormat))
    window.fake = Fake()
    monkeypatch.setattr(window.backend, 'command', window.fake.command)
    try:
        window._ready()
        window.fake.reply(window, ASS_COLOUR_SPACE, 'video')     # the player's own mpv: it has the option
        assert window.display.ass_srgb
        window.display.info = SDR_CLASSIC
        window.source = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
        window._event({'event': 'start-file'})
        window._event({'event': 'file-loaded'})
        prop(window, 'video-params', SDR_VIDEO)
        window.fake.clear()
        select(window, 1)
        window.fake.reply(window, 'sub-ass-extradata', NO_MATRIX)
        assert compat_sets(window) == ['no'] and window.display.sent[ASS_COLOUR_COMPAT] == 'no'
        # the greys keep the video's colour space on an SDR output
        assert window.display.sent[ASS_COLOUR_SPACE] == 'video'
        # SD video (BT.601): the same choice (there mpv's `basic` would move nothing either)
        window.fake.clear()
        prop(window, 'video-params', SD_VIDEO)
        assert compat_sets(window) == [] and window.display.sent[ASS_COLOUR_COMPAT] == 'no'
        # HDR video tone-mapped to this SDR output: mpv's own handling
        prop(window, 'video-params', PQ_VIDEO)
        assert compat_sets(window) == ['basic']
        prop(window, 'video-params', SDR_VIDEO)
        assert compat_sets(window) == ['basic', 'no']
        # a header that names a matrix: what the file asks for
        window.fake.clear()
        select(window, 2)
        window.fake.reply(window, 'sub-ass-extradata', TV601)
        assert compat_sets(window) == ['basic']
    finally:
        window.close()
