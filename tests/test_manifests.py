# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""HLS and DASH manifests (luxacris.manifests, design 11.31): variants, the one Quality picks, the
colours its first frames get, live playlists and WebVTT timing. Text only: nothing is fetched
except from a server of the test's own on 127.0.0.1."""
import functools
import http.server
from pathlib import Path
import shutil
import ssl
import subprocess
import threading
import time
import urllib.request

import pytest

from luxacris import manifests
from luxacris.manifests import ManifestError, Variant, choose, colour, parse_dash, parse_hls, predicted, vtt_offset

MASTER = '''#EXTM3U
#EXT-X-VERSION:6
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",LANGUAGE="en",URI="subs/en.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="Main",URI="audio.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=12000000,RESOLUTION=3840x2160,CODECS="hvc1.2.4.L153.B0,mp4a.40.2",VIDEO-RANGE=PQ,SUBTITLES="subs"
v2160/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=6000000,RESOLUTION=1920x1080,CODECS="hvc1.2.4.L123.B0,mp4a.40.2",VIDEO-RANGE=PQ,SUBTITLES="subs"
https://cdn.example.com/v1080/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720,CODECS="hvc1.2.4.L93.B0,mp4a.40.2",VIDEO-RANGE=PQ,SUBTITLES="subs"
v720/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=64000,CODECS="mp4a.40.2"
audio-only.m3u8
'''

MPD = '''<?xml version="1.0" encoding="utf-8"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" xmlns:scte214="urn:scte:dash:scte214-extensions" type="{type}">
  <Period id="0">
    <AdaptationSet contentType="video" mimeType="video/mp4">
      <SupplementalProperty schemeIdUri="urn:mpeg:mpegB:cicp:TransferCharacteristics" value="{transfer}"/>
      <SupplementalProperty schemeIdUri="urn:mpeg:mpegB:cicp:ColourPrimaries" value="9"/>
      <Representation id="a" bandwidth="8000000" width="3840" height="2160" codecs="{codecs}" {extra}/>
      <Representation id="b" bandwidth="3000000" width="1920" height="1080" codecs="{codecs}" {extra}/>
    </AdaptationSet>
    <AdaptationSet contentType="audio" mimeType="audio/mp4">
      <Representation id="c" bandwidth="128000" codecs="mp4a.40.2"/>
    </AdaptationSet>
  </Period>
</MPD>'''


def mpd(type='static', transfer=16, codecs='hvc1.2.4.L153.B0', extra=''):
    return MPD.format(type=type, transfer=transfer, codecs=codecs, extra=extra)


def test_an_hls_master_lists_its_video_variants_and_subtitles():
    stream = parse_hls(MASTER, 'https://example.com/live/master.m3u8')
    assert stream.kind == 'hls' and stream.master and stream.live is None
    assert [(v.height, v.bandwidth) for v in stream.variants] == [(2160, 12000000), (1080, 6000000), (720, 2500000),
                                                                  (0, 64000)]
    # Relative addresses against the manifest's, absolute ones as they are.
    assert stream.variants[0].url == 'https://example.com/live/v2160/index.m3u8'
    assert stream.variants[1].url == 'https://cdn.example.com/v1080/index.m3u8'
    assert stream.variants[0].video_range == 'PQ' and stream.variants[0].subtitles == 'subs'
    (subs,) = stream.subtitles      # the audio rendition is not a subtitle one
    assert (subs.url, subs.language, subs.name) == ('https://example.com/live/subs/en.m3u8', 'en', 'English')
    assert not stream.variants[3].video


def test_quality_picks_the_variant_mpv_will_play():
    stream = parse_hls(MASTER, 'https://example.com/m.m3u8')
    # Best: mpv's hls-bitrate=max, the highest bandwidth.
    assert choose(stream, None).height == 2160
    assert choose(stream, 2160).height == 2160
    assert choose(stream, 1440).height == 1080
    assert choose(stream, 1080).height == 1080
    assert choose(stream, 720).height == 720
    # None that low: the lowest video variant (never the audio-only one).
    assert choose(stream, 480).height == 720
    # The tallest first, then the highest bandwidth among equals.
    two = parse_hls('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1280x720\na.m3u8\n'
                    '#EXT-X-STREAM-INF:BANDWIDTH=4500000,RESOLUTION=1280x720\nb.m3u8\n'
                    '#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=640x360\nc.m3u8\n', 'https://e.com/m.m3u8')
    assert choose(two, 1080).url.endswith('/b.m3u8')
    assert choose(parse_hls('#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\nseg.ts\n#EXT-X-ENDLIST\n'), 720) is None


