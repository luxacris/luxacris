# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import json
from pathlib import Path
import re
import statistics

import pytest

from luxacris import rca
from luxacris.browser_protocol import validate
from luxacris.config import DEFAULT_RESTORER, RESTORERS, picture_properties, with_debander, with_restorer, with_sharpener
from luxacris.hook_gate import PAD
from luxacris.rca import auto, glsl, shader as S


def hooks(text):
    """(stage, desc, w, h) of every hook from its gate: w x h, the decoder's padded
    coded planes included (luxacris.hook_gate)."""
    found = re.findall(r'//!HOOK (\w+)\n//!DESC ([^\n]*)\n//!WHEN HOOKED.w (\d+) > HOOKED.w (\d+) < \* '
                       r'HOOKED.h (\d+) > \* HOOKED.h (\d+) < \*', text)
    out = []
    for stage, desc, w0, w1, h0, h1 in found:
        w, h = int(w0) + 1, int(h0) + 1
        assert (int(w1), int(h1)) == (w + PAD, h + PAD)
        out.append((stage, desc, w, h))
    return out


def sigma_default(text):
    return float(re.search(r'//!MAXIMUM [^\n]*\n([^\n]+)\n', text).group(1))


def test_weights_ship_with_the_package():
    for name in (S.LUMA_NET, S.CHROMA_NET):
        d = S.load_weights(name)
        assert d['run'] and d['C'] % 8 == 0 and d['knots'][0] == 0
        assert len(d['cg']) == len(d['cu']) == len(d['W'])
    assert S.load_weights(S.CHROMA_NET)['chroma'] is True


@pytest.mark.parametrize('w,h,bits', [(3840, 2160, 10), (1920, 1080, 8), (641, 359, 12)])
def test_every_hook_is_gated_on_the_exact_plane_size(w, h, bits):
    text = S.generate(w, h, bits)
    found = hooks(text)
    layers = len(S.load_weights(S.LUMA_NET)['W']), len(S.load_weights(S.CHROMA_NET)['W'])
    assert len(found) == text.count('//!HOOK') == sum(layers) + 1
    assert {(k, int(a), int(b)) for k, _, a, b in found} == {('LUMA', w, h), ('CHROMA', -(-w // 2), -(-h // 2))}
    # The luma chain runs first, then a copy of the restored luma (RCA_GUIDE) is saved: the
    # chroma net is guided by it, even when a later LUMA hook (Double) enlarges LUMA.
    assert [k for k, *_ in found] == ['LUMA'] * (layers[0] + 1) + ['CHROMA'] * layers[1]
    assert found[layers[0]][1] == 'RCA Y guide' and '//!SAVE RCA_GUIDE' in text
    chroma = text[text.index('//!DESC RCA C'):]
    assert '//!BIND RCA_GUIDE' in chroma and 'LUMA_raw' not in chroma and 'RCA_GUIDE_raw' in chroma
    assert all(desc.startswith('RCA ') for _, desc, *_ in found)
    assert text.count('#define SIGMA rca_sigma') == sum(layers)


def passes(text):
    """The GLSL of every pass: what libplacebo compiles and caches."""
    return [re.sub(r'^//!.*$', '', block, flags=re.M) for block in text.split('//!HOOK')[1:]]


def buffers(text):
    return {int(n) for n in re.findall(r'//!VAR uvec4 F[AB]\[(\d+)\]', text)}


@pytest.mark.parametrize('w,h,bucket', [(1280, 720, 0), (1080, 1920, 0), (1920, 1080, 0), (3840, 2160, 1),
                                        (4096, 1716, 1), (7680, 4320, None)])
def test_feature_buffers_hold_the_larger_plane_chain_in_size_buckets(w, h, bucket):
    y, c = S.load_weights(S.LUMA_NET), S.load_weights(S.CHROMA_NET)
    need = max(glsl.plan(y, w, h)[1], glsl.plan(c, -(-w // 2), -(-h // 2))[1])
    (n,) = buffers(S.generate(w, h, 8))
    assert n >= need
    assert n == (need if bucket is None else S.buffer_size(y, c, *S.BUCKETS[bucket]))


def test_pass_text_is_shared_by_every_size_and_preset_of_a_bucket():
    """mpv caches compiled passes by their text: one slow first compile per bucket."""
    ref = S.generate(1920, 1080, 10, preset='detail', hdr=True)
    for w, h, preset in ((1280, 720, 'compressed'), (1440, 1080, 'detail'), (3840, 2160, 'compressed'),
                         (641, 359, 'detail')):
        assert passes(S.generate(w, h, 10, preset=preset, hdr=True)) == passes(ref)


def test_422_restores_luma_only():
    text = S.generate(1920, 1080, 10, sub=(2, 1))
    assert {k for k, *_ in hooks(text)} == {'LUMA'} and '//!BIND LUMA' not in text


@pytest.mark.parametrize('preset', list(S.PRESETS))
def test_presets_set_the_strength_per_transfer(preset):
    assert sigma_default(S.generate(1280, 720, 8, preset=preset)) == S.PRESETS[preset]['sdr']
    assert sigma_default(S.generate(1280, 720, 10, preset=preset, hdr=True)) == S.PRESETS[preset]['hdr']
    assert S.PRESETS[preset]['hdr'] < S.PRESETS[preset]['sdr']


def test_code_scale_matches_libplacebo_containers():
    assert S.code_scale(8) == 255.0
    assert S.code_scale(10) == 65535.0 / 64    # 10-bit in a 16-bit container
    # every depth is expressed in 8-bit-equivalent codes inside the nets
    assert float(S._s8(10)) == pytest.approx(65535.0 / 64 / 4)


def test_float_literals_round_trip_float32():
    assert glsl.f(0.1) == '0.10000000149011612' and glsl.f(2) == '2.0'
    assert all(re.fullmatch(r'-?\d+\.\d+(e-?\d+)?', glsl.f(v)) for v in (1e-9, -3.5, 12345.678))


@pytest.mark.parametrize('params,layer,expected', [
    ({'w': 3840, 'h': 2160, 'pixelformat': 'yuv420p10', 'gamma': 'pq'}, None, (10, (2, 2), True)),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'd3d11', 'hw-pixelformat': 'nv12', 'gamma': 'bt.1886'}, None,
     (8, (2, 2), False)),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'p012', 'gamma': 'hlg'}, None, (12, (2, 2), True)),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'yuv422p10le'}, None, (10, (2, 1), False)),
    # Dolby Vision profile 7 where nothing is added after the hooks
    ({'w': 3840, 'h': 2160, 'pixelformat': 'p010', 'gamma': 'pq'}, 'mel', (10, (2, 2), True)),
    ({'w': 3840, 'h': 2160, 'pixelformat': 'p010', 'gamma': 'pq'}, 'off', (10, (2, 2), True)),
    ({'w': 3840, 'h': 2160, 'pixelformat': 'p010', 'gamma': 'pq'}, 'base', (10, (2, 2), True))])
