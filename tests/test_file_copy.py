# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""The file's set (luxacris.file_copy): what a processed copy's mpv is told, from the planning player's."""
import dataclasses

import pytest

from luxacris import config as C, display_output as D, display_probe as P, file_copy as F, motion as M
from luxacris import player_motion as PM, view_math as V

FPS = 24000 / 1001
SIZE = (3840, 2160)
DENOISE = 'C:\\T\\Shaders\\denoise-1920x1080-8bit-22-medium-c1b10aeb48fd-pregrain1.glsl'
# A planning player's mpv on an HDR display: the picture's options and others
WINDOW = {
    'dither': False, 'dither-depth': 10, 'sid': 1, 'target-colorspace-hint': True, 'target-peak': 1470,
    'target-prim': 'bt.2020', 'target-trc': 'pq', 'target-gamut': '0.669922,0.311523,0.273438,0.65918,0.15332,'
    '0.044922,0.3125,0.329102', 'hdr-reference-white': 160, 'scale': 'ewa_lanczossharp', 'hdr-trims': True,
    'tone-mapping': 'spline', 'video-output-levels': 'limited', 'hdr-peak-percentile': 99.995003,
    'glsl-shader-opts': {'motion_dur': '0.041708333291625', 'motion_pause': '1', 'levels_gain': '1.1'},
    'video-sync': 'display-resample', 'audio-delay': 0.067, 'volume': 40, 'wid': 1234, 'mute': True,
    'input-ipc-server': '\\\\.\\pipe\\luxacris', 'force-render': True, 'pause': True,
}
CHAIN = C.ShaderChain([DENOISE, 'C:\\T\\Shaders\\motion-3840x2160-pq-fbc723fd4a73.glsl',
                       'C:\\T\\Shaders\\room-dim-1000nits-0123456789ab.glsl',
                       'C:\\T\\Shaders\\dither-ed-10bit-9446e837bab3.glsl'],
                      ['denoise', 'motion', 'room', 'dither'])


def plan(kind, made, window=WINDOW, chain=CHAIN, setup=None, level='off', picture=SIZE, **kw):
    return F.file_options(window, chain, F.Video(FPS, kind), setup or D.DisplaySetup(), level, picture,
                          shaders=made, build=tuple(D.BUILD_OPTIONS), **kw)


def names(paths):
    return [str(p).replace('\\', '/').rsplit('/', 1)[1] for p in paths]


def test_an_sdr_source_makes_an_sdr_file(tmp_path):
    out, lag, motion_off = plan('sdr', tmp_path)
    assert out['glsl-shaders'] == [DENOISE]                 # no Motion (Off), Room and Dither not loaded
    assert {k: out.get(k) for k in ('dither', 'dither-depth', 'sid', 'target-colorspace-hint', 'target-prim',
                                    'target-trc', 'target-peak', 'hdr-reference-white', 'video-output-levels',
                                    'inverse-tone-mapping', 'gamut-mapping-mode')} == {
        'dither': 'no', 'dither-depth': 'no', 'sid': 'no', 'target-colorspace-hint': 'no', 'target-prim': 'bt.709',
        'target-trc': 'bt.1886', 'target-peak': None, 'hdr-reference-white': None, 'video-output-levels': None,
        'inverse-tone-mapping': None, 'gamut-mapping-mode': 'clip'}             # the exact conversion to BT.709
    assert out['tone-mapping'] == 'spline' and out['scale'] == 'ewa_lanczossharp'   # the video's own, the chain's
    assert out['video-sync'] == 'display-desync' and out['video-sync-max-video-change'] == 0
    assert F.RATE not in out and lag == 0.0 and motion_off == 'Off'
    # the player's choices for SDR video on an HDR output do not reach an SDR file; nor does the peak
    for setup in (D.DisplaySetup(sdr_mode='brighter', sdr_white=300), D.DisplaySetup(sdr_mode='expand', sdr_peak=600),
                  D.DisplaySetup(sdr_wide=True)):
        assert plan('sdr', tmp_path, setup=setup).options == out
    assert plan('sdr', tmp_path, peak=1470).options == out