def test_the_first_frames_kind_comes_from_the_variants_colours():
    stream = parse_hls(MASTER, 'https://example.com/m.m3u8')
    found, variant = predicted(stream, 1080)
    assert variant.height == 1080
    assert (found.codec, found.transfer, found.primaries, found.source, found.kind) == ('hevc', 16, 9, 'manifest', 'hdr')
    hlg = colour(Variant(codecs='hvc1.2.4.L150.B0', video_range='HLG', height=2160))
    assert (hlg.transfer, hlg.kind) == (18, 'hdr')
    assert colour(Variant(codecs='avc1.640028', video_range='SDR', height=720)).kind == 'sdr'
    # H.264 without a range is SDR as packaged; HEVC, AV1 or VP9 without one could be either: no prediction.
    assert colour(Variant(codecs='avc1.640028', height=720)).kind == 'sdr'
    assert colour(Variant(codecs='hvc1.2.4.L153.B0', height=2160)) is None
    assert colour(Variant(codecs='av01.0.12M.10', height=2160)) is None
    assert colour(Variant(codecs='mp4a.40.2')) is None
    assert colour(None) is None


def test_dolby_vision_from_codecs_and_supplemental_codecs():
    # Profile 8.1: HEVC with an RPU over an HDR10 base layer (Apple's form: SUPPLEMENTAL-CODECS, db1p).
    p81 = colour(Variant(codecs='hvc1.2.4.L153.b0', video_range='PQ', supplemental='dvh1.08.07/db1p', height=2160))
    assert (p81.dolby_vision.profile, p81.dolby_vision.level, p81.dolby_vision.compatibility) == (8, 7, 1)
    assert p81.dolby_vision.rpu and p81.transfer == 16
    # 8.4 over HLG, from its brand; 8 with the range alone.
    assert colour(Variant(codecs='hvc1.2.4.L150', video_range='HLG', supplemental='dvh1.08.06/db4h')
                  ).dolby_vision.compatibility == 4
    assert colour(Variant(codecs='dvh1.08.06', video_range='HLG')).dolby_vision.compatibility == 4
    # Profile 5 has no base layer of its own: HDR whatever the range says.
    p5 = colour(Variant(codecs='dvh1.05.06'))
    assert p5.dolby_vision.profile == 5 and p5.dolby_vision.compatibility == 0 and p5.transfer == 16
    # Profile 10 is AV1.
    assert colour(Variant(codecs='dav1.10.09', video_range='PQ')).codec == 'av1'


def test_variants_that_mpv_could_take_for_the_same_bandwidth_must_agree():
    mixed = parse_hls('#EXTM3U\n'
                      '#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080,CODECS="avc1.640028",VIDEO-RANGE=SDR\na.m3u8\n'
                      '#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080,CODECS="hvc1.2.4.L123",VIDEO-RANGE=PQ\nb.m3u8\n',
                      'https://e.com/m.m3u8')
    assert predicted(mixed, None) == (None, mixed.variants[0])
    # Different bandwidths: mpv takes exactly one, so its colours count.
    apart = parse_hls('#EXTM3U\n'
                      '#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080,CODECS="avc1.640028",VIDEO-RANGE=SDR\na.m3u8\n'
                      '#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=1920x1080,CODECS="hvc1.2.4.L123",VIDEO-RANGE=PQ\nb.m3u8\n',
                      'https://e.com/m.m3u8')
    assert predicted(apart, None)[0].kind == 'hdr' and predicted(apart, 1080)[1].url.endswith('/b.m3u8')


def test_live_and_vod_media_playlists():
    live = parse_hls('#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:40\n#EXTINF:2.0,\ns40.ts\n'
                     '#EXTINF:2.0,\ns41.ts\n#EXTINF:2.0,\ns42.ts\n')
    assert (live.master, live.live, live.target, live.window) == (False, True, 2.0, 6.0)
    assert parse_hls('#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\na.ts\n#EXT-X-ENDLIST\n').live is False
    # An event playlist still growing is live; a VOD one is not, even before its end tag is read.
    assert parse_hls('#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXTINF:6,\na.ts\n').live is True
    assert parse_hls('#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXTINF:6,\na.ts\n').live is False
    assert parse_hls('not a playlist') is None and parse_hls('') is None