def test_video_format(params, layer, expected):
    fmt = rca.video_format(params, layer)
    assert fmt.supported and (fmt.bits, fmt.sub, fmt.hdr) == expected


@pytest.mark.parametrize('params,layer,reason', [
    (None, None, 'no video'),
    ({'w': 3840, 'h': 2160, 'pixelformat': 'p010'}, 'composed', 'Dolby Vision enhancement layer (FEL)'),
    ({'w': 3840, 'h': 2160, 'pixelformat': 'p010'}, 'unknown', 'profile 7 (enhancement layer not identified)'),
    ({'w': 1920, 'h': 1080, 'pixelformat': 'yuv444p'}, None, 'not supported')])
def test_bypassed_formats(params, layer, reason):
    fmt = rca.video_format(params, layer)
    assert not fmt.supported and reason in fmt.describe()
    with pytest.raises(ValueError):
        rca.shader_file(fmt, 'detail', '.')


def test_shader_file_is_cached_by_content(tmp_path):
    fmt = rca.video_format({'w': 1280, 'h': 720, 'pixelformat': 'yuv420p', 'gamma': 'bt.1886'})
    a = rca.shader_file(fmt, 'detail', tmp_path)
    assert a.name.startswith('rca-1280x720-8bit-22-sdr-detail-') and a.read_text(encoding='utf-8').splitlines()[2].startswith('// Lux Acris Restore (detail, SDR)')
    assert rca.shader_file(fmt, 'detail', tmp_path) == a
    b = rca.shader_file(fmt, 'compressed', tmp_path)
    assert b != a and len(list(tmp_path.iterdir())) == 2
    hdr = rca.video_format({'w': 1280, 'h': 720, 'pixelformat': 'yuv420p10', 'gamma': 'pq'})
    assert '-10bit-22-hdr-compressed-' in rca.shader_file(hdr, 'compressed', tmp_path).name