def test_an_hdr_source_makes_hdr10_at_the_peak(tmp_path):
    out = plan('hdr', tmp_path).options
    assert {k: out.get(k) for k in ('target-prim', 'target-trc', 'target-gamut', 'target-peak',
                                    'target-colorspace-hint', 'hdr-reference-white')} == {
        'target-prim': 'bt.2020', 'target-trc': 'pq', 'target-gamut': 'bt.2020', 'target-peak': 1000,
        'target-colorspace-hint': 'no', 'hdr-reference-white': None}
    assert plan('hdr', tmp_path, peak=1470).options['target-peak'] == 1470
    off = plan('hdr', tmp_path, setup=D.DisplaySetup(tone_peak_detect=False, tone_contrast=0.3)).options
    assert off['hdr-compute-peak'] == 'no' and off['hdr-contrast-recovery'] == 0.3   # the viewer's tone choices
    # the build's own options only where this mpv has them
    assert 'hdr-trims' not in F.file_options(
        {k: v for k, v in WINDOW.items() if k != 'hdr-trims'}, CHAIN, F.Video(FPS, 'hdr'), D.DisplaySetup(), 'off',
        SIZE, shaders=tmp_path).options


def test_only_the_pictures_options_reach_a_file(tmp_path):
    out = plan('hdr', tmp_path).options
    assert not {'volume', 'wid', 'mute', 'input-ipc-server', 'force-render', 'pause', 'audio-delay'} & set(out)
    assert out['glsl-shader-opts'] == {'levels_gain': '1.1'}         # the chain's own; nothing of the window's Motion
    assert all(F.picture_option(name) or name in F.SET for name in out)
    # a name mpv keeps only to say that its option is gone is not read: asking writes that warning to the copy's log
    assert F.picture_option('gamut-mapping-mode') and F.picture_option('tone-mapping-max-boost')
    assert not any(F.picture_option(name) for name in ('gamut-warning', 'gamut-clipping', 'gamma-auto',
                                                       'tone-mapping-desaturate', 'tone-mapping-desaturate-exponent'))


def test_a_subtitle_track_drawn_is_the_files_with_the_players_look_and_none_otherwise(tmp_path):
    """No subtitles in a file's picture but the track drawn: its id, the planning player's subtitle options (the
    viewer's look as the player sets it) but those that load or hide subtitles and its delay, and the subtitle
    files in mpv's order, none found by mpv itself. Its delay is the one asked and the file's Motion lag, once
    (the planning mpv's holds its own lag)."""
    window = {**WINDOW, 'sub-scale': 1.2, 'sub-delay': 0.5, 'sub-color': '#FFFF00', 'image-subs-scale': 'spline36',
              'sub-files': ['C:\\x.srt'], 'sub-visibility': False, 'sub-auto': 'fuzzy', 'sub-ass-shaper': 'simple'}
    plain = plan('sdr', tmp_path, window=window).options
    assert plain['sid'] == 'no' and not [name for name in plain if name.startswith(('sub-', 'image-subs-'))]
    drawn = plan('sdr', tmp_path, window=window, drawn=3, subtitle_files=['C:\\a.srt', 'C:\\b.ass'],
                 sub_delay=0.2).options
    assert drawn['sid'] == 3 and drawn['sub-auto'] == 'no' and drawn['sub-files'] == ['C:\\a.srt', 'C:\\b.ass']
    assert {name: drawn[name] for name in ('sub-scale', 'sub-delay', 'sub-color', 'image-subs-scale')} == {
        'sub-scale': 1.2, 'sub-delay': 0.2, 'sub-color': '#FFFF00', 'image-subs-scale': 'spline36'}
    moving = plan('sdr', tmp_path, window=window, level='smooth', rate=60.0, drawn=3, sub_delay=0.2)
    assert moving.lag > 0 and moving.options['sub-delay'] == pytest.approx(0.2 + moving.lag, abs=1e-6)
    assert 'sub-visibility' not in drawn and 'sub-ass-shaper' not in drawn       # shown; a replaced name not read
    assert 'sub-files' not in plan('sdr', tmp_path, window=window, drawn=2).options    # a track of the video's own
    assert '--sid=3' in F.arguments(drawn) and '--sub-files-append=C:\\b.ass' in F.arguments(drawn)