def test_an_mpds_variants_are_its_first_periods_video_representations():
    """Video by the AdaptationSet's or the Representation's kind, or by a video codec alone; a Representation's
    own colour property wins over its AdaptationSet's."""
    text = ('<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static"><Period>'
            '<AdaptationSet contentType="video"><Representation id="kind" height="720" codecs="x"/></AdaptationSet>'
            '<AdaptationSet><Representation id="codec" height="540" codecs="avc1.640028"/>'
            '<Representation id="mime" height="480" mimeType="video/mp4" codecs="x"/>'
            '<Representation id="sound" height="0" mimeType="audio/mp4" codecs="mp4a.40.2"/></AdaptationSet>'
            '<AdaptationSet contentType="video">'
            '<SupplementalProperty schemeIdUri="urn:mpeg:mpegB:cicp:TransferCharacteristics" value="1"/>'
            '<Representation id="own" height="360" codecs="hvc1.2.4.L93.B0">'
            '<SupplementalProperty schemeIdUri="urn:mpeg:mpegB:cicp:TransferCharacteristics" value="16"/>'
            '</Representation></AdaptationSet></Period>'
            '<Period><AdaptationSet contentType="video"><Representation id="later" height="2160" codecs="x"/>'
            '</AdaptationSet></Period></MPD>')
    variants = parse_dash(text).variants
    assert [v.height for v in variants] == [720, 540, 480, 360]
    assert variants[-1].transfer == 16


def test_dash_representations_colours_and_live():
    stream = parse_dash(mpd())
    assert stream.kind == 'dash' and stream.live is False
    assert [(v.height, v.bandwidth) for v in stream.variants] == [(2160, 8000000), (1080, 3000000)]
    found, variant = predicted(stream, 1080)
    assert variant.height == 1080 and found.kind == 'hdr' and (found.transfer, found.primaries) == (16, 9)
    assert predicted(stream, None)[1].height == 2160       # Best: the tallest (stream_quality.lua)
    assert parse_dash(mpd(type='dynamic')).live is True
    assert colour(parse_dash(mpd(transfer=18)).variants[0]).transfer == 18
    assert colour(parse_dash(mpd(transfer=1, codecs='avc1.640028')).variants[0]).kind == 'sdr'
    dv = parse_dash(mpd(codecs='hvc1.2.4.L153.B0', extra='scte214:supplementalCodecs="dvh1.08.07"'))
    assert colour(dv.variants[0]).dolby_vision.profile == 8
    for text in ('<html></html>', '<MPD><Period>', '<!DOCTYPE MPD [<!ENTITY a "aaaa">]><MPD>&a;</MPD>'):
        assert parse_dash(text) is None, text


LIVE_MPD = ('''<?xml version="1.0"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="dynamic" {mpd}>
  <Period>{period}
    <AdaptationSet contentType="video" mimeType="video/mp4">{adaptation}
      <Representation id="a" bandwidth="3000000" width="1920" height="1080" codecs="avc1.640028">{representation}
      </Representation>
    </AdaptationSet>
    <AdaptationSet contentType="audio" mimeType="audio/mp4">
      <SegmentTemplate duration="20" timescale="1"/>
      <Representation id="c" bandwidth="128000" codecs="mp4a.40.2"/>
    </AdaptationSet>
  </Period>
</MPD>''')


def live_mpd(mpd='', period='', adaptation='', representation=''):
    return parse_dash(LIVE_MPD.format(mpd=mpd, period=period, adaptation=adaptation, representation=representation))


def test_a_live_mpd_gives_its_part_length():
    # Its video segments' duration over their timescale, each attribute from the nearest element that has it;
    # the audio's parts are not the picture's.
    assert live_mpd(adaptation='<SegmentTemplate duration="96000" timescale="48000"/>').target == 2.0
    assert live_mpd(period='<SegmentTemplate duration="6"/>').target == 6.0                     # timescale 1
    assert live_mpd(adaptation='<SegmentTemplate duration="10000" timescale="1000"/>',
                    representation='<SegmentTemplate timescale="2000" media="$Number$.m4s"/>').target == 5.0
    # A timeline: its longest part.
    assert live_mpd(adaptation='<SegmentTemplate timescale="1000"><SegmentTimeline><S t="0" d="2002" r="3"/>'
                               '<S d="4004"/><S d="1001"/></SegmentTimeline></SegmentTemplate>').target == 4.004
    assert live_mpd(representation='<SegmentList duration="8" timescale="2"/>').target == 4.0
    # None of those: the MPD's longest part, else not known (the player assumes 4 s).
    assert live_mpd(mpd='maxSegmentDuration="PT3.2S"').target == 3.2
    assert live_mpd(mpd='maxSegmentDuration="PT6S"', adaptation='<SegmentTemplate duration="2"/>').target == 2.0
    assert live_mpd().target == 0.0
    for bad in ('duration="inf"', 'duration="nan"', 'duration="-4"', 'duration="0"', 'duration="x"'):
        assert live_mpd(adaptation=f'<SegmentTemplate {bad}/>', mpd='maxSegmentDuration="PT2S"').target == 2.0, bad
    for bad in ('P1Y', 'PT', 'P', '-PT2S', 'PT2', '2S', 'PT1H2X'):
        assert live_mpd(mpd=f'maxSegmentDuration="{bad}"').target == 0.0, bad
    assert live_mpd(mpd='maxSegmentDuration="P1DT1H1M1.5S"').target == 90061.5
    assert parse_dash(mpd()).target == 0.0