def test_restorer_runs_before_the_debander_and_other_shaders():
    pmp, restore = Path('pmp.glsl'), Path('rca.glsl')
    props = with_restorer(with_debander(with_sharpener(picture_properties(), "sharpen.glsl"), pmp), restore)
    assert props['glsl-shaders'][:2] == [str(restore), str(pmp)] and len(props['glsl-shaders']) == 3
    assert with_restorer(picture_properties(), None) == picture_properties()
    assert set(RESTORERS.values()) == set(S.PRESETS) | {'auto'} and RESTORERS[DEFAULT_RESTORER] == 'auto'


def test_browser_protocol_allowlists_restorers():
    for name in RESTORERS:
        change = {'artifacts': True, 'restorer': name}
        assert validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': change})['value'] == change
    # a name of an earlier build is an unknown value (the clean break)
    for bad in ({'restorer': 'RCA · detail-preserving'}, {'restorer': 'rca.glsl'}, {'artifacts': 1}, {'restorer': True}):
        with pytest.raises(ValueError):
            validate({'action': 'picture', 'video': 'aqz-KE-bpKQ', 'value': bad})


def test_cli_writes_the_player_shader(tmp_path):
    from luxacris.rca.__main__ import main
    out = tmp_path / 'rca.glsl'
    main(['1920', '1080', '--bits', '10', '--hdr', '--preset', 'compressed', '-o', str(out)])
    assert out.read_text(encoding='utf-8') == S.generate(1920, 1080, 10, preset='compressed', hdr=True)
    main(['1920', '1080', '--luma-only', '-o', str(out)])
    assert '//!HOOK CHROMA' not in out.read_text(encoding='utf-8')


def test_weights_are_plain_json():
    for path in S.WEIGHTS.glob('*.json'):
        json.loads(path.read_text(encoding='utf-8'))


def test_auto_leaves_lossless_video_alone_and_waits_for_a_bitrate():
    for codec in ('ffv1', 'prores', 'rawvideo'):
        choice = auto.choose(codec, 50e6, 1920, 1080, 24)
        assert choice.preset is None and 'lossless' in choice.reason
    # each by its own name, as the other codecs are
    assert auto.choose('prores', 50e6, 1920, 1080, 24).reason.startswith('ProRes ')
    assert auto.choose('rawvideo', 50e6, 1920, 1080, 24).reason.startswith('uncompressed video ')
    assert auto.choose('h264', None, 1920, 1080, 24) == auto.Choice(None, '')
    assert auto.choose('h264', 5e6, 1920, 1080, None) == auto.Choice(None, '')


@pytest.mark.parametrize('hdr', [False, True])
@pytest.mark.parametrize('codec', ['h264', 'hevc', 'vp9', 'av1', 'mpeg2video', 'mpeg4', 'vc1'])
def test_auto_tiers_are_monotone_in_the_rate(codec, hdr):
    order = ('compressed', 'detail', None)
    presets = [auto.choose(codec, r * 1920 * 1080 * 24, 1920, 1080, 24, hdr).preset
               for r in (1e-4, 1e-3, 0.003, 0.01, 0.03, 0.1, 0.3, 1, 3)]
    assert presets == sorted(presets, key=order.index)
    assert presets[-1] is None and 'detail' in presets   # good sources are left alone


@pytest.mark.parametrize('source,codec,mbit,w,h,fps,hdr,expected', [
    ('Blu-ray remux', 'h264', 30, 1920, 1080, 24, False, None),
    ('UHD Blu-ray remux', 'hevc', 60, 3840, 2160, 24, True, None),
    ('YouTube 2160p60 VP9', 'vp9', 16, 3840, 2160, 60, False, None),
    ('YouTube 2160p60 AV1', 'av1', 12, 3840, 2160, 60, False, None),
    ('YouTube 2160p60 HDR VP9', 'vp9', 20, 3840, 2160, 60, True, None),
    ('YouTube 1080p30 VP9', 'vp9', 2.5, 1920, 1080, 30, False, 'detail'),
    ('YouTube 1080p60 VP9', 'vp9', 4.5, 1920, 1080, 60, False, 'detail'),
    ('YouTube 1080p30 AV1', 'av1', 1.5, 1920, 1080, 30, False, 'detail'),
    ('YouTube 720p30 VP9', 'vp9', 1.2, 1280, 720, 30, False, 'detail'),
    ('YouTube 360p H.264', 'h264', 0.5, 640, 360, 30, False, 'detail'),
    ('1080p x264 rip, 1.5 GB for 2 h', 'h264', 1.6, 1920, 1080, 24, False, 'detail'),
    ('XviD rip', 'mpeg4', 0.8, 640, 272, 24, False, 'detail'),
    ('starved 1080p H.264', 'h264', 0.8, 1920, 1080, 30, False, 'compressed'),
    ('starved 1080p HEVC', 'hevc', 0.35, 1920, 1080, 24, False, 'compressed'),
])
def test_auto_tiers_for_typical_sources(source, codec, mbit, w, h, fps, hdr, expected):
    assert auto.choose(codec, mbit * 1e6, w, h, fps, hdr).preset == expected, source