def test_motion_at_the_videos_rate_has_no_picture_and_says_why(tmp_path):
    # the planning player's own rate for its window is not the file's: a picture a frame of the video
    assert F.RATE not in plan('sdr', tmp_path, window={**WINDOW, F.RATE: 60.0}).options
    assert plan('sdr', tmp_path, window={**WINDOW, F.RATE: 60.0}, rate=50.0).options[F.RATE] == 50.0
    out, lag, motion_off = plan('sdr', tmp_path, level='smooth')
    assert out['glsl-shaders'] == [DENOISE] and out['glsl-shader-opts'] == {'levels_gain': '1.1'}
    assert lag == 0.0 and F.DELAY not in out
    assert motion_off == 'Not needed · the display is not faster than the video'


def test_motion_at_a_set_rate_is_the_players_for_that_rate(tmp_path):
    out, lag, motion_off = plan('sdr', tmp_path, level='smooth', rate=59.94, audio_offset=0.2)
    shader = M.shader_name(3840, 2160, 'sdr')
    assert names(out['glsl-shaders']) == [names([DENOISE])[0], shader] and (tmp_path / shader).is_file()
    assert out['glsl-shader-opts'] == {'levels_gain': '1.1', **M.shader_opts('smooth', 59.94, FPS, 1.0, epoch=1)}
    assert lag == M.lag(FPS) and out[F.DELAY] == round(0.2 + M.lag(FPS), 3) and motion_off == ''
    assert out[F.RATE] == 59.94
    hdr = plan('hdr', tmp_path, level='smooth', rate=59.94).options
    assert names(hdr['glsl-shaders'])[-1] == M.shader_name(3840, 2160, 'pq')          # Motion's units: the output's
    # made for the rectangle the picture has in the file
    narrow = plan('sdr', tmp_path, level='smooth', rate=59.94, picture=(3840, 1608)).options
    assert names(narrow['glsl-shaders'])[-1] == M.shader_name(3840, 1608, 'sdr')
    # Remove judder at a rate whose frames are already even: no picture, in the player's words
    even = plan('sdr', tmp_path, level='even', rate=FPS * 2)
    assert even.lag == 0.0 and even.motion_off == 'Not needed · every frame is already shown for the same time'
    assert even.options['glsl-shaders'] == [DENOISE]


def test_the_viewers_pictures_per_second_cap_holds_for_the_files_rate(tmp_path):
    # a cap at or above the file's rate changes nothing; one below the rate's lowest step leaves Motion out, as
    # on a display of that rate, and says so in the player's words
    free = plan('sdr', tmp_path, level='smooth', rate=60.0)
    assert plan('sdr', tmp_path, level='smooth', rate=60.0, cap=60) == free and free.motion_off == ''
    capped = plan('sdr', tmp_path, level='smooth', rate=60.0, cap=40)
    assert capped.options['glsl-shaders'] == [DENOISE] and capped.lag == 0.0 and F.DELAY not in capped.options
    assert capped.motion_off.startswith('Off · capped at 40 fps')
    # the cap is Partial's and Smooth's: Remove judder runs under it
    even = plan('sdr', tmp_path, level='even', rate=60.0)
    assert plan('sdr', tmp_path, level='even', rate=60.0, cap=40) == even and even.motion_off == ''


def test_a_videos_own_state_is_the_files_but_the_view():
    extras = {'picture': {'post': {'sharpen': True}}, 'edition': 1, 'audio_offset': 0.12, 'secondary_sid': 3,
              'view': {'mode': 'crop-2.39', 'zoom': 0.4, 'aspect': '16:9', 'crop': '3840x1608+0+276'}}
    assert F.file_extras(extras) == {'picture': {'post': {'sharpen': True}}, 'edition': 1, 'audio_offset': 0.12,
                                     'view': {'mode': 'fit', 'aspect': '16:9'}}
    assert extras['view']['mode'] == 'crop-2.39'                        # the player's own record is not changed
    # no aspect correction: no view of its own (Fit); nothing kept: nothing
    assert F.file_extras({'view': {'mode': 'fill'}, 'edition': 2}) == {'edition': 2}
    assert F.file_extras(None) == {} and F.file_extras({'view': 'broken'}) == {}