def test_a_live_mpd_takes_its_nearest_segments_and_its_longest_video_part():
    # The nearest level that gives segments wins: its duration, else its timeline, over the nearest timescale.
    assert live_mpd(adaptation='<SegmentTemplate duration="9"/>',
                    representation='<SegmentTemplate duration="2"/>').target == 2.0
    assert live_mpd(period='<SegmentTemplate><SegmentTimeline><S d="8"/></SegmentTimeline></SegmentTemplate>',
                    representation='<SegmentTemplate><SegmentTimeline><S d="3"/></SegmentTimeline>'
                                   '</SegmentTemplate>').target == 3.0
    assert live_mpd(period='<SegmentTemplate duration="2" timescale="1"/>',
                    representation='<SegmentTemplate timescale="1000"><SegmentTimeline><S d="6000" r="-1"/>'
                                   '</SegmentTimeline></SegmentTemplate>').target == 6.0
    # Several video representations: the longest part, wherever it is listed.
    three = ''.join(f'<Representation id="{n}" bandwidth="{n}000000" codecs="avc1.640028">'
                    f'<SegmentTemplate duration="{d}"/></Representation>' for n, d in ((1, 2), (2, 6), (3, 4)))
    assert live_mpd(adaptation=three).target == 6.0
    # A live MPD's newest parts are in its last period: the last whose video gives a length.
    two = LIVE_MPD.replace('<Period>{period}', '<Period><AdaptationSet contentType="video"><SegmentTemplate '
                           'duration="2"/><Representation id="p1" codecs="avc1.640028"/></AdaptationSet></Period>'
                           '<Period>{period}')
    assert parse_dash(two.format(mpd='', period='', adaptation='<SegmentTemplate duration="8"/>',
                                 representation='')).target == 8.0
    for after in ('<Period xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="https://ads.example.com/x" '
                  'xlink:actuate="onLoad"/>',
                  '<Period><AdaptationSet contentType="audio"><SegmentTemplate duration="20"/>'
                  '<Representation id="m" codecs="mp4a.40.2"/></AdaptationSet></Period>'):
        last = LIVE_MPD.replace('</Period>', '</Period>' + after)
        assert parse_dash(last.format(mpd='', period='', adaptation='<SegmentTemplate duration="6"/>',
                                      representation='')).target == 6.0, after
    # No finite number above 0: not known.
    for mpd_attributes, template in (('maxSegmentDuration="PT' + '9' * 400 + 'S"', ''),
                                     ('maxSegmentDuration="P1' + '0' * 305 + 'D"', ''),
                                     ('', '<SegmentTemplate duration="1e300" timescale="1e-300"/>'),
                                     ('', '<SegmentTemplate duration="2" timescale="1e-320"/>'),
                                     ('maxSegmentDuration="P1DT"', '')):
        assert live_mpd(mpd=mpd_attributes, adaptation=template).target == 0.0, (mpd_attributes, template)
    # Passed over for the next level, or the MPD's longest part.
    assert live_mpd(mpd='maxSegmentDuration="PT2S"',
                    adaptation='<SegmentTemplate duration="1e300" timescale="1e-300"/>').target == 2.0
    assert live_mpd(mpd='maxSegmentDuration="PT3S"',
                    representation='<SegmentTemplate duration="2" timescale="1e-320"/>').target == 3.0
    # The next level's duration over the same nearest timescale: finite, so taken (however long).
    assert live_mpd(mpd='maxSegmentDuration="PT3S"', adaptation='<SegmentTemplate duration="4"/>',
                    representation='<SegmentTemplate duration="1e300" timescale="1e-300"/>').target == 4 / 1e-300
    assert parse_hls('#EXTM3U\n#EXT-X-TARGETDURATION:-2\n#EXTINF:2.0,\na.ts\n').target == 0.0


def test_webvtt_cues_are_moved_as_x_timestamp_map_says():
    assert vtt_offset('WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:126000,LOCAL:00:00:00.000\n\n1\n00:00.000 --> 00:01.000\nA') == 1.4
    assert vtt_offset('WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:01.000,MPEGTS:900000\n') == 9.0
    assert vtt_offset('WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000\n') == 0.0
    # 2^33 ticks wrap to 0.
    assert vtt_offset(f'WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:{(1 << 33) + 90000},LOCAL:00:00:00.000\n') == 1.0
    for head in ('WEBVTT\n', 'WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:x,LOCAL:00:00:00.000\n',
                 'WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:90000,LOCAL:soon\n'):
        assert vtt_offset(head) is None, head