def test_auto_quality_scale():
    q = auto.quality('h264', 8e6, 1920, 1080, 24)
    assert q == pytest.approx(8e6 / 24 / (1920 * 1080))
    assert auto.quality('av1', 8e6, 1920, 1080, 24) == pytest.approx(q * auto.EFFICIENCY['av1'])
    assert auto.quality('vc1', 8e6, 1920, 1080, 24) == pytest.approx(q)      # unmeasured: H.264
    assert auto.quality('mpeg4', 8e6, 1920, 1080, 24, hdr=True) == pytest.approx(q * auto.EFFICIENCY['mpeg4'])
    # twice the frame rate at 1.5x the bitrate is the same quality; a 4K frame needs fewer bits per pixel
    assert auto.quality('h264', 12e6, 1920, 1080, 48) == pytest.approx(q, rel=0.01)
    assert auto.quality('h264', 8e6 * 4, 3840, 2160, 24) > q
    assert auto.quality('h264', None, 1920, 1080, 24) is None and auto.quality('h264', 8e6, 1920, 1080, 0) is None
    # AV1 blurs rather than blocks: the compressed preset only far lower than for H.264
    assert auto.compressed_below('av1', False) < auto.compressed_below('h264', False) == auto.COMPRESSED_BELOW
    assert auto.compressed_below('av1', True) == 0.0
    assert auto.choose('h264', 30e6, 1920, 1080, 24).reason == '30 Mb/s H.264: high quality source'
    assert auto.choose('h264', 3e6, 1920, 1080, 24).reason == '3 Mb/s H.264'