def test_shaders_are_taken_by_the_stage_the_player_set_them_at(tmp_path):
    """A viewer's own shader named like one of the player's is theirs: kept where a stage's is left out, and Motion
    lands at its stage (config.PIPELINE: before Sharpen)."""
    chain = C.ShaderChain(['C:\\T\\upscale-1.glsl', 'C:\\Mine\\dither-mine.glsl', 'C:\\T\\sharpen-medium-2.glsl',
                           'C:\\Mine\\motion-mine.glsl', 'C:\\T\\dither-ed-10bit-3.glsl'],
                          ['upscale', 'custom_scaled', 'sharpen', 'custom_output', 'dither'])
    out = plan('sdr', tmp_path, chain=chain, level='smooth', rate=59.94).options
    assert names(out['glsl-shaders']) == ['upscale-1.glsl', 'dither-mine.glsl', M.shader_name(3840, 2160, 'sdr'),
                                          'sharpen-medium-2.glsl', 'motion-mine.glsl']
    assert 'glsl-shaders' not in plan('sdr', tmp_path, chain=C.ShaderChain()).options


def test_the_sound_is_delayed_by_the_films_offset_and_motions_lag(tmp_path):
    assert plan('sdr', tmp_path, audio_offset=0.2, level='smooth').options[F.DELAY] == 0.2   # no Motion at its rate
    assert F.DELAY not in plan('sdr', tmp_path).options      # the window's own (the screen's lag) is not a file's
    late = plan('sdr', tmp_path, audio_offset=-0.1, level='smooth', rate=59.94)
    assert late.options[F.DELAY] == round(M.lag(FPS) - 0.1, 3)


def test_every_setup_field_is_decided():
    """Each field of the player's DisplaySetup is the viewer's choice about the picture (kept) or the display's (the
    file's own value); a field the list does not name stops the copy."""
    assert set(F.SETUP_FIELDS) == {f.name for f in dataclasses.fields(D.DisplaySetup)}
    newer = dataclasses.make_dataclass('Newer', [('glow', bool, dataclasses.field(default=False))],
                                       bases=(D.DisplaySetup,), frozen=True)
    with pytest.raises(F.Undecided):
        F.file_setup(newer(), 'sdr', 1000)
    hdr = F.file_setup(D.DisplaySetup(mode='sdr', peak=400, tone_curve='bt.2390', room='bright'), 'hdr', 800)
    assert (hdr.mode, hdr.peak, hdr.tone_curve, hdr.room) == ('hdr10', 800, 'bt.2390', 'dark')
    sdr = F.file_setup(D.DisplaySetup(mode='hdr10', peak=400), 'sdr', 800)
    assert (sdr.mode, sdr.peak) == ('sdr', None)


def test_a_profile_and_the_displays_own_do_not_reach_a_file(tmp_path):
    own = D.DisplaySetup(icc_mode='file', icc_file='C:\\icc\\native.icm', output_range='limited', room='bright',
                         tone_mapper='display', tone_peak_detect=False)
    for kind in ('sdr', 'hdr'):
        props = F.rule(kind, own, 1000)
        assert props['icc-profile'] == '' and props['icc-profile-auto'] is False
        assert props['video-output-levels'] == 'auto' and props['target-colorspace-hint-mode'] == 'target'
    out = plan('sdr', tmp_path, setup=own).options
    assert out['target-prim'] == 'bt.709' and out['target-trc'] == 'bt.1886' and 'icc-profile' not in out
    hdr = plan('hdr', tmp_path, setup=own).options
    assert hdr['hdr-compute-peak'] == 'no' and hdr['target-peak'] == 1000       # a picture choice kept; the form's
    # the display in front of the viewer is not asked: the file's display has no white, peak or primaries of its own
    assert F.FILE_HDR == P.DisplayInfo(name='a file', hdr_enabled=True, hdr_supported=True, advanced_color=True)