def test_numbers_that_are_not_finite_and_bad_addresses_never_raise():
    """A hostile manifest: inf and nan are no numbers, an address urljoin refuses is left out."""
    media = parse_hls('#EXTM3U\n#EXT-X-TARGETDURATION:inf\n#EXTINF:inf,\na.ts\n#EXTINF:nan,\nb.ts\n'
                      '#EXTINF:2.0,\nc.ts\n')
    assert (media.live, media.target, media.window) == (True, 0.0, 2.0)
    master = parse_hls('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=inf,RESOLUTION=1920x1080\nhttp://[x\n'
                       '#EXT-X-STREAM-INF:BANDWIDTH=nan\nv.m3u8\n'
                       '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",URI="http://[y"\n', 'https://example.com/')
    assert [(v.url, v.bandwidth) for v in master.variants] == [('https://example.com/v.m3u8', 0)]
    assert master.subtitles == ()
    for head in ('WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:90000,LOCAL:00:00:nan\n',
                 'WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:90000,LOCAL:00:00:inf\n',
                 'WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:90000,LOCAL:-99:00:00.000\n'):
        assert vtt_offset(head) is None, head


def test_is_manifest_by_the_addresss_path():
    assert manifests.is_manifest('https://e.com/a/master.m3u8?token=1') == 'hls'
    assert manifests.is_manifest('https://e.com/a/LIVE.M3U8') == 'hls'
    assert manifests.is_manifest('https://e.com/v.mpd#t=1') == 'dash'
    for url in ('https://e.com/watch?v=x.m3u8', 'https://e.com/v.mp4', 'https://e.com/', 'http://[::1'):
        assert manifests.is_manifest(url) is None, url


@pytest.fixture
def server(tmp_path):
    (tmp_path / 'master.m3u8').write_text(MASTER.replace('https://cdn.example.com/', ''), encoding='utf-8')
    for name in ('v2160', 'v1080', 'v720'):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'index.m3u8').write_text('#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\ns.ts\n',
                                                    encoding='utf-8')
    (tmp_path / 'subs').mkdir()
    (tmp_path / 'subs' / 'en.m3u8').write_text('#EXTM3U\n#EXTINF:30,\nen0.vtt\n#EXT-X-ENDLIST\n', encoding='utf-8')
    (tmp_path / 'subs' / 'en0.vtt').write_text('WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:900000,LOCAL:00:00:00.000\n\n'
                                               + 'x' * 10000, encoding='utf-8')
    (tmp_path / 'big.m3u8').write_text('#EXTM3U\n' + '#' * (manifests.LIMIT + 10), encoding='utf-8')
    seen = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append((self.path, dict(self.headers.items())))
            if self.path in ('/elsewhere.m3u8', '/ftp.m3u8'):
                self.send_response(302)
                self.send_header('Location', 'file:///C:/Windows/win.ini' if self.path == '/elsewhere.m3u8'
                                 else 'ftp://127.0.0.1:9/x.m3u8')
                self.end_headers()
                return
            super().do_GET()
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=str(tmp_path)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{httpd.server_port}', seen
    httpd.shutdown()
    httpd.server_close()


def test_read_and_follow_a_served_stream(server):
    address, seen = server
    stream = manifests.read(f'{address}/master.m3u8', [('Referer', 'https://example.com/')])
    variant = choose(stream, 1080)
    assert variant.url == f'{address}/v1080/index.m3u8'
    follow = manifests.follow(stream, variant)
    assert follow.live is True and follow.target == 4.0 and follow.sub_offset == 10.0 and not follow.errors
    # mpv's user agent, the request headers given; the subtitle segment's head only.
    assert seen[0][1]['User-Agent'] == 'libmpv' and seen[0][1]['Referer'] == 'https://example.com/'
    assert [path for path, _ in seen] == ['/master.m3u8', '/v1080/index.m3u8', '/subs/en.m3u8', '/subs/en0.vtt']


def test_a_manifest_that_cannot_be_read_says_why(server):
    address, _ = server
    for url, why in ((f'{address}/missing.m3u8', 'HTTP 404'), (f'{address}/big.m3u8', 'it is too large'),
                     # urllib refuses a redirect to a file itself; one to FTP, which it would follow, is refused here.
                     (f'{address}/elsewhere.m3u8', 'HTTP 302'),
                     (f'{address}/ftp.m3u8', 'it redirects to another kind of address'),
                     (f'{address}/v720/index.m3u8x', 'not a manifest address'),
                     ('http://127.0.0.1:9/x.m3u8', 'no answer')):
        with pytest.raises(ManifestError, match=why):
            manifests.read(url)
    (stream_text,) = [MASTER]
    stream = parse_hls(stream_text, f'{address}/gone/master.m3u8')
    follow = manifests.follow(stream, choose(stream, 720))
    assert follow.live is None and follow.sub_offset is None
    assert follow.errors == ('variant playlist: HTTP 404', 'subtitles: HTTP 404')