@pytest.mark.parametrize('source,hint', [
    (r'D:\x\Film.2025.2160p.UHD.BluRay.REMUX.DV.HDR.TrueHD.Atmos.7.1.HEVC-GROUP.mkv', 'remux'),
    (r'D:\x\Film\BDMV\STREAM\00000.m2ts', 'remux'),
    ('/media/Film.2019.BDRemux.1080p.mkv', 'remux'),
    (r'D:\x\Film.2024.HDTS.x264.mkv', 'cam'),
    (r'D:\x\Film.2024.CAMRip.avi', 'cam'),
    (r'D:\x\Film.2024.DVDScr.XviD.avi', 'cam'),
    (r'D:\x\Film (2024) HDCAM.mkv', 'cam'),             # a long tag is a release tag anywhere in the name
    # a short tag in a release name: after a separator and after the release's year, or in a name without
    # spaces before a source or codec
    (r'D:\x\Film.2024.720p.TS.x264-GROUP.mkv', 'cam'),
    (r'D:\x\Film.2024.CAM.XviD.avi', 'cam'),
    (r'D:\x\Film 2024 1080p CAM x264.mp4', 'cam'),
    (r'D:\x\Film.2024.TC.AAC.mp4', 'cam'),
    (r'D:\x\Film.2024.SCR.H264.mkv', 'cam'),
    (r'D:\x\Film.2024.TS-GROUP.mkv', 'cam'),
    (r'D:\x\Film.2024.HDRip.TS.mkv', 'cam'),
    (r'D:\x\Film 2024 TS.mp4', 'cam'),
    (r'D:\m\Movie.2024.TS.mkv', 'cam'),
    (r'D:\m\Movie (2024) [CAM].mp4', 'cam'),
    (r'D:\m\movie.2024.cam.mp4', 'cam'),
    (r'D:\m\Movie 2024 TC.avi', 'cam'),
    (r'D:\m\Movie_2024_CAM_x264.mkv', 'cam'),
    (r'D:\m\Movie.2024.HQ.CAM.AAC.mp4', 'cam'),
    (r'D:\m\[GRP] Movie (2024) TS 1080p.mkv', 'cam'),
    (r'D:\m\Movie.2024.NEW.SOURCE.TS.V2.XviD-GRP.avi', 'cam'),
    (r'D:\m\Movie.2024.CAM.1080p.mkv', 'cam'),
    (r'D:\m\Movie.CAM.x264-GRP.mkv', 'cam'),
    # a short tag in an ordinary name is a word: a resolution, a year after it, a date or a codec in a name
    # with spaces is no release context
    (r'D:\Videos\garden cam 2024.mp4', None),
    (r'D:\x\cam 1080p.mp4', None),                      # its first word, not a tag
    (r'D:\x\ts notes x264.mkv', None),
    (r'D:\x\home-cam-garden.mp4', None),
    (r'D:\v\Backyard cam 1080p.mp4', None),
    (r'D:\v\Front door cam 2024-05-01 720p.mp4', None),
    (r'D:\v\2024-05-01 Front door cam 720p.mp4', None),  # a date before the tag is not a year
    (r'D:\v\Trip 01.05.2024 cam.mp4', None),
    (r'D:\v\Driveway.Cam.2024.mp4', None),
    (r'D:\v\Bird feeder cam HEVC.mp4', None),
    (r'D:\v\Office cam x264.mkv', None),
    (r'D:\v\holiday.cam.part-two.mp4', None),
    (r'D:\v\garden.cam.2024-final.mp4', None),
    (r'D:\v\Band Live (TS) 2160p.mkv', None),
    (r'D:\v\Concert TS 1080p.mkv', None),
    (r'D:\v\Lecture 3 - TS 1080p.mp4', None),
    (r'D:\v\Kitchen - cam - 1080p.mp4', None),
    (r'D:\v\GoPro cam 4K.mp4', None),
    (r'D:\v\Dashcam 2024 1080p.mp4', None),
    (r'D:\v\news 2024.ts', None),
    (r'D:\TS\Holiday.2004.1080p.mkv', None),            # a folder's name is not the release's
    (r'D:\rec\news.ts', None),                         # an MPEG-TS recording, not a telesync
    (r'D:\TS\Tsunami.2004.1080p.mkv', None),
    (r'D:\x\Film.mkv', None),
    # Remux only in the file name or a Blu-ray's folder layout
    (r'D:\Videos\Remux queue\holiday.mkv', None),
    (r'D:\remux\Film.2019.1080p.mkv', None),
    (r'D:\x\BDMV\notes.mp4', None),
    (r'D:\Videos\Remux queue\Film.2019.1080p.BluRay.REMUX.AVC-GROUP.mkv', 'remux'),
    (r'D:\x\Film\BDMV\index.bdmv', 'remux'),
    (r'D:\m\Movie\BDMV\STREAM\00800.M2TS', 'remux'),
    (r'D:/m/Movie/BDMV/STREAM/00800.m2ts', 'remux'),
    (r'D:\m\Movie\BDMV\STREAM\SSIF\00000.ssif', 'remux'),     # a 3D disc's streams
    (r'D:\m\Movie (2019) BDRemux 1080p.mkv', 'remux'),
    ('https://www.youtube.com/watch?v=TS', None),       # stream titles are not release names
    ('', None),
])
def test_auto_release_names(source, hint):
    assert auto.source_hint(source) == hint