def test_every_view_setting_is_decided(tmp_path, monkeypatch):
    """Each of the player's view settings, and of mpv's fit, is decided once: the aspect override (the source's
    shape corrected) stays; Fill, Zoom, pan, alignment and a crop (the viewer's screen) do not; a view setting of
    the player's the list does not name stops the copy."""
    assert set(V.view_properties()) <= set(F.VIEW)
    view = {**V.view_properties('fill', zoom=0.3, aspect='4:3', crop='1920x800+0+140'), 'video-pan-x': 0.1,
            'video-align-y': -1, 'keepaspect': False, 'video-unscaled': True}
    out = plan('sdr', tmp_path, window={**WINDOW, **view}).options
    assert out['video-aspect-override'] == '4:3'
    assert not {name for name, why in F.VIEW.items() if why is not F.KEEP} & set(out)
    assert all(F.picture_option(name) for name in F.VIEW)
    monkeypatch.setattr(V, 'view_properties', lambda *a, **k: {'video-glow': '1'})
    with pytest.raises(F.Undecided):
        plan('sdr', tmp_path)


def test_file_motion_answers_the_players_refusals_for_faster_forms(tmp_path):
    """Frames faster than the refreshes (59.94 in 50 Hz): a turned video and a chain that reads three frames ahead
    before Motion are refused in the player's words."""
    assert F.file_motion('smooth', (1920, 1080), 'sdr', 50.0, 59.94, tmp_path)[0] is not None
    turned = F.file_motion('smooth', (1920, 1080), 'sdr', 50.0, 59.94, tmp_path, rotate=90)
    assert turned[0] is None and turned[3] == 'Off · frames skipped: not for a video turned by 90° yet'
    ahead = tmp_path / 'denoise-1920x1080-8bit-0123456789ab.glsl'
    ahead.write_text('//!HOOK LUMA\n//!BIND HOOKED\n//!BIND NEXT3_LUMA\n', encoding='utf-8')
    blocked = F.file_motion('smooth', (1920, 1080), 'sdr', 50.0, 59.94, tmp_path,
                            chain=C.ShaderChain([str(ahead)], ['denoise']))
    assert blocked[0] is None and blocked[3] == 'Off · frames skipped: not with Denoise yet'
    # the stages after Motion do not count: file_options hands it the ones before
    after = C.ShaderChain([str(ahead)], ['custom_output'])
    video = F.Video(59.94, 'sdr')
    late = F.file_options({}, after, video, D.DisplaySetup(), 'smooth', (1920, 1080), rate=50.0, shaders=tmp_path)
    assert late.motion_off == '' and len(late.options['glsl-shaders']) == 2
    # and it hands Motion the stages before it and the video's turn
    before = F.file_options({}, C.ShaderChain([str(ahead)], ['denoise']), video, D.DisplaySetup(), 'smooth',
                            (1920, 1080), rate=50.0, shaders=tmp_path)
    assert before.motion_off == blocked[3] and before.options['glsl-shaders'] == [str(ahead)]
    turned = F.file_options({}, C.ShaderChain([], []), F.Video(59.94, 'sdr', 90), D.DisplaySetup(), 'smooth',
                            (1920, 1080), rate=50.0, shaders=tmp_path)
    assert turned.motion_off == 'Off · frames skipped: not for a video turned by 90° yet'


def test_the_set_as_mpvs_arguments():
    options = {'glsl-shaders': ['C:\\a b\\one.glsl', 'C:\\two.glsl'], 'glsl-shader-opts': {'a': 1.0, 'b': '0.5'},
               'dither': 'no', 'hdr-trims': True, 'target-peak': 1000.0, 'video-sync-max-video-change': 0,
               'vf': [{'name': 'format', 'label': 'luxacris-display', 'enabled': True,
                       'params': {'colorlevels': 'limited'}},
                      {'name': 'pullup', 'enabled': False, 'params': {}}, {'name': 'bwdif', 'params': {}}]}
    assert F.arguments(options) == [
        '--dither=no', '--glsl-shader-opts=a=1,b=0.5', '--glsl-shaders-clr', '--glsl-shaders-append=C:\\a b\\one.glsl',
        '--glsl-shaders-append=C:\\two.glsl', '--hdr-trims=yes', '--target-peak=1000',
        '--vf=@luxacris-display:format=colorlevels=limited,bwdif', '--video-sync-max-video-change=0']
    assert F.same(99.995, 99.995003) and F.same('auto', 'auto') and not F.same(1000, 1470) and F.same(False, 'no')