# ------------------------------------------------------------------ what the player's own reads send where
class _Served:
    """A server on 127.0.0.1 answering ``routes`` (path -> text, or (code, Location)); every
    request's (path, headers) is in ``seen``. ``tls``: (certificate, key) for https."""

    def __init__(self, routes, drip=0.0, tls=None):
        self.routes, self.seen = routes, []
        served = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_CONNECT(self):
                served.seen.append((self.path, dict(self.headers.items())))
                self.send_error(502)  # record the tunnel destination without opening it

            def do_GET(self):
                served.seen.append((self.path, dict(self.headers.items())))
                answer = served.routes.get(self.path.split('?', 1)[0], (404, None))
                if isinstance(answer, tuple):
                    self.send_response(answer[0])
                    if answer[1]:
                        self.send_header('Location', answer[1])
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                body = answer.encode('utf-8')
                if not drip:
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                # The whole answer a byte at a time, its status line and headers too.
                raw = f'HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n'.encode('ascii') + body
                self.close_connection = True
                try:
                    for byte in raw:
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        time.sleep(drip)
                except OSError:
                    pass        # the reader gave up (the deadline)
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        if tls is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(str(tls[0]), str(tls[1]))
            self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_port
        self.address = f"{'https' if tls else 'http'}://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def headers(self, path):
        return [headers for seen, headers in self.seen if seen.split('?', 1)[0] == path]


MEDIA = '#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\ns0.ts\n#EXT-X-ENDLIST\n'


@pytest.fixture
def two_hosts():
    """The address's server on 127.0.0.1 and another host (localhost, another port) for its variant,
    subtitles, segments and redirect targets."""
    other = _Served({'/v.m3u8': MEDIA, '/subs.m3u8': '#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nen0.vtt\n',
                     '/en0.vtt': 'WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:126000,LOCAL:00:00:00.000\n',
                     '/moved.m3u8': MEDIA})
    elsewhere = f'http://localhost:{other.port}'
    master = (f'#EXTM3U\n#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",NAME="en",URI="{elsewhere}/subs.m3u8"\n'
              f'#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=1280x720,SUBTITLES="s"\n{elsewhere}/v.m3u8\n')
    own = _Served({'/master.m3u8': master, '/same.m3u8': MEDIA,
                   '/away.m3u8': (302, f'{elsewhere}/moved.m3u8'), '/here.m3u8': (302, '/same.m3u8')})
    yield own, other
    own.close()
    other.close()


def test_the_players_reads_send_the_request_headers_only_to_the_addresss_own_site(two_hosts):
    own, other = two_hosts
    token = [('X-Token', 'tok, 42'), ('User-Agent', 'Mine/1')]
    stream = manifests.read(f'{own.address}/master.m3u8', token)
    follow = manifests.follow(stream, choose(stream, 720), token, f'{own.address}/master.m3u8')
    assert follow.live is False and follow.sub_offset == 1.4 and not follow.errors
    assert own.headers('/master.m3u8')[0]['X-Token'] == 'tok, 42'
    assert own.headers('/master.m3u8')[0]['User-Agent'] == 'Mine/1'
    # The variant, the subtitle playlist and its segment are on another host: no header of the user's.
    for path in ('/v.m3u8', '/subs.m3u8', '/en0.vtt'):
        (headers,) = other.headers(path)
        assert 'X-Token' not in headers and headers['User-Agent'] == 'libmpv', path
    # Without the address they were given for, follow sends none at all.
    other.seen.clear()
    manifests.follow(stream, choose(stream, 720), token)
    assert other.seen and all('X-Token' not in headers for _, headers in other.seen)


def test_a_redirect_to_another_host_drops_the_request_headers(two_hosts):
    own, other = two_hosts
    token = [('X-Token', 'secret-value')]
    answer = manifests.fetch(f'{own.address}/away.m3u8', token)
    assert manifests.parse_hls(answer) is not None
    assert answer.url == f'http://localhost:{other.port}/moved.m3u8'     # the base of its addresses
    (moved,) = other.headers('/moved.m3u8')
    assert 'X-Token' not in moved and moved['User-Agent'] == 'libmpv'
    # A redirect on the same site keeps them.
    manifests.fetch(f'{own.address}/here.m3u8', token)
    assert own.headers('/same.m3u8')[0]['X-Token'] == 'secret-value'
    # Another port of the same host is another site.
    assert manifests.site('http://127.0.0.1:1/a') != manifests.site('http://127.0.0.1:2/a')
    assert manifests.site('https://Example.com/a') == manifests.site('https://example.com:443/b')