# Release names, and home and ordinary names that must stay words: a short tag counts only with
# release words after it and the release's year before it, or in a -GROUP name without spaces before a
# source or codec. "Garden 2024 cam" and "IMG_2024_cam" read as releases: such a name has nothing else to tell them apart.
@pytest.mark.parametrize('source,hint', [
    (r'D:\m\Movie.2024.CAM.x264-GRP.mkv', 'cam'),
    (r'D:\m\Movie.2024.TS.mkv', 'cam'),
    (r'D:\m\Movie (2024) [CAM].mp4', 'cam'),
    (r'D:\m\Movie.2024.CAM-GRP.mkv', 'cam'),
    (r'D:\m\Movie_2024_CAM_x264.mkv', 'cam'),
    (r'D:\m\Movie.2024.HQ.CAM.AAC.mp4', 'cam'),
    (r'D:\m\[GRP] Movie (2024) TS 1080p.mkv', 'cam'),
    (r'D:\m\Movie.2024.NEW.SOURCE.TS.V2.XviD-GRP.avi', 'cam'),
    (r'D:\m\Movie 2024 HDTS 720p.mp4', 'cam'),
    (r'D:\m\Movie.2024.720p.HDCAM-GRP.mp4', 'cam'),
    (r'D:\m\Movie 2024 TC.avi', 'cam'),
    (r'D:\m\Movie.2024.TELECINE.x264.mkv', 'cam'),
    (r'D:\m\Movie.2024.CAM.1080p.mkv', 'cam'),
    (r'D:\m\movie.2024.cam.mp4', 'cam'),
    (r'D:\m\Movie.2024.2160p.UHD.BluRay.REMUX.HDR.HEVC.Atmos-GRP.mkv', 'remux'),
    (r'D:\m\Movie (2019) BDRemux 1080p.mkv', 'remux'),
    (r'D:\m\Movie.2019.1080p.Remux.mkv', 'remux'),
    (r'D:\m\Movie.2019.1080p.BluRay.REMUX.AVC-GRP\grp-movie-1080p.mkv', None),
    (r'D:\m\Movie\BDMV\STREAM\00800.M2TS', 'remux'),
    (r'D:/m/Movie/BDMV/STREAM/00800.m2ts', 'remux'),
    (r'D:\m\Movie\BDMV\STREAM\SSIF\00000.ssif', 'remux'),
    (r'D:\v\Backyard cam 1080p.mp4', None),
    (r'D:\v\Front door cam 2024-05-01 720p.mp4', None),
    (r'D:\v\Driveway.Cam.2024.mp4', None),
    (r'D:\v\Bird feeder cam HEVC.mp4', None),
    (r'D:\v\Office cam x264.mkv', None),
    (r'D:\v\holiday.cam.part-two.mp4', None),
    (r'D:\v\garden.cam.2024-final.mp4', None),
    (r'D:\v\Band Live (TS) 2160p.mkv', None),
    (r'D:\v\Concert TS 1080p.mkv', None),
    (r'D:\v\Lecture 3 - TS 1080p.mp4', None),
    (r'D:\v\rec.ts', None),
    (r'D:\v\news 2024.ts', None),
    (r'D:\v\GoPro cam 4K.mp4', None),
    (r'D:\v\Webcam 1080p.mp4', None),
    (r'D:\v\Remux test.mkv', 'remux'),
    (r'D:\v\my remux of holiday.mkv', 'remux'),
    (r'D:\v\Dashcam 2024 1080p.mp4', None),
    (r'D:\v\scr 1080p.mp4', None),
    (r'D:\v\Kitchen - cam - 1080p.mp4', None),
    (r'D:/m/Movie.2024.HQ.CAM.x264-GRP.mkv', 'cam'),
    (r'D:/m/Movie.CAM.x264-GRP.mkv', 'cam'),
    (r'D:/m/Movie 2024 CAM.mkv', 'cam'),
    (r'D:/m/Movie.2024.NEW.SOURCE.CAM-GRP.mkv', 'cam'),
    (r'D:/m/Movie.2024.720p.TS.x264-GRP.mkv', 'cam'),
    (r'D:/m/Movie 2 (2024) TS 720p x264.mkv', 'cam'),
    (r'D:/m/Movie.2024.TS.LINE.AUDIO.mkv', 'cam'),
    (r'D:/m/Movie.TS.mkv', None),
    (r'D:/m/Movie CAM x264.mkv', None),
    (r'D:/m/Movie.4721.2017.CAM.mkv', 'cam'),
    (r'D:/m/Movie_2024_TC_AAC.mp4', 'cam'),
    (r'D:/m/Movie.2024.SCR.mkv', 'cam'),
    (r'D:/m/Movie [2024] HDCAM.mkv', 'cam'),
    (r'D:/m/Movie.2024.1080p.WEB-DL.mkv', None),
    (r'D:/v/Christmas 2023 cam 2.mp4', None),
    (r'D:/v/Paris 2019 GoPro cam.mp4', None),
    (r'D:/v/Vacation 2023 - dash cam.mp4', None),
    (r'D:/v/Garden 2024 cam.mp4', 'cam'),
    (r'D:/v/Office_cam_x264.mkv', None),
    (r'D:/v/front_door_cam_h264.mp4', None),
    (r'D:/v/cam_2024-05-01_12-00-00.mp4', None),
    (r'D:/v/Front door cam 01.05.2024.mp4', None),
    (r'D:/v/Recording 2024-05-01 TS.mp4', None),
    (r'D:/v/Zoom 2024 TS meeting.mp4', None),
    (r'D:/v/Bird feeder cam HEVC.mp4', None),
    (r'D:/v/Webcam 2024.mp4', None),
    (r'D:/v/IMG_2024_cam.mp4', 'cam'),
    (r'D:/v/Doorbell.Cam.HEVC.mp4', None),
    (r'D:/v/stream 2024 tc 3.mkv', None),
])
def test_auto_release_names_and_home_names(source, hint):
    assert auto.source_hint(source) == hint