def test_the_files_size_keeps_the_pictures_shape_inside_the_frame_chosen():
    assert F.file_size((1920, 1080), 'video') == (1920, 1080) and F.file_size((1920, 1080), '4k') == (3840, 2160)
    assert F.file_size((3840, 1608), '1080p') == (1920, 804)        # a scope film: the frame's width, its own shape
    assert F.file_size((1440, 1080), '4k') == (2880, 2160)          # a 4:3 picture: the frame's height
    assert F.file_size((720, 405), 'video') == (720, 404)           # an encoder's 4:2:0 picture has even sides
    assert F.file_size((853, 480), '1080p') == (1920, 1080)
    with pytest.raises(ValueError):
        F.file_size((0, 1080), '4k')
    assert set(F.SIZES) == {'video', '1080p', '4k'}


def test_the_command_writes_the_plan_with_the_encoder_and_the_track(tmp_path):
    made = plan('hdr', tmp_path, level='smooth', rate=60.0)
    line = F.command('mpv.exe', r'C:\films\a b.mkv', r'D:\out\a b.mkv.part', made, (3840, 2160), 'amf', track=2,
                     cache=('--gpu-shader-cache=yes',))
    assert line[:2] == ['mpv.exe', r'C:\films\a b.mkv'] and '--no-config' in line and '--gpu-shader-cache=yes' in line
    for argument in F.arguments(made.options):
        assert argument in line
    assert line[line.index('--vo=gpu-next-lavc'):] == [
        '--vo=gpu-next-lavc', '--gpu-next-lavc-w=3840', '--gpu-next-lavc-h=2160', '--gpu-next-lavc-format=p010',
        f'--gpu-next-lavc-drain={M.lag(FPS):.6f}', '--untimed', r'--o=D:\out\a b.mkv.part', '--of=matroska',
        '--ovc=hevc_amf', f'--ovcopts={F.ENCODERS["amf"].options}', '--aid=2', '--oac=flac',
        '--audio-channels=auto']               # every channel of the track: mpv's own default writes two
    assert not [a for a in line if a.startswith('--edition')]
    assert '--edition=1' in F.command('mpv.exe', 'a.mkv', 'b.part', made, (3840, 2160), 'amf', edition=1)
    # at the video's own rate nothing is held past the end; without a track the file has no sound; x265's form
    own = F.command('mpv.exe', 'a.mkv', 'b.part', plan('sdr', tmp_path, level='smooth'), (1920, 1080), 'x265')
    assert not [a for a in own if 'drain' in a] and own[-1] == '--audio=no' and '--oac=flac' not in own
    assert '--audio-channels=auto' not in own
    assert '--gpu-next-lavc-format=yuv420p10' in own and '--ovc=libx265' in own
    # every encoder is HEVC at 10 bits in a form the output has
    for encoder in F.ENCODERS.values():
        assert encoder.form in ('p010', 'yuv420p10') and 'main10' in encoder.options and 'hevc' in encoder.codec \
            or encoder.codec == 'libx265'


def test_each_gpu_encoder_is_asked_for_a_constant_quantizer():
    """The one rate control every GPU of the three makers has, in each encoder's own words. Intel's needs the
    flag: without it the same number asks for its ICQ mode, at the lowest quality."""
    asked = {key: dict(pair.split('=', 1) for pair in F.ENCODERS[key].options.split(','))
             for key in ('amf', 'nvenc', 'qsv')}
    assert asked['amf']['rc'] == 'cqp' and asked['amf']['qp_i'] == asked['amf']['qp_p'] == '20'
    assert asked['nvenc']['rc'] == 'constqp' and asked['nvenc']['qp'] == '20'
    assert asked['qsv']['flags'] == '+qscale' and int(asked['qsv']['global_quality']) == 20 * 118


def test_motions_auto_answers_for_the_files_rate():
    video = F.Video(FPS, 'sdr')
    assert F.motion_level(False, 'partial', video, 60.0) == 'partial'       # the viewer's own level, at any rate
    assert F.motion_level(True, 'partial', video, 60.0) == PM.auto_answer(FPS, 60.0).level
    assert F.motion_level(True, 'partial', video, None) == PM.auto_answer(FPS, FPS).level
    assert F.motion_level(True, 'smooth', F.Video(60.0, 'sdr'), 60.0) == PM.auto_answer(60.0, 60.0).level