def test_a_read_has_one_deadline_for_the_whole_request():
    slow = _Served({'/drip.m3u8': MEDIA * 4}, drip=0.05)       # ~10 s at a byte each 50 ms
    try:
        start = time.monotonic()
        with pytest.raises(ManifestError, match='timed out'):
            manifests.fetch(f'{slow.address}/drip.m3u8', timeout=1.0)
        assert time.monotonic() - start < 1.8
    finally:
        slow.close()


def test_a_host_name_lookup_counts_in_the_reads_deadline(monkeypatch):
    """A resolver that has not answered by the deadline ends the read as timed out, on time, its thread never holding
    up the player's exit; one that answers in time leaves the read to go on, and one that fails (a malformed name
    too) says the server gave no answer."""
    import socket
    real, release = socket.getaddrinfo, threading.Event()

    def resolver(host, port, *args, **kwargs):      # localhost's port says how this lookup goes
        if port == 1:
            release.wait(10)                          # a resolver that answers after the deadline
            raise socket.gaierror(11001, 'host not found')
        if port == 2:
            raise socket.gaierror(11001, 'host not found')
        if port == 3:
            raise UnicodeError('label empty or too long')     # as getaddrinfo says of a name like a..b
        return real('127.0.0.1', port, *args, **kwargs)
    monkeypatch.setattr(socket, 'getaddrinfo', resolver)
    served = _Served({'/a.m3u8': MEDIA})
    try:
        start = time.monotonic()
        with pytest.raises(ManifestError, match='^timed out$'):
            manifests.fetch('http://localhost:1/a.m3u8', timeout=1.0)
        assert time.monotonic() - start < 1.5
        lookups = [t for t in threading.enumerate() if t.name == 'manifest lookup']
        assert lookups and all(t.daemon for t in lookups)       # the one still waiting holds up no exit
        for port in (2, 3):
            with pytest.raises(ManifestError, match='^no answer$'):
                manifests.fetch(f'http://localhost:{port}/a.m3u8', timeout=1.0)
        assert manifests.fetch(f'http://localhost:{served.port}/a.m3u8', timeout=1.0) == MEDIA
    finally:
        release.set()
        served.close()


def test_localhost_falls_back_to_ipv4_quickly():
    # The server listens on 127.0.0.1 only; localhost's ::1 comes first and answers nothing.
    v4 = _Served({'/a.m3u8': MEDIA})
    try:
        start = time.monotonic()
        assert manifests.fetch(f'http://localhost:{v4.port}/a.m3u8') == MEDIA
        assert time.monotonic() - start < manifests.CONNECT_STAGGER + 0.5
    finally:
        v4.close()


def test_a_handler_set_on_the_module_is_the_one_fetch_uses(monkeypatch):
    """manifests._Http, _Https and _Redirect are defined at the first fetch (no urllib.request at the
    player's start); one set on the module, as a test patches it, is still the one used."""
    used = []

    class Http(manifests._Http):
        def http_open(self, request):
            used.append(request.full_url)
            return super().http_open(request)
    monkeypatch.setattr(manifests, '_Http', Http)
    served = _Served({'/a.m3u8': MEDIA})
    try:
        assert manifests.fetch(f'{served.address}/a.m3u8') == MEDIA
    finally:
        served.close()
    assert used == [f'{served.address}/a.m3u8']


def test_the_reads_use_the_environments_proxy_never_the_systems(monkeypatch):
    target = _Served({'/a.m3u8': MEDIA})
    proxy = _Served({})
    try:
        for name in ('http_proxy', 'HTTP_PROXY', 'https_proxy', 'HTTPS_PROXY', 'no_proxy', 'NO_PROXY'):
            monkeypatch.delenv(name, raising=False)
        # The Windows system proxy (urllib.request.getproxies reads the registry) is not used.
        monkeypatch.setattr(urllib.request, 'getproxies', lambda: {'http': proxy.address})
        monkeypatch.setattr(urllib.request, 'getproxies_registry', lambda: {'http': proxy.address}, raising=False)
        assert manifests.fetch(f'{target.address}/a.m3u8') == MEDIA and proxy.seen == []
        # An http_proxy in the environment is used (mpv's FFmpeg reads it too).
        monkeypatch.setenv('http_proxy', proxy.address)
        with pytest.raises(ManifestError, match='HTTP 404'):
            manifests.fetch(f'{target.address}/a.m3u8')
        assert proxy.seen and proxy.seen[0][0] == f'{target.address}/a.m3u8'
        tunnel = f'127.0.0.1:{target.port}'
        with pytest.raises(ManifestError):
            manifests.fetch(f'https://{tunnel}/a.m3u8')
        assert [path for path, _ in proxy.seen] == [f'{target.address}/a.m3u8', tunnel]
        monkeypatch.setenv('https_proxy', target.address)
        with pytest.raises(ManifestError):
            manifests.fetch(f'https://{tunnel}/a.m3u8')
        assert [path for path, _ in target.seen] == ['/a.m3u8', tunnel]
    finally:
        target.close()
        proxy.close()