@pytest.mark.parametrize('source,hint', [
    # dotted codec and audio forms are one word each, and the release's other words follow the tag
    (r'D:\m\Movie.2024.TS.DD5.1.x264-GRP.mkv', 'cam'),
    (r'D:\m\Movie.2024.CAM.H.264-GRP.mkv', 'cam'),
    (r'D:\m\Movie 2024 HDRip TS AAC2.0.mkv', 'cam'),
    (r'D:\m\Movie.2024.TS.XviD.AC3.5.1-GRP.avi', 'cam'),
    (r'D:\m\Movie.2024.TS.DDP5.1.H.264-GRP.mkv', 'cam'),
    (r'D:\m\Movie.2024.CAM.TrueHD.7.1.Atmos-GRP.mkv', 'cam'),
    (r'D:\m\Movie 2024 TS HC ENGSUBS 1.4GB.mp4', 'cam'),
    (r'D:\m\Movie.2024.CAM.DUBBED.READNFO.x264-GRP.mkv', 'cam'),
    (r'D:\m\Movie.2024.TC.10bit.LIMITED.INTERNAL-GRP.mkv', 'cam'),
    (r'D:\m\Heist.8.2024.CAM.mkv', 'cam'),             # other numbers are cut: 2024 is the year
    (r'D:\v\Christmas 2023 cam 2.mp4', None),           # a bare number is no release word
    # the accepted trade-off: "<words> <year> cam" with release words around reads as a release
    (r'D:\v\Garden 2024 cam HD.mp4', 'cam'),
    (r'D:\v\Trip 2023 HD cam.mp4', 'cam'),
    (r'D:\v\Lecture 2024 TS 1080p.mp4', 'cam'),
])
def test_auto_release_names_with_dotted_and_other_release_words(source, hint):
    assert auto.source_hint(source) == hint