def test_a_plain_m3u_list_is_not_hls():
    plain = '#EXTM3U\n#EXTINF:120,Film\nhttp://127.0.0.1:1/film.mp4\n#EXTINF:90,Other\nother.mp4\n'
    assert parse_hls(plain) is None and parse_hls('http://127.0.0.1:1/film.mp4\n') is None
    served = _Served({'/list.m3u': plain, '/list.m3u8': plain, '/bare.m3u': 'film.mp4\n', '/page.m3u8': '<html>'})
    try:
        for path in ('/list.m3u', '/list.m3u8', '/bare.m3u'):
            with pytest.raises(manifests.PlainList):
                manifests.read(served.address + path)
        with pytest.raises(ManifestError, match='not an HLS playlist') as error:
            manifests.read(served.address + '/page.m3u8')
        assert not isinstance(error.value, manifests.PlainList)
    finally:
        served.close()


def test_relative_addresses_after_a_redirect_come_from_the_address_asked_for(two_hosts):
    # As this mpv: a 302 from C/only/r.m3u8 to B/vod.m3u8 made it ask C/only/v1080/... (measured).
    own, other = two_hosts
    other.routes['/vod.m3u8'] = '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=1280x720\nv720/index.m3u8\n'
    own.routes['/only/r.m3u8'] = (302, f'http://localhost:{other.port}/vod.m3u8')
    stream = manifests.read(f'{own.address}/only/r.m3u8')
    assert [v.url for v in stream.variants] == [f'{own.address}/only/v720/index.m3u8']


def test_an_upgrade_to_https_on_the_same_host_keeps_the_request_headers():
    origin = manifests.site('http://localhost/a.m3u8')
    assert manifests.same_site(origin, 'https://localhost/b.m3u8')
    assert manifests.same_site(origin, 'http://localhost:80/b.m3u8')
    for url in ('https://localhost:8443/b.m3u8', 'http://localhost:8080/b.m3u8', 'https://127.0.0.1/b.m3u8'):
        assert not manifests.same_site(origin, url), url
    # Not the other way: https on 443 to http on 80 is another site.
    assert not manifests.same_site(manifests.site('https://localhost/a.m3u8'), 'http://localhost/b.m3u8')
    # a downgrade on the same port is another site too: the headers never travel unencrypted
    assert not manifests.same_site(manifests.site('https://localhost:8443/a.m3u8'), 'http://localhost:8443/b.m3u8')
    # The redirect handler keeps them for the upgrade and drops them for any other change.
    handler = manifests._Redirect(origin)
    for url, kept in (('https://localhost/b.m3u8', True), ('https://localhost:8443/b.m3u8', False),
                      ('http://127.0.0.1/b.m3u8', False)):
        request = urllib.request.Request('http://localhost/a.m3u8', headers={'X-Token': 'tok', 'User-Agent': 'Mine'})
        new = handler.redirect_request(request, None, 302, 'Found', {}, url)
        assert (new.get_header('X-token') == 'tok') is kept, url
        assert new.get_header('User-agent') == ('Mine' if kept else 'libmpv'), url


def _openssl():
    for candidate in (shutil.which('openssl'), r'C:\Program Files\Git\mingw64\bin\openssl.exe',
                      r'C:\Program Files\Git\usr\bin\openssl.exe'):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


@pytest.fixture
def tls(tmp_path, monkeypatch):
    """A self-signed certificate for localhost, made here, trusted through SSL_CERT_FILE."""
    openssl = _openssl()
    if openssl is None:
        pytest.skip('no openssl to make a test certificate')
    cert, key = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    subprocess.run([openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(cert),
                    '-days', '1', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'],
                   check=True, capture_output=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    monkeypatch.setenv('SSL_CERT_FILE', str(cert))
    return cert, key


def test_a_read_over_https_has_the_same_deadline(tls):
    cert, key = tls
    fast = _Served({'/a.m3u8': MEDIA}, tls=(cert, key))
    slow = _Served({'/drip.m3u8': MEDIA * 4}, drip=0.05, tls=(cert, key))      # ~10 s at a byte each 50 ms
    try:
        assert manifests.fetch(f'https://localhost:{fast.port}/a.m3u8') == MEDIA     # the certificate holds
        start = time.monotonic()
        with pytest.raises(ManifestError, match='timed out'):
            manifests.fetch(f'https://localhost:{slow.port}/drip.m3u8', timeout=1.0)
        assert time.monotonic() - start < 1.8
    finally:
        fast.close()
        slow.close()