@pytest.mark.parametrize('source,hint', [
    # DTS-HD MA and DTS-X with their channels are one audio word
    (r'D:\m\Movie.2024.TS.DTS-HD.MA.5.1.x264-GRP.mkv', 'cam'),
    (r'D:\m\Movie 2024 TS DTS-HD MA 5.1.mkv', 'cam'),
    (r'D:\m\Movie.2024.CAM.DTS-HD.mkv', 'cam'),
    (r'D:\m\Movie 2024 CAM DTS-HD 1080p.mkv', 'cam'),
    (r'D:\m\Movie 2024 CAM DTSX 7.1.mkv', 'cam'),
    (r'D:\m\Movie.2024.CAM.DTS-X.7.1-GRP.mkv', 'cam'),
    # a release's languages are release words after the tag
    (r'D:\m\Movie 2024 CAM Hindi.mp4', 'cam'),
    (r'D:\m\Movie.2024.TS.ENG.x264-GRP.mkv', 'cam'),
    (r'D:\m\Movie.2024.TS.MULTi.VOSTFR.mkv', 'cam'),
    (r'D:\m\Movie.2024.TS.ESP.mkv', 'cam'),
    (r'D:\m\Movie (2024) CAM Dual-Audio.mkv', 'cam'),
    (r'D:\m\Movie 2024 CAM Dual-Audio 1080p.mkv', 'cam'),
    (r'D:\m\Movie 2024 CAM Multi-Audio 1080p.mkv', 'cam'),
    # ... and only there: before it they are ordinary words
    (r'D:\m\Movie 2024 Hindi CAM.mp4', None),
    (r'D:\v\Wedding 2023 multi cam.mp4', None),
    (r'D:\v\Car 2024 dual cam.mp4', None),
    (r'D:\v\Hotel 2024 spa cam.mp4', None),
    (r'D:\v\Hotel 2024 cam spa.mp4', None),
    (r'D:\v\Paris 2019 cam French Riviera.mp4', None),    # one language word makes no release
    (r'D:\v\Trip 2023 cam Italian.mp4', 'cam'),           # the trade-off: "<words> <year> cam" with release words
    # a -GROUP ending is no word of a name with spaces either, after a source or codec, a resolution or
    # an audio codec
    (r'D:\m\Movie 2024 CAM x264-GRP.mkv', 'cam'),
    (r'D:\m\Movie (2024) TS 720p x264-GRP.mkv', 'cam'),
    (r'D:\m\Movie 2024 CAM AAC2.0-GRP.mkv', 'cam'),
    (r'D:\m\Movie 2024 CAM 1080p-GRP.mkv', 'cam'),
    (r'D:\v\Garden 2024 cam take-two.mp4', None),
    (r'D:\v\Christmas 2023 cam 2-final.mp4', None),
    (r'D:\v\Garden 2024 cam-front.mp4', None),
    (r'D:\v\Zoom 2024 TS-final.mp4', None),
    (r'D:\v\Party 2023 cam new-year.mp4', None),
    (r'D:\v\Concert 2023 cam line-up.mp4', None),
    (r'D:\v\Garden 2024 cam hd-clip.mp4', None),
    (r'D:\v\Sunset 2024 cam 4k-final.mp4', None),
    # ... but a name without a year counts by its -GROUP only without spaces
    (r'D:\m\Movie CAM x264-GRP.mkv', None),
    (r'D:\v\Office cam x264-final.mkv', None),
    # a last word that is release vocabulary whole is no -GROUP ending (so a name without a year
    # has no -GROUP to count by)
    (r'D:\m\Movie.2024.CAM.WEB-DL.mkv', 'cam'),
    (r'D:\m\Movie 2024 TS WEB-DL.mkv', 'cam'),
    (r'D:\m\Movie.CAM.x264.Dual-Audio.mkv', None),
    (r'D:\m\Movie.CAM.x264.DTS-HD.mkv', None),
])
def test_auto_release_names_with_dts_hd_languages_and_a_group_after_spaces(source, hint):
    assert auto.source_hint(source) == hint


def test_auto_release_names_decide_before_the_rate():
    assert auto.choose('h264', 30e6, 1920, 1080, 24, hint='cam') == auto.Choice('compressed', 'camera or telesync release')
    assert auto.choose('h264', 0.5e6, 1920, 1080, 24, hint='remux') == auto.Choice(None, 'Blu-ray remux')
    assert auto.choose('h264', None, 1920, 1080, 24, hint='remux').reason   # decided without a bitrate
    assert auto.choose('ffv1', 1e6, 1920, 1080, 24, hint='cam').preset is None


def test_auto_bitrate_estimate_measures_only_without_a_whole_stream_rate():
    e = auto.BitrateEstimate()
    assert e.value is None and not e.measured
    e.average = 30e6
    assert e.value == 30e6
    e.declared = 20e6
    assert e.value == 20e6
    for b in (None, 0, 'x', 9e6, 11e6):
        e.add_sample(b)
    assert e.value == 20e6 and not e.measured
    e.add_sample(40e6)
    assert e.measured and e.value == 20e6     # a quiet start does not undercut the declared rate
    for b in (40e6, 40e6):
        e.add_sample(b)
    assert statistics.median(e.samples) == 40e6 and e.value == 20e6    # nor does a busy one exceed it
    e.samples = [9e6, 11e6, 40e6]
    e.declared = e.average = None
    assert e.value == 11e6
    e.add_sample(1e6)
    e.add_sample(1e6)
    assert e.value == 9e6


def test_declared_video_bitrate_from_yt_dlp_info():
    merged = {'requested_formats': [{'vcodec': 'vp09.00.51.08', 'acodec': 'none', 'vbr': 2500.5, 'tbr': 2500.5},
                                    {'vcodec': 'none', 'acodec': 'opus', 'abr': 130}]}
    assert auto.declared_video_bitrate(merged) == 2500500.0
    assert auto.declared_video_bitrate({'vcodec': 'avc1', 'acodec': 'mp4a', 'tbr': 900}) == 900e3
    assert auto.declared_video_bitrate({'vcodec': 'avc1', 'acodec': 'mp4a'}) is None
    assert auto.declared_video_bitrate({'requested_formats': [{'vcodec': 'none', 'abr': 130}]}) is None
    assert auto.declared_video_bitrate(None) is None
